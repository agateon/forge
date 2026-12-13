# Project Playbook

- **Tech Stack**: <fill in language / framework>
- **Test Command**: `<fill in test command>`
- **Hard Invariants**:
  - <fill in project-specific rules>
- **Workspace 3-Zone Boundary** *(will the product or a future teammate still need this in 6 months?)*:
  - **Product truth** (your existing code/test/doc layout): update long-lived assets in place; never drop per-Goal/per-Task scratch files here. If existing standalone docs or special folders trigger `hygiene_check.py`, whitelist them in `.agents/config.json` (`hygiene.ignore_globs` / `hygiene.standard_entrypoints`).
  - **Active Goal box** (`.agents/goals/<gid>/` & `.agents/goals/<gid>/evidence/`, with backward-compatible read support for legacy v0.4.8 layouts): keep all Goal-scoped state and sanitized evidence here (no per-task `.md`); archive intact via `proto.py archive`.
  - **Scratch** (`$TMPDIR` or `.tmp/`): temporary logs, probes, commit messages (`.tmp/commit_msg.txt`); never commit to Git.
