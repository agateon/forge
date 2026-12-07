#!/usr/bin/env sh
# Install Agateon Forge (.agents/ protocol, scripts, skill, and starter templates) into a target repo.
set -eu

TARGET_DIR="${1:-.}"
if [ ! -d "$TARGET_DIR" ]; then
  echo "ERROR: Target directory does not exist: $TARGET_DIR" >&2
  exit 1
fi

FORGE_ROOT=""
if [ -f "${0:-}" ]; then
  SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
  CANDIDATE_ROOT="$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)"
  if [ -f "$CANDIDATE_ROOT/.agents/PROTOCOL.md" ] && [ -f "$CANDIDATE_ROOT/templates/install.sh" ]; then
    FORGE_ROOT="$CANDIDATE_ROOT"
  fi
fi

mkdir -p "$TARGET_DIR/.agents/scripts" "$TARGET_DIR/.agents/skills/autodev-protocol" "$TARGET_DIR/.agents/current"

if [ -n "$FORGE_ROOT" ]; then
  echo "[forge:install] Installing from local Forge checkout: $FORGE_ROOT"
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
  for doc in AGENTS.md CLAUDE.md; do
    if [ ! -e "$TARGET_DIR/$doc" ]; then
      cp "$FORGE_ROOT/templates/$doc" "$TARGET_DIR/$doc"
    fi
  done
else
  BASE_URL="https://raw.githubusercontent.com/agateon/forge/main"
  echo "[forge:install] Downloading Forge assets from $BASE_URL ..."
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
  for doc in AGENTS.md CLAUDE.md; do
    if [ ! -e "$TARGET_DIR/$doc" ]; then
      curl -fsSL "$BASE_URL/templates/$doc" -o "$TARGET_DIR/$doc"
    fi
  done
fi

echo "[forge:install] Done. Run: python3 .agents/scripts/proto.py check"
