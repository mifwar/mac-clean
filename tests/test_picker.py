#!/usr/bin/env python3
"""The interactive list, driven through a real pseudo-terminal in throwaway home folders.

Run: python3 tests/test_picker.py
"""
import fcntl
import os
import pty
import re
import select
import shutil
import struct
import subprocess
import tempfile
import termios
import time

from test_leftovers import MB, age, repo, write
from test_safe_delete import BIN, ROOT

DOWN, RIGHT, LEFT = b"\x1b[B", b"\x1b[C", b"\x1b[D"


class Term:
    def __init__(self, home, *args, rows=40):
        self.master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, 100, 0, 0))
        self.before = termios.tcgetattr(slave)
        self.slave = slave
        self.p = subprocess.Popen([BIN, *args], stdin=slave, stdout=slave, stderr=slave, cwd="/",
                                  env=dict(os.environ, HOME=home, NO_COLOR="1", TERM="xterm"))
        self.raw = b""

    def read(self, quiet=0.4, limit=20, until=None):
        """Output since the last call, once `until` shows up and nothing new arrives."""
        got, end = b"", time.time() + limit
        while time.time() < end:
            if select.select([self.master], [], [], quiet)[0]:
                try:
                    got += os.read(self.master, 65536)
                except OSError:
                    break
            elif until is None or until in got.decode(errors="replace") or self.p.poll() is not None:
                break
        self.raw += got
        text = got.decode(errors="replace").split("\x1b[H")[-1]
        text = re.sub(r"\x1b\[[?\d;]*[A-Za-z]", "", text)
        assert until is None or until in text, (until, text)
        return text

    def key(self, k, until=None):
        os.write(self.master, k)
        return self.read(until=until)

    def end(self):
        code = self.p.wait(20)
        assert termios.tcgetattr(self.slave) == self.before, "terminal settings not restored"
        assert self.raw.count(b"\x1b[?1049h") == self.raw.count(b"\x1b[?1049l"), "screen not restored"
        os.close(self.slave)
        os.close(self.master)
        return code


def setup(home):
    write(home + "/.npm/_npx/f", 4 * MB)
    write(home + "/.gradle/caches/f", 3 * MB)
    return repo(home)


def case_enter_y_deletes_only_safe_items(home):
    p = setup(home)
    t = Term(home)
    s = t.read(until="4.0M ticked")
    assert "[x]    4.0M  npm npx" in s and "[ ]    3.0M  Gradle" in s, s
    s = t.key(b"\r", until="for good?")
    assert "npm npx" in s and "Gradle" not in s, s
    assert os.path.exists(home + "/.npm/_npx/f")
    s = t.key(b"y", until="disk free")
    assert "removed 4.0M" in s, s
    assert t.end() == 0
    assert os.listdir(home + "/.npm/_npx") == []
    assert os.path.exists(home + "/.gradle/caches/f") and os.path.exists(p + "/dist/out.js")


def case_leaving_deletes_nothing(home):
    setup(home)
    for keys in (b"q", b"\x1b", b"\x03"):
        t = Term(home)
        t.read(until="ticked")
        t.key(b"\r", until="for good?")
        t.key(b"\r", until="ticked")
        assert "Nothing was deleted" in t.key(keys, until="Nothing was deleted")
        assert t.end() == 0
    assert os.path.exists(home + "/.npm/_npx/f")


def case_one_folder_inside_an_item(home):
    p = setup(home)
    t = Term(home)
    t.read(until="ticked")
    t.key(b" ", until="0B ticked")
    s = t.key(DOWN * 1, until="> ")
    while "> +" not in s:
        s = t.key(DOWN, until="> ")
    s = t.key(RIGHT, until="~/code/p/dist")
    t.key(DOWN)
    s = t.key(DOWN)
    assert re.search(r"> +\[ \] +1\.0M +~/code/p/dist", s), s
    s = t.key(b" ", until="1.0M ticked")
    assert "[~]" in s and "1 of 2" in s, s
    t.key(b"\r", until="(1 of 2)")
    t.key(b"y", until="disk free")
    assert t.end() == 0
    assert not os.path.exists(p + "/dist") and os.path.exists(p + "/node_modules/a/index.js")
    assert os.path.exists(home + "/.npm/_npx/f")


def case_change_while_the_list_is_open_is_kept(home):
    p = setup(home)
    t = Term(home)
    t.read(until="ticked")
    t.key(b" ")
    s = t.key(DOWN)
    while "> +" not in s:
        s = t.key(DOWN, until="> ")
    t.key(b" ", until="3.0M ticked")
    write(p + "/dist/new.js")
    t.key(b"\r", until="for good?")
    s = t.key(b"y", until="left alone")
    assert "1 place was left alone" in s, s
    t.end()
    assert os.path.exists(p + "/dist/out.js") and not os.path.exists(p + "/node_modules")


def case_all_stays_in_its_group(home):
    setup(home)
    write(home + "/.Trash/mine", 2 * MB)
    t = Term(home)
    t.read(until="Yours")
    t.key(b"a", until="0B ticked")
    s = t.key(b"a", until="4.0M ticked")
    assert "[ ]    2.0M  Trash" in s, s
    t.key(b"q")
    t.end()


def case_preview_deletes_nothing(home):
    setup(home)
    t = Term(home, "-n")
    t.read(until="enter preview")
    out = t.key(b"\r", until="without -n")
    assert "DRY RUN" in out and "in total" in out, out
    assert "--yes" not in out and "paths)" not in out, out
    assert t.end() == 0 and os.path.exists(home + "/.npm/_npx/f")


def case_small_window_scrolls(home):
    p = repo(home)
    for i in range(30):
        write(p + "/m%02d/package.json" % i, b'{"scripts": {"build": "x"}}')
        write(p + "/m%02d/dist/f" % i, MB)
        age(p + "/m%02d/dist" % i)
    t = Term(home, rows=12)
    t.read(until="ticked")
    t.key(RIGHT, until="node_modules")
    for _ in range(40):
        os.write(t.master, DOWN)
    s = t.read()
    assert s.count("\n") < 12 and re.search(r"> +\[ \] +1\.0M", s), s
    t.key(LEFT, until="Project build output")
    t.key(b"q")
    t.end()


def case_names_cannot_send_escape_codes(home):
    p = repo(home, "evil\x1b]0;pwned\x07")
    t = Term(home)
    t.read(until="ticked")
    t.key(RIGHT, until="evil")
    t.key(b"q")
    t.end()
    assert b"\x1b]0;" not in t.raw and os.path.exists(p)


def case_piped_shows_help(home):
    r = subprocess.run([BIN], capture_output=True, text=True, stdin=subprocess.DEVNULL, env=dict(os.environ, HOME=home))
    assert r.returncode == 0 and "mac-clean clean ID" in r.stdout and "\x1b" not in r.stdout + r.stderr


def main():
    cases = [(k, v) for k, v in sorted(globals().items()) if k.startswith("case_")]
    for name, fn in cases:
        tmp = os.path.realpath(tempfile.mkdtemp(prefix="mac-clean-test-"))
        try:
            fn(tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        print("ok", name, flush=True)
    print("%d passed" % len(cases))


if __name__ == "__main__":
    main()
