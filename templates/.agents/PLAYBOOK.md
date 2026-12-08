# Project Playbook

- **Tech Stack**: <fill in language / framework>
- **Test Command**: `<fill in test command>`
- **Hard Invariants**:
  - <fill in project-specific rules>
- **File Placement Rules**:
  - Temporary / scratch files: `$TMPDIR` (outside repo) or gitignored `.tmp/` — never commit.
  - Authoritative specs, designs, ADRs (or Spec Kit `specs/`): keep in project `docs/` or `specs/` and link via `.agents/current/GOAL.md` (`Authority Refs`) — never duplicate into `.agents/current/`.
  - Active Goal state & L3 evidence: `.agents/current/` and `.agents/current/evidence/` (archived intact via `proto.py archive` on completion).
