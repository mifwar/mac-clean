#!/bin/sh
# Install mac-clean: build the native Blood binary, symlink into ~/.local/bin,
# and symlink the agent skill into ~/.agents/skills, ~/.claude/skills, ~/.codex/skills.
set -eu

REPO_DIR="$(cd "$(dirname "$0")" && pwd)"
export PATH="$HOME/.blood/bin:$PATH"

mkdir -p "$REPO_DIR/bin"
if command -v blood >/dev/null 2>&1; then
    (cd "$REPO_DIR" && blood build --release -o "$REPO_DIR/bin/mac-clean")
elif [ ! -x "$REPO_DIR/bin/mac-clean" ]; then
    echo "mac-clean: Blood compiler not found and no prebuilt bin/mac-clean present." >&2
    echo "Install Blood from https://blood-lang.org or copy bin/mac-clean." >&2
    exit 1
fi

chmod +x "$REPO_DIR/bin/mac-clean"

mkdir -p "$HOME/.local/bin"
ln -sfn "$REPO_DIR/bin/mac-clean" "$HOME/.local/bin/mac-clean"

SKILL_SRC="$REPO_DIR/skills/mac-clean"
if [ -f "$SKILL_SRC/SKILL.md" ]; then
    mkdir -p "$HOME/.agents/skills"
    ln -sfn "$SKILL_SRC" "$HOME/.agents/skills/mac-clean"
    for base in "$HOME/.claude/skills" "$HOME/.codex/skills"; do
        if [ -d "$base" ]; then
            ln -sfn "$SKILL_SRC" "$base/mac-clean"
        fi
    done
fi

echo "mac-clean -> $HOME/.local/bin/mac-clean"
echo "skill     -> $HOME/.agents/skills/mac-clean"
case ":$PATH:" in
    *":$HOME/.local/bin:"*) ;;
    *) echo "note: ~/.local/bin is not on PATH; add it or call ~/.local/bin/mac-clean" ;;
esac

"$REPO_DIR/bin/mac-clean" status || true
