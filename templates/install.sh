#!/usr/bin/env sh
# Install Agateon Forge (.agents/ protocol, scripts, skill, and starter templates) into a target repo.
set -eu

TARGET_DIR=""
WITH_CI=0
WITH_AUTO_PR=0
FORGE_REF="${FORGE_REF:-main}"

while [ $# -gt 0 ]; do
  case "$1" in
    --with-ci) WITH_CI=1; shift ;;
    --with-auto-pr) WITH_CI=1; WITH_AUTO_PR=1; shift ;;
    --ref)
      if [ $# -lt 2 ] || [ -z "$2" ]; then
        echo "ERROR: --ref requires a branch, tag, or commit SHA" >&2
        exit 2
      fi
      FORGE_REF="$2"
      shift 2
      ;;
    -h|--help)
      echo "Usage: sh install.sh [TARGET_DIR] [--ref <branch|tag|sha>] [--with-ci] [--with-auto-pr]"
      echo "Env:   FORGE_REF=<branch|tag|sha> (default: main; when piping, pass after '|': curl ... | FORGE_REF=v0.3.0 bash -s -- .)"
      exit 0
      ;;
    -*)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
    *)
      if [ -z "$TARGET_DIR" ]; then
        TARGET_DIR="$1"
      else
        echo "Unexpected argument: $1" >&2
        exit 2
      fi
      shift
      ;;
  esac
done

TARGET_DIR="${TARGET_DIR:-.}"
if [ ! -d "$TARGET_DIR" ]; then
  echo "ERROR: Target directory does not exist: $TARGET_DIR" >&2
  exit 1
fi

FORGE_ROOT=""
if [ -f "${0:-}" ]; then
  SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
  CANDIDATE_ROOT="$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)"
  if [ -f "$CANDIDATE_ROOT/runtime/PROTOCOL.md" ] && [ -f "$CANDIDATE_ROOT/templates/install.sh" ]; then
    FORGE_ROOT="$CANDIDATE_ROOT"
  fi
fi

mkdir -p "$TARGET_DIR/.agents/scripts" "$TARGET_DIR/.agents/skills/autodev-protocol" "$TARGET_DIR/.agents/adapters" "$TARGET_DIR/.agents/current"

fetch_or_copy() {
  rel_src="$1"
  rel_dst="$2"
  overwrite="$3"
  dst_path="$TARGET_DIR/$rel_dst"
  if [ "$overwrite" -eq 0 ] && [ -e "$dst_path" ]; then
    return 0
  fi
  mkdir -p "$(dirname "$dst_path")"
  if [ -n "$FORGE_ROOT" ]; then
    cp "$FORGE_ROOT/$rel_src" "$dst_path"
  else
    curl -fsSL "https://raw.githubusercontent.com/agateon/forge/${FORGE_REF}/$rel_src" -o "$dst_path"
  fi
}

if [ -n "$FORGE_ROOT" ]; then
  echo "[forge:install] Installing from local checkout: $FORGE_ROOT (source: runtime/)"
else
  echo "[forge:install] Downloading Forge runtime assets from GitHub (agateon/forge@${FORGE_REF})..."
fi

# Always sync generic protocol, skill, adapters, and scripts from runtime/
fetch_or_copy "runtime/PROTOCOL.md" ".agents/PROTOCOL.md" 1
fetch_or_copy "runtime/RELEASE-ACCEPTANCE.md" ".agents/RELEASE-ACCEPTANCE.md" 1
fetch_or_copy "runtime/TEMPLATES.md" ".agents/TEMPLATES.md" 1
for adapter_doc in README.md gemini-task-sandbox.md dsh.md local-cli.md connector-3d.md; do
  fetch_or_copy "runtime/adapters/$adapter_doc" ".agents/adapters/$adapter_doc" 1
done
if [ -f "$TARGET_DIR/.agents/CONNECTOR-ADAPTER.md" ]; then
  rm -f "$TARGET_DIR/.agents/CONNECTOR-ADAPTER.md"
  echo "[forge:install] Migrated legacy .agents/CONNECTOR-ADAPTER.md -> .agents/adapters/connector-3d.md (removed legacy file)."
fi
fetch_or_copy "runtime/skills/autodev-protocol/SKILL.md" ".agents/skills/autodev-protocol/SKILL.md" 1
fetch_or_copy "runtime/scripts/proto.py" ".agents/scripts/proto.py" 1
fetch_or_copy "runtime/scripts/connector_turn.py" ".agents/scripts/connector_turn.py" 1
fetch_or_copy "runtime/scripts/hygiene_check.py" ".agents/scripts/hygiene_check.py" 1
fetch_or_copy "runtime/scripts/init.sh" ".agents/scripts/init.sh" 1
fetch_or_copy "runtime/scripts/forge-loop.sh" ".agents/scripts/forge-loop.sh" 1
chmod +x \
  "$TARGET_DIR/.agents/scripts/init.sh" \
  "$TARGET_DIR/.agents/scripts/forge-loop.sh" \
  "$TARGET_DIR/.agents/scripts/proto.py" \
  "$TARGET_DIR/.agents/scripts/connector_turn.py" \
  "$TARGET_DIR/.agents/scripts/hygiene_check.py"

# Initialize project-private templates only if absent
for f in config.json PLAYBOOK.md lock.json; do
  fetch_or_copy "templates/.agents/$f" ".agents/$f" 0
done
for f in GOAL.md TASKS.yaml DECISIONS.md HANDOFF.md PROGRESS.jsonl; do
  fetch_or_copy "templates/.agents/current/$f" ".agents/current/$f" 0
done
for doc in AGENTS.md CLAUDE.md; do
  fetch_or_copy "templates/$doc" "$doc" 0
done

# Optional CI & Auto-PR workflows
if [ "$WITH_CI" -eq 1 ]; then
  fetch_or_copy "templates/.github/workflows/ci.yml" ".github/workflows/ci.yml" 0
fi
if [ "$WITH_AUTO_PR" -eq 1 ]; then
  fetch_or_copy "templates/.github/workflows/auto-pr.yml" ".github/workflows/auto-pr.yml" 0
fi

# Ensure .tmp/ is gitignored (idempotent)
GITIGNORE="$TARGET_DIR/.gitignore"
if [ ! -f "$GITIGNORE" ]; then
  printf ".tmp/\n" > "$GITIGNORE"
elif ! grep -qxF ".tmp/" "$GITIGNORE" && ! grep -qxF ".tmp" "$GITIGNORE"; then
  printf "\n.tmp/\n" >> "$GITIGNORE"
fi

echo "[forge:install] Done. Verify with: python3 .agents/scripts/proto.py check"
