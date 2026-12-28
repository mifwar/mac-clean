#!/usr/bin/env python3
"""What the fixed rules offer: old versions, logs, sessions, scratch, running programs.

Everything happens in throwaway home folders. Run: python3 tests/test_rules.py
"""
import json
import os
import shutil
import subprocess
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "bin", "mac-clean")
DAY = 86400
SESSION = "0a1b2c3d-1111-2222-3333-444455556666"
SUPPORT = "Library/Application Support"


def write(home, path, days=0, data=None):
    path = os.path.join(home, path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data or os.urandom(20000))
    age(path, days)
    return path


def age(path, days):
    when = time.time() - days * DAY
    os.utime(path, (when, when), follow_symlinks=False)


def age_tree(top, days):
    for base, dirs, files in os.walk(top):
        for name in dirs + files:
            age(os.path.join(base, name), days)
    age(top, days)


def scan(home):
    p = subprocess.run([BIN, "scan", "--json"], capture_output=True, text=True, check=True,
                       env=dict(os.environ, HOME=home), cwd="/")
    return {i["id"]: i for i in json.loads(p.stdout)["items"]}


def offered(home, rule):
    item = scan(home).get(rule)
    return {os.path.relpath(p, home) for p in item["paths"]} if item else set()


def case_old_versions(home):
    for v in ("0.21.36", "0.22.0", "0.9.1"):
        write(home, ".t3/tools/agent-device/%s/bin" % v)
    for v in ("v3", "v10", "v11", "tmp"):
        write(home, "Library/pnpm/store/%s/f" % v)
    for t in ("stable-x", "1.90-x", "1.80-x"):
        write(home, ".rustup/toolchains/%s/bin/rustc" % t)
    assert offered(home, "rust-toolchains-old") == set()  # no settings: can't know
    write(home, ".rustup/settings.toml", data=b'default_toolchain = "stable-x"\n[overrides]\n"/p" = "1.90-x"\n')
    assert offered(home, "rust-toolchains-old") == {".rustup/toolchains/1.80-x"}
    assert offered(home, "t3-tools-old") == {".t3/tools/agent-device/0.21.36", ".t3/tools/agent-device/0.9.1"}
    assert offered(home, "pnpm-store-old") == {"Library/pnpm/store/v3", "Library/pnpm/store/v10"}


def case_running_tool_is_kept(home):
    old = os.path.join(home, ".t3/tools/x/1.0.0")
    write(home, ".t3/tools/x/1.0.0/f")
    write(home, ".t3/tools/x/2.0.0/f")
    p = subprocess.Popen(["/bin/sleep", "60"], cwd=old)
    try:
        assert offered(home, "t3-tools-old") == set()
    finally:
        p.kill()
        p.wait()
    assert offered(home, "t3-tools-old") == {".t3/tools/x/1.0.0"}


def case_logs(home):
    logs = ".t3/userdata/logs/"
    for name in ("server.log", "server.log.1", "a.ndjson.2", "notes.txt", "provider/events.x.log"):
        write(home, logs + name, 4)
    write(home, logs + "server.log.2", 1)
    write(home, logs + "provider/events.y.log", 1)
    assert offered(home, "t3-logs-old") == {logs + "server.log.1", logs + "a.ndjson.2", logs + "provider/events.x.log"}


def case_scratch_uses_newest_change_and_is_never_safe(home):
    for name in ("old", "touched"):
        write(home, ".t3/scratch/%s/deep/er/f" % name)
        age_tree(os.path.join(home, ".t3/scratch", name), 9)
    deep = os.path.join(home, ".t3/scratch/touched/deep/er/f")
    age(deep, 1)
    assert offered(home, "t3-scratch-old") == {".t3/scratch/old"}
    assert scan(home)["t3-scratch-old"]["tier"] == "call"


def case_sessions(home):
    base = ".claude/projects/-p/"
    write(home, base + SESSION + ".jsonl", 20)
    write(home, base + SESSION + "/subagents/a.jsonl", 20)
    write(home, ".claude/file-history/%s/f" % SESSION, 20)
    write(home, base + SESSION.replace("0a", "ff") + ".jsonl", 2)
    write(home, base + "memory/note.md", 90)
    write(home, base + "memory.jsonl", 90)
    write(home, ".codex/sessions/2026/01/02/r.jsonl", 40)
    write(home, ".codex/sessions/2026/01/02/s.jsonl", 3)
    want = {base + SESSION + ".jsonl", base + SESSION, ".claude/file-history/" + SESSION}
    assert offered(home, "claude-transcripts-old") == want
    assert offered(home, "codex-sessions-old") == {".codex/sessions/2026/01/02/r.jsonl"}
    # Shared with another Mac: deleting here would delete there.
    write(home, SUPPORT + "/Syncthing/config.xml", data=(
        '<configuration><folder id="c" path="%s/.claude/projects"><device id="A"></device><device id="B"></device>'
        "</folder></configuration>" % home).encode())
    assert offered(home, "claude-transcripts-old") == set()
    # Only the memory folders are shared.
    write(home, ".claude/projects/.stignore", data=b"!/*/memory\n!/*/memory/**\n*\n")
    assert offered(home, "claude-transcripts-old") == want


def case_app_caches_leave_data_and_wait_for_the_app(home):
    write(home, SUPPORT + "/Slack/Cache/f")
    write(home, SUPPORT + "/Slack/Local Storage/f")
    assert offered(home, "slack-cache") == {SUPPORT + "/Slack/Cache"}
    app = os.path.join(home, "Slack.app/Contents/MacOS")
    os.makedirs(app)
    p = subprocess.Popen(["/bin/sleep", "60"], cwd=app)
    try:
        assert "Slack is running" in scan(home)["slack-cache"]["blocked"]
        subprocess.run([BIN, "clean", "slack-cache", "--yes"], capture_output=True, env=dict(os.environ, HOME=home))
        assert os.path.exists(os.path.join(home, SUPPORT, "Slack/Cache/f"))
    finally:
        p.kill()
        p.wait()


def case_listed_but_never_deleted(home):
    media = write(home, "Library/Group Containers/group.net.whatsapp.WhatsApp.shared/Message/Media/f")
    sim = write(home, "Library/Developer/CoreSimulator/Devices/U/f")
    tree = write(home, ".t3/worktrees/p/branch/f")
    write(home, "Library/Caches/com.raycast.macos/Clipboard/f")
    found = scan(home)
    assert not any("com.raycast" in p for i in found.values() for p in i["paths"])
    subprocess.run([BIN, "clean", "whatsapp-media", "simulator-devices", "worktrees", "--yes"],
                   capture_output=True, env=dict(os.environ, HOME=home))
    for rule, path in (("whatsapp-media", media), ("simulator-devices", sim), ("worktrees", tree)):
        assert rule in found and os.path.exists(path), rule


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
