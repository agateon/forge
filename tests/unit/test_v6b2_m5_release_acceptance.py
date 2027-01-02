# contract: V6B2-C5
"""Contract tests for Goal V6B2 / T105 (M5 real self-bootstrap acceptance, quality targets, beta.2 pre-release)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shlex
import subprocess
import sys
import tarfile
import tomllib
from datetime import datetime
from pathlib import Path
from statistics import median

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
for _path in (str(SRC_DIR), str(RUNTIME_SCRIPTS)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import proto  # noqa: E402
from forge_lib import fsm_ops, verify_binding  # noqa: E402

RESEARCH_DOC = REPO_ROOT / "docs" / "research" / "v0.6-beta2-self-bootstrap-acceptance.md"
QUALITY_TARGETS_SCRIPT = REPO_ROOT / "scripts" / "quality_targets.py"
QUALITY_TARGETS_BASELINE = REPO_ROOT / "docs" / "research" / "v0.6-beta2-quality-targets.json"

IMPL_OWNER = "impl-node-1"
REVIEW_OWNER = "reviewer-2"
T998_OWNER = "t998-node"
T999_OWNER = "t999-node"
W531_REUSE_BINDING_FIELDS = (
    "verify_cmd_digest",
    "verification_input_digest",
    "input_digest",
    "scope_digest",
    "scope_paths",
    "claimed_goal_revision",
)


@pytest.fixture(autouse=True)
def _clean_forge_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith("FORGE_"):
            monkeypatch.delenv(key, raising=False)


def _env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("FORGE_") and k != "BASH_ENV"}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if extra:
        env.update(extra)
    return env


def _run(cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, env=env or _env(), capture_output=True, text=True, check=False)


def _run_cli(
    invocation_log: list[tuple[list[str], int, str]],
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    proc = _run(cmd, cwd=cwd, env=env)
    invocation_log.append((list(cmd), proc.returncode, proc.stdout + proc.stderr))
    assert proc.returncode == 0, f"command failed ({proc.returncode}): {' '.join(cmd)}\n{proc.stdout}\n{proc.stderr}"
    return proc


def _assert_clean_invocations(
    invocation_log: list[tuple[list[str], int, str]],
    label: str,
) -> None:
    assert invocation_log, f"{label}: expected real CLI invocations"
    failed = [(cmd, rc, out[:500]) for cmd, rc, out in invocation_log if rc != 0]
    assert failed == [], f"{label}: command-argument trial-and-error detected: {failed}"
    help_calls = [
        cmd
        for cmd, _, _ in invocation_log
        if any(arg == "-h" or arg == "--help" or arg.startswith("--help-") for arg in cmd)
    ]
    assert help_calls == [], f"{label}: help/usage retries detected: {help_calls}"


def _json_output(proc: subprocess.CompletedProcess[str]) -> dict:
    text = proc.stdout.strip()
    assert text, f"expected JSON output, got empty stdout; stderr={proc.stderr}"
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        assert start >= 0, f"expected JSON object in stdout: {text[:500]}"
        doc = json.loads(text[start:])
    assert isinstance(doc, dict), f"expected JSON object, got {type(doc).__name__}"
    return doc


def _git(repo: Path, *args: str) -> str:
    proc = _run(["git", "-C", str(repo), *args], cwd=repo)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout.strip()


def _init_host(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", "dev/auto-dev")
    _git(path, "config", "user.name", "Forge Test")
    _git(path, "config", "user.email", "test@example.com")
    (path / "README.md").write_text("# Acceptance Host\n", encoding="utf-8")
    _git(path, "add", "README.md")
    _git(path, "commit", "-q", "-m", "init")


def _goal_spec(
    path: Path,
    *,
    goal_id: str,
    obligation_id: str,
    module_name: str,
    function_name: str,
    summary: str,
) -> Path:
    path.write_text(
        json.dumps(
            {
                "goal_id": goal_id,
                "title": f"{goal_id} Self-Bootstrap Acceptance Goal",
                "summary": summary,
                "authority_refs": ["README.md"],
                "clauses": [
                    {
                        "id": obligation_id,
                        "text": f"{function_name} satisfies the contract and is proven by a real product test",
                    }
                ],
                "tasks": [
                    {
                        "id": "T101",
                        "title": f"Implement {function_name} and deterministic product verification",
                        "clauses": [obligation_id],
                        "write_scope": [f"{module_name}.py", "verify.py", f"test_{module_name}.py"],
                        "verify_cmd": f"{sys.executable} verify.py",
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return path


def _thin_forge_shim(shim_dir: Path) -> Path:
    shim_dir.mkdir(parents=True, exist_ok=True)
    shim = shim_dir / "forge"
    shim.write_text(
        f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -m agateon_forge \"$@\"\n",
        encoding="utf-8",
    )
    shim.chmod(0o755)
    return shim


def _verify_runner(test_module: str) -> str:
    return (
        "from pathlib import Path\n"
        "import unittest\n"
        f"suite = unittest.defaultTestLoader.loadTestsFromName({test_module!r})\n"
        "result = unittest.TextTestRunner(verbosity=1).run(suite)\n"
        "trace = Path('.tmp/verify-executions.log')\n"
        "trace.parent.mkdir(parents=True, exist_ok=True)\n"
        "with trace.open('a', encoding='utf-8') as handle:\n"
        "    handle.write('verify.py executed\\n')\n"
        "raise SystemExit(0 if result.wasSuccessful() else 1)\n"
    )


def _task_map(goal_dir: Path) -> dict[str, dict]:
    parsed = proto.parse_tasks_yaml((goal_dir / "TASKS.yaml").read_text(encoding="utf-8"))
    return {str(task["id"]): task for task in parsed.get("tasks", [])}


def _assert_statuses(goal_dir: Path, expected: dict[str, str]) -> None:
    actual = {task_id: str(task.get("status") or "") for task_id, task in _task_map(goal_dir).items()}
    assert actual == expected, f"unexpected task states in {goal_dir}: {actual} != {expected}"


def _write_worker_result(host: Path, document: dict) -> Path:
    result_path = host / ".tmp" / "worker-result.json"
    result_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return result_path


def _begin_slice(
    proto_call,
    host: Path,
    *,
    owner: str,
    task_id: str,
    mode: str,
    epoch: int,
    driver_commits: list[str],
) -> dict:
    doc = _json_output(proto_call("driver-begin", "--owner", owner, "--json"))
    assert doc.get("ok") is True
    assert doc.get("action") == "DISPATCH"
    assert doc.get("decision") == "CLAIM"
    assert doc.get("task_id") == task_id
    assert doc.get("mode") == mode
    assert doc.get("owner") == owner
    assert doc.get("epoch") == epoch
    head = _git(host, "rev-parse", "HEAD")
    assert doc.get("base_sha") == head
    assert doc.get("commit_sha") == head
    template = doc.get("result_template")
    assert isinstance(template, dict)
    assert template.get("task_id") == task_id
    assert template.get("owner") == owner
    assert template.get("epoch") == epoch
    assert template.get("base_sha") == head
    assert isinstance(template.get("goal_revision"), int) and template["goal_revision"] > 0
    assert _git(host, "log", "-1", "--format=%s") == (
        f"chore: lock {owner} claim {task_id} {mode.lower()} epoch {epoch}"
    )
    assert _git(host, "status", "--porcelain", "--untracked-files=no") == ""
    driver_commits.append(head)
    return doc


def _settle_slice(
    proto_call,
    host: Path,
    begin_doc: dict,
    payload: dict,
    driver_commits: list[str],
) -> dict:
    result_doc = dict(begin_doc["result_template"])
    result_doc.update(payload)
    result_path = _write_worker_result(host, result_doc)
    proc = proto_call(
        "driver-settle",
        "--result-file",
        str(result_path),
        "--owner",
        begin_doc["owner"],
        "--expected-epoch",
        str(begin_doc["epoch"]),
        "--base-sha",
        begin_doc["base_sha"],
        "--json",
    )
    settled = _json_output(proc)
    assert settled.get("ok") is True
    assert settled.get("task_id") == begin_doc["task_id"]
    assert settled.get("owner") == begin_doc["owner"]
    assert settled.get("epoch") == begin_doc["epoch"]
    assert settled.get("delivery_type") == result_doc["delivery_type"]
    assert settled.get("verdict") == result_doc["verdict"]
    assert settled.get("effective_verdict") == result_doc["verdict"]
    assert settled.get("blocking") is False
    assert settled.get("unlocked") is True
    commit_sha = str(settled.get("commit_sha") or "")
    assert len(commit_sha) == 40
    assert commit_sha == _git(host, "rev-parse", "HEAD")
    assert _git(host, "status", "--porcelain", "--untracked-files=no") == ""
    driver_commits.append(commit_sha)
    return settled


def _verify_execution_count(host: Path) -> int:
    trace = host / ".tmp" / "verify-executions.log"
    return len(trace.read_text(encoding="utf-8").splitlines()) if trace.is_file() else 0


def _execute_full_lifecycle(
    *,
    proto_call,
    host: Path,
    goal_id: str,
    obligation_id: str,
    test_case: str,
    product_files: dict[str, str],
) -> None:
    goal_dir = host / ".agents" / "goals" / goal_id
    archive_dir = host / ".agents" / "archive" / goal_id
    goal_rel = f".agents/goals/{goal_id}"
    initial_statuses = {"T000": "TODO", "T101": "TODO", "T998": "TODO", "T999": "TODO"}
    _assert_statuses(goal_dir, initial_statuses)
    lifecycle_start = _git(host, "rev-parse", "HEAD")
    driver_commits: list[str] = []

    begin_000 = _begin_slice(
        proto_call, host, owner=IMPL_OWNER, task_id="T000", mode="IMPLEMENT", epoch=1, driver_commits=driver_commits
    )
    _assert_statuses(goal_dir, initial_statuses)
    _settle_slice(
        proto_call, host, begin_000, {"summary": "baseline checks pass"}, driver_commits
    )
    after_000 = {**initial_statuses, "T000": "DONE"}
    _assert_statuses(goal_dir, after_000)

    begin_101_impl = _begin_slice(
        proto_call, host, owner=IMPL_OWNER, task_id="T101", mode="IMPLEMENT", epoch=2, driver_commits=driver_commits
    )
    _assert_statuses(goal_dir, after_000)
    for rel, content in product_files.items():
        product_path = host / rel
        product_path.parent.mkdir(parents=True, exist_ok=True)
        product_path.write_text(content, encoding="utf-8")
    verify_receipt_proc = proto_call("run-verify", "--task-id", "T101", "--json")
    verify_receipt_proc_doc = _json_output(verify_receipt_proc)
    receipt_path = goal_dir / "evidence" / "verify-T101.json"
    initial_receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert verify_receipt_proc_doc["exit_code"] == 0
    assert verify_receipt_proc_doc["receipt_sha256"] == initial_receipt["receipt_sha256"]
    assert initial_receipt["candidate_sha"] == begin_101_impl["base_sha"]
    assert initial_receipt["claimed_goal_revision"] == begin_101_impl["result_template"]["goal_revision"]
    for field in W531_REUSE_BINDING_FIELDS:
        assert initial_receipt.get(field) not in (None, "", []), f"missing W531 binding field {field}"
    initial_binding = {field: initial_receipt[field] for field in W531_REUSE_BINDING_FIELDS}
    executed_at = str(initial_receipt["executed_at"])
    assert _verify_execution_count(host) == 1

    _settle_slice(
        proto_call,
        host,
        begin_101_impl,
        {"summary": f"implemented {test_case} with real verify.py PASS"},
        driver_commits,
    )
    after_101_impl = {**after_000, "T101": "IN_REVIEW"}
    _assert_statuses(goal_dir, after_101_impl)
    receipt_after_impl = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert _verify_execution_count(host) == 1, "implement settlement must reuse unchanged run-verify receipt"
    assert receipt_after_impl["executed_at"] == executed_at
    assert receipt_after_impl.get("reused_same_task") is True
    assert receipt_after_impl.get("reused_by") == IMPL_OWNER
    assert receipt_after_impl.get("reused_fencing_token") == 2
    assert receipt_after_impl["candidate_sha"] == begin_101_impl["base_sha"]
    assert receipt_after_impl["reused_from_receipt_sha256"] == initial_receipt["receipt_sha256"]
    assert {field: receipt_after_impl[field] for field in W531_REUSE_BINDING_FIELDS} == initial_binding

    begin_review = _begin_slice(
        proto_call, host, owner=REVIEW_OWNER, task_id="T101", mode="REVIEW", epoch=3, driver_commits=driver_commits
    )
    _assert_statuses(goal_dir, after_101_impl)
    review_settle = _settle_slice(
        proto_call,
        host,
        begin_review,
        {
            "delivery_type": "review",
            "verdict": "APPROVE",
            "required_obligations_passed": True,
            "findings": [],
            "summary": "independent review passed",
            "isolation_mode": "independent_session",
            "worker_session_id": "reviewer-2-session",
        },
        driver_commits,
    )
    assert review_settle["effective_verdict"] == "APPROVE"
    after_review = {**after_101_impl, "T101": "DONE"}
    _assert_statuses(goal_dir, after_review)
    receipt_after_review = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert _verify_execution_count(host) == 1, "independent review settlement must not rerun unchanged verify_cmd"
    assert receipt_after_review["executed_at"] == executed_at
    assert receipt_after_review.get("reused_same_task") is True
    assert receipt_after_review.get("reused_by") == REVIEW_OWNER
    assert receipt_after_review.get("reused_fencing_token") == 3
    assert receipt_after_review["candidate_sha"] == begin_review["base_sha"]
    assert receipt_after_review["original_candidate_sha"] == initial_receipt["candidate_sha"]
    assert receipt_after_review["reused_from_receipt_sha256"] == initial_receipt["receipt_sha256"]
    assert {field: receipt_after_review[field] for field in W531_REUSE_BINDING_FIELDS} == initial_binding
    assert IMPL_OWNER != REVIEW_OWNER

    begin_998 = _begin_slice(
        proto_call, host, owner=T998_OWNER, task_id="T998", mode="IMPLEMENT", epoch=4, driver_commits=driver_commits
    )
    _assert_statuses(goal_dir, after_review)
    _settle_slice(
        proto_call,
        host,
        begin_998,
        {
            "summary": "zero gaps; convergence audit and hygiene passed",
            "isolation_mode": "fresh_subprocess",
            "worker_session_id": "t998-session",
        },
        driver_commits,
    )
    after_998 = {**after_review, "T998": "DONE"}
    _assert_statuses(goal_dir, after_998)
    receipt_998 = json.loads((goal_dir / "evidence" / "verify-T998.json").read_text(encoding="utf-8"))
    assert receipt_998["exit_code"] == 0
    assert "verify.py" in receipt_998["verify_cmd"]
    assert "--strict-contracts" in receipt_998["verify_cmd"]
    # T998 convergence executes product verification once alongside hygiene (not a review/settlement rerun).
    assert _verify_execution_count(host) == 2

    begin_999 = _begin_slice(
        proto_call, host, owner=T999_OWNER, task_id="T999", mode="IMPLEMENT", epoch=5, driver_commits=driver_commits
    )
    _assert_statuses(goal_dir, after_998)
    receipt_rel = f"{goal_rel}/evidence/verify-T101.json"
    receipt_doc = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert receipt_doc["exit_code"] == 0 and "OK" in str(receipt_doc.get("stderr_tail") or "")
    assert receipt_doc.get("reused_by") == REVIEW_OWNER and receipt_doc.get("reused_same_task") is True
    artifact_rel = f"{goal_rel}/evidence/acceptance-{obligation_id}.json"
    artifact_path = host / artifact_rel
    artifact_doc = {
        "schema_version": 1,
        "goal_id": goal_id,
        "obligation_id": obligation_id,
        "candidate_sha": begin_999["base_sha"],
        "execution": "OBSERVED",
        "verdict": "PASS",
        "entrypoint": receipt_doc["verify_cmd"],
        "observation": (
            f"Real {receipt_doc['verify_cmd']} ran {test_case} with exit=0; "
            "verify receipt reused across implement/review settlement without rerun"
        ),
        "verify_receipt": receipt_rel,
        "verify_receipt_sha256": hashlib.sha256(receipt_path.read_bytes()).hexdigest(),
        "producer": IMPL_OWNER,
        "reviewer": REVIEW_OWNER,
    }
    artifact_path.write_text(json.dumps(artifact_doc, indent=2) + "\n", encoding="utf-8")
    artifact_sha = hashlib.sha256(artifact_path.read_bytes()).hexdigest()
    _settle_slice(
        proto_call,
        host,
        begin_999,
        {
            "delivery_type": "accept",
            "verdict": "PASS",
            "required_obligations_passed": True,
            "evidence_refs": [artifact_rel],
            "release_obligations": {
                obligation_id: {
                    "execution": "OBSERVED",
                    "verdict": "PASS",
                    "environment": "TARGET",
                    "entrypoint": receipt_doc["verify_cmd"],
                    "observation": (
                        f"Real {receipt_doc['verify_cmd']} ran {test_case} with PASS; "
                        "verify receipt reused across implement/review settlement without rerun"
                    ),
                    "producer": IMPL_OWNER,
                    "verifier": T999_OWNER,
                    "artifact": artifact_rel,
                    "sha256": artifact_sha,
                    "candidate_sha": begin_999["base_sha"],
                    "supporting_artifacts": [receipt_rel],
                }
            },
            "summary": "T999 release candidate validation PASS",
            "isolation_mode": "independent_session",
            "worker_session_id": "t999-session",
        },
        driver_commits,
    )
    after_999 = {**after_998, "T999": "DONE"}
    _assert_statuses(goal_dir, after_999)
    assert _verify_execution_count(host) == 2, "T999 release gate must not rerun product verification"
    receipt_999 = json.loads((goal_dir / "evidence" / "verify-T999.json").read_text(encoding="utf-8"))
    assert receipt_999["exit_code"] == 0
    assert "check" in receipt_999["verify_cmd"] and "--require-release" in receipt_999["verify_cmd"]
    release_path = goal_dir / "RELEASE.json"
    release_doc = json.loads(release_path.read_text(encoding="utf-8"))
    assert release_doc["goal_id"] == goal_id
    assert release_doc["candidate"] == begin_999["base_sha"]
    assert release_doc["verifier_node"] == T999_OWNER
    assert release_doc["verdict"] == "PASS"
    result = release_doc["results"][obligation_id]
    assert result["execution"] == "OBSERVED" and result["verdict"] == "PASS" and result["environment"] == "TARGET"
    assert result["candidate_sha"] == begin_999["base_sha"]
    assert result["entrypoint"] == receipt_doc["verify_cmd"]
    assert result["producer"] == IMPL_OWNER and result["verifier"] == T999_OWNER
    assert result["artifact"] == artifact_rel and result["sha256"] == artifact_sha
    assert result["supporting_artifacts"] == [receipt_rel]
    coord_before_archive = json.loads((host / ".agents" / "coordination.json").read_text(encoding="utf-8"))
    assert coord_before_archive["active_goals"][goal_id]["status"] == "ACCEPTED"
    assert coord_before_archive["fencing_token"] == 5

    progress_entries = [
        json.loads(line)
        for line in (goal_dir / "PROGRESS.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(progress_entries) == 6
    assert progress_entries[0]["node"] == "init-goal" and progress_entries[0]["action"] == "bootstrap"
    events = progress_entries[1:]
    assert [(event["task_id"], event["action"], event["node"]) for event in events] == [
        ("T000", "implement", IMPL_OWNER),
        ("T101", "implement", IMPL_OWNER),
        ("T101", "review_pass", REVIEW_OWNER),
        ("T998", "implement", T998_OWNER),
        ("T999", "implement", T999_OWNER),
    ]
    assert events[1]["node"] != events[2]["node"]
    assert events[2]["isolation_mode"] == "independent_session"
    assert events[2]["worker_session_id"] == "reviewer-2-session"
    assert events[2]["review_grading"]["verdict"] == "PASS"
    assert events[2]["review_grading"]["required_obligations_passed"] is True
    assert events[3]["single_pass_independent"] is True
    assert events[3]["isolation_mode"] == "fresh_subprocess"
    assert events[4]["single_pass_independent"] is True
    assert events[4]["isolation_mode"] == "independent_session"
    assert all(event["verify_exit"] == 0 for event in events)

    release_bytes = release_path.read_bytes()
    archive_doc = _json_output(proto_call("archive", "--goal-id", goal_id, "--json"))
    assert archive_doc.get("ok") is True and archive_doc.get("command") == "archive"
    assert f"Archived {goal_id}" in str(archive_doc.get("output") or "")
    assert not goal_dir.exists() and archive_dir.is_dir()
    _assert_statuses(archive_dir, after_999)
    assert (archive_dir / "RELEASE.json").read_bytes() == release_bytes
    coord_after_archive = json.loads((host / ".agents" / "coordination.json").read_text(encoding="utf-8"))
    assert goal_id not in coord_after_archive["active_goals"]
    assert coord_after_archive["fencing_token"] == 5
    archived_receipt = json.loads((archive_dir / "evidence" / "verify-T101.json").read_text(encoding="utf-8"))
    assert archived_receipt.get("reused_same_task") is True and archived_receipt.get("reused_by") == REVIEW_OWNER

    commits = _git(host, "log", "--reverse", "--format=%H", f"{lifecycle_start}..HEAD").splitlines()
    assert commits == driver_commits and len(commits) == 10
    subjects = _git(host, "log", "--reverse", "--format=%s", f"{lifecycle_start}..HEAD").splitlines()
    assert subjects == [
        f"chore: lock {IMPL_OWNER} claim T000 implement epoch 1",
        "forge(implement): T000 [epoch=1] (DONE)",
        f"chore: lock {IMPL_OWNER} claim T101 implement epoch 2",
        "forge(implement): T101 [epoch=2] (DONE)",
        f"chore: lock {REVIEW_OWNER} claim T101 review epoch 3",
        "forge(review): T101 [epoch=3] (APPROVE)",
        f"chore: lock {T998_OWNER} claim T998 implement epoch 4",
        "forge(implement): T998 [epoch=4] (DONE)",
        f"chore: lock {T999_OWNER} claim T999 implement epoch 5",
        "forge(accept): T999 [epoch=5] (PASS)",
    ]
    status_proc = _run(["git", "-C", str(host), "status", "--porcelain", "--untracked-files=no"], cwd=host)
    assert status_proc.returncode == 0
    for line in status_proc.stdout.splitlines():
        changed = line[3:].strip().strip('"')
        assert changed == ".agents/coordination.json" or changed.startswith(f"{goal_rel}/"), f"unexpected dirty path: {line}"
    untracked = _git(host, "ls-files", "--others", "--exclude-standard").splitlines()
    assert all(path.startswith(f".agents/archive/{goal_id}/") or path.startswith(".tmp/") for path in untracked)


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c5_real_thin_repo_self_bootstrap_zero_manual_ledger_edits(tmp_path: Path) -> None:
    # contract: V6B2-C5
    repo = tmp_path / "thin_host"
    _init_host(repo)
    shim_dir = tmp_path / "bin"
    forge_shim = _thin_forge_shim(shim_dir)
    cli_env = _env({"PYTHONPATH": str(SRC_DIR), "PATH": f"{shim_dir}{os.pathsep}{os.environ.get('PATH', '')}"})
    invocation_log: list[tuple[list[str], int, str]] = []

    def forge_cli(*args: str) -> subprocess.CompletedProcess[str]:
        return _run_cli(
            invocation_log,
            [str(forge_shim), "--repo-root", str(repo), *args],
            cwd=REPO_ROOT,
            env=cli_env,
        )

    install = forge_cli("install", "--json")
    install_doc = _json_output(install)
    assert install_doc["ok"] is True
    assert install_doc["install_mode"] == "thin"
    assert install_doc["installed_assets_count"] == 0
    assert not (repo / ".agents" / "scripts").exists()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "chore: install Forge thin runtime")
    assert _git(repo, "status", "--porcelain", "--untracked-files=no") == ""

    coord_path = repo / ".agents" / "coordination.json"
    assert coord_path.is_file()
    before_bytes = coord_path.read_bytes()

    boot1 = forge_cli("bootstrap", "--json")
    boot2 = forge_cli("bootstrap", "--json")
    boot1_doc = _json_output(boot1)
    boot2_doc = _json_output(boot2)
    assert boot1_doc["ok"] is True and boot2_doc["ok"] is True
    assert boot2_doc["idempotent_replay"] is True
    assert coord_path.read_bytes() == before_bytes, "bootstrap replay must leave the authoritative ledger byte-identical"

    spec = _goal_spec(
        tmp_path / "goal_spec.json",
        goal_id="G1",
        obligation_id="G1-C1",
        module_name="app",
        function_name="add(a, b)",
        summary="Thin-Repo self-bootstrap acceptance",
    )
    init = forge_cli(
        "proto", "init-goal", "--from-json", str(spec), "--acceptance-mode", "bootstrap", "--unlock", "--json"
    )
    assert (repo / ".agents" / "goals" / "G1" / "TASKS.yaml").is_file()
    assert (repo / ".agents" / "goals" / "G1" / "PROGRESS.jsonl").is_file()
    coord = json.loads(coord_path.read_text(encoding="utf-8"))
    assert "G1" in coord["active_goals"]
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "chore: initialize Goal G1")
    assert _git(repo, "status", "--porcelain", "--untracked-files=no") == ""

    _execute_full_lifecycle(
        proto_call=lambda *args: forge_cli("proto", *args),
        host=repo,
        goal_id="G1",
        obligation_id="G1-C1",
        test_case="test_app.AddContractTest",
        product_files={
            "app.py": "def add(a, b):\n    return a + b\n",
            "test_app.py": (
                "# contract: G1-C1\n"
                "import unittest\n"
                "import app\n\n"
                "class AddContractTest(unittest.TestCase):\n"
                "    def test_add(self):\n"
                "        self.assertEqual(app.add(2, 3), 5)\n"
                "        self.assertEqual(app.add(-1, 1), 0)\n\n"
                "if __name__ == '__main__':\n"
                "    unittest.main()\n"
            ),
            "verify.py": _verify_runner("test_app"),
        },
    )
    _assert_clean_invocations(invocation_log, "Thin-Repo")


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c5_real_vendored_offline_self_bootstrap(tmp_path: Path) -> None:
    # contract: V6B2-C5
    dist = tmp_path / "dist"
    invocation_log: list[tuple[list[str], int, str]] = []
    build = _run_cli(
        invocation_log,
        [
            sys.executable,
            "scripts/build_release_artifacts.py",
            "offline-bundle",
            "--repo-root",
            str(REPO_ROOT),
            "--dist-dir",
            str(dist),
            "--ref",
            "v0.6.0-beta.2",
        ],
        cwd=REPO_ROOT,
    )
    bundles = sorted(dist.glob("agateon-forge-0.6.0-beta.2-offline.tar.gz"))
    assert len(bundles) == 1
    extracted = tmp_path / "bundle"
    extracted.mkdir()
    with tarfile.open(bundles[0], "r:gz") as tf:
        tf.extractall(extracted)
    meta_path = extracted / "bundle-meta.json"
    assert meta_path.is_file()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["version"] == "0.6.0-beta.2"
    assert meta["prerelease"] is True
    meta_sha = hashlib.sha256(meta_path.read_bytes()).hexdigest()

    host = tmp_path / "vendored_host"
    _init_host(host)
    _run_cli(
        invocation_log,
        [
            "sh",
            str(REPO_ROOT / "templates" / "install.sh"),
            str(host),
            "--source-dir",
            str(extracted),
            "--offline",
            "--expected-manifest-sha256",
            meta_sha,
        ],
        cwd=REPO_ROOT,
    )
    assert (host / ".agents" / "scripts" / "proto.py").is_file()
    assert (host / ".agents" / "coordination.json").is_file()
    _git(host, "add", "-A")
    _git(host, "commit", "-q", "-m", "chore: install Forge vendored runtime")
    assert _git(host, "status", "--porcelain", "--untracked-files=no") == ""
    vendored_env = _env({"PYTHONPATH": ""})

    def vendored_cli(*args: str) -> subprocess.CompletedProcess[str]:
        return _run_cli(
            invocation_log,
            [sys.executable, ".agents/scripts/proto.py", *args],
            cwd=host,
            env=vendored_env,
        )

    # Installed vendored runtime itself satisfies strict-contracts hygiene before any Goal work is claimed.
    _run_cli(
        invocation_log,
        [sys.executable, ".agents/scripts/hygiene_check.py", "--strict-contracts"],
        cwd=host,
        env=vendored_env,
    )

    spec = _goal_spec(
        tmp_path / "vendored_goal_spec.json",
        goal_id="GV1",
        obligation_id="GV1-C1",
        module_name="calc",
        function_name="subtract(a, b)",
        summary="Vendored/offline self-bootstrap acceptance",
    )
    vendored_cli(
        "init-goal", "--from-json", str(spec), "--acceptance-mode", "bootstrap", "--unlock", "--json"
    )
    coord = json.loads((host / ".agents" / "coordination.json").read_text(encoding="utf-8"))
    assert "GV1" in coord["active_goals"]
    _git(host, "add", "-A")
    _git(host, "commit", "-q", "-m", "chore: initialize Goal GV1")
    assert _git(host, "status", "--porcelain", "--untracked-files=no") == ""

    _execute_full_lifecycle(
        proto_call=vendored_cli,
        host=host,
        goal_id="GV1",
        obligation_id="GV1-C1",
        test_case="test_calc.CalcContractTest",
        product_files={
            "calc.py": "def subtract(a, b):\n    return a - b\n",
            "test_calc.py": (
                "# contract: GV1-C1\n"
                "import unittest\n"
                "import calc\n\n"
                "class CalcContractTest(unittest.TestCase):\n"
                "    def test_subtract(self):\n"
                "        self.assertEqual(calc.subtract(5, 2), 3)\n"
                "        self.assertEqual(calc.subtract(-2, -5), 3)\n\n"
                "if __name__ == '__main__':\n"
                "    unittest.main()\n"
            ),
            "verify.py": _verify_runner("test_calc"),
        },
    )
    _assert_clean_invocations(invocation_log, "Vendored/offline")


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c5_zero_redundant_review_round_verification_reruns(tmp_path: Path) -> None:
    # contract: V6B2-C5
    repo = tmp_path / "reuse_repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "dev/auto-dev")
    _git(repo, "config", "user.name", "Forge Test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "app.txt").write_text("v1\n", encoding="utf-8")
    cfg = repo / ".agents" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        json.dumps({"protocol": {"integration_branch": "dev/auto-dev", "release_branch": "main"}}) + "\n",
        encoding="utf-8",
    )
    cur = repo / ".agents" / "current"
    cur.mkdir(parents=True)
    (cur / "GOAL.md").write_text("# Goal G105\n- **G105-C1**: demo\n", encoding="utf-8")
    (cur / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G105", "obligations": {"G105-C1": {"criterion": "demo"}}}) + "\n",
        encoding="utf-8",
    )
    counter = tmp_path / "counter.txt"
    counter.write_text("0", encoding="utf-8")
    runner = tmp_path / "inc.py"
    runner.write_text(
        f"from pathlib import Path\np=Path({str(counter)!r})\np.write_text(str(int(p.read_text())+1))\n",
        encoding="utf-8",
    )
    verify_cmd = f"{sys.executable} {runner}"
    tasks_path = cur / "TASKS.yaml"
    tasks_path.write_text(
        "goal_id: G105\ntasks:\n  - id: T101\n    status: IN_REVIEW\n    depends_on: []\n"
        "    write_scope: [app.txt]\n"
        f"    verify_cmd: {json.dumps(verify_cmd)}\n",
        encoding="utf-8",
    )
    (repo / ".agents" / "lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "locked", "owner": "worker-1", "task_id": "T101", "fencing_token": 1})
        + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init reuse repo")
    receipt_path = cur / "evidence" / "verify-T101.json"

    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="worker-1", fencing_token=1) == 0
    assert int(counter.read_text(encoding="utf-8")) == 1
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    for key in (
        "verify_cmd_digest",
        "verification_input_digest",
        "scope_digest",
        "scope_paths",
        "candidate_sha",
        "claimed_goal_revision",
    ):
        assert receipt.get(key) not in (None, ""), f"missing W531 binding field {key}"

    # Independent review round reuses the bound receipt instead of rerunning verify_cmd.
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="reviewer-2", fencing_token=2) == 0
    reused = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert int(counter.read_text(encoding="utf-8")) == 1, "review round must not rerun verify_cmd on identical bound inputs"
    assert reused.get("reused_same_task") is True
    assert reused.get("verification_input_digest") == receipt["verification_input_digest"]

    task_obj = next(t for t in proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))["tasks"] if t["id"] == "T101")
    assert verify_binding.reuse_binding_errors(
        repo,
        reused,
        goal_id="G105",
        task_id="T101",
        task_obj=task_obj,
        verify_cmd=verify_cmd,
        env_fingerprint=reused.get("env_fingerprint", ""),
    ) == []
    assert verify_binding.validate_receipt_binding(
        repo,
        reused,
        goal_id="G105",
        task_id="T101",
        task_obj=task_obj,
        verify_cmd=verify_cmd,
        env_fingerprint=reused.get("env_fingerprint", ""),
    ) == []


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c5_quality_targets_tracked_without_quality_loss() -> None:
    # contract: V6B2-C5
    src_root = REPO_ROOT / "src" / "agateon_forge"
    all_src_files = sorted(src_root.rglob("*.py"))
    # Byte-identical migrated runtime modules under engine/forge_lib are tracked once
    # under runtime_file_count; the source-band distribution tracks hand-authored
    # source modules while the hard redline still applies to every src file.
    migrated_root = src_root / "engine" / "forge_lib"
    src_files = [p for p in all_src_files if migrated_root not in p.parents]
    runtime_files = sorted((REPO_ROOT / "runtime" / "scripts").rglob("*.py"))
    assert len(all_src_files) > len(src_files) > 20 and len(runtime_files) > 10

    all_src_line_counts = [len(p.read_text(encoding="utf-8").splitlines()) for p in all_src_files]
    src_line_counts = [len(p.read_text(encoding="utf-8").splitlines()) for p in src_files]
    runtime_line_counts = [len(p.read_text(encoding="utf-8").splitlines()) for p in runtime_files]
    tracked = {
        "in_target_band": sum(1 for n in src_line_counts if 300 <= n <= 600),
        "below_target": sum(1 for n in src_line_counts if n < 300),
        "above_target": sum(1 for n in src_line_counts if n > 600),
        "total_files": len(src_line_counts),
    }
    # Hard redline retained; 300-600 band remains a tracked optimization target, not a mechanical split rule.
    assert max(all_src_line_counts) <= 2000
    assert max(runtime_line_counts) <= 2000

    # Independent review turnaround observation parsed from real Goal PROGRESS records (upper bound incl. queue/claim).
    progress_path = REPO_ROOT / ".agents" / "goals" / "V6B2" / "PROGRESS.jsonl"
    entries = []
    if progress_path.is_file():
        for line in progress_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                entries.append(json.loads(line))
    gaps: list[float] = []
    previous_ts: dict[str, datetime] = {}
    for entry in entries:
        task_id = str(entry.get("task_id") or "")
        raw_ts = str(entry.get("ts") or "").replace("Z", "+00:00")
        try:
            ts = datetime.fromisoformat(raw_ts)
        except ValueError:
            continue
        if entry.get("action") in {"review_pass", "review_reject"} and task_id in previous_ts:
            gaps.append(max(0.0, (ts - previous_ts[task_id]).total_seconds()))
        previous_ts[task_id] = ts

    # The tracker CLI must emit live tracked metrics matching an independent recomputation.
    proc = _run(
        [sys.executable, str(QUALITY_TARGETS_SCRIPT), "--repo-root", str(REPO_ROOT), "--json"],
        cwd=REPO_ROOT,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    envelope = json.loads(proc.stdout)
    assert envelope["ok"] is True
    report = envelope["report"]
    assert report["targets"] == {
        "file_size_target_lines": [300, 600],
        "file_size_hard_redline_lines": 2000,
        "review_latency_target_seconds": 35.0,
        "enforcement": "optimization_target_not_mechanical_gate",
    }
    observed = report["observed"]
    assert observed["src_file_count"] == len(src_files)
    assert observed["runtime_file_count"] == len(runtime_files)
    assert observed["file_size_distribution"] == tracked
    assert observed["max_src_lines"] == max(src_line_counts)
    assert observed["max_runtime_lines"] == max(runtime_line_counts)
    latency = observed["review_latency"]
    assert latency["samples"] == len(gaps)
    if gaps:
        assert latency["median_seconds"] == pytest.approx(float(median(gaps)))
        assert latency["target_met"] is (median(gaps) <= 35.0)
    else:
        assert latency["median_seconds"] is None and latency["target_met"] is None

    # The committed baseline must match stable live metrics and pin the optimization thresholds so
    # drift is falsifiable rather than a tautology.
    assert QUALITY_TARGETS_BASELINE.is_file(), "quality-target tracking baseline must be committed"
    baseline = json.loads(QUALITY_TARGETS_BASELINE.read_text(encoding="utf-8"))
    assert baseline["targets"] == report["targets"]
    assert baseline["observed"]["file_size_distribution"] == tracked
    assert baseline["observed"]["max_src_lines"] == max(src_line_counts)
    assert baseline["observed"]["max_runtime_lines"] == max(runtime_line_counts)
    base_latency = baseline["observed"]["review_latency"]
    assert base_latency["target_seconds"] == 35.0
    assert base_latency["samples"] > 0 and isinstance(base_latency["median_seconds"], float)
    assert base_latency["median_seconds"] > 0.0
    assert base_latency["target_met"] is (base_latency["median_seconds"] <= 35.0)
    assert latency["samples"] >= base_latency["samples"]
    if latency["samples"] == base_latency["samples"]:
        assert latency["median_seconds"] == pytest.approx(base_latency["median_seconds"])

    baseline_check = _run(
        [
            sys.executable,
            str(QUALITY_TARGETS_SCRIPT),
            "--repo-root",
            str(REPO_ROOT),
            "--check-baseline",
            "--json",
        ],
        cwd=REPO_ROOT,
    )
    assert baseline_check.returncode == 0, baseline_check.stdout + baseline_check.stderr
    baseline_envelope = json.loads(baseline_check.stdout)
    assert baseline_envelope["ok"] is True and baseline_envelope["errors"] == []

    assert RESEARCH_DOC.is_file(), "quality-target evidence document must exist"
    doc_text = RESEARCH_DOC.read_text(encoding="utf-8")
    for token in (
        "300-600",
        "35",
        "median",
        "optimization target",
        "scripts/quality_targets.py",
        "v0.6-beta2-quality-targets.json",
    ):
        assert token in doc_text, token


def _load_quality_targets_module():
    spec = importlib.util.spec_from_file_location("forge_quality_targets", QUALITY_TARGETS_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c5_quality_target_tracker_boundaries_are_falsifiable() -> None:
    # contract: V6B2-C5
    mod = _load_quality_targets_module()
    assert (mod.FILE_SIZE_TARGET_MIN, mod.FILE_SIZE_TARGET_MAX) == (300, 600)
    assert mod.HARD_REDLINE_LINES == 2000
    assert mod.REVIEW_LATENCY_TARGET_SECONDS == 35.0
    assert mod.classify_line_counts([299, 300, 600, 601, 601]) == {
        "in_target_band": 2,
        "below_target": 1,
        "above_target": 2,
        "total_files": 5,
    }
    assert mod.compute_review_latency([10.0, 20.0, 30.0]) == {
        "samples": 3,
        "median_seconds": 20.0,
        "target_seconds": 35.0,
        "target_met": True,
    }
    over = mod.compute_review_latency([10.0, 36.0, 100.0])
    assert over["median_seconds"] == 36.0 and over["target_met"] is False
    assert mod.compute_review_latency([]) == {
        "samples": 0,
        "median_seconds": None,
        "target_seconds": 35.0,
        "target_met": None,
    }
    baseline = {
        "schema_version": 1,
        "goal_id": "V6B2",
        "targets": {
            "file_size_target_lines": [300, 600],
            "file_size_hard_redline_lines": 2000,
            "review_latency_target_seconds": 35.0,
            "enforcement": "optimization_target_not_mechanical_gate",
        },
        "observed": {
            "src_file_count": 1,
            "runtime_file_count": 1,
            "file_size_distribution": {
                "in_target_band": 1,
                "below_target": 0,
                "above_target": 0,
                "total_files": 1,
            },
            "max_src_lines": 400,
            "max_runtime_lines": 400,
            "review_latency": {
                "samples": 1,
                "median_seconds": 20.0,
                "target_seconds": 35.0,
                "target_met": True,
            },
        },
    }
    assert mod.compare_with_baseline(baseline, baseline) == []
    distribution_drift = json.loads(json.dumps(baseline))
    distribution_drift["observed"]["file_size_distribution"]["above_target"] = 1
    assert mod.compare_with_baseline(baseline, distribution_drift) != []
    threshold_drift = json.loads(json.dumps(baseline))
    threshold_drift["targets"]["review_latency_target_seconds"] = 350.0
    assert mod.compare_with_baseline(baseline, threshold_drift) != []
    dishonest_claim = json.loads(json.dumps(baseline))
    dishonest_claim["observed"]["review_latency"]["target_met"] = False
    assert mod.compare_with_baseline(baseline, dishonest_claim) != []


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c5_release_version_prerelease_closure_and_zero_third_party_deps() -> None:
    # contract: V6B2-C5
    version = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert version == "0.6.0-beta.2"
    tag = f"v{version}"
    pep440_version = "0.6.0b2"
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [0.6.0-beta.2] - 2027-01-02" in changelog
    assert "[0.6.0-beta.2]: https://github.com/agateon/forge/compare/v0.6.0-beta.1...v0.6.0-beta.2" in changelog
    assert "[Unreleased]: https://github.com/agateon/forge/compare/v0.6.0-beta.2...HEAD" in changelog

    show = _run([sys.executable, "scripts/bump_version.py", "show"], cwd=REPO_ROOT)
    assert show.returncode == 0, show.stdout + show.stderr
    assert f"version={version}" in show.stdout
    assert f"tag={tag}" in show.stdout
    assert f"pep440={pep440_version}" in show.stdout
    assert "prerelease=true" in show.stdout
    check = _run([sys.executable, "scripts/bump_version.py", "check", "--tag", "v0.6.0-beta.2"], cwd=REPO_ROOT)
    assert check.returncode == 0, check.stdout + check.stderr
    notes = _run([sys.executable, "scripts/bump_version.py", "notes", "0.6.0-beta.2"], cwd=REPO_ROOT)
    assert notes.returncode == 0 and "### Added" in notes.stdout, notes.stdout + notes.stderr

    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = pyproject.get("project", {})
    assert project.get("dependencies") == []
    assert project.get("requires-python") == ">=3.11"
    assert pyproject.get("tool", {}).get("setuptools", {}).get("dynamic", {}).get("version") == {"file": "VERSION"}
    scanned = sorted((REPO_ROOT / "src" / "agateon_forge").rglob("*.py")) + sorted(
        (REPO_ROOT / "runtime" / "scripts").rglob("*.py")
    )
    for py_file in scanned:
        assert not py_file.is_dir()
        text = py_file.read_text(encoding="utf-8", errors="replace")
        assert "import sqlite3" not in text and "from sqlite3" not in text, py_file

    ci_thin = (REPO_ROOT / "templates" / ".github" / "workflows" / "ci-thin.yml").read_text(encoding="utf-8")
    assert tag in ci_thin and "v0.6.0-beta.1" not in ci_thin
    for rel in ("README.md", "README.zh-CN.md", "docs/ADOPTION-GUIDE.md"):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert tag in text and pep440_version in text, rel
        assert "v0.6.0-beta.1" not in text and "0.6.0b1" not in text, rel

    # Pre-release authorization under RELEASE_POLICY closure ordering.
    policy = (REPO_ROOT / "RELEASE_POLICY.md").read_text(encoding="utf-8")
    assert "Pre-Releases (`alpha` / `beta` / `rc`)" in policy
    assert "MUST NEVER claim formal acceptance completion" in policy
    assert "prematurely close/archive a Goal" in policy
    closure = policy.split("closure in this exact order:", 1)[1]
    ordered_steps = [
        '**Quality acceptance**: `T999` PASS with `RELEASE.json` `"verdict": "PASS"`',
        "**`main` integration (`--no-archive`)**",
        "**Actual release verification**",
        "**Final trusted archive**",
    ]
    positions = [closure.find(step) for step in ordered_steps]
    assert all(position >= 0 for position in positions), positions
    assert positions == sorted(positions), positions
    assert "only after live release verification succeeds" in closure
