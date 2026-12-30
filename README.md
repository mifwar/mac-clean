# mac-clean

Clone-aware disk cleanup for macOS — a CLI for humans and an agent skill for coding
agents (Claude Code, Codex, opencode, ...).

It scans what is taking space, ranks candidates into tiers, and deletes only what you
approve. Sizes are what deleting really frees, so APFS clones and hard links (pnpm store,
`node_modules`, worktrees) aren't counted double like `du` does.

```sh
git clone https://github.com/mifwar/mac-clean.git ~/code/mac-clean
~/code/mac-clean/install.sh          # symlinks ~/.local/bin/mac-clean + the agent skill
mac-clean                            # pick from a list, confirm, done
mac-clean status                     # disk, swap, uptime, Full Disk Access probe
mac-clean scan                       # ranked: safe / rebuildable / call / keep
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
| `mac-clean memory [--top N]` | swap, the biggest programs with their helpers, and programs left running |
| `mac-clean discover [PATH] [--top N] [--json]` | largest children of a directory (clone-aware) |
| `mac-clean clean ID... [--tier safe\|rebuildable] [--yes] [--json]` | dry-run unless `--yes`; re-evaluates rules before deleting |

`scan` and `discover` are read-only. `clean` re-computes the exact paths for the requested
IDs right before deleting them, prints `removed X measured · disk free A -> B`, and appends
a line to `~/.local/state/mac-clean/audit.log`.

In a terminal, `scan` and `clean` show a live progress line on stderr (current rule, elapsed
time, size found so far). It is erased before results print and never appears when output
is piped or captured, so agents and `--json` see no change. `MAC_CLEAN_PROGRESS=0` turns it off.

## Tiers

- **safe** — caches that come back on their own: package managers (npm, pnpm, Yarn, Bun, uv, pip,
  Homebrew, CocoaPods), compilers (Blood, Clang, Go), apps (T3 Code, Slack, Discord, Figma,
  VS Code, Claude, Codex, Spotify, Chrome), updater downloads, map tiles, T3 logs >3 days and
  old T3 tool versions.
- **rebuildable** — costs a redownload or rebuild: project leftovers and `.next` builds unused
  for 7 days (see below), Gradle/Cargo/Go modules/Playwright, Xcode DerivedData, old Claude Code
  and Codex builds, old pnpm stores, Rust toolchains that are neither the default nor an override.
- **call** — may be your own data; never included in `--tier`: T3 scratch folders and `lode/tmp`
  unused for 7 days, Claude Code sessions >14 days, Codex sessions >30 days, Downloads
  installers/archives >10 days, Android NDK and emulators, Trash. Agent worktrees, simulator
  devices and Apple container data are only listed.
- **memory** — programs left running after their parent ended (see below). Never ticked beforehand
  and never included in `--tier`.
- **keep** — listed so nobody proposes them again: Steam, Ardia cache, Codex runtimes, Hugging
  Face cache, nvim state, T3 provider bundles, Hermes, WhatsApp media (use `wa-stash`).

Defaults are tuned for [@mifwar](https://github.com/mifwar)'s Macs; fork and edit
the rules to taste (see Extending).

## Safety

- `clean` refuses paths outside `$HOME` / `DARWIN_USER_CACHE_DIR`, top-level dirs, protected
  parents, anything containing the current working directory, and symlink escapes.
- Caches of a running app or tool are `BLOCKED`. Old versions and scratch folders are left out
  while a process works in them or runs from them.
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

## Programs left running

Memory that doesn't fit is written to swap files, which take disk space. The Memory group lists
programs of yours that use 50 MB or more, whose parent is gone, and that macOS (launchd) doesn't
manage: Neovim without a window, idle Gradle and Kotlin daemons, language servers, dev servers,
test browsers, and anything else, which may run on purpose.

- Memory includes what is compressed or swapped out, and everything the program started.
- For Neovim it names files with unsaved changes. Every program is asked to quit and forced after
  5 seconds. A Neovim with unsaved changes is forced only after its recovery files and their text are
  copied to `~/.local/state/mac-clean/recovered/`; if any copy fails it stays running. Only what reached the
  recovery files is kept: changes since their last write, and buffers without one (`noswapfile`), are
  lost. A program that started a Neovim with unsaved changes is left running. Nothing removes those copies.
- Right before ending one, it checks that it is still the same program and still has no parent.
- Apps, terminal sessions (tmux, screen, zellij), ssh and key agents are never offered. Put a
  program's path or working folder on the keep list to hide it.
- Arguments are not shown, because they can hold passwords.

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
  "version": "2.0.0", "host": "eros", "os": "27.0.1",
  "disk": {"free": 10000000000, "total": 245107195904, "used": 235107195904, "percent": 96},
  "swap": {"total": 5368709120, "used": 3300000000, "free": 2000000000},
  "items": [
    {"id": "blood-cache", "tier": "safe", "title": "Blood compiler cache",
     "bytes": 4096000000, "allocated": 4096000000, "files": 1200, "paths": ["..."],
     "action": "clear", "note": "...", "blocked": ""}
  ]
}
```

`clean ID --yes --json` returns `{dry_run, before, after, freed_measured, memory_freed, results}`; each result
has `ok`, `bytes`, `paths`, `skipped` and `errors`.

## Extending

A cache at a fixed place is one line in `src/caches.blood`:

```
w.add(mut out, "my-cache", "safe", "My app cache", ["$caches/com.example.app"], "clear", "Rebuilt when needed.", "My App")
```

The last value is the app that must not be running (`""` for none). `clear` empties the folder,
`rm` removes each path and lets the list open it, `manual` and `keep` are only listed.
Kinds of leftover programs are in `src/memory.blood`.

Other rules: `src/versions.blood` (old versions), `src/personal.blood` (logs, sessions, your own
files), `src/leftovers.blood` (project folders). Try one with `mac-clean clean <id>` (dry run).

## Tests

```sh
python3 tests/test_old_claude.py    # the old-claude-versions rule
python3 tests/test_rules.py         # old versions, logs, sessions, scratch, running apps
python3 tests/test_leftovers.py     # project leftovers: what is offered, every reason to keep
python3 tests/test_memory.py        # programs left running, with small programs of its own
python3 tests/test_picker.py        # the list, through a real pseudo-terminal
python3 tests/test_safe_delete.py   # identity check, keep list, failure reports (throwaway homes)
```

## License

MIT
