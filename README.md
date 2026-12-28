# mac-clean

Clone-aware disk cleanup for macOS — a CLI for humans and an agent skill for coding
agents (Claude Code, Codex, opencode, ...).

It scans what is taking space, ranks candidates into tiers, and deletes only what you
approve. Sizes are **physical bytes** (`F_LOG2PHYS_EXT`), so APFS clones (pnpm store,
`node_modules`, worktrees) are counted once instead of being double-counted like `du` does.

```sh
git clone https://github.com/mifwar/mac-clean.git ~/code/mac-clean
~/code/mac-clean/install.sh          # symlinks ~/.local/bin/mac-clean + the agent skill
mac-clean                            # pick from a list, confirm, done
mac-clean status                     # disk, swap, uptime, Full Disk Access probe
mac-clean scan                       # ranked: safe / rebuildable / call / keep  (~1 min)
mac-clean clean --tier safe --yes    # delete approved safe items (dry-run without --yes)
```

Requires [Blood](https://blood-lang.org) (`v0.0.23+`) and `clang` (Xcode CLT) to build from source (`install.sh` compiles a ~750 KB native arm64 binary into `bin/mac-clean` and symlinks `~/.local/bin/mac-clean`).

## Commands

| Command | What it does |
|---|---|
| `mac-clean` | the list: space ticks, → opens an item, enter then `y` deletes, q quits. Safe items start ticked |
| `mac-clean -n` | the same list, but only shows what would go |
| `mac-clean status [--json]` | disk free/total, swap used, uptime, Full Disk Access check |
| `mac-clean scan [--json] [--tier T] [--no-keep]` | ranked candidates in tiers, with notes and guards |
| `mac-clean discover [PATH] [--top N] [--json]` | largest children of a directory (clone-aware) |
| `mac-clean clean ID... [--tier safe\|rebuildable] [--yes] [--json]` | dry-run unless `--yes`; re-evaluates rules before deleting |

`scan` and `discover` are read-only. `clean` re-computes the exact paths for the requested
IDs right before deleting them, prints `removed X measured · disk free A -> B`, and appends
a line to `~/.local/state/mac-clean/audit.log`.

In a terminal, `scan` and `clean` show a live progress line on stderr (current rule, elapsed
time, size found so far). It is erased before results print and never appears when output
is piped or captured, so agents and `--json` see no change. `MAC_CLEAN_PROGRESS=0` turns it off.

## Tiers

- **safe** — pure cache/scratch, regenerates on its own: Electron caches (T3 Code, Slack),
  Spotify/Chrome/Homebrew/pnpm/npm/uv/pip/yarn/bun/clojure-lsp caches, npm `_npx`,
  Google updater `crx_cache`, Raycast updates, wallpaper aerials, WhatsApp Sparkle staging,
  clang module cache, T3 logs >3 days, T3 scratch dirs >7 days, `lode/tmp`, old T3 tool
  versions, `pnpm store prune` (unreferenced packages only).
- **rebuildable** — costs a redownload or rebuild: project leftovers and `.next` builds unused
  for 7 days (see below), Gradle/Cargo/
  Playwright caches, old Claude Code builds, old Codex daemon releases, unused Rust
  toolchains, Xcode DerivedData, T3 worktree checkouts.
- **call** — user data / apps / stacks, never auto-deleted via `--tier`: agent worktrees
  (manual), Codex sessions >30 days, Claude Code transcripts >14 days (paired with their
  tool-results/subagents folders and file-history), Downloads installers/archives >10 days,
  Android NDK/AVDs, simulator devices (manual), Apple container data (manual), Trash.
- **keep** — listed so nobody re-proposes them: Steam (Stardew Valley), Ardia cache, Codex
  runtimes + `.tmp`, Hugging Face cache, nvim state, T3 provider bundles, Hermes gateway,
  WhatsApp media (must go through `wa-stash`, never `rm`).

Defaults are tuned for [@mifwar](https://github.com/mifwar)'s Macs; fork and edit the `r_keep`
rule / rule list to taste.

## Safety

- `clean` refuses paths outside `$HOME` / `DARWIN_USER_CACHE_DIR`, top-level dirs, protected
  parents, anything containing the current working directory, and symlink escapes.
- Running-process guards: Spotify / Slack / Chrome caches and Codex cache are `BLOCKED` while
  the app is running.
- Right before deleting, `clean` checks that each path is still the same file or folder it
  measured. If it was replaced or turned into a link, it stays and is reported. Links are
  removed, never followed, and other volumes are never touched.
- **Keep list:** `~/.config/mac-clean/keep`, one path per line (`~/` allowed, `*` matches within
  one folder name, `#` starts a comment). Neither the path nor anything in it is ever offered or
  deleted. If the file can't be read or has a bad line, `scan` and `clean` stop.
- If anything can't be deleted, the item is marked `FAIL`, only the space really freed is
  counted, and `clean` exits with 1.
- The list scans again after you confirm. Anything that changed or came into use while it was
  open is left alone.
- `t3-scratch-old` never touches the current session's working directory.
- `call` and `keep` items are never deleted via `--tier`; they need explicit IDs and the
  user's approval. `manual` items are never auto-deleted.
- Full Disk Access is respected: `status`/`scan` report which paths are unreadable (WhatsApp
  media, Chrome/Firefox profiles, Mail/Messages, Trash) so the user can grant it.

## Project leftovers

`project-leftovers` finds `node_modules`, `dist`, `build`, `target`, `.build`, `.gradle`, `venv`,
`.venv`, `.turbo`, `.expo`, `.astro`, `.svelte-kit` and `.nuxt` under `~/code` and
`~/.t3/worktrees`; `stale-next` does the same for `.next`. `mac-clean clean project-leftovers`
lists every folder with its size, and says why others were kept.

A folder is offered only when all of this holds; any doubt keeps it:

- Nothing in it changed for 7 days, and all of it can be read.
- Git ignores it and tracks nothing in it. Folders outside a git repository are never offered.
- A build file next to it can recreate it (`Cargo.toml`, `Package.swift`, a `build` script, ...);
  `node_modules` also needs a lockfile.
- It holds no git repository. `dist`, `build` and `target` also hold no installers, archives,
  signing keys, R8 `mapping.txt` or `.env` files.
- No running process has its working folder or program inside that repository.
- Deleting it can't reach another Mac: in a shared Syncthing folder, `.stignore` must ignore it.
- It isn't on the keep list.

Sizes are what deleting really frees: hard links and APFS clones count only when every copy is
among the offered folders.

## How sizes are measured

`scan`, `clean` and the list show what deleting really frees: hard links and clones count only
when every copy goes. They read folders in bulk (`src/tree.c`) without opening files.

`discover` walks files and asks the kernel for each file's physical extents
(`fcntl(F_LOG2PHYS_EXT)`), then merges overlapping extents:

- `physical` (the `bytes` field in items) — unique physical bytes; clones, hardlinks and
  sparse holes counted once. The top-level `physical` of a `phys` call dedupes across all
  paths given.
- `allocated` — sum of `st_blocks * 512`, i.e. what `du` reports (clones counted every time).
- `logical` — sum of `st_size`.

Example: a 32 MiB file plus `cp -c` clone = 64 MiB allocated, 32 MiB physical. Plain `cp`
and Node's default `fs.copyFileSync` are real copies (64 MiB physical).

## Agent skill

`install.sh` links `skills/mac-clean/SKILL.md` into `~/.agents/skills/mac-clean`,
`~/.claude/skills/mac-clean` and `~/.codex/skills/mac-clean` (when those directories exist),
so agents discover the workflow automatically: run `mac-clean status` / `scan`, present the
tiered report, wait for approval, then `clean --tier safe --yes` / `clean <ids> --yes`, and
report before/after `df`.

`scan --json` returns:

```json
{
  "host": "eros", "os": "27.0.1", "time": "2026-12-22 13:46",
  "disk": {"free": 10000000000, "total": 245107195904, "used": 235107195904, "percent": 96},
  "swap": {"total": 5368709120, "used": 3300000000, "free": 2000000000},
  "fda": {"granted": false, "denied": ["~/Library/Mail", "..."]},
  "items": [
    {"id": "stale-next", "tier": "rebuildable", "title": "Stale Next.js build output (.next)",
     "bytes": 17207328462, "allocated": 0, "files": 0, "paths": ["..."], "action": "rm",
     "note": "No dev/build server uses these; ... Active, skipped: ..."}
  ],
  "totals": {"safe": 8090531185, "rebuildable": 20000000000, "call": 8748000000, "keep": 8800000000}
}
```

`clean ID --yes --json` returns `{dry_run, before, after, freed_measured, results}`; each result
has `ok`, `bytes`, `paths`, `skipped` and `errors`.

## Extending

Rules are `@rule`-decorated functions in `mac-clean`, e.g.:

```python
@rule
def r_my_cache(want):
    if not want("my-cache"):
        return []
    return [mk("my-cache", "safe", "My app cache", [e("~/Library/Caches/com.example.app")],
               action="clear", note="Rebuilds on next launch.")]
```

`action`: `rm` (remove path), `clear` (remove children, keep dir), `cmd` (run `cmd`),
`manual` (listed only), `keep`. `want(id)` lets `clean <id>` evaluate only that rule.
Test with `mac-clean scan --tier <tier>` and `mac-clean clean <id>` (dry run).

## Tests

```sh
python3 tests/test_old_claude.py    # the old-claude-versions rule
python3 tests/test_leftovers.py    # project leftovers: what is offered, every reason to keep
python3 tests/test_picker.py       # the list, through a real pseudo-terminal
python3 tests/test_safe_delete.py   # identity check, keep list, failure reports (throwaway homes)
```

## License

MIT
