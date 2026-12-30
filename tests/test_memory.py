#!/usr/bin/env python3
"""Programs left running: which are offered, what is said about them, and how they end.

Starts small programs of its own with a throwaway HOME; mac-clean only looks at programs with the
same HOME, so nothing else on the Mac can be ended. Run: python3 tests/test_memory.py
"""
import ctypes
import glob
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time

from test_picker import DOWN, Term
from test_safe_delete import BIN, ROOT, keep, write

SOURCE = r"""
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
int main(int argc, char **argv) {
    /* Stands in for `nvim -r N.swp ... -c "w N.txt"`. */
    for (int i = 1; i < argc; i++)
        if (!strcmp(argv[i], "-r")) {
            if (getenv("NO_RECOVERY")) return 1;
            char out[64];
            snprintf(out, sizeof(out), "%.*s.txt", (int)strcspn(argv[i + 1], "."), argv[i + 1]);
            FILE *f = fopen(out, "w");
            return !f || fputs("recovered\n", f) < 0 || fclose(f);
        }
    size_t mb = (size_t)atoi(getenv("MB"));
    if (getenv("DEAF")) signal(SIGTERM, SIG_IGN);
    if (getenv("CHILD")) { unsetenv("CHILD"); if (fork() == 0) execv(argv[0], argv); }
    char *p = malloc(mb << 20);
    arc4random_buf(p, mb << 20);
    if (getenv("BUSY")) for (;;) p[1]++;
    for (;;) pause();
}
"""


class Lab:
    def __init__(self, home):
        self.home, self.pids = home, []
        self.prog = os.path.join(home, "prog")
        subprocess.run(["clang", "-O1", "-x", "c", "-", "-o", self.prog], input=SOURCE, text=True, check=True)

    def orphan(self, name, *args, home=None, mb=60, **env):
        """Starts it from a shell that ends right away, so it has no parent left."""
        exe = os.path.join(self.home, "bin", name)
        os.makedirs(os.path.dirname(exe), exist_ok=True)
        if not os.path.exists(exe):
            shutil.copy(self.prog, exe)
        p = subprocess.run(["/bin/sh", "-c", '"$0" "$@" >/dev/null 2>&1 & echo $!', exe, *args], text=True, cwd=self.home,
                           stdout=subprocess.PIPE, env=dict(os.environ, HOME=home or self.home, MB=str(mb), **env))
        pid = int(p.stdout)
        self.pids.append(pid)
        return pid

    def close(self):
        subprocess.run(["pkill", "-KILL", "-f", self.home + "/bin/"])


def run(home, *args, **env):
    p = subprocess.run([BIN, *args], capture_output=True, text=True, env=dict(os.environ, HOME=home, **env), cwd="/")
    return p


def scan(home):
    items = json.loads(run(home, "scan", "--json").stdout)["items"]
    return {i["id"]: i for i in items if i["tier"] == "memory"}


def running(pid):
    p = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(p) and not p.startswith("Z")


def swap_file(home, pid, name, dirty=True):
    b = bytearray(4096)
    b[0:2] = b"b0"
    b[24:28] = pid.to_bytes(4, "little")
    b[108:108 + len(name)] = name
    b[1007] = 0x55 if dirty else 0
    path = write(home + "/.local/state/nvim/swap/%d.swp" % len(name))
    with open(path, "wb") as fh:
        fh.write(b)


def case_offers_leftovers_by_kind(lab):
    vim = lab.orphan("nvim", "--embed")
    lab.orphan("java", "-cp", "x", "org.gradle.launcher.daemon.bootstrap.GradleDaemon")
    lab.orphan("node", "/p/node_modules/next/dist/bin/next", "dev", "--token=hunter2")
    lab.orphan("server")
    lab.orphan("tmux")
    small = lab.orphan("small", mb=5)
    other = lab.orphan("nvim", "--embed", home="/var/empty")
    child = subprocess.Popen([lab.home + "/bin/server"], env=dict(os.environ, HOME=lab.home, MB="60"))
    time.sleep(1)
    found = scan(lab.home)
    child.kill()
    child.wait()
    assert set(found) == {"leftover-nvim", "leftover-build-daemons", "leftover-dev-servers", "leftover-programs"}, found
    assert [len(i["paths"]) for i in found.values()] == [1, 1, 1, 1], found
    text = json.dumps(found)
    assert "pid %d" % vim in text and "pid %d" % small not in text and "pid %d" % other not in text
    assert "hunter2" not in text, "arguments can hold passwords"
    assert 60 << 20 <= found["leftover-nvim"]["bytes"] < 80 << 20, found


def case_working_build_daemon_is_kept(lab):
    lab.orphan("java", "GradleDaemon", BUSY="1")
    time.sleep(1)
    assert scan(lab.home) == {}


def case_ends_the_program_and_its_children(lab):
    lab.orphan("server", CHILD="1", DEAF="1")
    bystander = lab.orphan("nvim", "--embed")
    time.sleep(1)
    assert scan(lab.home)["leftover-programs"]["bytes"] >= 120 << 20
    p = run(lab.home, "clean", "leftover-programs")
    assert "would leftover-programs" in p.stdout and "(1 programs)" in p.stdout, p.stdout
    assert running(lab.pids[0]), "a preview ended it"
    out = json.loads(run(lab.home, "clean", "leftover-programs", "--yes", "--json").stdout)
    assert out["results"][0]["ok"] and out["memory_freed"] >= 120 << 20 and out["freed_measured"] == 0, out
    assert subprocess.run(["pgrep", "-f", lab.home + "/bin/server"], capture_output=True).stdout == b""
    assert running(bystander)


def recovered(home):
    return sorted(glob.glob(home + "/.local/state/mac-clean/recovered/*/*"))


def case_unsaved_changes_are_copied_before_forcing(lab):
    pid = lab.orphan("nvim", "--embed", DEAF="1")
    clean = lab.orphan("nvim", "--embed", "x")
    time.sleep(1)
    swap_file(lab.home, pid, b"~me/notes.md")
    swap_file(lab.home, clean, b"~me/saved", dirty=False)
    labels = scan(lab.home)["leftover-nvim"]["paths"]
    assert sum("UNSAVED: ~me/notes.md" in x and "pid %d" % pid in x for x in labels) == 1, labels
    assert not any("saved" in x for x in labels if "pid %d" % clean in x), labels
    p = run(lab.home, "clean", "leftover-nvim", "--yes")
    assert p.returncode == 0 and "forced to quit" in p.stdout, p.stdout
    assert not running(pid) and not running(clean)
    assert [os.path.basename(x) for x in recovered(lab.home)] == ["0.swp", "0.txt"], recovered(lab.home)


def case_unsaved_changes_that_cannot_be_copied_are_never_forced(lab):
    pid = lab.orphan("nvim", "--embed", DEAF="1")
    time.sleep(1)
    swap_file(lab.home, pid, b"~me/notes.md")
    p = run(lab.home, "clean", "leftover-nvim", "--yes", NO_RECOVERY="1")
    assert p.returncode == 1 and "couldn't be copied" in p.stdout, p.stdout
    assert running(pid)


def case_a_nested_neovim_with_unsaved_text_is_left_running(lab):
    pid = lab.orphan("nvim", "--embed", CHILD="1", DEAF="1")
    time.sleep(1)
    child = int(subprocess.check_output(["pgrep", "-P", str(pid)]))
    swap_file(lab.home, child, b"~me/inner.md")
    p = run(lab.home, "clean", "leftover-nvim", "--yes")
    assert p.returncode == 1 and "a Neovim it started" in p.stdout, p.stdout
    assert running(pid) and running(child)


def case_real_neovim_text_is_kept_exactly(lab):
    nvim = shutil.which("nvim")
    if not nvim:
        print("   (skipped: nvim isn't installed)")
        return
    # Outside HOME: nvim stores names under HOME as ~user/..., which would point elsewhere.
    work = os.path.realpath(tempfile.mkdtemp(prefix="mac-clean-nvim-"))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "NVIM"))}
    env["HOME"] = lab.home
    note, sock, fifo = work + "/note.md", work + "/s", work + "/in"
    with open(work + "/.editorconfig", "w") as fh:
        fh.write("root = true\n[*]\ntrim_trailing_whitespace = true\n")
    with open(note, "w") as fh:
        fh.write("on disk\n")
    os.mkfifo(fifo)
    start = 'exec 3<>"$1"; "$2" --embed --headless -u NONE --listen "$3" "$4" <&3 >/dev/null 2>&1 & echo $!'
    pid = int(subprocess.check_output(["/bin/sh", "-c", start, "sh", fifo, nvim, sock, note], env=env, cwd=work))
    try:
        for _ in range(50):
            if os.path.exists(sock):
                break
            time.sleep(0.1)
        for expr in ('setline(1, ["trailing   ", "emoji \U0001F600"] + repeat([repeat("a", 40)], 1500000))', 'execute("preserve")'):
            subprocess.run([nvim, "--clean", "--headless", "--server", sock, "--remote-expr", expr], env=env, check=True, capture_output=True, timeout=60)
        os.kill(pid, signal.SIGSTOP)
        p = run(lab.home, "clean", "leftover-nvim", "--yes")
        assert p.returncode == 0 and "forced to quit" in p.stdout, p.stdout
        assert not running(pid)
        with open(recovered(lab.home)[-1], "rb") as fh:
            text = fh.read()
        assert text == ("trailing   \nemoji \U0001F600\n" + ("a" * 40 + "\n") * 1500000).encode(), text[:80]
    finally:
        if running(pid):
            os.kill(pid, signal.SIGKILL)
        shutil.rmtree(work, ignore_errors=True)


def case_needs_an_explicit_choice(lab):
    pid = lab.orphan("server")
    time.sleep(1)
    assert run(lab.home, "clean", "--tier", "memory", "--yes").returncode == 2
    run(lab.home, "clean", "--tier", "safe", "--yes")
    assert running(pid)
    keep(lab.home, lab.home + "/bin/server")
    assert scan(lab.home) == {}


def case_picker(lab):
    write(lab.home + "/.npm/_npx/f", 4 << 20)
    pid = lab.orphan("nvim", "--embed")
    time.sleep(1)
    swap_file(lab.home, pid, b"~me/notes.md")
    t = Term(lab.home, rows=8)
    assert "more below" in t.read(until="4.0M ticked")
    t.key(b"q")
    t.end()
    t = Term(lab.home)
    s = t.read(until="4.0M ticked")
    assert "Memory: programs left running" in s and "UNSAVED" in s, s
    t.key(DOWN)
    s = t.key(b" ", until="memory")
    s = t.key(b"\r", until="End programs")
    assert "UNSAVED: ~me/notes.md" in s and "Delete 4.0M" in s, s
    t.key(b"y", until="ended programs")
    assert t.end() == 0 and not running(pid)


def case_reused_number_is_left_alone(lab):
    pid = lab.orphan("server")
    time.sleep(0.5)
    lib = os.path.join(lab.home, "proc.dylib")
    subprocess.run(["clang", "-dynamiclib", "-o", lib, os.path.join(ROOT, "src/proc.c")], check=True)
    c = ctypes.CDLL(lib)
    c.mc_end_program.argtypes = [ctypes.c_int64, ctypes.c_int64, ctypes.c_int32]
    assert c.mc_end_program(pid, 12345, 1) == 1 and running(pid)


def main():
    cases = [(k, v) for k, v in sorted(globals().items()) if k.startswith("case_")]
    for name, fn in cases:
        tmp = os.path.realpath(tempfile.mkdtemp(prefix="mac-clean-test-"))
        lab = Lab(tmp)
        try:
            fn(lab)
        finally:
            lab.close()
            shutil.rmtree(tmp, ignore_errors=True)
        print("ok", name, flush=True)
    print("%d passed" % len(cases))


if __name__ == "__main__":
    main()
