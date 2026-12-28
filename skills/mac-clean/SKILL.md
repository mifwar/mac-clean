---
name: mac-clean
description: Clone-aware macOS disk cleanup — scan what is taking space in tiers (safe / rebuildable / call / keep), report a ranked list, and delete only what the user approves. Use when the user asks to free disk space, find safely deletable files, scan storage, or check what is filling a Mac (df / swap / big folders).
---

# mac-clean

`mac-clean` is a clone-aware disk cleanup CLI for macOS. It measures real physical bytes
(APFS clones counted once via `F_LOG2PHYS_EXT`), ranks candidates into tiers, guards running
apps and Next.js servers, and deletes only what the user approved. It replaces hand-run
`du`/`df` archaeology: one scan takes ~1 minute and gives trustworthy numbers.

## Locate / install

```sh
command -v mac-clean || ls ~/code/mac-clean/mac-clean ~/Sync/mac-disk-cleanup/bin/mac-clean 2>/dev/null
# if missing:
git clone https://github.com/mifwar/mac-clean.git ~/code/mac-clean && ~/code/mac-clean/install.sh
```

`install.sh` symlinks `~/.local/bin/mac-clean` and this skill into `~/.agents/skills/mac-clean`
(plus `~/.claude/skills/mac-clean` and `~/.codex/skills/mac-clean` when those folders exist).
The first run compiles `phys.c` into `~/.cache/mac-clean/phys` with `clang`; if clang is
missing it falls back to `du` (no clone dedupe). Requires Python 3.9+ (system python3 is fine).

## Workflow (follow in order)

1. `mac-clean status` — disk free, swap used, uptime, Full Disk Access probe.
   If FDA is `no`, tell the user which paths are unreadable (WhatsApp media, Chrome/Firefox
   profiles, Mail/Messages, Trash...) and that granting Full Disk Access to the terminal /
   T3 Code / agent host unlocks them. Never work around TCC.
2. `mac-clean scan` (add `--json` for structured data) — ranked candidates, ~1 min:
   - `safe` — pure cache/scratch, regenerates on its own, no user data.
   - `rebuildable` — costs a redownload or rebuild (`project-leftovers`, stale `.next`, old Claude/Codex builds,
     gradle/playwright caches, old tool versions).
   - `call` — user data / apps / stacks: ASK the user (worktrees, Codex/Claude history,
     Downloads, Apple container data, simulators, Android NDK/AVDs, Trash).
   - `keep` — listed so nobody re-proposes them (Steam/Stardew, Ardia cache, Codex runtimes,
     nvim state, T3 providers, WhatsApp media).
3. Report to the user: disk state, totals per tier, a compact table of the big items
   (id, size, what it is), blocked/active notes, and your recommendation. Ask for approval.
   Do not delete anything yet.
4. After explicit approval only:
   - `mac-clean clean --tier safe --yes` or `mac-clean clean ID [ID...] --yes`
   - `mac-clean clean project-leftovers` lists each folder and why others were kept: show the user
     the list, then add `--yes`. `stale-next` is the same for `.next`. To leave some out, put
     them on the keep list (ask first)
   - `call` items need explicit IDs (e.g. `mac-clean clean codex-sessions-old downloads-old --yes`).
   `clean` without `--yes` is a dry run.
5. Report `removed X measured · disk free A -> B` (printed by `clean`). If df barely moved,
   check `mac-clean status`: swap on disk or concurrent writes can absorb freed blocks.

## Rules and traps

- Never delete anything the user did not approve. A question is not approval.
- To protect something for good, add it to `~/.config/mac-clean/keep` (one path per line) instead
  of remembering to skip it. Only add or remove lines when the user asks.
- `clean` exits 1 and prints `FAIL` when something is left; report that, don't call it done.
- Never `rm` WhatsApp media (`~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared/Message/Media`).
  It is `keep`; purge it per chat with `wa-stash` / `wa-review`. It needs Full Disk Access to measure.
- Do not hand-run `du` over `~/Library` or `~/code`: it is slow and overstates APFS clones.
  `mac-clean discover [PATH]` shows the largest children of any folder (clone-aware), and
  `mac-clean scan` covers the usual suspects. Use `discover` for repos/clones outside the rules
  (then check `git status` before proposing deletion).
- `du` lies in both directions: APFS clones (pnpm store, node_modules, worktrees) make sums too
  big; cloud placeholders (iCloud, Google Drive) and mounted disk images are not real local
  usage. `mac-clean` reports physical extents from `phys.c`, and `--json` includes `allocated`
  (du-like) next to `bytes` (physical) so you can compare.
- `.next` and project leftovers are skipped while any process works in that repository, or if used in the last 7 days. Never
  delete `.next` of an active project. Next builds do not use APFS clones (`cp -c` only shares
  blocks at copy time), so deleting stale `.next` is the right move; active ones rebuild in minutes.
- Running apps guard: Spotify/Slack/Chrome caches and Codex cache are `BLOCKED` while the app
  runs; quit the app or skip them.
- Syncthing: folders shared send-receive replicate deletions. `.stignore` is per device.
  `lode/tmp` and `.next` in shared folders can propagate to the peer unless its `.stignore`
  ignores them. Never delete `*.sync-conflict-*` or `.git` blindly.
- `pnpm-store-prune` runs `pnpm store prune` with whichever pnpm owns the big store (PATH pnpm,
  vite-plus pnpm, corepack pnpm 11+); it only removes unreferenced packages and reports freed
  space from df after the run.
- Swap: heavy browser tabs (Ardia/Chromium helpers) can pin GBs of swap on disk. Closing or
  restarting them frees space without deleting anything.
- `manual` items (worktrees, simulator devices, container data) are never auto-deleted: inspect
  with `git status`, `xcrun simctl delete <UUID>` (with
  `DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer`), or `container ls -a` /
  `container system df`.
- Extending: rules are `@rule` functions in `mac-clean`; each returns items via
  `mk(id, tier, title, paths, note=..., action=...)` with `action` in `rm`, `clear`, `cmd`,
  `manual`, `keep`. Test with `mac-clean scan --tier <tier>` and `mac-clean clean <id>` (dry run).

## Commands

`mac-clean` alone opens a list for a person at a terminal; suggest it when the user wants to pick
themselves. Agents use the commands below.

```sh
mac-clean status [--json]
mac-clean scan [--json] [--tier safe|rebuildable|call|keep] [--no-keep]
mac-clean discover [PATH] [--top N] [--json]
mac-clean clean ID... [--tier safe|rebuildable] [--yes] [--json]
mac-clean --version
```

## JSON

- `scan --json`: `{host, os, time, disk:{free,total,used,percent}, swap, uptime, fda:{granted,denied},
  items:[{id,tier,title,bytes,allocated,files,paths,action,note,blocked?,cmd?,...}], totals}`
- `clean ID --yes --json`: `{dry_run, before, after, freed_measured,
  results:[{id,ok,bytes,paths,skipped,errors}]}`
- Audit log: `~/.local/state/mac-clean/audit.log` (one line per real clean run).
