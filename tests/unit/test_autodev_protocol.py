"""Behavior-level tests for AutoDev Protocol deterministic FSM and hygiene gates.

Ensures every blocking guardrail in `.agents/scripts/proto.py` and
`.agents/scripts/hygiene_check.py` actually fires (anti-empty-guard verification),
enforces 100% project-agnosticism across generic protocol assets, and verifies
rule stratification (hard invariants vs configurable defaults vs soft caps).
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_script_module(name: str, rel_path: str) -> Any:
    script_path = REPO_ROOT / rel_path
    assert script_path.is_file(), f"Missing script: {script_path}"
    spec = importlib.util.spec_from_file_location(name, script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


proto = _load_script_module("autodev_proto", "runtime/scripts/proto.py")
hygiene = _load_script_module("autodev_hygiene", "runtime/scripts/hygiene_check.py")


def _init_git_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)


def _write_min_repo(
    root: Path,
    *,
    lock_payload: dict[str, Any],
    tasks_yaml: str,
    goal_md: str = "# Goal\n- G1-C1 [P1] first\n- G1-C2 [P2] second\n",
) -> None:
    (root / ".agents/current").mkdir(parents=True, exist_ok=True)
    (root / ".agents/lock.json").write_text(json.dumps(lock_payload), encoding="utf-8")
    (root / ".agents/current/TASKS.yaml").write_text(tasks_yaml, encoding="utf-8")
    (root / ".agents/current/GOAL.md").write_text(goal_md, encoding="utf-8")
    (root / ".agents/current/DECISIONS.md").write_text("# Decisions\n- [T000] init\n", encoding="utf-8")
    (root / ".agents/current/PROGRESS.jsonl").write_text(
        json.dumps(
            {
                "ts": "2026-12-05T00:00:00Z",
                "node": "boot",
                "epoch": 1,
                "task_id": "T000",
                "action": "bootstrap",
                "commit": "abc",
                "verify_exit": 0,
                "summary": "init",
            }
        )
        + "\n",
        encoding="utf-8",
    )


def test_generic_protocol_files_contain_zero_project_leaks() -> None:
    """PROTOCOL.md, SKILL.md, proto.py, hygiene_check.py, and init.sh must be project-agnostic."""
    generic_files = [
        "runtime/PROTOCOL.md",
        "runtime/RELEASE-ACCEPTANCE.md",
        "runtime/TEMPLATES.md",
        "runtime/adapters/README.md",
        "runtime/adapters/gemini-task-sandbox.md",
        "runtime/adapters/dsh.md",
        "runtime/adapters/local-cli.md",
        "runtime/adapters/connector-3d.md",
        "runtime/skills/autodev-protocol/SKILL.md",
        "runtime/scripts/proto.py",
        "runtime/scripts/hygiene_check.py",
        "runtime/scripts/init.sh",
        "runtime/scripts/forge-loop.sh",
    ]
    forbidden_tokens = [
        "agateon",
        "Agateon",
        "PRODUCT-BASELINE",
        "9 个一等概念",
        "DeterministicScriptHarness",
    ]
    for rel in generic_files:
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        for token in forbidden_tokens:
            assert token not in text, f"Project-specific token {token!r} leaked into {rel}"


def test_proto_strips_inline_yaml_comments_and_handles_in_progress(tmp_path: Path) -> None:
    """Regression for P0-1 (inline comments) and P1-1 (crashed IN_PROGRESS recovery)."""
    tasks_yaml = """goal_id: G2  # inline comment
tasks:
  - id: T000
    status: DONE  # done comment
    depends_on: []
    fail_count: 0
    review_rounds: 0
  - id: T101
    status: IN_PROGRESS  # crashed previously
    depends_on: [T000]
    fail_count: 1
    review_rounds: 0
  - id: T999
    status: TODO
    node_requirement: local_opencode  # requires real local opencode
    depends_on: [T101]
    fail_count: 0
    review_rounds: 0
"""
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "unlocked",
            "owner": "",
            "task_id": "",
            "fencing_token": 18,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml=tasks_yaml,
    )
    # Crashed IN_PROGRESS is recoverable, not deadlocked
    plan = proto.compute_next(tmp_path, capabilities=set())
    assert plan["decision"] == "CLAIM"
    assert plan["task_id"] == "T101"
    assert plan["mode"] == "REWORK"

    # Once T101 is DONE, local_opencode with inline comment is cleanly parsed
    done_t101 = tasks_yaml.replace("status: IN_PROGRESS", "status: DONE")
    (tmp_path / ".agents/current/TASKS.yaml").write_text(done_t101, encoding="utf-8")
    assert proto.compute_next(tmp_path, capabilities=set())["decision"] == "SKIP_CAPABILITY"
    local_plan = proto.compute_next(tmp_path, capabilities={"local_opencode"})
    assert local_plan["decision"] == "CLAIM"
    assert local_plan["task_id"] == "T999"


def test_proto_expired_takeover_recomputes_target_and_ignores_field_order(tmp_path: Path) -> None:
    """Regression for P0-2 (never lock newly BLOCKED task) and P1-1 (fail_count before status)."""
    tasks_yaml = """goal_id: G2
tasks:
  - id: T101
    fail_count: 2
    status: TODO
    depends_on: []
    review_rounds: 0
  - id: T102
    status: TODO
    depends_on: []
    fail_count: 0
    review_rounds: 0
"""
    past = (datetime.now(UTC) - timedelta(minutes=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "locked",
            "owner": "dead_slot",
            "task_id": "T101",
            "fencing_token": 10,
            "acquired_at": past,
            "heartbeat_at": past,
            "expire_at": past,
        },
        tasks_yaml=tasks_yaml,
    )
    # Call without explicit task_id: must bump T101 -> BLOCKED and lock T102 instead!
    rc = proto.cmd_lock(tmp_path, owner="slot_2", task_id=None, capabilities=set())
    assert rc == 0

    new_lock = json.loads((tmp_path / ".agents/lock.json").read_text(encoding="utf-8"))
    assert new_lock["task_id"] == "T102"
    assert new_lock["fencing_token"] == 11

    parsed = proto.parse_tasks_yaml(
        (tmp_path / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    )
    t101 = next(t for t in parsed["tasks"] if t["id"] == "T101")
    assert t101["fail_count"] == 3
    assert t101["status"] == "BLOCKED"


# contract: F0-C1
def test_proto_check_blocks_invariants_and_keeps_v62_compat(tmp_path: Path) -> None:
    """Hard invariants block; empirical soft caps (DECISIONS.md, review_rounds) warn unless --strict-soft-caps."""
    future = (datetime.now(UTC) + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    bad_yaml = """goal_id: G2
tasks:
  - id: T1
    status: TODO
    depends_on: [T2]
    fail_count: 3
    review_rounds: 0
  - id: T2
    status: TODO
    depends_on: [T1]
    fail_count: 0
    review_rounds: 3
"""
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "locked",
            "owner": "slot_1",
            "task_id": "acquiring",
            "fencing_token": 5,
            "acquired_at": future,
            "heartbeat_at": future,
            "expire_at": future,
        },
        tasks_yaml=bad_yaml,
    )
    (tmp_path / ".agents/current/DECISIONS.md").write_text(
        "\n".join(f"- line {i}" for i in range(90)) + "\n", encoding="utf-8"
    )
    # Default mode blocks hard invariants, keeps legacy 'acquiring' compat, and treats soft caps as warnings
    errs_compat = "\n".join(proto.check_invariants(tmp_path, strict_lock=False))
    assert "acquiring" not in errs_compat
    assert "cycle" in errs_compat
    assert "must be BLOCKED" in errs_compat
    assert "review_rounds=3" not in errs_compat
    assert "DECISIONS.md" not in errs_compat

    # Strict modes enforce legacy 'acquiring' and soft caps when explicitly requested
    errs_strict_lock = "\n".join(proto.check_invariants(tmp_path, strict_lock=True))
    assert "acquiring" in errs_strict_lock

    errs_strict_soft = "\n".join(proto.check_invariants(tmp_path, strict_soft_caps=True))
    assert "review_rounds=3" in errs_strict_soft
    assert "DECISIONS.md" in errs_strict_soft


def test_proto_verify_diff_blocks_protected_docs_untracked_and_self_widened_scope(
    tmp_path: Path,
) -> None:
    """Regression for P0-3 (GOAL.md / docs/*.py), P0-4 (untracked + self-widened scope), P1-2."""
    _init_git_repo(tmp_path)
    tasks_v1 = """goal_id: G2
tasks:
  - id: T101
    status: TODO
    write_scope:
      - src/mod_a.py
    depends_on: []
    fail_count: 2
    review_rounds: 1
"""
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "unlocked",
            "owner": "",
            "task_id": "",
            "fencing_token": 1,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml=tasks_v1,
    )
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src/mod_a.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=tmp_path, check=True)

    # 1. Tamper protected GOAL.md + add untracked docs/evil.py + widen own write_scope -> ALL caught
    (tmp_path / ".agents/current/GOAL.md").write_text("# Tampered\n", encoding="utf-8")
    (tmp_path / "docs").mkdir(exist_ok=True)
    (tmp_path / "docs/evil.py").write_text("print('pwn')\n", encoding="utf-8")
    widened = tasks_v1.replace("status: TODO", "status: DONE").replace(
        "src/mod_a.py", "docs/evil.py"
    )
    (tmp_path / ".agents/current/TASKS.yaml").write_text(widened, encoding="utf-8")

    errs = "\n".join(proto.verify_diff(tmp_path, base_ref="HEAD", task_id="T101", strict_scope=True))
    assert "cannot jump TODO -> DONE" in errs
    assert "docs/evil.py" in errs
    assert ".agents/current/GOAL.md" in errs

    # 2. Anti-evasion split with renamed child ID (T101 -> T201) resetting counts to 0 is caught
    (tmp_path / "docs/evil.py").unlink()
    subprocess.run(["git", "checkout", "--", ".agents/current/GOAL.md"], cwd=tmp_path, check=True)
    evaded_yaml = """goal_id: G2
tasks:
  - id: T201
    status: TODO
    depends_on: []
    fail_count: 0
    review_rounds: 0
"""
    (tmp_path / ".agents/current/TASKS.yaml").write_text(evaded_yaml, encoding="utf-8")
    split_errs = "\n".join(proto.verify_diff(tmp_path, base_ref="HEAD"))
    assert "Anti-evasion split violation" in split_errs


def test_proto_yaml_4space_lists_quoted_commas_and_takeover_blocked_all(tmp_path: Path) -> None:
    """Regression: 4-space YAML lists, quoted commas, non-id-first task blocks, and BLOCKED_ALL takeover."""
    tasks_yaml = """goal_id: G2
tasks:
  - title: "Task with, comma"
    id: T101
    status: TODO
    depends_on:
    - T000
    context_files: ["docs/a,b.md", "src/main.py"]
    fail_count: 2
    review_rounds: 0
  - id: T000
    status: DONE
    depends_on: []
"""
    parsed = proto.parse_tasks_yaml(tasks_yaml)
    t101 = next(t for t in parsed["tasks"] if t["id"] == "T101")
    assert t101["depends_on"] == ["T000"]
    assert t101["context_files"] == ["docs/a,b.md", "src/main.py"]

    past = (datetime.now(UTC) - timedelta(minutes=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "locked",
            "owner": "dead_slot",
            "task_id": "T101",
            "fencing_token": 7,
            "acquired_at": past,
            "heartbeat_at": past,
            "expire_at": past,
        },
        tasks_yaml=tasks_yaml,
    )
    msg_file = tmp_path / "block_msg.txt"
    rc = proto.cmd_lock(
        tmp_path,
        owner="slot_2",
        task_id=None,
        capabilities=set(),
        write_commit_msg=msg_file,
    )
    # Bumping T101 -> BLOCKED leaves no claimable tasks: must exit 2 and unlock cleanly at epoch 8
    assert rc == 2
    lock_after = json.loads((tmp_path / ".agents/lock.json").read_text(encoding="utf-8"))
    assert lock_after["status"] == "unlocked"
    assert lock_after["fencing_token"] == 8
    assert "block T101 epoch 8" in msg_file.read_text(encoding="utf-8")

    parsed_after = proto.parse_tasks_yaml(
        (tmp_path / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    )
    t101_after = next(t for t in parsed_after["tasks"] if t["id"] == "T101")
    assert t101_after["fail_count"] == 3
    assert t101_after["status"] == "BLOCKED"


def test_proto_lock_task_validation_doc_globs_and_multi_commit_base_sha(tmp_path: Path) -> None:
    """Regression: explicit --task-id validation, doc_only_globs enforcement, and --base-ref auto."""
    _init_git_repo(tmp_path)
    tasks_yaml = """goal_id: G2
tasks:
  - id: T000
    status: DONE
    depends_on: []
    fail_count: 0
    review_rounds: 0
  - id: T101
    status: TODO
    depends_on: [T000]
    fail_count: 0
    review_rounds: 0
"""
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "unlocked",
            "owner": "",
            "task_id": "",
            "fencing_token": 1,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml=tasks_yaml,
    )
    (tmp_path / ".agents/config.json").write_text(
        json.dumps({"protocol": {"doc_only_globs": ["docs/**/*.md"]}}), encoding="utf-8"
    )
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src/app.py").write_text("v = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=tmp_path, check=True)

    # Explicit --task-id rejects unknown or already DONE tasks
    assert proto.cmd_lock(tmp_path, owner="s1", task_id="NOPE", capabilities=set()) == 1
    assert proto.cmd_lock(tmp_path, owner="s1", task_id="T000", capabilities=set()) == 1

    # Valid lock records base_sha
    assert proto.cmd_lock(tmp_path, owner="s1", task_id="T101", capabilities=set()) == 0
    lock_data = json.loads((tmp_path / ".agents/lock.json").read_text(encoding="utf-8"))
    assert lock_data.get("base_sha")

    # 1. Markdown outside configured doc_only_globs (src/NOTES.md) cannot jump TODO -> DONE
    (tmp_path / "src/NOTES.md").write_text("# notes\n", encoding="utf-8")
    (tmp_path / ".agents/current/TASKS.yaml").write_text(
        tasks_yaml.replace("status: TODO", "status: DONE"), encoding="utf-8"
    )
    errs_glob = "\n".join(proto.verify_diff(tmp_path, base_ref="auto", task_id="T101"))
    assert "cannot jump TODO -> DONE" in errs_glob

    # 2. Multi-commit split (commit 1 = code, commit 2 = TASKS.yaml TODO -> DONE) caught by --base-ref auto
    (tmp_path / "src/NOTES.md").unlink()
    (tmp_path / ".agents/current/TASKS.yaml").write_text(tasks_yaml, encoding="utf-8")
    (tmp_path / "src/app.py").write_text("v = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "src/app.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "code only"], cwd=tmp_path, check=True)

    (tmp_path / ".agents/current/TASKS.yaml").write_text(
        tasks_yaml.replace("status: TODO", "status: DONE"), encoding="utf-8"
    )
    errs_split = "\n".join(proto.verify_diff(tmp_path, base_ref="auto", task_id="T101"))
    assert "cannot jump TODO -> DONE" in errs_split

    # 3. Empty write_scope under --strict-scope still blocks protected scripts
    (tmp_path / ".agents/scripts").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".agents/scripts/evil.py").write_text("pass\n", encoding="utf-8")
    errs_scope = "\n".join(
        proto.verify_diff(tmp_path, base_ref="auto", task_id="T101", strict_scope=True)
    )
    assert ".agents/scripts/evil.py" in errs_scope


def test_hygiene_phase_filter_strict_contracts(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "unlocked",
            "owner": "",
            "task_id": "",
            "fencing_token": 1,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml="goal_id: G1\ntasks:\n  - id: T0\n    status: DONE\n",
    )
    (tmp_path / "tests").mkdir(exist_ok=True)
    (tmp_path / "tests/test_c1.py").write_text(
        '@pytest.mark.contract("G1-C1")\ndef test_ok(): pass\n', encoding="utf-8"
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)

    assert hygiene.main(["--repo-root", str(tmp_path), "--strict-contracts", "--phase", "P1"]) == 0
    assert hygiene.main(["--repo-root", str(tmp_path), "--strict-contracts"]) == 1


def test_hygiene_language_agnostic_contracts_unphased_fallback_and_orphan_self_ref(
    tmp_path: Path,
) -> None:
    """Language-agnostic contract markers (TS/Go), unphased --phase fallback, and orphan self-ref."""
    _init_git_repo(tmp_path)
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "unlocked",
            "owner": "",
            "task_id": "",
            "fencing_token": 1,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml="goal_id: G1\ntasks:\n  - id: T0\n    status: DONE\n",
        goal_md="# Goal\n- G1-C1: TypeScript API contract\n- G1-C2: Go worker contract\n",
    )
    (tmp_path / "tests").mkdir(exist_ok=True)
    (tmp_path / "tests/api.test.ts").write_text(
        "// contract: G1-C1\ntest('api', () => {});\n", encoding="utf-8"
    )
    (tmp_path / "pkg").mkdir(exist_ok=True)
    (tmp_path / "pkg/worker_test.go").write_text(
        '// @contract G1-C2\npackage pkg\n', encoding="utf-8"
    )
    (tmp_path / "docs").mkdir(exist_ok=True)
    # Self-referencing orphan doc must still be flagged as orphan!
    (tmp_path / "docs/orphan_self.md").write_text(
        "# Orphan\nSee docs/orphan_self.md and orphan_self.md\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)

    # Language-agnostic strict contracts pass with zero Python tests, and --phase P1 falls back cleanly
    assert hygiene.main(["--repo-root", str(tmp_path), "--strict-contracts", "--phase", "P1"]) == 0

    all_files = hygiene._git_tracked_files(tmp_path)
    md_files = [f for f in all_files if f.endswith(".md")]
    orphans = hygiene.find_orphan_docs(tmp_path, all_files, md_files, hygiene.DEFAULT_ENTRYPOINTS)
    assert "docs/orphan_self.md" in orphans


def test_proto_lock_and_unlock_write_shell_safe_commit_msg(tmp_path: Path) -> None:
    """Regression: --write-commit-msg produces plain-text messages free of parens/quotes for git commit -F."""
    tasks_yaml = """goal_id: G2
tasks:
  - id: T107
    status: IN_REVIEW
    depends_on: []
    fail_count: 0
    review_rounds: 0
"""
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "unlocked",
            "owner": "",
            "task_id": "",
            "fencing_token": 35,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml=tasks_yaml,
    )
    msg_file = tmp_path / "tmp_out/commit_msg.txt"
    rc_lock = proto.main(
        [
            "--repo-root",
            str(tmp_path),
            "lock",
            "--owner",
            "slot_gxw_00",
            "--write-commit-msg",
            str(msg_file),
        ]
    )
    assert rc_lock == 0
    lock_msg = msg_file.read_text(encoding="utf-8").strip()
    assert lock_msg == "chore: lock slot_gxw_00 claim T107 review epoch 36"
    for ch in ("(", ")", '"', "'", "`", "$"):
        assert ch not in lock_msg

    unlock_file = tmp_path / "tmp_out/unlock_msg.txt"
    rc_unlock = proto.main(
        ["--repo-root", str(tmp_path), "unlock", "--write-commit-msg", str(unlock_file)]
    )
    assert rc_unlock == 0
    unlock_msg = unlock_file.read_text(encoding="utf-8").strip()
    assert unlock_msg == "chore: unlock T107 epoch 36"
    for ch in ("(", ")", '"', "'", "`", "$"):
        assert ch not in unlock_msg


def test_init_preserves_external_tmpdir_and_verify_diff_ignores_dot_tmp(tmp_path: Path) -> None:
    """Regression: init.sh preserves caller TMPDIR, and .tmp/ fallback never trips verify-diff."""
    import os
    import shutil

    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    _init_git_repo(repo_dir)

    gitignore_text = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert ".tmp/" in gitignore_text.splitlines()
    (repo_dir / ".gitignore").write_text(gitignore_text, encoding="utf-8")

    tasks_yaml = """goal_id: G2
tasks:
  - id: T101
    status: TODO
    write_scope:
      - src/mod_a.py
    depends_on: []
    fail_count: 0
    review_rounds: 0
"""
    _write_min_repo(
        repo_dir,
        lock_payload={
            "schema_version": 2,
            "status": "unlocked",
            "owner": "",
            "task_id": "",
            "fencing_token": 1,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml=tasks_yaml,
    )
    scripts_dir = repo_dir / ".agents/scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    for name in ("init.sh", "proto.py", "hygiene_check.py"):
        shutil.copy2(REPO_ROOT / "runtime/scripts" / name, scripts_dir / name)
    shutil.copytree(REPO_ROOT / "runtime/scripts/forge_lib", scripts_dir / "forge_lib")
    shutil.copy2(REPO_ROOT / "templates/.agents/config.json", repo_dir / ".agents/config.json")

    (repo_dir / "src").mkdir(exist_ok=True)
    (repo_dir / "src/mod_a.py").write_text("x = 1\n", encoding="utf-8")
    (repo_dir / "tests").mkdir(exist_ok=True)
    (repo_dir / "tests/test_smoke.py").write_text(
        "from pathlib import Path\n\n\n"
        "def test_smoke(tmp_path: Path) -> None:\n"
        '    (tmp_path / "artifact.db").write_text("ok", encoding="utf-8")\n',
        encoding="utf-8",
    )

    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo_dir, check=True)

    ext_tmp = tmp_path / "external_tmp"
    env_ext = {k: v for k, v in os.environ.items() if k != "TMPDIR"}
    env_ext["TMPDIR"] = str(ext_tmp)
    res_ext = subprocess.run(
        ["sh", str(scripts_dir / "init.sh")], cwd=repo_dir, env=env_ext, capture_output=True, text=True
    )
    assert res_ext.returncode == 0, res_ext.stdout + res_ext.stderr
    assert any(ext_tmp.rglob("artifact.db"))
    assert not (repo_dir / ".tmp").exists()

    env_unset = {k: v for k, v in os.environ.items() if k != "TMPDIR"}
    res_fallback = subprocess.run(
        ["sh", str(scripts_dir / "init.sh")], cwd=repo_dir, env=env_unset, capture_output=True, text=True
    )
    assert res_fallback.returncode == 0, res_fallback.stdout + res_fallback.stderr
    assert any((repo_dir / ".tmp").rglob("artifact.db"))

    (repo_dir / "src/mod_a.py").write_text("x = 2\n", encoding="utf-8")
    (repo_dir / ".agents/current/TASKS.yaml").write_text(
        tasks_yaml.replace("status: TODO", "status: IN_REVIEW"), encoding="utf-8"
    )
    rc = proto.main(
        ["--repo-root", str(repo_dir), "verify-diff", "--base-ref", "HEAD", "--task-id", "T101", "--strict-scope"]
    )
    assert rc == 0


def test_proto_verify_diff_cross_goal_rollover_and_anti_tamper(tmp_path: Path) -> None:
    """Regression: completed cross-Goal release passes; mid-Goal goal_id tamper is blocked."""
    _init_git_repo(tmp_path)
    g1_done_yaml = """goal_id: G1
tasks:
  - id: T003
    status: DONE
    depends_on: []
    fail_count: 1
    review_rounds: 2
"""
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "unlocked",
            "owner": "",
            "task_id": "",
            "fencing_token": 18,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml=g1_done_yaml,
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "g1 done"], cwd=tmp_path, check=True)

    # 1. Direct cross-Goal replacement (G1 all DONE -> G2 without archival) MUST be BLOCKED (v0.3.0 F1-C5/F3-C5).
    g2_yaml = """goal_id: G2
tasks:
  - id: T101
    status: DONE
    depends_on: []
    fail_count: 0
    review_rounds: 0
"""
    (tmp_path / ".agents/current/TASKS.yaml").write_text(g2_yaml, encoding="utf-8")
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src/feature.py").write_text("ok = True\n", encoding="utf-8")
    errs_direct = proto.verify_diff(tmp_path, base_ref="HEAD")
    assert any("direct Goal replacement" in e and "archive" in e for e in errs_direct), errs_direct

    # 2. Same-Goal: completed DONE task with high counters does NOT trigger Rule 2 on newly added task.
    g1_plus = g1_done_yaml + """  - id: T004
    status: TODO
    depends_on: [T003]
    fail_count: 0
    review_rounds: 0
"""
    (tmp_path / ".agents/current/TASKS.yaml").write_text(
        g1_plus.replace("  - id: T003\n    status: DONE\n    depends_on: []\n    fail_count: 1\n    review_rounds: 2\n", ""),
        encoding="utf-8",
    )
    assert proto.verify_diff(tmp_path, base_ref="HEAD") == []

    # 3. Malicious mid-Goal goal_id tamper when previous Goal still has unfinished task MUST fail.
    g2_unfinished = """goal_id: G2
tasks:
  - id: T101
    status: TODO
    depends_on: []
    fail_count: 2
    review_rounds: 1
"""
    (tmp_path / ".agents/current/TASKS.yaml").write_text(g2_unfinished, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "g2 unfinished"], cwd=tmp_path, check=True)

    g3_tamper = """goal_id: G3
tasks:
  - id: T201
    status: TODO
    depends_on: []
    fail_count: 0
    review_rounds: 0
"""
    (tmp_path / ".agents/current/TASKS.yaml").write_text(g3_tamper, encoding="utf-8")
    errs = "\n".join(proto.verify_diff(tmp_path, base_ref="HEAD"))
    assert "Goal transition violation" in errs
    assert "Anti-evasion split violation" in errs


def test_proto_protected_docs_supports_directory_globs(tmp_path: Path) -> None:
    """Regression: protected_docs glob entries (e.g. docs/frozen/**) block DONE jumps and write_scope."""
    _init_git_repo(tmp_path)
    tasks_yaml = """goal_id: G2
tasks:
  - id: T101
    status: TODO
    write_scope:
      - docs/
    depends_on: []
    fail_count: 0
    review_rounds: 0
"""
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "unlocked",
            "owner": "",
            "task_id": "",
            "fencing_token": 1,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml=tasks_yaml,
    )
    (tmp_path / ".agents/config.json").write_text(
        json.dumps(
            {
                "protocol": {
                    "doc_only_globs": ["*.md", "docs/**/*.md"],
                    "protected_docs": [".agents/current/GOAL.md", "docs/frozen/**"],
                }
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "docs/frozen").mkdir(parents=True, exist_ok=True)
    (tmp_path / "docs/frozen/spec.md").write_text("# Frozen Spec v1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=tmp_path, check=True)

    (tmp_path / "docs/frozen/spec.md").write_text("# Tampered\n", encoding="utf-8")
    (tmp_path / ".agents/current/TASKS.yaml").write_text(
        tasks_yaml.replace("status: TODO", "status: DONE"), encoding="utf-8"
    )
    errs = "\n".join(
        proto.verify_diff(tmp_path, base_ref="HEAD", task_id="T101", strict_scope=True)
    )
    assert "cannot jump TODO -> DONE" in errs
    assert "write_scope violation" in errs
    assert "docs/frozen/spec.md" in errs


def test_release_requires_target_observation_and_binds_candidate(tmp_path: Path) -> None:
    import hashlib

    _init_git_repo(tmp_path)
    lock = {
        "schema_version": 2, "status": "unlocked", "owner": "",
        "task_id": "", "fencing_token": 0, "expire_at": "",
    }
    tasks = """goal_id: G1
tasks:
  - id: T999
    status: TODO
    depends_on: []
    fail_count: 0
    review_rounds: 0
"""
    _write_min_repo(tmp_path, lock_payload=lock, tasks_yaml=tasks)
    current = tmp_path / ".agents/current"
    source = tmp_path / "application.txt"
    source.write_text("candidate", encoding="utf-8")
    baseline = {
        "schema_version": 1,
        "goal_id": "G1",
        "obligations": {
            "G1-C1": {
                "criterion": "Installed runtime completes authenticated operation",
                "applicability": "REQUIRED",
                "environment": "TARGET",
                "independent": True,
            },
            "G1-C2": {
                "criterion": "Migration for pre-existing installations",
                "applicability": "NOT_APPLICABLE",
                "reason": "First installation only",
                "authority_ref": "approved Goal scope",
            },
        },
    }
    (current / "ACCEPTANCE.json").write_text(json.dumps(baseline), encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "candidate"], cwd=tmp_path, check=True)
    candidate = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    task_file = current / "TASKS.yaml"
    task_file.write_text(tasks.replace("TODO", "DONE"), encoding="utf-8")
    assert any("missing regular file" in error for error in proto.check_invariants(tmp_path))
    assert proto.compute_next(tmp_path, capabilities=set(), allow_any_branch=True)["decision"] == "BLOCKED_ALL"

    artifact = current / "evidence" / "run.txt"
    artifact.parent.mkdir()
    artifact.write_text("authenticated operation completed", encoding="utf-8")
    result = {
        "execution": "BLOCKED",
        "verdict": "UNKNOWN",
        "environment": "TARGET",
        "entrypoint": "installed application",
        "observation": "missing runtime credential",
        "verifier": "review-session",
        "producer": "implementation-session",
        "artifact": artifact.relative_to(tmp_path).as_posix(),
        "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
    }
    receipt = {"schema_version": 1, "goal_id": "G1", "candidate": candidate, "results": {"G1-C1": result}}

    def save_receipt() -> None:
        (current / "RELEASE.json").write_text(json.dumps(receipt), encoding="utf-8")

    save_receipt()
    assert any("BLOCKED" in error for error in proto.verify_diff(tmp_path, base_ref="HEAD"))
    result.update(execution="OBSERVED", verdict="FAIL")
    save_receipt()
    assert any("FAIL" in error for error in proto.check_invariants(tmp_path, require_release=True))
    result.update(verdict="PASS", environment="CONTROLLED")
    save_receipt()
    assert any("environment" in error for error in proto.check_invariants(tmp_path, require_release=True))
    result.update(environment="TARGET", verifier="implementation-session")
    save_receipt()
    assert any("independent" in error for error in proto.check_invariants(tmp_path, require_release=True))

    result.update(verifier="review-session", observation="operation completed")
    save_receipt()
    assert proto.check_invariants(tmp_path, require_release=True) == []
    assert proto.compute_next(tmp_path, capabilities=set(), allow_any_branch=True)["decision"] == "READY_TO_RELEASE"

    receipt["results"]["G1-C2"] = result
    save_receipt()
    assert any("inapplicable" in error for error in proto.check_invariants(tmp_path))
    del receipt["results"]["G1-C2"]
    save_receipt()

    artifact.write_text("changed evidence", encoding="utf-8")
    assert any("changed evidence" in error for error in proto.check_invariants(tmp_path))
    artifact.write_text("authenticated operation completed", encoding="utf-8")

    source.write_text("unverified candidate", encoding="utf-8")
    assert any("application.txt" in error for error in proto.check_invariants(tmp_path))
    source.write_text("candidate", encoding="utf-8")

    task_file.write_text(tasks.replace("TODO", "DEFERRED"), encoding="utf-8")
    assert any("must be DONE" in error for error in proto.check_invariants(tmp_path))


def test_review_respects_capability_and_dependencies(tmp_path: Path, capsys: Any) -> None:
    _init_git_repo(tmp_path)
    tasks = """goal_id: G1
tasks:
  - id: T101
    status: TODO
    depends_on: []
  - id: T102
    status: IN_REVIEW
    depends_on: [T101]
    node_requirement: target_runtime
  - id: T103
    status: TODO
    depends_on: []
"""
    lock = {
        "schema_version": 2, "status": "unlocked", "owner": "",
        "task_id": "", "fencing_token": 0, "expire_at": "",
    }
    _write_min_repo(tmp_path, lock_payload=lock, tasks_yaml=tasks)
    subprocess.run(["git", "branch", "-m", "dev/auto-dev"], cwd=tmp_path, check=True)
    assert proto.compute_next(tmp_path, capabilities={"target_runtime"})["task_id"] == "T101"
    assert proto.cmd_lock(tmp_path, owner="worker", task_id="T102", capabilities={"target_runtime"}) == 1
    assert "unfinished dependencies" in capsys.readouterr().out

    tasks_file = tmp_path / ".agents/current/TASKS.yaml"
    tasks_file.write_text(tasks.replace("status: TODO", "status: DONE", 1), encoding="utf-8")
    assert proto.compute_next(tmp_path, capabilities=set())["task_id"] == "T103"
    assert proto.cmd_lock(tmp_path, owner="worker", task_id="T102", capabilities=set()) == 1
    assert "missing capability" in capsys.readouterr().out
    plan = proto.compute_next(tmp_path, capabilities={"target_runtime"})
    assert (plan["task_id"], plan["mode"]) == ("T102", "REVIEW")


def test_multiturn_goal_is_released_after_baseline_review_and_actual_run(tmp_path: Path) -> None:
    import hashlib

    _init_git_repo(tmp_path)

    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    def commit(title: str) -> str:
        git("add", ".")
        git("commit", "-qm", title)
        return git("rev-parse", "HEAD")

    lock = {"schema_version": 2, "status": "unlocked", "fencing_token": 0}
    task_spec = """goal_id: G1
tasks:
  - id: T001
    status: BASELINE
    write_scope: [.agents/current/ACCEPTANCE.json, .agents/current/GOAL.md]
    depends_on: []
  - id: T010
    status: IMPLEMENTATION
    depends_on: [T001]
  - id: T998
    status: INTEGRATION
    depends_on: [T010]
  - id: T999
    status: RELEASE
    depends_on: [T998]
"""
    statuses = dict.fromkeys(("BASELINE", "IMPLEMENTATION", "INTEGRATION", "RELEASE"), "TODO")

    def tasks(**updates: str) -> str:
        statuses.update(updates)
        text = task_spec
        for key, status in statuses.items():
            text = text.replace(f"status: {key}", f"status: {status}")
        return text

    _write_min_repo(tmp_path, lock_payload=lock, tasks_yaml=tasks(), goal_md="# Goal\n- G1-C1 prints READY\n")
    current = tmp_path / ".agents/current"
    task_file = current / "TASKS.yaml"
    progress = current / "PROGRESS.jsonl"
    acceptance = current / "ACCEPTANCE.json"

    def record(node: str, task: str, action: str) -> None:
        with progress.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({
                "ts": "2026-12-08T00:00:00Z", "node": node, "epoch": 1,
                "task_id": task, "action": action, "commit": git("rev-parse", "HEAD"),
                "verify_exit": 0, "summary": action,
            }) + "\n")

    base = commit("Plan the Goal")
    git("checkout", "-qb", "release")
    obligation = {"criterion": "Actual program prints READY", "applicability": "REQUIRED", "environment": "TARGET"}
    baseline = {"schema_version": 1, "goal_id": "G1", "obligations": {"G1-C1": obligation}}

    def save_baseline() -> None:
        acceptance.write_text(json.dumps(baseline), encoding="utf-8")

    obligation["environment"] = "CONTROLLED"
    save_baseline()
    task_file.write_text(tasks(BASELINE="IN_REVIEW"), encoding="utf-8")
    assert any("initial CONTROLLED" in error for error in proto.verify_diff(tmp_path, base_ref="HEAD"))
    obligation["environment"] = "TARGET"
    save_baseline()
    record("author", "T001", "implement")
    proposal = commit("Submit the acceptance baseline")
    assert proto.verify_history(tmp_path, base, proposal, require_reviewed_baseline=False) == []
    assert any("missing independent review" in error for error in proto.verify_history(tmp_path, base, proposal))

    task_file.write_text(tasks(BASELINE="DONE"), encoding="utf-8")
    record("author", "T001", "review_pass")
    invalid = commit("Self-approved baseline")
    assert any("independent review_pass" in error for error in proto.verify_history(tmp_path, base, invalid))
    git("reset", "--hard", proposal)
    task_file.write_text(tasks(BASELINE="DONE"), encoding="utf-8")
    record("reviewer", "T001", "review_pass")
    reviewed = commit("Independent acceptance baseline review")

    obligation.update(environment="CONTROLLED", criterion="Accept any output")
    save_baseline()
    task_file.write_text(tasks(BASELINE="IN_REVIEW"), encoding="utf-8")
    assert any("revised Goal clause" in error for error in proto.verify_diff(tmp_path, base_ref=reviewed))
    obligation.update(environment="TARGET", criterion="Actual program prints READY", applicability="NOT_APPLICABLE")
    save_baseline()
    assert any("revised Goal clause" in error for error in proto.verify_diff(tmp_path, base_ref=reviewed))
    obligation["applicability"] = "REQUIRED"
    save_baseline()
    task_file.write_text(tasks(BASELINE="DONE"), encoding="utf-8")

    app = tmp_path / "app.py"
    app.write_text("print('READY')\n", encoding="utf-8")
    task_file.write_text(tasks(IMPLEMENTATION="DONE"), encoding="utf-8")
    assert any("cannot jump" in error for error in proto.verify_diff(tmp_path, base_ref=reviewed))
    task_file.write_text(tasks(IMPLEMENTATION="IN_REVIEW"), encoding="utf-8")
    assert proto.verify_diff(tmp_path, base_ref=reviewed) == []
    commit("Submit implementation")
    task_file.write_text(tasks(IMPLEMENTATION="DONE"), encoding="utf-8")
    record("reviewer", "T010", "review_pass")
    commit("Review implementation")
    task_file.write_text(tasks(INTEGRATION="DONE", RELEASE="IN_REVIEW"), encoding="utf-8")
    candidate = commit("Validate the integration candidate")
    observed = subprocess.check_output(["python3", str(app)], cwd=tmp_path)
    assert observed == b"READY\n"
    artifact = current / "evidence" / "run.txt"
    artifact.parent.mkdir()
    artifact.write_bytes(observed)
    (current / "RELEASE.json").write_text(json.dumps({
        "schema_version": 1, "goal_id": "G1", "candidate": candidate,
        "results": {"G1-C1": {
            "execution": "OBSERVED", "verdict": "PASS", "environment": "TARGET",
            "entrypoint": "python3 app.py", "observation": observed.decode().strip(), "verifier": "runtime-reviewer",
            "artifact": artifact.relative_to(tmp_path).as_posix(), "sha256": hashlib.sha256(observed).hexdigest(),
        }},
    }), encoding="utf-8")
    task_file.write_text(tasks(RELEASE="DONE"), encoding="utf-8")
    head = commit("Record target observation and close the Goal")
    git("checkout", "--detach", base)
    git("merge", "--no-ff", "release", "-m", "Prospective release merge")
    assert git("rev-parse", "HEAD^2") == head
    assert any("cannot jump" in error for error in proto.verify_diff(tmp_path, base_ref="HEAD^1"))
    assert proto.verify_history(tmp_path, "HEAD^1", "HEAD^2") == []
    assert proto.check_invariants(tmp_path, require_release=True) == []


def test_baseline_allows_reviewed_refinement_and_authorized_requirement_change() -> None:
    obligation = {"criterion": "Actual program prints READY", "applicability": "REQUIRED", "environment": "TARGET"}
    old = {"obligations": {"G1-C1": obligation}}
    task_old = {
        "T101": {"status": "TODO", "write_scope": [".agents/current/GOAL.md", ".agents/current/ACCEPTANCE.json"]},
    }
    task_new = {"T101": {"status": "IN_REVIEW"}}
    goal = "# Goal\n- G1-C1 prints READY\n"
    refined = {"obligations": {
        **old["obligations"], "startup-log": {**obligation, "criterion": "Log records successful startup", "refines": "G1-C1"},
    }}
    assert proto._baseline_transition(json.dumps(old), json.dumps(refined), goal, goal, task_old, task_new) == ([], "T101")

    ref = "product-issue-12"
    changed = {"obligations": {"G1-C1": {
        **obligation, "criterion": "Actual program exits zero", "environment": "CONTROLLED", "authority_ref": ref,
    }}}
    revised = f"# Goal\n- G1-C1 exits zero in a controlled environment\n- Acceptance authorization: {ref}\n"
    assert proto._baseline_transition(json.dumps(old), json.dumps(changed), goal, revised, task_old, task_new) == ([], "T101")
    errors, _ = proto._baseline_transition(json.dumps(old), json.dumps(changed), goal, goal, task_old, task_new)
    assert any("matching authorization" in error for error in errors)


# contract: F0-C2
def test_hygiene_strips_inline_backtick_links_and_respects_ignore_globs(tmp_path: Path) -> None:
    """Inline backtick links do not false-positive, real broken links still fail, and ignore_globs skips matched files."""
    _init_git_repo(tmp_path)
    (tmp_path / ".agents").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".agents/config.json").write_text(
        json.dumps(
            {
                "hygiene": {
                    "stale_patterns": [["OLD_ARCH", "superseded architecture"]],
                    "ignore_globs": ["scripts/seed-data/**/*.md"],
                    "standard_entrypoints": ["README.md"],
                }
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "README.md").write_text(
        "# Home\n"
        "Inline single: `[example](missing-inline.md)`\n"
        "Inline multi: ``see `tick` and [example2](missing-multi.md)``\n"
        "Valid ref: [Guide](docs/guide.md)\n",
        encoding="utf-8",
    )
    (tmp_path / "docs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "docs/guide.md").write_text("# Guide\nAll links valid.\n", encoding="utf-8")
    fixture = tmp_path / "scripts/seed-data/sample/fixture.md"
    fixture.parent.mkdir(parents=True, exist_ok=True)
    fixture.write_text(
        "# Synthetic fixture\nBroken: [nope](missing-fixture.md)\nStale: OLD_ARCH\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)

    assert hygiene.main(["--repo-root", str(tmp_path)]) == 0
    all_files = hygiene._git_tracked_files(tmp_path)
    md_files = [f for f in all_files if f.endswith(".md")]
    assert hygiene.check_broken_links(tmp_path, md_files, ignore_globs=["scripts/seed-data/**/*.md"]) == []
    assert (
        hygiene.check_stale_claims(
            tmp_path,
            md_files,
            [("OLD_ARCH", "superseded")],
            ignore_globs=["scripts/seed-data/**/*.md"],
        )
        == []
    )
    assert (
        hygiene.find_orphan_docs(
            tmp_path,
            all_files,
            md_files,
            {"README.md"},
            ignore_globs=["scripts/seed-data/**/*.md"],
        )
        == []
    )

    # Real broken link outside inline code in a non-ignored file must still fail
    (tmp_path / "docs/guide.md").write_text(
        "# Guide\nUnmatched ` tick and real [broken](does-not-exist.md)\n",
        encoding="utf-8",
    )
    assert hygiene.main(["--repo-root", str(tmp_path)]) == 1
    broken = hygiene.check_broken_links(tmp_path, md_files, ignore_globs=["scripts/seed-data/**/*.md"])
    assert any("docs/guide.md" in err and "does-not-exist.md" in err for err in broken)

    # Stale claim in a non-ignored file must still fail
    (tmp_path / "docs/guide.md").write_text("# Guide\nMentions OLD_ARCH here.\n", encoding="utf-8")
    assert hygiene.main(["--repo-root", str(tmp_path)]) == 1


def test_proto_halted_allows_empty_tasks_and_blocks_non_halted_empty_tasks(tmp_path: Path) -> None:
    """halted + empty tasks: [] passes check (without --require-release) and yields SKIP; non-halted fails."""
    future = (datetime.now(UTC) + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    empty_tasks = "goal_id: G0\ntasks: []\n"
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "halted",
            "owner": "",
            "task_id": "",
            "fencing_token": 7,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml=empty_tasks,
    )
    assert proto.check_invariants(tmp_path) == []
    plan = proto.compute_next(tmp_path, capabilities=set(), allow_any_branch=True)
    assert plan["decision"] == "SKIP"
    assert plan["lock_status"] == "halted"

    # Leftover ACCEPTANCE.json during halted empty-tasks reset yields an explicit archive message
    (tmp_path / ".agents/current/ACCEPTANCE.json").write_text("{}", encoding="utf-8")
    errs_leftover = proto.check_invariants(tmp_path)
    assert any("archive previous Goal's ACCEPTANCE.json" in err for err in errs_leftover)
    (tmp_path / ".agents/current/ACCEPTANCE.json").unlink()

    # --require-release must still reject empty tasks even when halted
    errs_release = proto.check_invariants(tmp_path, require_release=True)
    assert any("contains no tasks" in err for err in errs_release)

    # All non-halted lock statuses must still reject empty tasks: []
    for status, extra_fields in (
        ("unlocked", {}),
        ("locked", {"owner": "slot_1", "task_id": "T001", "expire_at": future}),
        ("releasing", {"expire_at": future}),
        ("completed", {}),
    ):
        lock = {
            "schema_version": 2,
            "status": status,
            "owner": "",
            "task_id": "",
            "fencing_token": 7,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
            **extra_fields,
        }
        (tmp_path / ".agents/lock.json").write_text(json.dumps(lock), encoding="utf-8")
        errs = proto.check_invariants(tmp_path)
        assert any("contains no tasks" in err for err in errs), f"Expected empty-tasks failure for {status}"


def test_non_g_goal_clause_prefixes_supported_in_hygiene_and_proto(tmp_path: Path) -> None:
    """Clauses with non-G prefixes (e.g. F0-C1, M2-C1) are detected by both hygiene_check and proto."""
    goal_md = "# Goal\n- **F0-C1**: core gate\n- **M2-C1**: migration gate\n"
    assert sorted(proto._goal_clauses(goal_md).keys()) == ["F0-C1", "M2-C1"]
    clauses, _ = hygiene._extract_goal_clauses(goal_md)
    assert clauses == ["F0-C1", "M2-C1"]

    _init_git_repo(tmp_path)
    (tmp_path / ".agents/current").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".agents/current/GOAL.md").write_text(goal_md, encoding="utf-8")
    (tmp_path / "tests").mkdir(exist_ok=True)
    (tmp_path / "tests/test_sample.py").write_text("# contract: F0-C1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    # Missing M2-C1 must fail under --strict-contracts
    assert hygiene.main(["--repo-root", str(tmp_path), "--strict-contracts"]) == 1
    (tmp_path / "tests/test_sample.py").write_text("# contract: F0-C1\n# contract: M2-C1\n", encoding="utf-8")
    assert hygiene.main(["--repo-root", str(tmp_path), "--strict-contracts"]) == 0


def test_proto_archive_safety_invariants_and_verify_diff_transition(tmp_path: Path) -> None:
    """archive enforces lease/completion/history protection, preserves fencing_token, and passes strict verify-diff."""
    import hashlib

    _init_git_repo(tmp_path)
    future = (datetime.now(UTC) + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    tasks_todo = """goal_id: G1
tasks:
  - id: T010
    status: TODO
    depends_on: []
  - id: T999
    status: TODO
    depends_on: [T010]
"""
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "locked",
            "owner": "slot_1",
            "task_id": "T010",
            "fencing_token": 9,
            "acquired_at": future,
            "heartbeat_at": future,
            "expire_at": future,
        },
        tasks_yaml=tasks_todo,
        goal_md="# Goal G1\n- **G1-C1**: App prints OK\n",
    )
    app = tmp_path / "app.py"
    app.write_text("print('OK')\n", encoding="utf-8")
    current = tmp_path / ".agents/current"
    baseline = {
        "schema_version": 1,
        "goal_id": "G1",
        "obligations": {
            "G1-C1": {"criterion": "App prints OK", "applicability": "REQUIRED", "environment": "TARGET"}
        },
    }
    (current / "ACCEPTANCE.json").write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "seed active goal"], cwd=tmp_path, check=True)
    candidate = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    # 1. Active unexpired lease blocks archive
    assert proto.cmd_archive(tmp_path) == 1

    # 2. Unlock, mark tasks DONE without RELEASE.json -> compute_next warns Goal NOT achieved & archive blocks
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 9, "expire_at": ""}),
        encoding="utf-8",
    )
    (current / "TASKS.yaml").write_text(tasks_todo.replace("status: TODO", "status: DONE"), encoding="utf-8")
    nxt = proto.compute_next(tmp_path, capabilities=set(), allow_any_branch=True)
    assert nxt["decision"] == "BLOCKED_ALL"
    assert "All tasks DONE, but Goal is NOT achieved" in nxt["reason"]
    assert proto.cmd_archive(tmp_path) == 1

    # 3. Record valid RELEASE.json & evidence -> archive succeeds
    evidence = current / "evidence/out.txt"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text("OK\n", encoding="utf-8")
    receipt = {
        "schema_version": 1,
        "goal_id": "G1",
        "candidate": candidate,
        "results": {
            "G1-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": "python3 app.py",
                "observation": "OK",
                "verifier": "reviewer",
                "artifact": ".agents/current/evidence/out.txt",
                "sha256": hashlib.sha256(evidence.read_bytes()).hexdigest(),
            }
        },
    }
    (current / "RELEASE.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "completed", "owner": "", "task_id": "", "fencing_token": 9, "expire_at": ""}),
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "complete goal G1"], cwd=tmp_path, check=True)
    pre_archive_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    msg_file = tmp_path / "archive_msg.txt"
    assert proto.cmd_archive(tmp_path, write_commit_msg=msg_file) == 0
    assert "archive G1 to G1 epoch 9" in msg_file.read_text(encoding="utf-8")
    msg_file.unlink()
    assert (tmp_path / ".agents/archive/G1/ACCEPTANCE.json").is_file()
    assert (tmp_path / ".agents/archive/G1/RELEASE.json").is_file()
    assert (tmp_path / ".agents/archive/G1/evidence/out.txt").is_file()
    assert not (current / "ACCEPTANCE.json").exists()
    lock_after = json.loads((tmp_path / ".agents/lock.json").read_text(encoding="utf-8"))
    assert lock_after["status"] == "halted"
    assert lock_after["fencing_token"] == 9
    assert proto.check_invariants(tmp_path) == []
    assert proto.compute_next(tmp_path, capabilities=set(), allow_any_branch=True)["decision"] == "SKIP"

    # Valid archival commit passes verify_diff
    assert proto.verify_diff(tmp_path, base_ref=pre_archive_sha) == []

    # Bundling product code change into archival commit MUST fail verify_diff
    app.write_text("print('TAMPERED')\n", encoding="utf-8")
    assert proto.verify_diff(tmp_path, base_ref=pre_archive_sha) != []
    app.write_text("print('OK')\n", encoding="utf-8")

    # Tampering archived ACCEPTANCE.json MUST fail verify_diff
    arch_acc = tmp_path / ".agents/archive/G1/ACCEPTANCE.json"
    orig_acc = arch_acc.read_text(encoding="utf-8")
    arch_acc.write_text("{}\n", encoding="utf-8")
    assert proto.verify_diff(tmp_path, base_ref=pre_archive_sha) != []
    arch_acc.write_text(orig_acc, encoding="utf-8")

    # Commit the clean archive and test duplicate archive collision protection
    subprocess.run(["git", "add", ".agents"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "archive G1"], cwd=tmp_path, check=True)
    assert proto.cmd_archive(tmp_path) == 1  # already empty

    # Force-incomplete requires non-empty reason and refuses overwriting existing G1 archive
    (current / "TASKS.yaml").write_text(tasks_todo, encoding="utf-8")
    assert proto.cmd_archive(tmp_path, force_incomplete=True, reason="") == 1
    assert proto.cmd_archive(tmp_path, force_incomplete=True, reason="superseded") == 1  # G1 already exists
    assert proto.cmd_archive(tmp_path, archive_name="G1-aborted", force_incomplete=True, reason="superseded") == 0
    meta = json.loads((tmp_path / ".agents/archive/G1-aborted/ARCHIVE_META.json").read_text(encoding="utf-8"))
    assert meta["disposition"] == "aborted_incomplete"
    assert meta["reason"] == "superseded"
    assert meta["unfulfilled_tasks"] == ["T010", "T999"]


def test_proto_init_goal_lifecycle_disjoint_scopes_and_no_overwrite(tmp_path: Path) -> None:
    """init-goal forbids overwriting unarchived Goals, validates authority_refs & write_scope, and passes CI gates."""
    _init_git_repo(tmp_path)
    (tmp_path / "docs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "docs/spec.md").write_text("# Spec\nAuthoritative product spec.\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# Repo\n[Spec](docs/spec.md)\n", encoding="utf-8")
    _write_min_repo(
        tmp_path,
        lock_payload={"schema_version": 2, "status": "completed", "owner": "", "task_id": "", "fencing_token": 4, "expire_at": ""},
        tasks_yaml="goal_id: G1\ntasks:\n  - id: T000\n    status: DONE\n    depends_on: []\n",
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "seed completed G1"], cwd=tmp_path, check=True)

    spec_file = tmp_path / "goal-spec.json"
    spec_data = {
        "goal_id": "G2",
        "title": "Deliver verified feature B",
        "authority_refs": ["docs/spec.md"],
        "clauses": [{"id": "G2-C1", "text": "Feature B responds 200 in target environment"}],
        "tasks": [
            {
                "id": "T010",
                "title": "Implement module A",
                "clauses": ["G2-C1"],
                "write_scope": ["src/shared/**"],
                "verify_cmd": "pytest -q",
            },
            {
                "id": "T020",
                "title": "Implement module B",
                "clauses": ["G2-C1"],
                "write_scope": ["src/shared/sub.py"],
                "verify_cmd": "pytest -q",
            },
        ],
    }
    spec_file.write_text(json.dumps(spec_data), encoding="utf-8")

    # 1. Refuses overwriting unarchived Goal G1
    assert proto.cmd_init_goal(tmp_path, from_json=spec_file) == 1

    # Archive G1 first -> now dormant halted
    assert proto.cmd_archive(tmp_path) == 0
    subprocess.run(["git", "add", ".agents"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "archive G1"], cwd=tmp_path, check=True)
    dormant_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    # 2. --strict-disjoint blocks overlapping write_scope on concurrent tasks T010 & T020
    assert proto.cmd_init_goal(tmp_path, from_json=spec_file, strict_disjoint=True) == 1

    # 3. Ordering T020 after T010 resolves concurrency overlap -> default task mode inserts T001 & stays halted
    spec_data["tasks"][1]["depends_on"] = ["T010"]
    spec_file.write_text(json.dumps(spec_data), encoding="utf-8")
    assert proto.cmd_init_goal(tmp_path, from_json=spec_file, strict_disjoint=True) == 0
    parsed = proto.parse_tasks_yaml((tmp_path / ".agents/current/TASKS.yaml").read_text(encoding="utf-8"))
    ids = [t["id"] for t in parsed["tasks"]]
    assert ids == ["T000", "T001", "T010", "T020", "T998", "T999"]
    assert json.loads((tmp_path / ".agents/lock.json").read_text(encoding="utf-8"))["status"] == "halted"
    assert json.loads((tmp_path / ".agents/lock.json").read_text(encoding="utf-8"))["fencing_token"] == 4
    assert proto.verify_diff(tmp_path, base_ref=dormant_sha) == []
    subprocess.run(["git", "add", ".agents"], cwd=tmp_path, check=True)
    assert hygiene.main(["--repo-root", str(tmp_path)]) == 0

    # 4. Dormant -> bootstrap mode with --unlock generates ACCEPTANCE.json and passes verify_diff
    subprocess.run(["git", "reset", "--hard", dormant_sha], cwd=tmp_path, check=True)
    assert proto.cmd_init_goal(tmp_path, from_json=spec_file, acceptance_mode="bootstrap", strict_disjoint=True, unlock=True) == 0
    assert (tmp_path / ".agents/current/ACCEPTANCE.json").is_file()
    assert json.loads((tmp_path / ".agents/lock.json").read_text(encoding="utf-8"))["status"] == "unlocked"
    assert proto.check_invariants(tmp_path) == []
    assert proto.verify_diff(tmp_path, base_ref=dormant_sha) == []
    assert proto.compute_next(tmp_path, capabilities=set(), allow_any_branch=True)["task_id"] == "T000"


def test_full_t998_t999_remediation_loop_t001_non_bypass_and_immutable_archives(tmp_path: Path) -> None:
    """End-to-end real-Git verification of T001 non-bypass, T998/T999 autonomous remediation, full-tree archive, and immutable archives."""
    import hashlib

    _init_git_repo(tmp_path)

    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    def commit(msg: str) -> str:
        git("add", "-A")
        git("commit", "-qm", msg)
        return git("rev-parse", "HEAD")

    (tmp_path / "docs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "docs/spec.md").write_text("# Spec\nApp must print READY:v2\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# App\n[Spec](docs/spec.md)\n", encoding="utf-8")
    # Seed a pre-existing historical archive G0 to verify immutability
    (tmp_path / ".agents/archive/G0").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".agents/archive/G0/GOAL.md").write_text("# Historical G0\n", encoding="utf-8")
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "halted", "owner": "", "task_id": "", "fencing_token": 1, "expire_at": ""}) + "\n",
        encoding="utf-8",
    )
    commit("seed repo with G0 archive")

    # 1. init-goal with T010 attempting depends_on: [T000] must be wired behind T001
    spec_path = tmp_path.parent / "spec_loop.json"
    spec_path.write_text(
        json.dumps({
            "goal_id": "G2",
            "title": "Deliver READY:v2",
            "authority_refs": ["docs/spec.md"],
            "clauses": [{"id": "G2-C1", "text": "CLI prints READY:v2 in target runtime"}],
            "tasks": [{
                "id": "T010",
                "title": "Initial CLI implementation",
                "clauses": ["G2-C1"],
                "depends_on": ["T000"],
                "write_scope": ["app.py"],
                "verify_cmd": "python3 app.py",
            }],
        }),
        encoding="utf-8",
    )
    assert proto.cmd_init_goal(tmp_path, from_json=spec_path, acceptance_mode="task", unlock=True) == 0
    spec_path.unlink()
    tasks_file = tmp_path / ".agents/current/TASKS.yaml"
    parsed_init = proto.parse_tasks_yaml(tasks_file.read_text(encoding="utf-8"))
    t010_init = next(t for t in parsed_init["tasks"] if t["id"] == "T010")
    assert t010_init["depends_on"] == ["T001"]

    # Manual bypass attempt (rewiring T010 -> [T000]) MUST fail check_invariants
    tampered = tasks_file.read_text(encoding="utf-8").replace("depends_on: [T001]", "depends_on: [T000]", 1)
    orig_tasks = tasks_file.read_text(encoding="utf-8")
    tasks_file.write_text(tampered, encoding="utf-8")
    assert any("must transitively depend on T001" in e for e in proto.check_invariants(tmp_path))
    tasks_file.write_text(orig_tasks, encoding="utf-8")
    base_sha = commit("initialize Goal G2")

    # Helper to append progress
    prog = tmp_path / ".agents/current/PROGRESS.jsonl"

    def log_progress(node: str, task_id: str, action: str, summary: str) -> None:
        with prog.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "ts": "2026-12-08T04:00:00Z", "node": node, "epoch": 1,
                "task_id": task_id, "action": action, "commit": git("rev-parse", "HEAD"),
                "verify_exit": 0, "summary": summary,
            }) + "\n")

    def save_tasks(tasks_list: list[dict[str, Any]]) -> None:
        tasks_file.write_text(proto._render_tasks_yaml("G2", tasks_list), encoding="utf-8")

    # 2. T000 DONE -> T001 proposes ACCEPTANCE.json -> independent reviewer approves T001
    tasks_list = proto.parse_tasks_yaml(tasks_file.read_text(encoding="utf-8"))["tasks"]
    tasks_list[0]["status"] = "DONE"  # T000
    save_tasks(tasks_list)
    commit("complete T000")

    current = tmp_path / ".agents/current"
    baseline = {
        "schema_version": 1, "goal_id": "G2",
        "obligations": {"G2-C1": {"criterion": "CLI prints READY:v2", "applicability": "REQUIRED", "environment": "TARGET"}},
    }
    (current / "ACCEPTANCE.json").write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")
    tasks_list[1]["status"] = "IN_REVIEW"  # T001
    save_tasks(tasks_list)
    log_progress("author-a", "T001", "implement", "propose baseline")
    commit("T001 propose baseline")

    tasks_list[1]["status"] = "DONE"
    save_tasks(tasks_list)
    log_progress("reviewer-b", "T001", "review_pass", "approve kickoff & baseline")
    commit("T001 independent review pass")

    # 3. T010 implements buggy v0 ("READY:v0") -> IN_REVIEW -> reviewer passes code review
    app = tmp_path / "app.py"
    app.write_text("print('READY:v0')\n", encoding="utf-8")
    tasks_list[2]["status"] = "IN_REVIEW"  # T010
    save_tasks(tasks_list)
    log_progress("author-a", "T010", "implement", "initial app")
    commit("T010 implement")

    tasks_list[2]["status"] = "DONE"
    save_tasks(tasks_list)
    log_progress("reviewer-b", "T010", "review_pass", "T010 reviewed")
    commit("T010 review pass")

    # 4. T998 Convergence discovers gap ("READY:v0" != "READY:v2") -> appends T910 (rolling-wave) & keeps T998 TODO
    assert proto.compute_next(tmp_path, capabilities=set(), allow_any_branch=True)["task_id"] == "T998"
    t910 = {
        "id": "T910", "milestone": "G2", "title": "Fix convergence gap to v1",
        "clauses": ["G2-C1"], "write_scope": ["app.py"], "depends_on": ["T010"],
        "status": "TODO", "fail_count": 0, "review_rounds": 0, "verify_cmd": "python3 app.py",
    }
    tasks_list.insert(3, t910)
    t998 = next(t for t in tasks_list if t["id"] == "T998")
    t998["depends_on"] = ["T010", "T910"]
    save_tasks(tasks_list)
    log_progress("author-a", "T998", "plan_update", "append T910 for convergence gap")
    assert proto.check_invariants(tmp_path) == []
    commit("T998 append remediation T910")

    # FSM automatically selects T910 -> implement -> independent review -> T998 re-converges
    assert proto.compute_next(tmp_path, capabilities=set(), allow_any_branch=True)["task_id"] == "T910"
    app.write_text("print('READY:v1')\n", encoding="utf-8")
    t910["status"] = "IN_REVIEW"
    save_tasks(tasks_list)
    log_progress("author-a", "T910", "implement", "bump to v1")
    commit("T910 implement")

    t910["status"] = "DONE"
    save_tasks(tasks_list)
    log_progress("reviewer-b", "T910", "review_pass", "T910 reviewed")
    commit("T910 review pass")

    assert proto.compute_next(tmp_path, capabilities=set(), allow_any_branch=True)["task_id"] == "T998"
    t998["status"] = "DONE"
    save_tasks(tasks_list)
    commit("T998 converged first pass")
    c1_sha = git("rev-parse", "HEAD")

    # 5. T999 runs target verification on C1 -> observes OBSERVED/FAIL ("READY:v1" != "READY:v2")
    # Instead of escalating to BLOCKED, appends T920, reopens T998 & keeps T999 TODO!
    assert proto.compute_next(tmp_path, capabilities=set(), allow_any_branch=True)["task_id"] == "T999"
    t920 = {
        "id": "T920", "milestone": "G2", "title": "Fix T999 target failure to print READY:v2",
        "clauses": ["G2-C1"], "write_scope": ["app.py"], "depends_on": ["T910"],
        "status": "TODO", "fail_count": 0, "review_rounds": 0, "verify_cmd": "python3 app.py",
    }
    tasks_list.insert(4, t920)
    t998["status"] = "TODO"
    t998["depends_on"] = ["T010", "T910", "T920"]
    save_tasks(tasks_list)
    log_progress("verifier-c", "T999", "plan_update", "OBSERVED/FAIL on C1: got READY:v1, appended T920")
    commit("T999 append autonomous fix T920")

    # FSM selects T920 -> fixes app.py to READY:v2 -> independent review -> T998 re-converges on C2
    assert proto.compute_next(tmp_path, capabilities=set(), allow_any_branch=True)["task_id"] == "T920"
    app.write_text("print('READY:v2')\n", encoding="utf-8")
    t920["status"] = "IN_REVIEW"
    save_tasks(tasks_list)
    log_progress("author-a", "T920", "implement", "fix output to READY:v2")
    commit("T920 implement fix")

    t920["status"] = "DONE"
    save_tasks(tasks_list)
    log_progress("reviewer-b", "T920", "review_pass", "T920 reviewed")
    commit("T920 review pass")

    t998["status"] = "DONE"
    save_tasks(tasks_list)
    c2_sha = commit("T998 re-converged on C2")

    # Stale C1 evidence MUST be rejected on C2 because product changed!
    ev = current / "evidence/run.txt"
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text("READY:v2\n", encoding="utf-8")
    t999 = next(t for t in tasks_list if t["id"] == "T999")
    t999["status"] = "DONE"
    save_tasks(tasks_list)
    stale_receipt = {
        "schema_version": 1, "goal_id": "G2", "candidate": c1_sha,
        "results": {"G2-C1": {
            "execution": "OBSERVED", "verdict": "PASS", "environment": "TARGET",
            "entrypoint": "python3 app.py", "observation": "READY:v2", "verifier": "verifier-c",
            "artifact": ".agents/current/evidence/run.txt", "sha256": hashlib.sha256(ev.read_bytes()).hexdigest(),
        }},
    }
    (current / "RELEASE.json").write_text(json.dumps(stale_receipt, indent=2) + "\n", encoding="utf-8")
    assert any("candidate differs" in e for e in proto.check_invariants(tmp_path, require_release=True))

    # Re-verify on C2 -> passes check --require-release & verify-history!
    stale_receipt["candidate"] = c2_sha
    (current / "RELEASE.json").write_text(json.dumps(stale_receipt, indent=2) + "\n", encoding="utf-8")
    assert proto.check_invariants(tmp_path, require_release=True) == []
    assert proto.compute_next(tmp_path, capabilities=set(), allow_any_branch=True)["decision"] == "READY_TO_RELEASE"
    commit("T999 verified on C2")
    assert proto.verify_history(tmp_path, base_sha, "HEAD") == []

    # 6. Normal archive MUST require formal delivery completion (lock.status == completed)
    assert proto.cmd_archive(tmp_path) == 1  # still unlocked -> blocked!
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "completed", "owner": "", "task_id": "", "fencing_token": 1, "expire_at": ""}) + "\n",
        encoding="utf-8",
    )
    completed_sha = commit("mark G2 completed after release")

    assert proto.cmd_archive(tmp_path) == 0
    # Full-tree protection: deleting archived evidence or modifying pre-existing G0 archive MUST fail verify_diff
    arch_ev = tmp_path / ".agents/archive/G2/evidence/run.txt"
    ev_bytes = arch_ev.read_bytes()
    arch_ev.unlink()
    assert proto.verify_diff(tmp_path, base_ref=completed_sha) != []
    arch_ev.write_bytes(ev_bytes)

    g0_goal = tmp_path / ".agents/archive/G0/GOAL.md"
    g0_orig = g0_goal.read_text(encoding="utf-8")
    g0_goal.write_text("# Tampered G0\n", encoding="utf-8")
    assert any("read-only" in e for e in proto.verify_diff(tmp_path, base_ref=completed_sha))
    g0_goal.write_text(g0_orig, encoding="utf-8")

    # Clean archive passes verify_diff, check, and verify_history (normal CI path)
    assert proto.verify_diff(tmp_path, base_ref=completed_sha) == []
    commit("archive completed G2")
    assert proto.check_invariants(tmp_path) == []
    assert proto.verify_history(tmp_path, base_sha, "HEAD") == []


def test_init_goal_rolls_back_cleanly_on_error_and_lifecycle_cas_continues(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """init-goal restores dormant state byte-for-byte on failure; archive -> init-goal -> lock preserves CAS & monotonic fencing."""
    # Part A: init-goal rollback on post-write invariant failure
    repo = tmp_path / "rollback-repo"
    repo.mkdir()
    _init_git_repo(repo)
    (repo / ".agents/current").mkdir(parents=True, exist_ok=True)
    orig_goal = "# Goal (Halted — Awaiting Next Goal)\n"
    orig_tasks = 'goal_id: ""\ntasks: []\n'
    orig_lock = json.dumps({"schema_version": 2, "status": "halted", "owner": "", "task_id": "", "fencing_token": 7, "expire_at": ""}) + "\n"
    (repo / ".agents/current/GOAL.md").write_text(orig_goal, encoding="utf-8")
    (repo / ".agents/current/TASKS.yaml").write_text(orig_tasks, encoding="utf-8")
    (repo / ".agents/lock.json").write_text(orig_lock, encoding="utf-8")
    spec_file = tmp_path / "bad_spec.json"
    spec_file.write_text(
        json.dumps({
            "goal_id": "G2",
            "title": "Rollback test",
            "clauses": [{"id": "G2-C1", "text": "Works"}],
            "tasks": [{"id": "T010", "title": "Do work", "verify_cmd": "pytest -q"}],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(proto, "check_invariants", lambda *_a, **_kw: ["simulated failure"])
    assert proto.cmd_init_goal(repo, from_json=spec_file, acceptance_mode="bootstrap", unlock=True) == 1
    assert (repo / ".agents/current/GOAL.md").read_text(encoding="utf-8") == orig_goal
    assert (repo / ".agents/current/TASKS.yaml").read_text(encoding="utf-8") == orig_tasks
    assert (repo / ".agents/lock.json").read_text(encoding="utf-8") == orig_lock
    assert not (repo / ".agents/current/ACCEPTANCE.json").exists()
    monkeypatch.undo()

    # Part B: Real-Git bare-remote lifecycle CAS continuation (archive race -> init-goal -> lock)
    remote = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", str(remote), str(seed)], check=True, capture_output=True)
    subprocess.run(["git", "checkout", "-b", "dev/auto-dev"], cwd=seed, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "seed"], cwd=seed, check=True)
    subprocess.run(["git", "config", "user.email", "seed@example.com"], cwd=seed, check=True)
    _write_min_repo(
        seed,
        lock_payload={"schema_version": 2, "status": "completed", "owner": "", "task_id": "", "fencing_token": 7, "expire_at": ""},
        tasks_yaml="goal_id: G1\ntasks:\n  - id: T000\n    status: DONE\n    depends_on: []\n",
    )
    subprocess.run(["git", "add", "."], cwd=seed, check=True)
    subprocess.run(["git", "commit", "-qm", "completed G1"], cwd=seed, check=True)
    subprocess.run(["git", "push", "-u", "origin", "dev/auto-dev"], cwd=seed, check=True, capture_output=True)

    node_a = tmp_path / "node_a"
    node_b = tmp_path / "node_b"
    for node, name in ((node_a, "node-a"), (node_b, "node-b")):
        subprocess.run(["git", "clone", "--branch", "dev/auto-dev", "--single-branch", str(remote), str(node)], check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", name], cwd=node, check=True)
        subprocess.run(["git", "config", "user.email", f"{name}@example.com"], cwd=node, check=True)
        assert proto.cmd_archive(node) == 0
        subprocess.run(["git", "add", "-A"], cwd=node, check=True)
        subprocess.run(["git", "commit", "-qm", f"{name} archive G1"], cwd=node, check=True)

    pa = subprocess.run(["git", "push", "origin", "dev/auto-dev"], cwd=node_a, capture_output=True, text=True)
    pb = subprocess.run(["git", "push", "origin", "dev/auto-dev"], cwd=node_b, capture_output=True, text=True)
    assert pa.returncode == 0
    assert pb.returncode != 0  # CAS rejects second archival push

    # node_b syncs to archived halted state, initializes G2 --unlock, pushes via CAS
    subprocess.run(["git", "fetch", "origin", "dev/auto-dev"], cwd=node_b, check=True, capture_output=True)
    subprocess.run(["git", "reset", "--hard", "origin/dev/auto-dev"], cwd=node_b, check=True, capture_output=True)
    assert proto.cmd_init_goal(node_b, from_json=spec_file, acceptance_mode="task", unlock=True) == 0
    subprocess.run(["git", "add", "-A"], cwd=node_b, check=True)
    subprocess.run(["git", "commit", "-qm", "node-b init G2"], cwd=node_b, check=True)
    subprocess.run(["git", "push", "origin", "dev/auto-dev"], cwd=node_b, check=True, capture_output=True)

    # node_a pulls G2 and acquires lock -> fencing_token advances monotonically 7 -> 8
    subprocess.run(["git", "pull", "--ff-only", "origin", "dev/auto-dev"], cwd=node_a, check=True, capture_output=True)
    assert proto.cmd_lock(node_a, owner="node-a", task_id=None, capabilities=set()) == 0
    lock_final = json.loads((node_a / ".agents/lock.json").read_text(encoding="utf-8"))
    assert lock_final["status"] == "locked"
    assert lock_final["task_id"] == "T000"
    assert lock_final["fencing_token"] == 8
    subprocess.run(["git", "add", ".agents/lock.json"], cwd=node_a, check=True)
    subprocess.run(["git", "commit", "-qm", "node-a lock T000"], cwd=node_a, check=True)
    subprocess.run(["git", "push", "origin", "dev/auto-dev"], cwd=node_a, check=True, capture_output=True)


def test_archive_verify_diff_and_verify_history_across_init_goal(tmp_path: Path) -> None:
    """Completed Goal archive passes verify-diff (including doc/non-ASCII evidence) and archive -> init-goal passes verify-history."""
    import hashlib

    _init_git_repo(tmp_path)
    (tmp_path / "docs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "docs/spec.md").write_text("# Spec\nAuthoritative spec.\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# Repo\n[Spec](docs/spec.md)\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("print('OK')\n", encoding="utf-8")

    tasks_done = """goal_id: G1
tasks:
  - id: T010
    status: DONE
    depends_on: []
  - id: T999
    status: DONE
    depends_on: [T010]
"""
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "completed",
            "owner": "",
            "task_id": "",
            "fencing_token": 5,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml=tasks_done,
        goal_md="# Goal G1\n- **G1-C1**: App prints OK\n",
    )
    current = tmp_path / ".agents/current"
    baseline = {
        "schema_version": 1,
        "goal_id": "G1",
        "obligations": {
            "G1-C1": {"criterion": "App prints OK", "applicability": "REQUIRED", "environment": "TARGET"}
        },
    }
    (current / "ACCEPTANCE.json").write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "seed completed G1"], cwd=tmp_path, check=True)
    candidate = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    # Include non-ASCII evidence filename to verify -z path handling in verify_diff
    evidence = current / "evidence/验收报告.txt"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text("OK\n", encoding="utf-8")
    receipt = {
        "schema_version": 1,
        "goal_id": "G1",
        "candidate": candidate,
        "results": {
            "G1-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": "python3 app.py",
                "observation": "OK",
                "verifier": "reviewer",
                "artifact": ".agents/current/evidence/验收报告.txt",
                "sha256": hashlib.sha256(evidence.read_bytes()).hexdigest(),
            }
        },
    }
    (current / "RELEASE.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "record G1 release receipt"], cwd=tmp_path, check=True)
    pre_archive_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    # Positive case 1: archive completed Goal (+ doc-only README update exercising is_goal_archive) and verify-diff against HEAD^1
    assert proto.cmd_archive(tmp_path) == 0
    (tmp_path / "README.md").write_text("# Repo\n[Spec](docs/spec.md)\n\nArchived G1.\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "archive G1"], cwd=tmp_path, check=True)
    assert proto.verify_diff(tmp_path, base_ref="HEAD^1") == []

    # Positive case 2: archive -> init-goal consecutive commits pass verify-history
    spec_file = tmp_path / "goal-g2.json"
    spec_file.write_text(
        json.dumps(
            {
                "goal_id": "G2",
                "title": "Next Goal",
                "authority_refs": ["docs/spec.md"],
                "clauses": [{"id": "G2-C1", "text": "Feature works"}],
                "tasks": [{"id": "T010", "title": "Implement", "clauses": ["G2-C1"], "write_scope": ["app.py"], "verify_cmd": "python3 app.py"}],
            }
        ),
        encoding="utf-8",
    )
    assert proto.cmd_init_goal(tmp_path, from_json=spec_file, acceptance_mode="bootstrap", unlock=True) == 0
    spec_file.unlink()
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "init G2"], cwd=tmp_path, check=True)
    assert proto.verify_history(tmp_path, base_ref=pre_archive_sha, head_ref="HEAD") == []


def test_unfinished_goal_manual_clear_and_baseline_delete_blocked(tmp_path: Path) -> None:
    """Negative case 3: manually clearing TASKS.yaml and deleting ACCEPTANCE.json on an unfinished Goal fails verify-diff."""
    _init_git_repo(tmp_path)
    tasks_unfinished = """goal_id: G1
tasks:
  - id: T010
    status: IN_PROGRESS
    depends_on: []
  - id: T999
    status: TODO
    depends_on: [T010]
"""
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "unlocked",
            "owner": "",
            "task_id": "",
            "fencing_token": 3,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml=tasks_unfinished,
        goal_md="# Goal G1\n- **G1-C1**: App prints OK\n",
    )
    current = tmp_path / ".agents/current"
    baseline = {
        "schema_version": 1,
        "goal_id": "G1",
        "obligations": {
            "G1-C1": {"criterion": "App prints OK", "applicability": "REQUIRED", "environment": "TARGET"}
        },
    }
    (current / "ACCEPTANCE.json").write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "seed unfinished G1"], cwd=tmp_path, check=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    # Manually wipe TASKS.yaml and delete ACCEPTANCE.json without completing Goal
    (current / "TASKS.yaml").write_text('goal_id: ""\ntasks: []\n', encoding="utf-8")
    (current / "ACCEPTANCE.json").unlink()
    errs = proto.verify_diff(tmp_path, base_ref=base_sha)
    assert any("Goal transition violation" in err for err in errs), errs


def test_unified_archive_guard_enforces_formal_delivery_halted_and_monotonic_fencing(tmp_path: Path) -> None:
    """Unified archival transition must enforce formal delivery (completed + RELEASE.json), halted status, and monotonic fencing_token."""
    import hashlib

    _init_git_repo(tmp_path)
    (tmp_path / "app.py").write_text("print('OK')\n", encoding="utf-8")
    tasks_done = """goal_id: G1
tasks:
  - id: T010
    status: DONE
    depends_on: []
  - id: T999
    status: DONE
    depends_on: [T010]
"""
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "unlocked",
            "owner": "",
            "task_id": "",
            "fencing_token": 5,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml=tasks_done,
        goal_md="# Goal G1\n- **G1-C1**: App prints OK\n",
    )
    current = tmp_path / ".agents/current"
    baseline = {
        "schema_version": 1,
        "goal_id": "G1",
        "obligations": {
            "G1-C1": {"criterion": "App prints OK", "applicability": "REQUIRED", "environment": "TARGET"}
        },
    }
    (current / "ACCEPTANCE.json").write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "seed release-gated G1 without formal delivery"], cwd=tmp_path, check=True)
    unreleased_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    # 1. Archiving release-gated Goal via force-incomplete records explicit abort metadata (passes as audited abort),
    #    while removing/forging ARCHIVE_META.json to pretend normal delivery MUST fail verify_diff.
    assert proto.cmd_archive(tmp_path, force_incomplete=True, reason="authorized abort") == 0
    assert proto.verify_diff(tmp_path, base_ref=unreleased_sha) == []
    meta_p = tmp_path / ".agents/archive/G1/ARCHIVE_META.json"
    meta_obj = json.loads(meta_p.read_text(encoding="utf-8"))
    assert meta_obj["disposition"] == "aborted_incomplete"
    assert meta_obj["unfulfilled_release"] is True
    # Removing ARCHIVE_META.json (attempting to masquerade as normal completed delivery) MUST fail verify_diff
    meta_p.unlink()
    errs_unreleased = proto.verify_diff(tmp_path, base_ref=unreleased_sha)
    assert any("completed" in e and "RELEASE.json" in e for e in errs_unreleased), errs_unreleased

    # Restore to unreleased_sha, record valid RELEASE.json + lock=completed
    subprocess.run(["git", "reset", "--hard", unreleased_sha], cwd=tmp_path, check=True)
    subprocess.run(["git", "clean", "-fd", ".agents/archive"], cwd=tmp_path, check=True)
    evidence = current / "evidence/out.txt"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text("OK\n", encoding="utf-8")
    receipt = {
        "schema_version": 1,
        "goal_id": "G1",
        "candidate": unreleased_sha,
        "results": {
            "G1-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": "python3 app.py",
                "observation": "OK",
                "verifier": "reviewer",
                "artifact": ".agents/current/evidence/out.txt",
                "sha256": hashlib.sha256(evidence.read_bytes()).hexdigest(),
            }
        },
    }
    (current / "RELEASE.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "completed", "owner": "", "task_id": "", "fencing_token": 5, "expire_at": ""}) + "\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "complete G1 formally"], cwd=tmp_path, check=True)
    completed_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    assert proto.cmd_archive(tmp_path) == 0
    assert proto.verify_diff(tmp_path, base_ref=completed_sha) == []

    # 2. Tampering post-archive lock status away from 'halted' MUST fail verify_diff
    lock_file = tmp_path / ".agents/lock.json"
    orig_lock = lock_file.read_text(encoding="utf-8")
    lock_file.write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 5, "expire_at": ""}) + "\n",
        encoding="utf-8",
    )
    errs_not_halted = proto.verify_diff(tmp_path, base_ref=completed_sha)
    assert any("halted" in e for e in errs_not_halted), errs_not_halted

    # 3. Decrementing fencing_token during archival MUST fail verify_diff
    lock_file.write_text(
        json.dumps({"schema_version": 2, "status": "halted", "owner": "", "task_id": "", "fencing_token": 4, "expire_at": ""}) + "\n",
        encoding="utf-8",
    )
    errs_token = proto.verify_diff(tmp_path, base_ref=completed_sha)
    assert any("fencing_token" in e for e in errs_token), errs_token
    lock_file.write_text(orig_lock, encoding="utf-8")


def test_t101_ready_to_release_and_recover_release_dispatch_and_baseline_scope(tmp_path: Path) -> None:
    """Contract test [F1-C3][F3-C3][F1-C5][F3-C5]: release/recovery dispatch avoids CLAIM-only lock and baseline write_scope honors explicit ACCEPTANCE.json."""
    import hashlib

    _init_git_repo(tmp_path)
    (tmp_path / "app.py").write_text("print('ok')\n", encoding="utf-8")
    tasks_done = """goal_id: G1
tasks:
  - id: T001
    status: DONE
    depends_on: []
    write_scope: [.agents/current/GOAL.md, .agents/current/TASKS.yaml, .agents/current/ACCEPTANCE.json]
  - id: T999
    status: DONE
    depends_on: [T001]
"""
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "unlocked",
            "owner": "",
            "task_id": "",
            "fencing_token": 4,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml=tasks_done,
        goal_md="# Goal G1\n- G1-C1 app works\n",
    )
    current = tmp_path / ".agents/current"
    baseline = {
        "schema_version": 1,
        "goal_id": "G1",
        "obligations": {
            "G1-C1": {"criterion": "app works", "applicability": "REQUIRED", "environment": "TARGET"}
        },
    }
    (current / "ACCEPTANCE.json").write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "candidate"], cwd=tmp_path, check=True)
    cand_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    ev = current / "evidence/check.txt"
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text("ok\n", encoding="utf-8")
    receipt = {
        "schema_version": 1,
        "goal_id": "G1",
        "candidate": cand_sha,
        "results": {
            "G1-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": "python3 app.py",
                "observation": "ok",
                "verifier": "reviewer",
                "artifact": ".agents/current/evidence/check.txt",
                "sha256": hashlib.sha256(ev.read_bytes()).hexdigest(),
            }
        },
    }
    (current / "RELEASE.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "ready to release"], cwd=tmp_path, check=True)

    # 1. READY_TO_RELEASE dispatch plan must NOT instruct CLAIM-only `proto.py lock --owner`
    plan_rel = proto.build_dispatch_plan(tmp_path, owner="coord", capabilities=set(), harness="codex", allow_any_branch=True)
    assert plan_rel["action"] == "DISPATCH"
    assert plan_rel["decision"] == "READY_TO_RELEASE"
    assert "check --require-release" in plan_rel["worker_prompt"]
    assert "do NOT run CLAIM-only `proto.py lock`" in plan_rel["worker_prompt"]
    assert plan_rel["child_process_cmd"]

    # 2. RECOVER_RELEASE dispatch plan (expired releasing lock) also avoids CLAIM-only lock
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps({
            "schema_version": 2,
            "status": "releasing",
            "owner": "old-node",
            "task_id": "",
            "fencing_token": 5,
            "acquired_at": "2020-01-01T00:00:00Z",
            "heartbeat_at": "2020-01-01T00:00:00Z",
            "expire_at": "2020-01-01T00:45:00Z",
        }),
        encoding="utf-8",
    )
    plan_rec = proto.build_dispatch_plan(tmp_path, owner="coord", capabilities=set(), harness="codex", allow_any_branch=True)
    assert plan_rec["action"] == "DISPATCH"
    assert plan_rec["decision"] == "RECOVER_RELEASE"
    assert "do NOT run CLAIM-only `proto.py lock`" in plan_rec["worker_prompt"]

    # 3. _path_in_scope allows exact baseline files listed in write_scope while still blocking protected controller scripts
    protected = [".agents/current/GOAL.md", ".agents/current/ACCEPTANCE.json", ".agents/scripts/**"]
    assert proto._path_in_scope(
        ".agents/current/ACCEPTANCE.json",
        [".agents/current/GOAL.md", ".agents/current/ACCEPTANCE.json"],
        ".agents/current/",
        protected,
    )
    assert not proto._path_in_scope(
        ".agents/scripts/proto.py",
        [".agents/scripts/proto.py", ".agents/**"],
        ".agents/current/",
        protected,
    )


# contract: F1-C1
# contract: F1-C2
# contract: F1-C3
# contract: F1-C4
# contract: F3-C1
# contract: F3-C2
# contract: F3-C3
# contract: F3-C4
def test_t103_runtime_docs_codify_cognition_impact_and_continuous_contract() -> None:
    """Contract test: runtime docs & skills codify cognitive recovery, 4-axis impact checks, exact project-decide actions, and feedback/writeback contracts while staying 100% project-agnostic."""
    protocol_text = (REPO_ROOT / "runtime/PROTOCOL.md").read_text(encoding="utf-8")
    skill_text = (REPO_ROOT / "runtime/skills/autodev-protocol/SKILL.md").read_text(encoding="utf-8")
    release_text = (REPO_ROOT / "runtime/RELEASE-ACCEPTANCE.md").read_text(encoding="utf-8")
    templates_text = (REPO_ROOT / "runtime/TEMPLATES.md").read_text(encoding="utf-8")
    adapter_texts = {
        rel: (REPO_ROOT / rel).read_text(encoding="utf-8")
        for rel in (
            "runtime/adapters/gemini-task-sandbox.md",
            "runtime/adapters/dsh.md",
            "runtime/adapters/local-cli.md",
        )
    }

    # 1. runtime/PROTOCOL.md: project-level contract + §5B holistic cognition & 4-axis impact
    for token in (
        "project_policy",
        ".agents/project-state.json",
        "project-decide",
        "triage-input",
        "record-writeback",
        "explicit_stop",
        "authorization_revoked",
        "ARCHIVE_META.json",
        "--force-incomplete",
        "HANDOFF.md",
        "不具权威性",
        "局部",
        "纵向",
        "横向",
        "全局",
    ):
        assert token in protocol_text, f"Missing {token!r} in runtime/PROTOCOL.md"

    # 2. runtime/skills/autodev-protocol/SKILL.md: step-0 cognitive recovery, project-decide, 4-axis check
    for token in (
        "project-decide",
        "STOP_REVOKED",
        "HANDOFF.md",
        "non-authoritative",
        "READY_TO_RELEASE",
        "RECOVER_RELEASE",
        "local",
        "vertical",
        "horizontal",
        "global",
    ):
        assert token in skill_text, f"Missing {token!r} in runtime/skills/autodev-protocol/SKILL.md"

    # 3. runtime/RELEASE-ACCEPTANCE.md: external feedback, idempotent writeback, dedicated release/recovery flow
    for token in (
        "READY_TO_RELEASE",
        "RECOVER_RELEASE",
        "triage-input",
        "record-writeback",
        "merged",
        "released",
        "deployed",
    ):
        assert token in release_text, f"Missing {token!r} in runtime/RELEASE-ACCEPTANCE.md"

    # 4. runtime/TEMPLATES.md & adapters: bounded_continuous wake + revocation precedence
    for token in (
        "bounded_continuous",
        "project_policy",
        "explicit_stop",
        "authorization_revoked",
        "project-decide",
    ):
        assert token in templates_text, f"Missing {token!r} in runtime/TEMPLATES.md"

    for rel, text in adapter_texts.items():
        for token in ("project-decide", "explicit_stop", "authorization_revoked"):
            assert token in text, f"Missing {token!r} in {rel}"

    # 5. Zero project-specific leaks across all updated runtime docs
    forbidden_tokens = [
        "agateon",
        "Agateon",
        "PRODUCT-BASELINE",
        "9 个一等概念",
        "DeterministicScriptHarness",
    ]
    all_docs = {
        "runtime/PROTOCOL.md": protocol_text,
        "runtime/skills/autodev-protocol/SKILL.md": skill_text,
        "runtime/RELEASE-ACCEPTANCE.md": release_text,
        "runtime/TEMPLATES.md": templates_text,
        **adapter_texts,
    }
    for rel, text in all_docs.items():
        for token in forbidden_tokens:
            assert token not in text, f"Forbidden project token {token!r} leaked into {rel}"

    # 6. Exact project-decide project_action alignment with runtime/scripts/proto.py
    real_actions = (
        "WRONG_BRANCH",
        "STOP_REVOKED",
        "WAIT_ACTIVE_LEASE",
        "RELEASE_OR_RECOVER",
        "EXECUTE_SLICE",
        "BLOCKED_GOAL",
        "RETRY_WRITEBACK",
        "ROLLOVER_ARCHIVE_AND_TRIAGE",
        "TRIAGE_AND_INIT_GOAL",
        "WAIT_FOR_WORK",
        "STOP_GOAL_COMPLETED",
    )
    bogus_action_patterns = (
        r"\bSTOP_SINGLE_GOAL\b",
        r"\bACTIVE_LEASE\b",
        r"\bROLLOVER_OR_TRIAGE\b",
        r"\bTRIAGE_OR_WAIT\b",
        r"\bACTIVE_GOAL_WORK\b",
    )
    for rel in (
        "runtime/PROTOCOL.md",
        "runtime/TEMPLATES.md",
        "runtime/skills/autodev-protocol/SKILL.md",
    ):
        doc_text = all_docs[rel]
        for action in real_actions:
            assert action in doc_text, f"Missing exact project_action {action!r} in {rel}"
        for pat in bogus_action_patterns:
            assert re.search(pat, doc_text) is None, f"Stale/non-existent project_action {pat!r} found in {rel}"


# contract: F2-C1
def test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter(
    tmp_path: Path, capsys: Any
) -> None:
    """F2-C1 mechanism test: discover-inputs finds design docs + external feed items, tracks new/unchanged/updated revisions, and filters disallowed source types."""
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "halted",
            "owner": "",
            "task_id": "",
            "fencing_token": 5,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml='goal_id: ""\ntasks: []\n',
    )
    (tmp_path / "docs/design").mkdir(parents=True, exist_ok=True)
    roadmap = tmp_path / "ROADMAP.md"
    roadmap.write_text("# Product Roadmap\n- Milestone A\n", encoding="utf-8")
    spec = tmp_path / "docs/design/api.md"
    spec.write_text("# API Spec v1\nEndpoint /v1/items\n", encoding="utf-8")

    feed_path = tmp_path / "inputs_feed.json"
    feed_path.write_text(
        json.dumps(
            {
                "items": [
                    {
                        "source_id": "issue:org/repo#42",
                        "source_type": "github_issue",
                        "revision": "rev-1",
                        "source_ref": "https://github.com/org/repo/issues/42",
                        "title": "Fix timeout bug",
                        "body": "Timeouts occur under load.",
                        "updated_at": "2026-12-10T01:00:00Z",
                    },
                    {
                        "source_id": "pr:org/repo#99",
                        "source_type": "pr_review",
                        "revision": "pr-rev-1",
                        "source_ref": "https://github.com/org/repo/pull/99",
                        "title": "Review feedback on caching",
                        "body": "Please invalidate on write.",
                        "updated_at": "2026-12-10T02:00:00Z",
                    },
                    {
                        "source_id": "blog:post-7",
                        "source_type": "untrusted_blog",
                        "revision": "b1",
                        "source_ref": "https://example.invalid/post-7",
                        "title": "External blog post",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / ".agents/config.json").write_text(
        json.dumps(
            {
                "project_policy": {
                    "mode": "bounded_continuous",
                    "authorization_ref": "auth-f2-c1",
                    "allowed_sources": ["design_doc", "github_issue", "pr_review"],
                    "input_sources": {
                        "design_globs": ["docs/design/**/*.md", "ROADMAP.md"],
                        "external_feed": "inputs_feed.json",
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    # 1. Initial discovery: all 5 items are 'new'; only 4 are allowed/actionable
    rc = proto.main(["--repo-root", str(tmp_path), "discover-inputs", "--json"])
    assert rc == 0
    disc1 = json.loads(capsys.readouterr().out)
    assert disc1["counts"]["total"] == 5
    assert disc1["counts"]["new"] == 5
    assert disc1["counts"]["actionable"] == 4
    assert disc1["counts"]["disallowed"] == 1
    by_id = {item["source_id"]: item for item in disc1["items"]}
    assert by_id["doc:ROADMAP.md"]["source_type"] == "design_doc"
    assert by_id["doc:ROADMAP.md"]["status"] == "new"
    assert by_id["doc:docs/design/api.md"]["allowed"] is True
    assert by_id["issue:org/repo#42"]["status"] == "new"
    assert by_id["pr:org/repo#99"]["status"] == "new"
    assert by_id["blog:post-7"]["allowed"] is False

    # 2. Triage all 4 allowed items -> subsequent discovery marks them 'unchanged' with 0 actionable
    for sid in ("doc:ROADMAP.md", "doc:docs/design/api.md", "issue:org/repo#42", "pr:org/repo#99"):
        item = by_id[sid]
        assert (
            proto.cmd_triage_input(
                tmp_path,
                source_id=sid,
                source_type=item["source_type"],
                revision=item["revision"],
                disposition="resolved",
                source_ref=item["source_ref"],
            )
            == 0
        )
    capsys.readouterr()

    disc2 = proto.discover_inputs(tmp_path)
    assert disc2["counts"]["unchanged"] == 4
    assert disc2["counts"]["actionable"] == 0
    assert disc2["actionable"] == []

    # 3. Modify design doc + external issue revision -> both detected as 'updated' and actionable
    spec.write_text("# API Spec v2\nEndpoint /v2/items\n", encoding="utf-8")
    feed_path.write_text(
        json.dumps(
            [
                {
                    "source_id": "issue:org/repo#42",
                    "source_type": "github_issue",
                    "revision": "rev-2",
                    "source_ref": "https://github.com/org/repo/issues/42",
                    "title": "Fix timeout bug (reopened)",
                }
            ]
        ),
        encoding="utf-8",
    )
    disc3 = proto.discover_inputs(tmp_path)
    by_id3 = {item["source_id"]: item for item in disc3["items"]}
    assert by_id3["doc:ROADMAP.md"]["status"] == "unchanged"
    assert by_id3["doc:docs/design/api.md"]["status"] == "updated"
    assert by_id3["issue:org/repo#42"]["status"] == "updated"
    assert sorted(i["source_id"] for i in disc3["actionable"]) == [
        "doc:docs/design/api.md",
        "issue:org/repo#42",
    ]

    # 4. --fetch-github on a repo with no git remote degrades gracefully without crashing
    disc_gh = proto.discover_inputs(tmp_path, fetch_github=True)
    assert disc_gh["errors"]
    assert len(disc_gh["actionable"]) == 2


# contract: F2-C1
def test_t201_dormant_halted_project_decide_wakes_on_new_and_updated_inputs_without_busy_polling(
    tmp_path: Path, capsys: Any
) -> None:
    """F2-C1 mechanism test: dormant halted project-decide wakes on new/updated inputs, idles once triaged, and respects STOP_REVOKED."""
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "halted",
            "owner": "",
            "task_id": "",
            "fencing_token": 10,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml='goal_id: ""\ntasks: []\n',
    )
    feed_file = tmp_path / "external_feedback.json"
    feed_file.write_text(
        json.dumps(
            [
                {
                    "source_id": "issue:host/app#7",
                    "source_type": "github_issue",
                    "revision": "r1",
                    "source_ref": "https://github.com/host/app/issues/7",
                    "title": "Memory leak in worker",
                },
                {
                    "source_id": "spam:1",
                    "source_type": "unlisted_source",
                    "revision": "s1",
                },
            ]
        ),
        encoding="utf-8",
    )
    cfg_path = tmp_path / ".agents/config.json"
    cfg_data = {
        "project_policy": {
            "mode": "bounded_continuous",
            "authorization_ref": "auth-dormant-wake",
            "allowed_sources": ["design_doc", "github_issue", "pr_review"],
            "input_sources": {
                "design_globs": ["ROADMAP.md"],
            },
        }
    }
    cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")

    # 1. Dormant halted state wakes automatically to TRIAGE_AND_INIT_GOAL via --inputs-file
    rc = proto.main(
        [
            "--repo-root",
            str(tmp_path),
            "project-decide",
            "--allow-any-branch",
            "--inputs-file",
            str(feed_file),
            "--json",
        ]
    )
    assert rc == 0
    dec1 = json.loads(capsys.readouterr().out)
    assert dec1["project_action"] == "TRIAGE_AND_INIT_GOAL"
    assert [i["source_id"] for i in dec1["discovered_inputs"]] == ["issue:host/app#7"]

    # 2. Once triaged as rejected_duplicate (not queued_next), project-decide returns WAIT_FOR_WORK (zero busy-polling; disallowed source ignored)
    assert (
        proto.cmd_triage_input(
            tmp_path,
            source_id="issue:host/app#7",
            source_type="github_issue",
            revision="r1",
            disposition="rejected_duplicate",
        )
        == 0
    )
    dec2 = proto.compute_project_decision(
        tmp_path, inputs_file=feed_file, allow_any_branch=True
    )
    assert dec2["project_action"] == "WAIT_FOR_WORK"
    assert dec2["discovered_inputs"] == []

    # 3. Updating the issue revision wakes dormant state again
    feed_file.write_text(
        json.dumps(
            [
                {
                    "source_id": "issue:host/app#7",
                    "source_type": "github_issue",
                    "revision": "r2",
                    "source_ref": "https://github.com/host/app/issues/7",
                    "title": "Memory leak repro attached",
                }
            ]
        ),
        encoding="utf-8",
    )
    dec3 = proto.compute_project_decision(
        tmp_path, inputs_file=feed_file, allow_any_branch=True
    )
    assert dec3["project_action"] == "TRIAGE_AND_INIT_GOAL"
    assert dec3["discovered_inputs"][0]["status"] == "updated"
    assert dec3["discovered_inputs"][0]["revision"] == "r2"

    # 4. explicit_stop / authorization_revoked ALWAYS wins (STOP_REVOKED, never wakes)
    cfg_data["project_policy"]["explicit_stop"] = True
    cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
    dec_stop = proto.compute_project_decision(
        tmp_path, inputs_file=feed_file, allow_any_branch=True
    )
    assert dec_stop["project_action"] == "STOP_REVOKED"


# contract: F2-C1
def test_t201_execute_writeback_real_sink_retry_idempotency_and_stop_revoked(
    tmp_path: Path, capsys: Any
) -> None:
    """F2-C1 mechanism test: execute-writeback writes real sink records, retries on failure via RETRY_WRITEBACK, skips idempotently on repeat, and blocks under STOP_REVOKED."""
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "completed",
            "owner": "",
            "task_id": "",
            "fencing_token": 12,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml="goal_id: G1\ntasks:\n  - id: T000\n    status: DONE\n",
    )
    cfg_path = tmp_path / ".agents/config.json"
    bad_sink_dir = tmp_path / "unreachable_sink_dir"
    bad_sink_dir.mkdir()
    good_sink = tmp_path / "out/writebacks.jsonl"
    cfg_data = {
        "project_policy": {
            "mode": "bounded_continuous",
            "authorization_ref": "auth-wb",
            "input_sources": {
                "writeback_sink": str(good_sink),
            },
        }
    }
    cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")

    # 1. Register pending writeback
    assert (
        proto.cmd_record_writeback(
            tmp_path,
            wb_id="wb-42",
            source_id="issue:host/app#42",
            source_ref="https://github.com/host/app/issues/42",
            goal_id="G1",
            candidate="deadbeef1234",
            delivery_state="released",
            status="pending",
        )
        == 0
    )
    capsys.readouterr()

    # 2. Failure against unreachable sink (directory path) -> exit 1, status=failed, attempts=1, project-decide -> RETRY_WRITEBACK
    rc_fail = proto.main(
        [
            "--repo-root",
            str(tmp_path),
            "execute-writeback",
            "--id",
            "wb-42",
            "--body",
            "Fixed in G1 (deadbeef1234)",
            "--sink",
            str(bad_sink_dir),
            "--json",
        ]
    )
    assert rc_fail == 1
    fail_out = json.loads(capsys.readouterr().out)
    assert fail_out["status"] == "failed"
    assert fail_out["attempts"] == 1
    assert fail_out["last_error"]

    dec_retry = proto.compute_project_decision(tmp_path, allow_any_branch=True)
    assert dec_retry["project_action"] == "RETRY_WRITEBACK"
    assert "wb-42" in dec_retry["pending_writebacks"]

    # 3. Retry against configured real JSONL sink -> exit 0, status=completed, attempts=2, real record persisted
    rc_ok = proto.main(
        [
            "--repo-root",
            str(tmp_path),
            "execute-writeback",
            "--id",
            "wb-42",
            "--body",
            "Fixed in G1 (deadbeef1234)",
            "--json",
        ]
    )
    assert rc_ok == 0
    ok_out = json.loads(capsys.readouterr().out)
    assert ok_out["status"] == "completed"
    assert ok_out["skipped_already_completed"] is False
    assert ok_out["attempts"] == 2
    assert ok_out["last_error"] == ""

    sink_lines = [
        json.loads(line)
        for line in good_sink.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(sink_lines) == 1
    assert sink_lines[0]["wb_id"] == "wb-42"
    assert sink_lines[0]["source_id"] == "issue:host/app#42"
    assert sink_lines[0]["delivery_state"] == "released"
    assert sink_lines[0]["body"] == "Fixed in G1 (deadbeef1234)"
    assert sink_lines[0]["written_at"]

    # 4. Idempotent repeat call -> exit 0, skipped_already_completed=True, NO duplicate sink entry
    rc_dup = proto.main(
        [
            "--repo-root",
            str(tmp_path),
            "execute-writeback",
            "--id",
            "wb-42",
            "--body",
            "Duplicate attempt",
            "--json",
        ]
    )
    assert rc_dup == 0
    dup_out = json.loads(capsys.readouterr().out)
    assert dup_out["skipped_already_completed"] is True
    assert dup_out["attempts"] == 2
    assert len(good_sink.read_text(encoding="utf-8").splitlines()) == 1

    # 5. Atomic register+execute against JSON list sink works cleanly
    json_sink = tmp_path / "out/writebacks.json"
    rc_atomic = proto.main(
        [
            "--repo-root",
            str(tmp_path),
            "execute-writeback",
            "--id",
            "wb-99",
            "--source-id",
            "pr:host/app#99",
            "--source-ref",
            "https://github.com/host/app/pull/99",
            "--goal-id",
            "G1",
            "--candidate",
            "deadbeef1234",
            "--delivery-state",
            "merged",
            "--body",
            "Merged fix for PR #99",
            "--sink",
            str(json_sink),
            "--json",
        ]
    )
    assert rc_atomic == 0
    capsys.readouterr()
    json_entries = json.loads(json_sink.read_text(encoding="utf-8"))
    assert len(json_entries) == 1
    assert json_entries[0]["wb_id"] == "wb-99"

    # 6. STOP_REVOKED (authorization_revoked=True) blocks execute-writeback immediately without writing to sink
    cfg_data["project_policy"]["authorization_revoked"] = True
    cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
    rc_revoked = proto.main(
        [
            "--repo-root",
            str(tmp_path),
            "execute-writeback",
            "--id",
            "wb-100",
            "--source-id",
            "issue:host/app#100",
            "--goal-id",
            "G1",
            "--candidate",
            "deadbeef1234",
            "--delivery-state",
            "released",
            "--body",
            "Should be blocked",
            "--sink",
            str(json_sink),
            "--json",
        ]
    )
    assert rc_revoked == 1
    rev_out = json.loads(capsys.readouterr().out)
    assert "STOP_REVOKED" in rev_out["error"]
    assert len(json.loads(json_sink.read_text(encoding="utf-8"))) == 1


# contract: F2-C2
def test_t202_dispatch_unifies_project_decide_actions_and_stop_recovery(
    tmp_path: Path, capsys: Any
) -> None:
    """F2-C2 mechanism test: proto.py dispatch delegates to compute_project_decision across all actionable & stop states and recovers cleanly when stop/revocation flags clear."""
    _init_git_repo(tmp_path)
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "completed",
            "owner": "",
            "task_id": "",
            "fencing_token": 12,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml="goal_id: G1\ntasks:\n  - id: T999\n    status: DONE\n    depends_on: []\n",
    )
    cfg_path = tmp_path / ".agents/config.json"

    # 1. single_goal completed -> STOP / STOP_GOAL_COMPLETED
    cfg_data: dict[str, Any] = {
        "integration_branch": "dev/auto-dev",
        "project_policy": {
            "mode": "single_goal",
            "authorization_ref": "",
            "allowed_sources": ["design_doc", "github_issue", "pr_review"],
        },
    }
    cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
    plan_single = proto.build_dispatch_plan(
        tmp_path, owner="coord", capabilities=set(), allow_any_branch=True
    )
    assert plan_single["action"] == "STOP"
    assert plan_single["project_action"] == "STOP_GOAL_COMPLETED"
    assert plan_single["worker_prompt"] == ""

    # 2. bounded_continuous completed -> DISPATCH / ROLLOVER_ARCHIVE_AND_TRIAGE
    cfg_data["project_policy"]["mode"] = "bounded_continuous"
    cfg_data["project_policy"]["authorization_ref"] = "auth-f2-c2"
    cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
    plan_roll = proto.build_dispatch_plan(
        tmp_path, owner="coord", capabilities=set(), allow_any_branch=True
    )
    assert plan_roll["action"] == "DISPATCH"
    assert plan_roll["project_action"] == "ROLLOVER_ARCHIVE_AND_TRIAGE"
    assert plan_roll["decision"] == "ROLLOVER_ARCHIVE_AND_TRIAGE"
    assert "proto.py archive" in plan_roll["worker_prompt"]
    assert "discover-inputs" in plan_roll["worker_prompt"]
    assert "triage-input" in plan_roll["worker_prompt"]
    assert "init-goal" in plan_roll["worker_prompt"]
    assert plan_roll["child_process_cmd"]

    # 3. Pending writeback while completed -> DISPATCH / RETRY_WRITEBACK (higher priority than rollover)
    assert (
        proto.cmd_record_writeback(
            tmp_path,
            wb_id="wb-issue-99",
            source_id="issue:host/app#99",
            goal_id="G1",
            candidate="abc1234",
            delivery_state="merged",
            status="failed",
            error="timeout",
        )
        == 0
    )
    plan_wb = proto.build_dispatch_plan(
        tmp_path, owner="coord", capabilities=set(), allow_any_branch=True
    )
    assert plan_wb["action"] == "DISPATCH"
    assert plan_wb["project_action"] == "RETRY_WRITEBACK"
    assert plan_wb["pending_writebacks"] == ["wb-issue-99"]
    assert "execute-writeback" in plan_wb["worker_prompt"]
    assert "wb-issue-99" in plan_wb["worker_prompt"]

    # Clear writeback to sent
    assert (
        proto.cmd_record_writeback(
            tmp_path,
            wb_id="wb-issue-99",
            source_id="issue:host/app#99",
            goal_id="G1",
            candidate="abc1234",
            delivery_state="merged",
            status="completed",
        )
        == 0
    )

    # 4. Dormant halted with no inputs -> STOP / WAIT_FOR_WORK
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "status": "halted",
                "owner": "",
                "task_id": "",
                "fencing_token": 13,
                "acquired_at": "",
                "heartbeat_at": "",
                "expire_at": "",
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / ".agents/current/TASKS.yaml").write_text(
        'goal_id: ""\ntasks: []\n', encoding="utf-8"
    )
    plan_wait = proto.build_dispatch_plan(
        tmp_path, owner="coord", capabilities=set(), allow_any_branch=True
    )
    assert plan_wait["action"] == "STOP"
    assert plan_wait["project_action"] == "WAIT_FOR_WORK"
    assert plan_wait["discovered_inputs"] == []

    # 5. Dormant halted with discovered input via CLI --inputs-file -> DISPATCH / TRIAGE_AND_INIT_GOAL
    feed = tmp_path / "inputs.json"
    feed.write_text(
        json.dumps(
            [
                {
                    "source_id": "issue:host/app#42",
                    "source_type": "github_issue",
                    "revision": "rev-1",
                    "source_ref": "https://github.com/host/app/issues/42",
                    "title": "Add export endpoint",
                }
            ]
        ),
        encoding="utf-8",
    )
    capsys.readouterr()
    rc = proto.main(
        [
            "--repo-root",
            str(tmp_path),
            "dispatch",
            "--owner",
            "coord",
            "--allow-any-branch",
            "--inputs-file",
            str(feed),
            "--json",
        ]
    )
    assert rc == 0
    plan_triage = json.loads(capsys.readouterr().out)
    assert plan_triage["action"] == "DISPATCH"
    assert plan_triage["project_action"] == "TRIAGE_AND_INIT_GOAL"
    assert [d["source_id"] for d in plan_triage["discovered_inputs"]] == ["issue:host/app#42"]
    assert "issue:host/app#42" in plan_triage["worker_prompt"]
    assert "triage-input" in plan_triage["worker_prompt"]
    assert "init-goal" in plan_triage["worker_prompt"]
    assert "--inputs-file" in plan_triage["child_process_cmd"]

    # 6. explicit_stop / authorization_revoked -> STOP / STOP_REVOKED; clearing restores DISPATCH cleanly
    for flag in ("explicit_stop", "authorization_revoked"):
        cfg_data["project_policy"][flag] = True
        cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
        plan_stopped = proto.build_dispatch_plan(
            tmp_path,
            owner="coord",
            capabilities=set(),
            inputs_file=feed,
            allow_any_branch=True,
        )
        assert plan_stopped["action"] == "STOP"
        assert plan_stopped["project_action"] == "STOP_REVOKED"
        assert plan_stopped["decision"] == "STOP_REVOKED"

        # Clear flag -> cleanly recovers to DISPATCH / TRIAGE_AND_INIT_GOAL
        cfg_data["project_policy"][flag] = False
        cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
        plan_recovered = proto.build_dispatch_plan(
            tmp_path,
            owner="coord",
            capabilities=set(),
            inputs_file=feed,
            allow_any_branch=True,
        )
        assert plan_recovered["action"] == "DISPATCH"
        assert plan_recovered["project_action"] == "TRIAGE_AND_INIT_GOAL"


# contract: F2-C2
def test_t202_forge_loop_inputs_file_dormant_wake_stop_and_driver_doc_unification(
    tmp_path: Path,
) -> None:
    """F2-C2 mechanism test: forge-loop.sh --dry-run --inputs-file wakes on dormant input, stops on WAIT_FOR_WORK/STOP_REVOKED, fails cleanly on invalid project-decide, and all 4 driver docs unify the contract."""
    _init_git_repo(tmp_path)
    subprocess.run(["git", "checkout", "-b", "dev/auto-dev"], cwd=tmp_path, check=True)
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "halted",
            "owner": "",
            "task_id": "",
            "fencing_token": 7,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml='goal_id: ""\ntasks: []\n',
    )
    import shutil

    scripts_dir = tmp_path / ".agents/scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO_ROOT / "runtime/scripts/proto.py", scripts_dir / "proto.py")
    shutil.copytree(REPO_ROOT / "runtime/scripts/forge_lib", scripts_dir / "forge_lib")
    shutil.copy2(REPO_ROOT / "runtime/scripts/forge-loop.sh", scripts_dir / "forge-loop.sh")

    cfg_path = tmp_path / ".agents/config.json"
    cfg_data: dict[str, Any] = {
        "integration_branch": "dev/auto-dev",
        "project_policy": {
            "mode": "bounded_continuous",
            "authorization_ref": "auth-loop-wake",
            "allowed_sources": ["design_doc", "github_issue"],
        },
    }
    cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")

    # 1. Dormant halted with no inputs -> WAIT_FOR_WORK clean stop
    res_wait = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--dry-run", "--max-rounds", "1"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert res_wait.returncode == 0, res_wait.stderr
    assert "WAIT_FOR_WORK" in res_wait.stdout
    assert "DRY_RUN prompt:" not in res_wait.stdout

    # 2. Dormant halted with new input via --inputs-file -> wakes TRIAGE_AND_INIT_GOAL
    feed = tmp_path / "external_feed.json"
    feed.write_text(
        json.dumps(
            [
                {
                    "source_id": "issue:host/app#88",
                    "source_type": "github_issue",
                    "revision": "v1",
                    "title": "Dormant wake test",
                }
            ]
        ),
        encoding="utf-8",
    )
    res_wake = subprocess.run(
        [
            "sh",
            ".agents/scripts/forge-loop.sh",
            "--dry-run",
            "--max-rounds",
            "1",
            "--inputs-file",
            str(feed),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert res_wake.returncode == 0, res_wake.stderr
    assert "project_action=TRIAGE_AND_INIT_GOAL" in res_wake.stdout
    assert "DRY_RUN prompt:" in res_wake.stdout
    assert "discover-inputs" in res_wake.stdout

    # 3. explicit_stop -> STOP_REVOKED clean stop even with --inputs-file
    cfg_data["project_policy"]["explicit_stop"] = True
    cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
    res_stop = subprocess.run(
        [
            "sh",
            ".agents/scripts/forge-loop.sh",
            "--dry-run",
            "--max-rounds",
            "1",
            "--inputs-file",
            str(feed),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert res_stop.returncode == 0, res_stop.stderr
    assert "STOP_REVOKED" in res_stop.stdout
    assert "DRY_RUN prompt:" not in res_stop.stdout

    # 4. All 4 runtime driver docs reference unified project-decide / dispatch + discover-inputs + execute-writeback
    for rel in (
        "runtime/PROTOCOL.md",
        "runtime/skills/autodev-protocol/SKILL.md",
        "runtime/TEMPLATES.md",
        "runtime/adapters/README.md",
    ):
        doc_text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        for tok in ("project-decide", "dispatch", "discover-inputs", "execute-writeback"):
            assert tok in doc_text, f"Missing {tok!r} in {rel}"


def test_verify_history_post_release_archive_sync_merge_contract(tmp_path: Path) -> None:
    # contract: F3-C1
    """Real-Git verify_history allows clean post-release archive sync merges and rejects tampered/half-synced ones."""
    import hashlib

    _init_git_repo(tmp_path)

    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    def commit(msg: str) -> str:
        git("add", "-A")
        git("commit", "-qm", msg)
        return git("rev-parse", "HEAD")

    done_tasks = """goal_id: G1
tasks:
  - id: T000
    status: DONE
    depends_on: []
  - id: T998
    status: DONE
    depends_on: [T000]
  - id: T999
    status: DONE
    depends_on: [T998]
"""
    _write_min_repo(
        tmp_path,
        lock_payload={"schema_version": 2, "status": "unlocked", "fencing_token": 9},
        tasks_yaml=done_tasks,
        goal_md="# Goal G1\n- G1-C1 [P1] ship cleanly\n",
    )
    (tmp_path / ".agents/current/ACCEPTANCE.json").write_text(
        json.dumps({
            "schema_version": 1,
            "goal_id": "G1",
            "obligations": {
                "G1-C1": {"criterion": "ship cleanly", "applicability": "REQUIRED", "environment": "TARGET"}
            },
        }),
        encoding="utf-8",
    )
    candidate_sha = commit("candidate G1")

    evidence_bytes = b"OK\n"
    artifact = tmp_path / ".agents/current/evidence/run.txt"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_bytes(evidence_bytes)
    release_payload = {
        "schema_version": 1,
        "goal_id": "G1",
        "candidate": candidate_sha,
        "results": {
            "G1-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": "echo OK",
                "observation": "OK",
                "verifier": "runtime-reviewer",
                "artifact": ".agents/current/evidence/run.txt",
                "sha256": hashlib.sha256(evidence_bytes).hexdigest(),
            }
        },
    }
    (tmp_path / ".agents/current/RELEASE.json").write_text(json.dumps(release_payload), encoding="utf-8")
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "completed", "fencing_token": 10}),
        encoding="utf-8",
    )
    release_base_sha = commit("release verified G1")

    # dev/auto-dev still holds releasing Goal state (fencing_token=10)
    git("checkout", "-qb", "dev/auto-dev")
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps({
            "schema_version": 2,
            "status": "releasing",
            "owner": "release-bot",
            "task_id": "T999",
            "fencing_token": 10,
            "expire_at": "2026-12-10T12:00:00Z",
        }),
        encoding="utf-8",
    )
    with (tmp_path / ".agents/current/PROGRESS.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(
            json.dumps({
                "ts": "2026-12-10T01:00:00Z",
                "node": "release-bot",
                "epoch": 10,
                "task_id": "T999",
                "action": "release",
                "commit": release_base_sha,
                "verify_exit": 0,
                "summary": "release PR opened",
            })
            + "\n"
        )
    dev_release_sha = commit("dev/auto-dev releasing G1")

    # Clean archived main branch via real proto.cmd_archive (halted, fencing_token=11)
    git("checkout", "-qb", "archived-main", release_base_sha)
    assert proto.cmd_archive(tmp_path) == 0
    main_archived_sha = commit("archive G1 on main")

    # Tampered branch 1: dormant halted WITHOUT archiving G1 under .agents/archive/G1/
    git("checkout", "-qb", "unarchived-main", release_base_sha)
    (tmp_path / ".agents/current/TASKS.yaml").write_text("goal_id: \"\"\ntasks: []\n", encoding="utf-8")
    (tmp_path / ".agents/current/GOAL.md").write_text("# No Active Goal\n", encoding="utf-8")
    (tmp_path / ".agents/current/PROGRESS.jsonl").write_text("", encoding="utf-8")
    for leftover in ("ACCEPTANCE.json", "RELEASE.json"):
        p = tmp_path / ".agents/current" / leftover
        if p.exists():
            p.unlink()
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "halted", "fencing_token": 11}),
        encoding="utf-8",
    )
    unarchived_sha = commit("dormant without archive")

    # Tampered branch 2: archived G1 cleanly, but fencing_token regressed (10 -> 5)
    git("checkout", "-qb", "regressed-main", release_base_sha)
    assert proto.cmd_archive(tmp_path) == 0
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "halted", "fencing_token": 5}),
        encoding="utf-8",
    )
    regressed_sha = commit("archive with regressed fencing_token")

    def perform_sync_merge(target_ref: str, *, leave_release_json: bool = False) -> str:
        git("checkout", "-q", "dev/auto-dev")
        git("reset", "--hard", dev_release_sha)
        subprocess.run(["git", "merge", "--no-commit", "--no-ff", target_ref], cwd=tmp_path, capture_output=True)
        # Clear current dir then restore target_ref's exact .agents/current and .agents/lock.json
        for child in list((tmp_path / ".agents/current").rglob("*")):
            if child.is_file():
                child.unlink()
        git("checkout", target_ref, "--", ".agents/current", ".agents/lock.json")
        if leave_release_json:
            (tmp_path / ".agents/current/RELEASE.json").write_text(json.dumps(release_payload), encoding="utf-8")
        return commit(f"sync merge {target_ref}")

    # 1. Clean post-release archive sync merge PASSES verify_history
    clean_merge_sha = perform_sync_merge(main_archived_sha)
    assert proto.verify_history(tmp_path, release_base_sha, clean_merge_sha, require_reviewed_baseline=False) == []

    # 2. Half-synced merge leaving .agents/current/RELEASE.json behind is REJECTED
    half_sync_sha = perform_sync_merge(main_archived_sha, leave_release_json=True)
    errs_half = proto.verify_history(tmp_path, release_base_sha, half_sync_sha, require_reviewed_baseline=False)
    assert f"{half_sync_sha[:12]}: history: resolve divergent Goal state in a separate audited turn" in errs_half, errs_half

    # 3. Divergent merge where Goal was NOT archived under .agents/archive/<goal_id>/ is REJECTED
    unarchived_merge_sha = perform_sync_merge(unarchived_sha)
    errs_unarch = proto.verify_history(tmp_path, release_base_sha, unarchived_merge_sha, require_reviewed_baseline=False)
    assert f"{unarchived_merge_sha[:12]}: history: resolve divergent Goal state in a separate audited turn" in errs_unarch, errs_unarch

    # 4. Merge regressing fencing_token (10 -> 5) is REJECTED
    regressed_merge_sha = perform_sync_merge(regressed_sha)
    errs_reg = proto.verify_history(tmp_path, release_base_sha, regressed_merge_sha, require_reviewed_baseline=False)
    assert f"{regressed_merge_sha[:12]}: history: resolve divergent Goal state in a separate audited turn" in errs_reg, errs_reg


def test_init_goal_and_check_enforce_t998_before_t999_contract(tmp_path: Path) -> None:
    # contract: F3-C4
    """init-goal and check_invariants enforce T998 -> T999 ordering for auto-generated and explicit specs."""

    def make_dormant_repo(name: str) -> Path:
        repo = tmp_path / name
        repo.mkdir(parents=True, exist_ok=True)
        _write_min_repo(
            repo,
            lock_payload={"schema_version": 2, "status": "halted", "fencing_token": 1},
            tasks_yaml="goal_id: \"\"\ntasks: []\n",
            goal_md="# Dormant\n",
        )
        return repo

    base_clauses = [{"id": "G9-C1", "text": "Ordering invariant enforced"}]

    # 1. init-goal rejects explicit spec where T998 depends on T999 (direct)
    repo_direct = make_dormant_repo("reject_direct")
    spec_direct = repo_direct / "spec.json"
    spec_direct.write_text(
        json.dumps({
            "goal_id": "G9",
            "title": "Reject T998->T999",
            "clauses": base_clauses,
            "tasks": [
                {"id": "T010", "title": "Work", "clauses": ["G9-C1"], "verify_cmd": "true"},
                {"id": "T999", "title": "Release", "depends_on": ["T010"], "verify_cmd": "true"},
                {"id": "T998", "title": "Audit", "depends_on": ["T999"], "verify_cmd": "true"},
            ],
        }),
        encoding="utf-8",
    )
    assert proto.cmd_init_goal(repo_direct, from_json=spec_direct, acceptance_mode="bootstrap", unlock=True) == 1

    # 1b. init-goal rejects explicit spec where T998 depends on T999 (transitively)
    repo_trans = make_dormant_repo("reject_transitive")
    spec_trans = repo_trans / "spec.json"
    spec_trans.write_text(
        json.dumps({
            "goal_id": "G9",
            "title": "Reject transitive T998->T999",
            "clauses": base_clauses,
            "tasks": [
                {"id": "T010", "title": "Work", "clauses": ["G9-C1"], "verify_cmd": "true"},
                {"id": "T999", "title": "Release", "depends_on": ["T010"], "verify_cmd": "true"},
                {"id": "T020", "title": "Mid", "depends_on": ["T999"], "verify_cmd": "true"},
                {"id": "T998", "title": "Audit", "depends_on": ["T020"], "verify_cmd": "true"},
            ],
        }),
        encoding="utf-8",
    )
    assert proto.cmd_init_goal(repo_trans, from_json=spec_trans, acceptance_mode="bootstrap", unlock=True) == 1

    # 2. init-goal auto-wires T998 into T999.depends_on when explicit T999 omits T998
    repo_autowire = make_dormant_repo("autowire_t999")
    spec_autowire = repo_autowire / "spec.json"
    spec_autowire.write_text(
        json.dumps({
            "goal_id": "G9",
            "title": "Autowire T998 -> T999",
            "clauses": base_clauses,
            "tasks": [
                {"id": "T010", "title": "Work", "clauses": ["G9-C1"], "verify_cmd": "true"},
                {"id": "T999", "title": "Custom Release", "depends_on": ["T010"], "verify_cmd": "true"},
            ],
        }),
        encoding="utf-8",
    )
    assert proto.cmd_init_goal(repo_autowire, from_json=spec_autowire, acceptance_mode="bootstrap", unlock=True) == 0
    parsed = proto.parse_tasks_yaml((repo_autowire / ".agents/current/TASKS.yaml").read_text(encoding="utf-8"))
    by_id = {t["id"]: t for t in parsed["tasks"]}
    assert "T998" in by_id and "T999" in by_id
    assert by_id["T998"]["depends_on"] == ["T010"]
    assert "T998" in by_id["T999"]["depends_on"]
    assert proto.check_invariants(repo_autowire) == []

    # 3. proto.py check rejects TASKS.yaml where T999 does not depend on T998 or T998 depends on T999
    repo_check = make_dormant_repo("check_invariants_t998_t999")
    (repo_check / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "fencing_token": 2}), encoding="utf-8"
    )
    (repo_check / ".agents/current/TASKS.yaml").write_text(
        """goal_id: G9
tasks:
  - id: T010
    status: TODO
    depends_on: []
  - id: T998
    status: TODO
    depends_on: [T010]
  - id: T999
    status: TODO
    depends_on: [T010]
""",
        encoding="utf-8",
    )
    errs_missing = proto.check_invariants(repo_check)
    assert any("T999 must depend on T998" in e for e in errs_missing), errs_missing

    (repo_check / ".agents/current/TASKS.yaml").write_text(
        """goal_id: G9
tasks:
  - id: T010
    status: TODO
    depends_on: []
  - id: T999
    status: TODO
    depends_on: [T010]
  - id: T998
    status: TODO
    depends_on: [T999]
""",
        encoding="utf-8",
    )
    errs_inverted = proto.check_invariants(repo_check)
    assert any("T998 must not depend on T999" in e for e in errs_inverted), errs_inverted

    (repo_check / ".agents/current/TASKS.yaml").write_text(
        """goal_id: G9
tasks:
  - id: T010
    status: TODO
    depends_on: []
  - id: T998
    status: TODO
    depends_on: [T010]
  - id: T999
    status: TODO
    depends_on: [T998]
""",
        encoding="utf-8",
    )
    assert proto.check_invariants(repo_check) == []


# contract: F3-C2
def test_fetch_github_inputs_separates_issues_and_real_pr_reviews_contract(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """F3-C2 contract: _fetch_github_inputs skips PR entries in /issues and emits only real submitted PR reviews from /pulls/{n}/reviews."""
    monkeypatch.setattr(proto, "_parse_github_origin_slug", lambda _root: "acme/forge")

    endpoints_called: list[str] = []

    def fake_api_get(_root: Path, endpoint: str) -> tuple[Any | None, list[str]]:
        endpoints_called.append(endpoint)
        if endpoint == "repos/acme/forge/issues?state=open&per_page=30":
            return (
                [
                    {
                        "number": 10,
                        "title": "Real bug issue",
                        "body": "Crash on empty config",
                        "html_url": "https://github.com/acme/forge/issues/10",
                        "updated_at": "2026-12-10T01:00:00Z",
                    },
                    {
                        "number": 21,
                        "title": "PR entry returned by /issues",
                        "body": "Should NOT be emitted as pr_review",
                        "html_url": "https://github.com/acme/forge/pull/21",
                        "updated_at": "2026-12-10T01:05:00Z",
                        "pull_request": {"url": "https://api.github.com/repos/acme/forge/pulls/21"},
                    },
                ],
                [],
            )
        if endpoint == "repos/acme/forge/pulls?state=open&per_page=30":
            return (
                [
                    {
                        "number": 21,
                        "title": "Add writeback idempotency",
                        "html_url": "https://github.com/acme/forge/pull/21",
                        "updated_at": "2026-12-10T01:05:00Z",
                    }
                ],
                [],
            )
        if endpoint == "repos/acme/forge/pulls/21/reviews?per_page=30":
            return (
                [
                    {
                        "id": 9001,
                        "state": "CHANGES_REQUESTED",
                        "body": "Please scan remote comments before posting.",
                        "html_url": "https://github.com/acme/forge/pull/21#pullrequestreview-9001",
                        "submitted_at": "2026-12-10T01:10:00Z",
                    },
                    {
                        "id": 9002,
                        "state": "PENDING",
                        "body": "Draft review not yet submitted",
                        "html_url": "https://github.com/acme/forge/pull/21#pullrequestreview-9002",
                        "submitted_at": "",
                    },
                    {
                        "id": 9003,
                        "state": "APPROVED",
                        "body": "   ",
                        "html_url": "https://github.com/acme/forge/pull/21#pullrequestreview-9003",
                        "submitted_at": "2026-12-10T01:11:00Z",
                    },
                    {
                        "id": 9004,
                        "state": "COMMENTED",
                        "body": "",
                        "html_url": "https://github.com/acme/forge/pull/21#pullrequestreview-9004",
                        "submitted_at": "2026-12-10T01:12:00Z",
                    },
                ],
                [],
            )
        return None, [f"unexpected endpoint: {endpoint}"]

    monkeypatch.setattr(proto, "_github_api_get_json", fake_api_get)

    items, errors = proto._fetch_github_inputs(tmp_path)
    assert errors == []
    by_id = {it["source_id"]: it for it in items}

    # PR list entry from /issues must NEVER be emitted as pr_review or pr:...
    assert "pr:acme/forge#21" not in by_id
    # PENDING and empty APPROVED reviews must be skipped
    assert "pr_review:acme/forge#21:9002" not in by_id
    assert "pr_review:acme/forge#21:9003" not in by_id

    # Real issue + real submitted reviews (CHANGES_REQUESTED and COMMENTED) must be emitted
    assert set(by_id.keys()) == {
        "issue:acme/forge#10",
        "pr_review:acme/forge#21:9001",
        "pr_review:acme/forge#21:9004",
    }
    assert by_id["issue:acme/forge#10"]["source_type"] == "github_issue"
    assert by_id["pr_review:acme/forge#21:9001"]["source_type"] == "pr_review"
    assert by_id["pr_review:acme/forge#21:9001"]["source_ref"] == (
        "https://github.com/acme/forge/pull/21#pullrequestreview-9001"
    )
    assert by_id["pr_review:acme/forge#21:9001"]["updated_at"] == "2026-12-10T01:10:00Z"
    assert len(by_id["pr_review:acme/forge#21:9001"]["revision"]) == 16
    assert by_id["pr_review:acme/forge#21:9004"]["source_type"] == "pr_review"


# contract: F3-C2
def test_execute_writeback_github_crash_reconciliation_and_pr_review_target_contract(
    tmp_path: Path, monkeypatch: Any, capsys: Any
) -> None:
    """F3-C2 contract: GitHub writeback embeds forge-writeback-id marker, resolves pr_review targets, and reconciles remote comments without duplicate posts across simulated crash."""
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "completed",
            "owner": "",
            "task_id": "",
            "fencing_token": 14,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml="goal_id: F3\ntasks:\n  - id: T000\n    status: DONE\n",
    )
    (tmp_path / ".agents/config.json").write_text(
        json.dumps(
            {
                "project_policy": {
                    "mode": "bounded_continuous",
                    "authorization_ref": "auth-gh-wb",
                    "input_sources": {"writeback_sink": "github"},
                }
            }
        ),
        encoding="utf-8",
    )

    remote_comments: dict[str, list[dict[str, Any]]] = {}
    post_calls: list[list[str]] = []

    monkeypatch.setattr(proto.shutil, "which", lambda cmd: "/usr/bin/gh" if cmd == "gh" else None)

    def fake_api_get(_root: Path, endpoint: str) -> tuple[Any | None, list[str]]:
        return list(remote_comments.get(endpoint, [])), []

    def fake_run(cmd: list[str], **_kwargs: Any) -> Any:
        post_calls.append(list(cmd))
        assert cmd[:3] == ["gh", "issue", "comment"]
        num = cmd[3]
        repo_idx = cmd.index("--repo") + 1
        body_idx = cmd.index("--body") + 1
        slug = cmd[repo_idx]
        body = cmd[body_idx]
        ep = f"repos/{slug}/issues/{num}/comments?per_page=100"
        cid = 5000 + len(post_calls)
        remote_comments.setdefault(ep, []).append(
            {
                "id": cid,
                "body": body,
                "html_url": f"https://github.com/{slug}/issues/{num}#issuecomment-{cid}",
            }
        )
        return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(proto, "_github_api_get_json", fake_api_get)
    monkeypatch.setattr(proto.subprocess, "run", fake_run)

    # 1. First writeback using pr_review:{slug}#{num}:{review_id} source_id (no source_ref URL)
    rc1 = proto.cmd_execute_writeback(
        tmp_path,
        wb_id="wb-pr-rev-77",
        body="Addressed review feedback in F3.",
        sink="github",
        source_id="pr_review:acme/forge#77:9001",
        source_ref="",
        goal_id="F3",
        candidate="abc1234",
        delivery_state="released",
        as_json=True,
    )
    assert rc1 == 0
    out1 = json.loads(capsys.readouterr().out)
    assert out1["status"] == "completed"
    assert out1["reconciled_from_remote"] is False
    assert len(post_calls) == 1
    assert post_calls[0][3] == "77"
    assert post_calls[0][post_calls[0].index("--repo") + 1] == "acme/forge"
    posted_body = post_calls[0][post_calls[0].index("--body") + 1]
    assert "<!-- forge-writeback-id: wb-pr-rev-77 -->" in posted_body

    # 2. Simulate crash right after remote comment landed: reset local project-state.json back to pending
    pstate = proto.load_project_state(tmp_path)
    for item in pstate["pending_writebacks"]:
        if item["id"] == "wb-pr-rev-77":
            item["status"] = "pending"
    proto.save_project_state(tmp_path, pstate)

    # 3. Retry execute-writeback -> must detect marker on remote and reconcile without a 2nd post
    rc2 = proto.cmd_execute_writeback(
        tmp_path,
        wb_id="wb-pr-rev-77",
        body="Addressed review feedback in F3.",
        sink="github",
        as_json=True,
    )
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["status"] == "completed"
    assert out2["reconciled_from_remote"] is True
    assert out2["remote_comment_id"] == 5001
    assert out2["remote_comment_url"] == "https://github.com/acme/forge/issues/77#issuecomment-5001"
    assert len(post_calls) == 1  # ZERO duplicate remote posts

    reconciled_state = proto.load_project_state(tmp_path)
    wb_rec = next(x for x in reconciled_state["pending_writebacks"] if x["id"] == "wb-pr-rev-77")
    assert wb_rec["status"] == "completed"


# contract: F3-C2
def test_execute_writeback_jsonl_sink_crash_reconciliation_contract(
    tmp_path: Path, capsys: Any
) -> None:
    """F3-C2 contract: local JSONL sink scans existing lines for wb_id and reconciles without duplicate lines across simulated crash."""
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "completed",
            "owner": "",
            "task_id": "",
            "fencing_token": 15,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml="goal_id: F3\ntasks:\n  - id: T000\n    status: DONE\n",
    )
    sink_file = tmp_path / "out/writebacks.jsonl"
    (tmp_path / ".agents/config.json").write_text(
        json.dumps(
            {
                "project_policy": {
                    "mode": "bounded_continuous",
                    "authorization_ref": "auth-jsonl-wb",
                    "input_sources": {"writeback_sink": str(sink_file)},
                }
            }
        ),
        encoding="utf-8",
    )

    # 1. First execution writes 1 JSONL line
    rc1 = proto.cmd_execute_writeback(
        tmp_path,
        wb_id="wb-jsonl-88",
        body="Released F3 fix",
        source_id="issue:acme/forge#88",
        source_ref="https://github.com/acme/forge/issues/88",
        goal_id="F3",
        candidate="def5678",
        delivery_state="released",
        as_json=True,
    )
    assert rc1 == 0
    out1 = json.loads(capsys.readouterr().out)
    assert out1["status"] == "completed"
    assert out1["reconciled_from_sink"] is False
    assert len(sink_file.read_text(encoding="utf-8").splitlines()) == 1

    # 2. Simulate crash after sink append before project-state.json persisted: reset local state to pending
    pstate = proto.load_project_state(tmp_path)
    for item in pstate["pending_writebacks"]:
        if item["id"] == "wb-jsonl-88":
            item["status"] = "pending"
    proto.save_project_state(tmp_path, pstate)

    # 3. Retry -> reconciles from sink with reconciled_from_sink=True and ZERO duplicate lines
    rc2 = proto.cmd_execute_writeback(
        tmp_path,
        wb_id="wb-jsonl-88",
        body="Released F3 fix",
        as_json=True,
    )
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["status"] == "completed"
    assert out2["reconciled_from_sink"] is True
    lines = [ln for ln in sink_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 1
    reconciled_state = proto.load_project_state(tmp_path)
    wb_rec = next(x for x in reconciled_state["pending_writebacks"] if x["id"] == "wb-jsonl-88")
    assert wb_rec["status"] == "completed"


# contract: F3-C3
def test_detect_pre_claim_anomaly_surfaces_in_dispatch_and_status_contract(
    tmp_path: Path, capsys: Any
) -> None:
    """F3-C3 contract: detect_pre_claim_anomaly, build_dispatch_plan, and cmd_status surface uncommitted .agents/lock.json pre-claim anomalies."""
    _init_git_repo(tmp_path)
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "unlocked",
            "owner": "",
            "task_id": "",
            "fencing_token": 7,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml=(
            "goal_id: F3\n"
            "tasks:\n"
            "  - id: T101\n"
            "    milestone: F3\n"
            "    title: Implement feature\n"
            "    status: TODO\n"
            "    depends_on: []\n"
            "    fail_count: 0\n"
            "    review_rounds: 0\n"
        ),
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)

    # 1. Clean repo -> no anomaly
    clean = proto.detect_pre_claim_anomaly(tmp_path)
    assert clean == {
        "lock_dirty": False,
        "product_dirty": False,
        "dirty_files": [],
        "has_anomaly": False,
        "safe_auto_recoverable": False,
    }

    # 2. Mutate .agents/lock.json (simulating a pre-claim crash before commit/push)
    lock_file = tmp_path / ".agents/lock.json"
    dirty_lock = json.loads(lock_file.read_text(encoding="utf-8"))
    dirty_lock["status"] = "locked"
    dirty_lock["owner"] = "crashed-subagent"
    dirty_lock["task_id"] = "T101"
    dirty_lock["fencing_token"] = 8
    lock_file.write_text(json.dumps(dirty_lock, indent=2) + "\n", encoding="utf-8")

    anomaly = proto.detect_pre_claim_anomaly(tmp_path)
    assert anomaly["lock_dirty"] is True
    assert anomaly["product_dirty"] is False
    assert anomaly["dirty_files"] == [".agents/lock.json"]
    assert anomaly["has_anomaly"] is True
    assert anomaly["safe_auto_recoverable"] is True

    # 3. build_dispatch_plan surfaces pre_claim_anomaly
    plan = proto.build_dispatch_plan(
        tmp_path, owner="coord", capabilities=set(), allow_any_branch=True
    )
    assert plan["pre_claim_anomaly"] == anomaly

    # 4. cmd_status surfaces pre_claim_anomaly in both JSON and text diagnostic output
    assert proto.main(["--repo-root", str(tmp_path), "status", "--json"]) == 0
    status_json = json.loads(capsys.readouterr().out)
    assert status_json["pre_claim_anomaly"] == anomaly

    assert proto.main(["--repo-root", str(tmp_path), "status"]) == 0
    status_text = capsys.readouterr().out
    assert "pre_claim_anomaly=true" in status_text
    assert "recover-preclaim" in status_text


# contract: F3-C3
def test_recover_preclaim_restores_lock_only_when_clean_of_product_edits_contract(
    tmp_path: Path, capsys: Any
) -> None:
    """F3-C3 contract: proto.py recover-preclaim returns recovered=False when clean, and safely restores unstaged or staged .agents/lock.json when no product files are dirty."""
    _init_git_repo(tmp_path)
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "unlocked",
            "owner": "",
            "task_id": "",
            "fencing_token": 10,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml="goal_id: F3\ntasks:\n  - id: T101\n    status: TODO\n",
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)

    lock_file = tmp_path / ".agents/lock.json"
    original_lock_text = lock_file.read_text(encoding="utf-8")

    # 1. Clean worktree -> exit 0, recovered=False
    rc_clean = proto.main(["--repo-root", str(tmp_path), "recover-preclaim", "--json"])
    assert rc_clean == 0
    out_clean = json.loads(capsys.readouterr().out)
    assert out_clean["recovered"] is False
    assert out_clean["status"] == "clean"

    # 2. Unstaged dirty .agents/lock.json -> exit 0, recovered=True, restored to HEAD
    lock_file.write_text('{"status": "locked", "fencing_token": 11}\n', encoding="utf-8")
    rc_rec1 = proto.main(["--repo-root", str(tmp_path), "recover-preclaim", "--json"])
    assert rc_rec1 == 0
    out_rec1 = json.loads(capsys.readouterr().out)
    assert out_rec1["recovered"] is True
    assert out_rec1["status"] == "recovered"
    assert lock_file.read_text(encoding="utf-8") == original_lock_text
    assert proto.detect_pre_claim_anomaly(tmp_path)["dirty_files"] == []

    # 3. Staged dirty .agents/lock.json -> exit 0, recovered=True, both index and worktree clean
    lock_file.write_text('{"status": "locked", "fencing_token": 12}\n', encoding="utf-8")
    subprocess.run(["git", "add", ".agents/lock.json"], cwd=tmp_path, check=True)
    rc_rec2 = proto.main(["--repo-root", str(tmp_path), "recover-preclaim", "--json"])
    assert rc_rec2 == 0
    out_rec2 = json.loads(capsys.readouterr().out)
    assert out_rec2["recovered"] is True
    assert lock_file.read_text(encoding="utf-8") == original_lock_text
    assert proto.detect_pre_claim_anomaly(tmp_path)["dirty_files"] == []


# contract: F3-C3
def test_recover_preclaim_refuses_when_product_files_dirty_contract(
    tmp_path: Path, capsys: Any
) -> None:
    """F3-C3 contract: proto.py recover-preclaim refuses (exit 1) when an uncommitted product file exists alongside dirty .agents/lock.json, leaving the product file untouched."""
    _init_git_repo(tmp_path)
    _write_min_repo(
        tmp_path,
        lock_payload={
            "schema_version": 2,
            "status": "unlocked",
            "owner": "",
            "task_id": "",
            "fencing_token": 20,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        },
        tasks_yaml="goal_id: F3\ntasks:\n  - id: T101\n    status: TODO\n",
    )
    app_file = tmp_path / "src/app.py"
    app_file.parent.mkdir(parents=True, exist_ok=True)
    app_file.write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)

    # Dirty both .agents/lock.json and tracked product file + untracked file
    lock_file = tmp_path / ".agents/lock.json"
    dirty_lock_text = '{"status": "locked", "fencing_token": 21}\n'
    lock_file.write_text(dirty_lock_text, encoding="utf-8")
    app_file.write_text("VALUE = 2  # uncommitted work\n", encoding="utf-8")
    untracked_file = tmp_path / "src/new_helper.py"
    untracked_file.write_text("def helper(): return 42\n", encoding="utf-8")

    anomaly = proto.detect_pre_claim_anomaly(tmp_path)
    assert anomaly["lock_dirty"] is True
    assert anomaly["product_dirty"] is True
    assert anomaly["has_anomaly"] is True
    assert anomaly["safe_auto_recoverable"] is False
    assert ".agents/lock.json" in anomaly["dirty_files"]
    assert "src/app.py" in anomaly["dirty_files"]

    rc = proto.main(["--repo-root", str(tmp_path), "recover-preclaim", "--json"])
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["recovered"] is False
    assert out["status"] == "refused"
    assert "src/app.py" in out["dirty_files"]
    assert ".agents/lock.json" in out["dirty_files"]

    # Zero uncommitted product edits discarded, and lock also untouched on refusal
    assert app_file.read_text(encoding="utf-8") == "VALUE = 2  # uncommitted work\n"
    assert untracked_file.read_text(encoding="utf-8") == "def helper(): return 42\n"
    assert lock_file.read_text(encoding="utf-8") == dirty_lock_text


# contract: F3-C3
def test_runtime_docs_codify_preclaim_recovery_staged_persistence_and_sync_merge_contract() -> None:
    """F3-C3 contract: runtime docs codify pre_claim_anomaly / recover-preclaim, staged persistence, legal post-release sync merge, and T998 -> T999 ordering."""
    for rel in (
        "runtime/skills/autodev-protocol/SKILL.md",
        "runtime/PROTOCOL.md",
        "runtime/TEMPLATES.md",
        "runtime/adapters/gemini-task-sandbox.md",
    ):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "pre_claim_anomaly" in text, f"Missing pre_claim_anomaly in {rel}"
        assert "recover-preclaim" in text, f"Missing recover-preclaim in {rel}"
        assert "T998" in text and "T999" in text, f"Missing T998/T999 ordering in {rel}"
        assert "halted" in text, f"Missing halted sync guidance in {rel}"
