#!/usr/bin/env sh
# Install Agateon Forge (.agents/ protocol, scripts, skill, and starter templates) into a target repo.
set -eu

TARGET_DIR="${1:-.}"
if [ ! -d "$TARGET_DIR" ]; then
  echo "ERROR: Target directory does not exist: $TARGET_DIR" >&2
  exit 1
fi

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
FORGE_ROOT="$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)"

if [ -f "$FORGE_ROOT/.agents/PROTOCOL.md" ] && [ -d "$FORGE_ROOT/templates/.agents" ]; then
  echo "[forge:install] Installing from local Forge checkout: $FORGE_ROOT"
  mkdir -p "$TARGET_DIR/.agents/scripts" "$TARGET_DIR/.agents/skills/autodev-protocol" "$TARGET_DIR/.agents/current"
  cp "$FORGE_ROOT/.agents/PROTOCOL.md" "$TARGET_DIR/.agents/PROTOCOL.md"
  cp "$FORGE_ROOT/.agents/skills/autodev-protocol/SKILL.md" "$TARGET_DIR/.agents/skills/autodev-protocol/SKILL.md"
  cp "$FORGE_ROOT/.agents/scripts/proto.py" "$TARGET_DIR/.agents/scripts/proto.py"
  cp "$FORGE_ROOT/.agents/scripts/hygiene_check.py" "$TARGET_DIR/.agents/scripts/hygiene_check.py"
  cp "$FORGE_ROOT/.agents/scripts/init.sh" "$TARGET_DIR/.agents/scripts/init.sh"
  chmod +x "$TARGET_DIR/.agents/scripts/init.sh"

  for f in config.json PLAYBOOK.md lock.json; do
    if [ ! -e "$TARGET_DIR/.agents/$f" ]; then
      cp "$FORGE_ROOT/templates/.agents/$f" "$TARGET_DIR/.agents/$f"
    fi
  done
  for f in GOAL.md TASKS.yaml DECISIONS.md HANDOFF.md PROGRESS.jsonl; do
    if [ ! -e "$TARGET_DIR/.agents/current/$f" ]; then
      cp "$FORGE_ROOT/templates/.agents/current/$f" "$TARGET_DIR/.agents/current/$f"
    fi
  done
  if [ ! -e "$TARGET_DIR/AGENTS.md" ]; then
    cp "$FORGE_ROOT/templates/AGENTS.md" "$TARGET_DIR/AGENTS.md"
  fi
else
  BASE_URL="https://raw.githubusercontent.com/agateon/forge/main"
  echo "[forge:install] Downloading Forge assets from $BASE_URL ..."
  mkdir -p "$TARGET_DIR/.agents/scripts" "$TARGET_DIR/.agents/skills/autodev-protocol" "$TARGET_DIR/.agents/current"
  curl -fsSL "$BASE_URL/.agents/PROTOCOL.md" -o "$TARGET_DIR/.agents/PROTOCOL.md"
  curl -fsSL "$BASE_URL/.agents/skills/autodev-protocol/SKILL.md" -o "$TARGET_DIR/.agents/skills/autodev-protocol/SKILL.md"
  curl -fsSL "$BASE_URL/.agents/scripts/proto.py" -o "$TARGET_DIR/.agents/scripts/proto.py"
  curl -fsSL "$BASE_URL/.agents/scripts/hygiene_check.py" -o "$TARGET_DIR/.agents/scripts/hygiene_check.py"
  curl -fsSL "$BASE_URL/.agents/scripts/init.sh" -o "$TARGET_DIR/.agents/scripts/init.sh"
  chmod +x "$TARGET_DIR/.agents/scripts/init.sh"

  for f in config.json PLAYBOOK.md lock.json; do
    if [ ! -e "$TARGET_DIR/.agents/$f" ]; then
      curl -fsSL "$BASE_URL/templates/.agents/$f" -o "$TARGET_DIR/.agents/$f"
    fi
  done
  for f in GOAL.md TASKS.yaml DECISIONS.md HANDOFF.md PROGRESS.jsonl; do
    if [ ! -e "$TARGET_DIR/.agents/current/$f" ]; then
      curl -fsSL "$BASE_URL/templates/.agents/current/$f" -o "$TARGET_DIR/.agents/current/$f"
    fi
  done
  if [ ! -e "$TARGET_DIR/AGENTS.md" ]; then
    curl -fsSL "$BASE_URL/templates/AGENTS.md" -o "$TARGET_DIR/AGENTS.md"
  fi
fi

echo "[forge:install] Done. Run: python3 .agents/scripts/proto.py check"
