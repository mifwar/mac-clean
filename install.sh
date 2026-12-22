#!/bin/sh
# Install mac-clean: symlink the CLI into ~/.local/bin and the agent skill into
# ~/.agents/skills, ~/.claude/skills, ~/.codex/skills (whichever exist).
set -eu

REPO_DIR="$(cd "$(dirname "$0")" && pwd)"
chmod +x "$REPO_DIR/mac-clean"

mkdir -p "$HOME/.local/bin"
ln -sfn "$REPO_DIR/mac-clean" "$HOME/.local/bin/mac-clean"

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

"$REPO_DIR/mac-clean" status || true
