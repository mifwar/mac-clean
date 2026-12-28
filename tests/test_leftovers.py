#!/usr/bin/env python3
"""The project-leftovers and stale-next rules: what is offered, and every reason to keep.

Everything happens in throwaway home folders. Run: python3 tests/test_leftovers.py
"""
import json
import os
import shutil
import subprocess
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "bin", "mac-clean")
MB = 1 << 20
IGNORE = "node_modules\ndist\nbuild\ntarget\n.build\n.next\n.venv\n"


def write(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(os.urandom(data) if isinstance(data, int) else data)
    return path


def age(path, days=30):
    t = time.time() - days * 86400
    for base, dirs, files in os.walk(path, topdown=False):
        for n in files + dirs:
            os.utime(os.path.join(base, n), (t, t), follow_symlinks=False)
    os.utime(path, (t, t))


def repo(home, name="p", ignore=IGNORE):
    """A git project with an old node_modules (2 MB) and dist (1 MB)."""
    p = os.path.join(home, "code", name)
    write(p + "/package.json", b'{"scripts": {"build": "x"}}')
    write(p + "/package-lock.json", b"{}")
    write(p + "/.gitignore", ignore.encode())
    subprocess.run(["git", "init", "-q", p], check=True)
    write(p + "/node_modules/a/index.js", 2 * MB)
    write(p + "/dist/out.js", MB)
    age(p + "/node_modules")
    age(p + "/dist")
    return p


def clean(home, *args, cwd="/"):
    p = subprocess.run([BIN, "clean", *(args or ("project-leftovers",)), "--json"], capture_output=True,
                       text=True, env=dict(os.environ, HOME=home), cwd=cwd)
    assert p.stdout, p.stderr
    return json.loads(p.stdout)


def offered(home, rule="project-leftovers", **kw):
    code = os.path.join(home, "code") + "/"
    return {x[len(code):] for r in clean(home, rule, **kw)["results"] for x in r["paths"]}


def note(home):
    p = subprocess.run([BIN, "clean", "project-leftovers"], capture_output=True, text=True,
                       env=dict(os.environ, HOME=home), cwd="/")
    return p.stdout


BOTH = {"p/node_modules", "p/dist"}


def case_offers_and_deletes_only_leftovers(home):
    p = repo(home)
    src = write(p + "/src/index.js")
    assert offered(home) == BOTH
    assert os.path.exists(p + "/dist/out.js")
    out = clean(home, "project-leftovers", "--yes")
    assert out["results"][0]["ok"] and out["freed_measured"] == 3 * MB, out
    assert not os.path.exists(p + "/node_modules") and not os.path.exists(p + "/dist")
    assert os.path.exists(src) and os.path.exists(p + "/.git")


def case_every_kind_needs_its_build_file(home):
    p = repo(home)
    kinds = {"rust/target": "Cargo.toml", "swift/.build": "Package.swift", "app/build": "build.gradle.kts"}
    for d, marker in kinds.items():
        write(p + "/" + d + "/f", MB)
        age(p + "/" + d)
    write(p + "/py/.venv/pyvenv.cfg")
    age(p + "/py/.venv")
    assert offered(home) == BOTH
    for d, marker in kinds.items():
        write(p + "/" + os.path.dirname(d) + "/" + marker)
    write(p + "/py/requirements.txt")
    assert offered(home) == BOTH | {"p/" + d for d in kinds} | {"p/py/.venv"}


def case_recent_is_kept(home):
    p = repo(home)
    write(p + "/dist/new.js")
    assert offered(home) == {"p/node_modules"} and "1 used this week" in note(home)


def case_not_ignored_or_tracked_is_kept(home):
    p = repo(home, ignore="node_modules\n")
    assert offered(home) == {"p/node_modules"}
    q = repo(home, "q")
    subprocess.run(["git", "-C", q, "add", "-f", "dist/out.js"], check=True)
    assert offered(home) == {"p/node_modules", "q/node_modules"}


def case_no_git_is_kept(home):
    """Real case: ~/code/x/build full of exported pictures, in a folder without git."""
    p = repo(home)
    shutil.rmtree(p + "/.git")
    assert offered(home) == set()


def case_release_files_are_kept(home):
    p = repo(home)
    for f in ("theme.zip", "app-release.apk", "outputs/mapping.txt", "key.jks"):
        write(p + "/dist/" + f)
        age(p + "/dist")
        assert offered(home) == {"p/node_modules"}, f
        os.unlink(p + "/dist/" + f)
        age(p + "/dist")
    assert offered(home) == BOTH


def case_nested_repository_is_kept(home):
    p = repo(home)
    os.makedirs(p + "/dist/site/.git")
    age(p + "/dist")
    assert offered(home) == {"p/node_modules"}


def case_swift_checkouts_are_not_a_reason(home):
    p = repo(home)
    write(p + "/Package.swift")
    os.makedirs(p + "/.build/checkouts/dep/.git")
    age(p + "/.build")
    assert offered(home) == BOTH | {"p/.build"}
    os.makedirs(p + "/.build/mine/.git")
    age(p + "/.build")
    assert offered(home) == BOTH


def case_no_lockfile_is_kept(home):
    p = repo(home)
    os.unlink(p + "/package-lock.json")
    assert offered(home) == {"p/dist"}


def case_running_process_keeps_the_repository(home):
    p = repo(home)
    os.makedirs(p + "/apps/web")
    proc = subprocess.Popen(["sleep", "60"], cwd=p + "/apps/web")
    try:
        assert offered(home) == set()
    finally:
        proc.kill()
        proc.wait()
    assert offered(home) == BOTH


def case_links_and_unreadable_are_kept(home):
    p = repo(home)
    shutil.move(p + "/dist", home + "/precious")
    os.symlink(home + "/precious", p + "/dist")
    os.chmod(p + "/node_modules/a", 0)
    try:
        assert offered(home) == set()
    finally:
        os.chmod(p + "/node_modules/a", 0o755)
    assert os.path.exists(home + "/precious/out.js")


def case_syncthing(home):
    p = repo(home)
    conf = home + "/Library/Application Support/Syncthing/config.xml"
    one = '<device id="A"></device>'
    xml = '<configuration><folder id="x" label="" path="%s" type="sendreceive">%s</folder><device id="A"/><device id="B"/></configuration>'
    write(conf, (xml % (p, one)).encode())
    assert offered(home) == BOTH, "not shared with anyone"
    write(conf, (xml % ("~/code/p", one * 2)).encode())
    assert offered(home) == set()
    write(p + "/.stignore", b"(?d)**/node_modules\n")
    assert offered(home) == {"p/node_modules"}
    write(p + "/.stignore", b"!node_modules\nnode_modules\ndist\n")
    assert offered(home) == set()
    write(p + "/.stignore", b"#include other\nnode_modules\ndist\n")
    assert offered(home) == set()
    os.chmod(conf, 0)
    os.unlink(p + "/.stignore")
    assert offered(home) == set()
    os.chmod(conf, 0o600)


def case_keep_list(home):
    repo(home)
    write(home + "/.config/mac-clean/keep", b"~/code/p/dist\n")
    assert offered(home) == {"p/node_modules"}


def case_next_is_its_own_rule(home):
    p = repo(home)
    write(p + "/.next/f", MB)
    age(p + "/.next")
    assert offered(home) == BOTH
    assert offered(home, "stale-next") == {"p/.next"}
    write(p + "/.next/g")
    assert offered(home, "stale-next") == set()


def case_shared_blocks_count_only_when_all_go(home):
    p = repo(home)
    subprocess.run(["cp", "-c", p + "/node_modules/a/index.js", home + "/store"], check=True)
    assert clean(home)["freed_measured"] == MB
    os.unlink(home + "/store")
    assert clean(home)["freed_measured"] == 3 * MB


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
