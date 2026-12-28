#!/usr/bin/env python3
"""Deletion safety: identity check, links, keep list, honest failure reports.

Everything happens in throwaway home folders. Run: python3 tests/test_safe_delete.py
"""
import ctypes
import json
import os
import shutil
import stat
import subprocess
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "bin", "mac-clean")


def write(path, size=65536):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(os.urandom(size))
    return path


def clean(home, *args):
    p = subprocess.run([BIN, "clean", *args, "--json"], capture_output=True, text=True,
                       env=dict(os.environ, HOME=home), cwd="/")
    return p.returncode, json.loads(p.stdout) if p.stdout else None, p.stderr


def keep(home, *lines):
    path = os.path.join(home, ".config/mac-clean/keep")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    return path


def shim(tmp):
    """The real C deletion code, called directly so a swap can be staged between scan and delete."""
    lib = os.path.join(tmp, "shim.dylib")
    subprocess.run(["clang", "-dynamiclib", "-Wall", "-Wextra", "-Werror", "-o", lib,
                    os.path.join(ROOT, "src/sysinfo.c")], check=True)
    c = ctypes.CDLL(lib)
    for fn in (c.mc_remove_tree, c.mc_clear_tree):
        fn.argtypes = [ctypes.c_char_p, ctypes.c_uint64, ctypes.c_uint64]
    return c


def ident(path):
    st = os.lstat(path)
    return st.st_dev, st.st_ino


def case_replaced_folder_is_kept(tmp):
    c = shim(tmp)
    for fn in (c.mc_remove_tree, c.mc_clear_tree):
        target = os.path.join(tmp, "a/cache")
        write(target + "/old")
        was = ident(target)
        os.rename(target, target + ".moved")
        new = write(target + "/new")
        assert fn(target.encode(), *was) == 1
        assert os.path.exists(new)
        shutil.rmtree(os.path.join(tmp, "a"))


def case_folder_swapped_for_link_is_kept(tmp):
    c = shim(tmp)
    for fn in (c.mc_remove_tree, c.mc_clear_tree):
        target = os.path.join(tmp, "a/cache")
        write(target + "/old")
        was = ident(target)
        precious = write(os.path.join(tmp, "a/precious/file"))
        os.rename(target, target + ".moved")
        os.symlink(os.path.dirname(precious), target)
        assert fn(target.encode(), *was) == 1
        assert os.path.exists(precious) and os.path.islink(target)
        shutil.rmtree(os.path.join(tmp, "a"))


def case_links_inside_are_removed_not_followed(home):
    precious = write(home + "/precious/file")
    write(home + "/.npm/_npx/a/f")
    os.symlink(home + "/precious", home + "/.npm/_npx/a/link")
    code, out, err = clean(home, "npm-npx", "--yes")
    assert code == 0, (out, err)
    assert os.path.exists(precious)
    assert os.listdir(home + "/.npm/_npx") == []


def case_many_files_all_go(home):
    for i in range(3000):
        write(home + "/.npm/_npx/d%d/f" % (i % 7) + str(i), 1)
    assert clean(home, "npm-npx", "--yes")[0] == 0
    assert os.listdir(home + "/.npm/_npx") == []


def case_cache_folder_that_is_a_link_is_refused(home):
    precious = write(home + "/precious/file")
    os.makedirs(home + "/.npm")
    os.symlink(home + "/precious", home + "/.npm/_npx")
    write(home + "/.npm/_cacache/f")
    code, out, _ = clean(home, "npm-npx", "npm-cacache", "--yes")
    assert os.path.exists(precious) and os.path.islink(home + "/.npm/_npx"), out
    assert not os.path.exists(home + "/.npm/_cacache/f")


def case_dry_run_deletes_nothing(home):
    f = write(home + "/.npm/_npx/f")
    code, out, _ = clean(home, "npm-npx")
    assert code == 0 and out["dry_run"] and os.path.exists(f)


def case_failure_is_reported_and_not_counted(home):
    write(home + "/.npm/_npx/ok/f", 1 << 20)
    stuck = write(home + "/.npm/_npx/stuck/f", 4 << 20)
    os.chflags(stuck, stat.UF_IMMUTABLE)
    try:
        code, out, _ = clean(home, "npm-npx", "--yes")
        r = out["results"][0]
        assert code == 1 and r["ok"] is False and r["errors"], out
        assert os.path.exists(stuck) and not os.path.exists(home + "/.npm/_npx/ok")
        assert r["bytes"] == out["freed_measured"] == 1 << 20, r["bytes"]
    finally:
        os.chflags(stuck, 0)


def case_read_only_cache_folders_go(home):
    write(home + "/Library/Caches/dotslash/ab/x/f")
    os.chmod(home + "/Library/Caches/dotslash/ab/x", 0o555)
    os.chmod(home + "/Library/Caches/dotslash/ab", 0o555)
    code, out, _ = clean(home, "dotslash-cache", "--yes")
    assert code == 0 and os.listdir(home + "/Library/Caches/dotslash") == [], out


def case_keep_list_protects_branch_and_size(home):
    kept = write(home + "/.npm/_npx/keepme/deep/f", 4 << 20)
    gone = write(home + "/.npm/_npx/other/f", 1 << 20)
    keep(home, "# mine", "", "~/.npm/_npx/KEEP*/deep/")
    _, dry, _ = clean(home, "npm-npx")
    assert dry["freed_measured"] == 1 << 20, dry
    code, out, _ = clean(home, "npm-npx", "--yes")
    assert code == 0 and os.path.exists(kept) and not os.path.exists(gone), out


def case_keep_list_whole_folder_and_parent(home):
    a = write(home + "/.npm/_npx/f")
    b = write(home + "/.gradle/caches/f")
    keep(home, "~/.npm", home + "/.gradle/caches")
    _, out, _ = clean(home, "npm-npx", "gradle-caches", "--yes")
    assert out["results"] == [] and os.path.exists(a) and os.path.exists(b), out


def case_keep_list_sees_through_linked_parent(home):
    f = write(home + "/real-npm/_npx/f")
    os.symlink(home + "/real-npm", home + "/.npm")
    keep(home, "~/real-npm/_npx")
    clean(home, "npm-npx", "--yes")
    assert os.path.exists(f)


def case_bad_keep_list_stops_everything(home):
    f = write(home + "/.npm/_npx/f")
    for line in ("relative/path", "~/a/**/b", "~/a/../b"):
        keep(home, line)
        code, out, err = clean(home, "npm-npx", "--yes")
        assert code == 2 and out is None and "keep list" in err and os.path.exists(f), (line, err)
    path = keep(home, "~/ok")
    os.chmod(path, 0)
    code, _, err = clean(home, "npm-npx", "--yes")
    os.chmod(path, 0o600)
    assert code == 2 and "can't read" in err and os.path.exists(f), err


def main():
    cases = [(k, v) for k, v in sorted(globals().items()) if k.startswith("case_")]
    for name, fn in cases:
        tmp = os.path.realpath(tempfile.mkdtemp(prefix="mac-clean-test-"))
        try:
            fn(tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        print("ok", name)
    print("%d passed" % len(cases))


if __name__ == "__main__":
    main()
