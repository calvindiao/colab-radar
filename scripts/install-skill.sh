#!/bin/sh
# User opt-in. No edits to either agent's settings, hooks or authorization.
set -eu
root=$(CDPATH= cd -P -- "$(dirname -- "$0")/.." && pwd -P)
skill="$root/skills/colab-radar"
test -x "$skill/scripts/radar" && test -f "$skill/SKILL.md" || exit 1
case "$*" in
    codex) set -- "$HOME/.agents/skills" ;;
    claude) set -- "$HOME/.claude/skills" ;;
    both) set -- "$HOME/.agents/skills" "$HOME/.claude/skills" ;;
    *) echo "Usage: $0 codex|claude|both" >&2; exit 2 ;;
esac
for folder do
    link="$folder/colab-radar"
    if [ -e "$link" ] || [ -L "$link" ]; then
        if [ "$(readlink "$link" || true)" != "$skill" ]; then
            echo "An existing skill would be replaced. Nothing installed." >&2
            exit 1
        fi
    fi
done
for folder do
    mkdir -p "$folder"
    link="$folder/colab-radar"
    if [ ! -L "$link" ]; then ln -s "$skill" "$link"; fi
done
echo "Colab Radar skill linked. Start a new session to use it."
