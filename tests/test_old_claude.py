#!/usr/bin/env python3
"""Regression tests for the old-claude-versions rule.

The rule must never select the active Claude Code build (the version that
~/.local/bin/claude points at), nor a newer build, nor anything when the active
build cannot be determined. A legacy script resolved the symlink all the way to
.../bundles/<ver>@<hash>/claude.app/Contents/MacOS/claude, took basename "claude"
as the active version and deleted the active bundle.

Run: python3 tests/test_old_claude.py
"""
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "mac-clean")


def make_bundle(home, ver, tag):
    rel = "versions/bundles/%s@%s/claude.app/Contents/MacOS/claude" % (ver, tag)
    p = os.path.join(home, ".local/share/claude", rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as fh:
        fh.write("#!/bin/sh\n" + "x" * 4096)
    os.chmod(p, 0o755)
    return p


def make_version_link(home, ver, tag):
    vdir = os.path.join(home, ".local/share/claude/versions")
    os.makedirs(vdir, exist_ok=True)
    os.symlink("bundles/%s@%s/claude.app/Contents/MacOS/claude" % (ver, tag),
               os.path.join(vdir, ver))


def set_bin_link(home, target):
    os.makedirs(os.path.join(home, ".local/bin"), exist_ok=True)
    link = os.path.join(home, ".local/bin/claude")
    if os.path.lexists(link):
        os.unlink(link)
    os.symlink(target, link)


def run_clean(home):
    env = dict(os.environ, HOME=home)
    p = subprocess.run([sys.executable, BIN, "clean", "old-claude-versions", "--json"],
                       capture_output=True, text=True, env=env)
    assert p.returncode == 0, p.stderr
    d = json.loads(p.stdout)
    paths = []
    for r in d["results"]:
        paths += r.get("paths", [])
    return set(os.path.relpath(x, home) for x in paths)


V = ".local/share/claude/versions"


def case_miftah_layout():
    """Active version is a symlink into bundles/ (the layout that broke the legacy script)."""
    home = tempfile.mkdtemp()
    try:
        make_bundle(home, "2.1.354", "aaa")
        make_bundle(home, "2.1.354", "old")
        make_bundle(home, "2.1.355", "bbb")
        make_version_link(home, "2.1.354", "aaa")
        make_version_link(home, "2.1.355", "bbb")
        set_bin_link(home, os.path.join(home, V, "2.1.355"))
        got = run_clean(home)
        want = {V + "/2.1.354", V + "/bundles/2.1.354@aaa", V + "/bundles/2.1.354@old"}
        assert got == want, "miftah layout: got %s want %s" % (sorted(got), sorted(want))
        assert not any("2.1.355" in p for p in got), got
    finally:
        pass


def case_eros_layout():
    """Active version is a regular file next to older version symlinks."""
    home = tempfile.mkdtemp()
    try:
        for ver, tag in (("2.1.352", "x"), ("2.1.353", "y")):
            make_bundle(home, ver, tag)
            make_version_link(home, ver, tag)
        vdir = os.path.join(home, V)
        active = os.path.join(vdir, "2.1.354")
        with open(active, "w") as fh:
            fh.write("#!/bin/sh\n" + "x" * 4096)
        os.chmod(active, 0o755)
        set_bin_link(home, active)
        got = run_clean(home)
        want = {V + "/2.1.352", V + "/2.1.353",
                V + "/bundles/2.1.352@x", V + "/bundles/2.1.353@y"}
        assert got == want, "eros layout: got %s want %s" % (sorted(got), sorted(want))
        assert not any("2.1.354" in p for p in got), got
    finally:
        pass


def case_newer_version_is_never_touched():
    """An updater may create the next version before switching the bin symlink."""
    home = tempfile.mkdtemp()
    try:
        make_bundle(home, "2.1.354", "aaa")
        make_bundle(home, "2.1.355", "bbb")
        make_bundle(home, "2.1.356", "ccc")
        for ver, tag in (("2.1.354", "aaa"), ("2.1.355", "bbb"), ("2.1.356", "ccc")):
            make_version_link(home, ver, tag)
        set_bin_link(home, os.path.join(home, V, "2.1.355"))
        got = run_clean(home)
        assert got == {V + "/2.1.354", V + "/bundles/2.1.354@aaa"}, got
    finally:
        pass


def case_bin_link_points_directly_at_bundle_binary():
    home = tempfile.mkdtemp()
    try:
        make_bundle(home, "2.1.354", "aaa")
        make_bundle(home, "2.1.355", "bbb")
        make_version_link(home, "2.1.354", "aaa")
        make_version_link(home, "2.1.355", "bbb")
        set_bin_link(home, os.path.join(home, V, "bundles/2.1.355@bbb/claude.app/Contents/MacOS/claude"))
        got = run_clean(home)
        assert got == {V + "/2.1.354", V + "/bundles/2.1.354@aaa"}, got
    finally:
        pass


def case_unknown_active_touches_nothing():
    home = tempfile.mkdtemp()
    try:
        make_bundle(home, "2.1.354", "aaa")
        make_bundle(home, "2.1.355", "bbb")
        make_version_link(home, "2.1.354", "aaa")
        make_version_link(home, "2.1.355", "bbb")
        # ~/.local/bin/claude is a regular file: active build unknown
        os.makedirs(os.path.join(home, ".local/bin"), exist_ok=True)
        with open(os.path.join(home, ".local/bin/claude"), "w") as fh:
            fh.write("#!/bin/sh\n")
        assert run_clean(home) == set()
        # no ~/.local/bin/claude at all
        os.unlink(os.path.join(home, ".local/bin/claude"))
        assert run_clean(home) == set()
    finally:
        pass


def main():
    cases = [v for k, v in sorted(globals().items()) if k.startswith("case_")]
    for fn in cases:
        fn()
        print("ok", fn.__name__)
    print("%d passed" % len(cases))


if __name__ == "__main__":
    main()
