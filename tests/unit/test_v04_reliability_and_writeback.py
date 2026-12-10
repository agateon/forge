"""Unit and contract tests for Forge v0.4.0 T405 (F4-C4):
- Failure taxonomy (`transient`, `environment`, `conflict`, `logic`, `permission`) and bounded retry/escalation.
- Same-workspace vs. cross-node CAS/fencing recovery (`git_fencing_protects_external_api=False`).
- Intent-first writeback recording, multi-page remote comment deduplication scan, and hard stop
  (zero POSTs) when remote pre-check GET fails or returns unknown state.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
PROTO_PATH = REPO_ROOT / "runtime/scripts/proto.py"
INSTALL_SH = REPO_ROOT / "templates/install.sh"


def _load_proto():
    spec = importlib.util.spec_from_file_location("forge_proto_t405", PROTO_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


proto = _load_proto()


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    if extra:
        env.update(extra)
    return env


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=check,
    )


def _init_host(tmp_path: Path, name: str = "host") -> Path:
    host = tmp_path / name
    host.mkdir(parents=True, exist_ok=True)
    _git(host, "init", "-b", "main")
    _git(host, "config", "user.name", "Forge Test")
    _git(host, "config", "user.email", "forge@example.com")
    (host / "README.md").write_text("# Host\n", encoding="utf-8")
    _git(host, "add", "README.md")
    _git(host, "commit", "-m", "chore: init host")
    _git(host, "checkout", "-b", "dev/auto-dev")

    res = subprocess.run(
        ["sh", str(INSTALL_SH), str(host), "--source-dir", str(REPO_ROOT)],
        capture_output=True,
        text=True,
        env=_clean_env(),
    )
    assert res.returncode == 0, res.stderr + res.stdout
    return host


def _host_proto(host: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", *args],
        cwd=host,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=check,
    )


# contract: F4-C4
def test_failure_taxonomy_classification_all_five_classes(tmp_path: Path) -> None:
    """classify-failure distinguishes transient, environment, conflict, logic, and permission with bounded retry/escalation."""
    host = _init_host(tmp_path, "host-classify-fail")

    cases = [
        ("HTTP Error 503: Service Temporarily Unavailable", 1, "transient", True, 3, "BOUNDED_RETRY"),
        ("gh CLI not available in PATH", 127, "environment", False, 0, "BLOCK_OR_DOWNGRADE"),
        ("STALE_DISPATCH: non-fast-forward CAS mismatch", 3, "conflict", False, 0, "DISCARD_AND_REDISPATCH"),
        ("NO_PROGRESS_EXIT_ZERO: pytest AssertionError", 4, "logic", True, 2, "BOUNDED_REWORK"),
        ("HTTP 403 Forbidden: authorization_revoked", 1, "permission", False, 0, "STOP_AND_ESCALATE"),
    ]
    for msg, rc, exp_cls, exp_retry, exp_max, exp_act in cases:
        res = _host_proto(
            host,
            "classify-failure",
            "--message",
            msg,
            "--exit-code",
            str(rc),
            "--json",
            check=True,
        )
        data = json.loads(res.stdout)
        assert data["failure_class"] == exp_cls
        assert data["retryable"] is exp_retry
        assert data["max_retries"] == exp_max
        assert data["recommended_action"] == exp_act


# contract: F4-C4
def test_same_workspace_vs_cross_node_recovery_and_api_boundary(tmp_path: Path) -> None:
    """recover-preclaim distinguishes same_workspace vs cross_node and explicitly states Git fencing does not protect external APIs."""
    host = _init_host(tmp_path, "host-recovery")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "chore: commit forge install")

    # 1. Cross-node recovery mode: does not mutate workspace, requires isolated workspace & remote CAS
    cross_res = _host_proto(host, "recover-preclaim", "--mode", "cross_node", "--json", check=True)
    cross_json = json.loads(cross_res.stdout)
    assert cross_json["status"] == "cross_node_cas_required"
    assert cross_json["recovery_model"]["recovery_scope"] == "cross_node"
    assert cross_json["recovery_model"]["requires_isolated_workspace"] is True
    assert cross_json["recovery_model"]["requires_pid_liveness_proof"] is False
    assert cross_json["recovery_model"]["git_fencing_protects_external_api"] is False

    # 2. Same-workspace recovery: dirty lock + dirty product file -> REFUSED (never discards product edits)
    lock_path = host / ".agents/lock.json"
    lock_path.write_text(json.dumps({"schema_version": 2, "status": "locked", "owner": "dead", "task_id": "T1", "fencing_token": 9}), encoding="utf-8")
    (host / "README.md").write_text("# Uncommitted product edit\n", encoding="utf-8")
    ref_res = _host_proto(host, "recover-preclaim", "--mode", "same_workspace", "--json")
    assert ref_res.returncode == 1
    ref_json = json.loads(ref_res.stdout)
    assert ref_json["status"] == "refused"
    assert ref_json["recovery_model"]["recovery_scope"] == "same_workspace"
    assert ref_json["recovery_model"]["git_fencing_protects_external_api"] is False

    # 3. Same-workspace recovery: dirty lock ONLY -> RECOVERED cleanly from HEAD
    _git(host, "checkout", "--", "README.md")
    ok_res = _host_proto(host, "recover-preclaim", "--mode", "same_workspace", "--json", check=True)
    ok_json = json.loads(ok_res.stdout)
    assert ok_json["status"] == "recovered"
    assert ok_json["recovered"] is True


# contract: F4-C4
def test_writeback_intent_first_paginated_dedup_and_hard_stop_on_precheck_error(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """execute-writeback persists intent first, scans all comment pages via Link rel=next, and hard-stops (0 POSTs) on pre-check error."""
    host = _init_host(tmp_path, "host-wb-safety")
    (host / ".agents/config.json").write_text(
        json.dumps(
            {
                "integration_branch": "dev/auto-dev",
                "project_policy": {
                    "mode": "bounded_continuous",
                    "authorization_ref": "auth-wb",
                    "input_sources": {"writeback_sink": "github"},
                },
            }
        ),
        encoding="utf-8",
    )
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "chore: seed github writeback config")

    marker = proto._writeback_marker("wb-gh-200")
    posted_calls: list[Any] = []

    real_subprocess_run = subprocess.run

    def _fake_subprocess_run(cmd: list[str], *args: Any, **kwargs: Any):
        if cmd and cmd[0] == "git":
            return real_subprocess_run(cmd, *args, **kwargs)
        posted_calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(proto.shutil, "which", lambda name: "/usr/bin/gh" if name == "gh" else None)
    monkeypatch.setattr(proto.subprocess, "run", _fake_subprocess_run)

    # Case A: Pre-check GET fails -> HARD STOP (zero POSTs), intent persisted first, precheck_state == UNKNOWN
    def _fail_get_page(_repo_root: Path, endpoint: str):
        return None, None, [f"503 Service Unavailable on {endpoint}"]

    monkeypatch.setattr(proto, "_github_api_get_page", _fail_get_page)
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc_fail = proto.cmd_execute_writeback(
            host,
            wb_id="wb-gh-200",
            body="Goal G1 released",
            sink="github",
            source_id="issue:org/repo#200",
            source_ref="https://github.com/org/repo/issues/200",
            goal_id="G1",
            candidate="a" * 40,
            delivery_state="released",
            as_json=True,
        )
    assert rc_fail == 1
    assert posted_calls == [], "gh issue comment MUST NOT be called when pre-check GET fails!"
    fail_out = json.loads(buf.getvalue())
    assert fail_out["precheck_state"] == "UNKNOWN"
    assert fail_out["retry_state"] == "RETRY_PENDING"
    assert fail_out["failure_classification"]["failure_class"] == "transient"

    # Verify intent was persisted in .agents/project-state.json before external attempt
    pstate = json.loads((host / ".agents/project-state.json").read_text(encoding="utf-8"))
    rec = pstate["pending_writebacks"][0]
    assert rec["writeback_id"] == "wb-gh-200"
    assert rec["intent_recorded_at"]
    assert rec["precheck_state"] == "UNKNOWN"

    # Case B: Marker exists on page 2 -> paginated scan finds it across pages and reconciles with ZERO POSTs
    def _paginated_get_page(_repo_root: Path, endpoint: str):
        if "page=2" in endpoint:
            return (
                [{"id": 902, "html_url": "https://github.com/org/repo/issues/200#issuecomment-902", "body": f"Done\n\n{marker}"}],
                None,
                [],
            )
        return (
            [{"id": 901, "body": "Unrelated comment on page 1"}],
            "repos/org/repo/issues/200/comments?per_page=100&page=2",
            [],
        )

    monkeypatch.setattr(proto, "_github_api_get_page", _paginated_get_page)
    buf2 = io.StringIO()
    with redirect_stdout(buf2):
        rc_ok = proto.cmd_execute_writeback(
            host,
            wb_id="wb-gh-200",
            body="Goal G1 released",
            sink="github",
            as_json=True,
        )
    assert rc_ok == 0
    assert posted_calls == [], "Paginated remote scan found marker on page 2; must NOT post duplicate!"
    ok_out = json.loads(buf2.getvalue())
    assert ok_out["status"] == "completed"
    assert ok_out["reconciled_from_remote"] is True
    assert ok_out["scanned_pages"] == 2
    assert ok_out["remote_comment_id"] == 902


def _init_host_with_bare_remote(tmp_path: Path, name: str) -> tuple[Path, Path]:
    bare = tmp_path / f"{name}-origin.git"
    bare.mkdir(parents=True, exist_ok=True)
    _git(bare, "init", "--bare")
    host = _init_host(tmp_path, name)
    _git(host, "remote", "add", "origin", str(bare))
    _git(host, "push", "-u", "origin", "dev/auto-dev")
    return host, bare


# contract: F4-C4
def test_writeback_github_persists_pending_intent_to_bare_remote_before_post(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """execute-writeback --sink github commits & CAS-pushes pending intent to bare origin BEFORE calling _write_github_comment."""
    host, bare = _init_host_with_bare_remote(tmp_path, "host-wb-remote-ok")
    (host / ".agents/config.json").write_text(
        json.dumps(
            {
                "integration_branch": "dev/auto-dev",
                "project_policy": {
                    "mode": "bounded_continuous",
                    "authorization_ref": "auth-wb-remote",
                    "input_sources": {"writeback_sink": "github"},
                },
            }
        ),
        encoding="utf-8",
    )
    _git(host, "add", ".agents/config.json")
    _git(host, "commit", "-m", "chore: configure github writeback")
    _git(host, "push", "origin", "dev/auto-dev")

    observed_remote_before_post: list[dict[str, Any]] = []

    def _spy_write_github_comment(_repo_root: Path, delivery_record: dict[str, Any]) -> dict[str, Any]:
        show = _git(bare, "show", "dev/auto-dev:.agents/project-state.json")
        remote_pstate = json.loads(show.stdout)
        observed_remote_before_post.append(remote_pstate)
        return {"reconciled_from_remote": False, "posted_wb_id": delivery_record["wb_id"]}

    monkeypatch.setattr(proto, "_write_github_comment", _spy_write_github_comment)

    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = proto.cmd_execute_writeback(
            host,
            wb_id="wb-gh-remote-1",
            body="Goal G4 released",
            sink="github",
            source_id="issue:org/repo#301",
            source_ref="https://github.com/org/repo/issues/301",
            goal_id="G4",
            candidate="b" * 40,
            delivery_state="released",
            as_json=True,
        )
    assert rc == 0
    assert len(observed_remote_before_post) == 1
    remote_wbs = observed_remote_before_post[0]["pending_writebacks"]
    assert len(remote_wbs) == 1
    assert remote_wbs[0]["writeback_id"] == "wb-gh-remote-1"
    assert remote_wbs[0]["status"] == "pending"
    assert remote_wbs[0]["intent_recorded_at"]

    out = json.loads(buf.getvalue())
    assert out["status"] == "completed"
    assert out["intent_persisted_in_git"] is True
    assert out["intent_pushed_remote"] is True
    assert len(out["intent_commit_sha"]) == 40


# contract: F4-C4
def test_writeback_github_aborts_before_post_when_remote_cas_push_rejected(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """Concurrent push on bare origin causing non-fast-forward rejection aborts execute-writeback BEFORE _write_github_comment (0 POSTs)."""
    host, bare = _init_host_with_bare_remote(tmp_path, "host-wb-cas-reject")
    (host / ".agents/config.json").write_text(
        json.dumps(
            {
                "integration_branch": "dev/auto-dev",
                "project_policy": {
                    "mode": "bounded_continuous",
                    "authorization_ref": "auth-wb-cas",
                    "input_sources": {"writeback_sink": "github"},
                },
            }
        ),
        encoding="utf-8",
    )
    _git(host, "add", ".agents/config.json")
    _git(host, "commit", "-m", "chore: configure github writeback")
    _git(host, "push", "origin", "dev/auto-dev")

    # Second node clones bare remote and pushes a competing commit to origin/dev/auto-dev
    other = tmp_path / "other-node"
    _git(tmp_path, "clone", "--branch", "dev/auto-dev", str(bare), str(other))
    _git(other, "config", "user.email", "other@example.com")
    _git(other, "config", "user.name", "Other Node")
    (other / "competing.txt").write_text("concurrent update\n", encoding="utf-8")
    _git(other, "add", "competing.txt")
    _git(other, "commit", "-m", "chore: competing remote commit")
    _git(other, "push", "origin", "dev/auto-dev")

    post_calls: list[dict[str, Any]] = []

    def _spy_write_github_comment(_repo_root: Path, delivery_record: dict[str, Any]) -> dict[str, Any]:
        post_calls.append(delivery_record)
        return {"reconciled_from_remote": False}

    monkeypatch.setattr(proto, "_write_github_comment", _spy_write_github_comment)

    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = proto.cmd_execute_writeback(
            host,
            wb_id="wb-gh-cas-reject-1",
            body="Goal G4 released",
            sink="github",
            source_id="issue:org/repo#302",
            source_ref="https://github.com/org/repo/issues/302",
            goal_id="G4",
            candidate="c" * 40,
            delivery_state="released",
            as_json=True,
        )
    assert rc == 1
    assert post_calls == [], "_write_github_comment MUST NOT be called when remote CAS push is rejected!"
    out = json.loads(buf.getvalue())
    assert out["status"] == "failed"
    assert out["aborted_before_side_effect"] is True
    assert out["intent_persisted_in_git"] is False
    assert out["intent_pushed_remote"] is False
    assert out["failure_classification"]["failure_class"] == "conflict"


# contract: F4-C4
def test_recover_preclaim_cross_node_fetches_remote_state_lease_and_side_effect_guard(
    tmp_path: Path,
) -> None:
    """recover-preclaim --workspace-mode cross_node fetches remote lock/state, evaluates lease expiry, and blocks blind re-POSTs."""
    node_a, bare = _init_host_with_bare_remote(tmp_path, "node-a-cross")
    node_b = tmp_path / "node-b-cross"
    _git(tmp_path, "clone", "--branch", "dev/auto-dev", str(bare), str(node_b))
    _git(node_b, "config", "user.email", "nodeb@example.com")
    _git(node_b, "config", "user.name", "Node B")

    # Case 1: Node A acquires unexpired remote lease + persists pending writeback intent on origin
    (node_a / ".agents/lock.json").write_text(
        json.dumps(
            {
                "status": "locked",
                "owner": "worker-node-a",
                "task_id": "T408",
                "fencing_token": 9,
                "expire_at": "2099-01-01T00:00:00Z",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (node_a / ".agents/project-state.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "pending_writebacks": [
                    {
                        "id": "wb-unconfirmed-1",
                        "writeback_id": "wb-unconfirmed-1",
                        "source_id": "issue:org/repo#401",
                        "source_ref": "https://github.com/org/repo/issues/401",
                        "status": "pending",
                        "intent_recorded_at": "2026-12-10T07:00:00Z",
                        "updated_at": "2026-12-10T07:00:00Z",
                    }
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    _git(node_a, "add", ".agents/lock.json", ".agents/project-state.json")
    _git(node_a, "commit", "-m", "chore: node A active lease and pending writeback")
    _git(node_a, "push", "origin", "dev/auto-dev")

    # Node B (still at stale local HEAD) invokes CLI recover-preclaim --workspace-mode cross_node --json
    buf1 = io.StringIO()
    with redirect_stdout(buf1):
        rc1 = proto.main(
            ["--repo-root", str(node_b), "recover-preclaim", "--workspace-mode", "cross_node", "--json"]
        )
    assert rc1 == 0
    out1 = json.loads(buf1.getvalue())
    assert out1["status"] == "cross_node_cas_required"
    assert out1["remote_fetched"] is True
    assert out1["remote_lock_status"] == "locked"
    assert out1["remote_fencing_token"] == 9
    assert out1["remote_owner"] == "worker-node-a"
    assert out1["remote_task"] == "T408"
    assert out1["lease_expired"] is False
    assert out1["can_attempt_cas_takeover"] is False
    assert out1["side_effect_guard_blocked"] is True
    assert out1["block_blind_repost"] is True
    assert len(out1["unconfirmed_writebacks"]) == 1
    assert out1["unconfirmed_writebacks"][0]["id"] == "wb-unconfirmed-1"
    assert out1["recovery_model"]["side_effect_guard_blocked"] is True
    assert out1["recovery_model"]["block_blind_repost"] is True
    assert out1["recovery_model"]["remote_fencing_token"] == 9

    # Case 2: Remote lease expires + writeback precheck_state is UNKNOWN
    (node_a / ".agents/lock.json").write_text(
        json.dumps(
            {
                "status": "locked",
                "owner": "worker-node-a",
                "task_id": "T408",
                "fencing_token": 10,
                "expire_at": "2020-01-01T00:00:00Z",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (node_a / ".agents/project-state.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "pending_writebacks": [
                    {
                        "id": "wb-unknown-2",
                        "writeback_id": "wb-unknown-2",
                        "source_id": "issue:org/repo#402",
                        "status": "failed",
                        "precheck_state": "UNKNOWN",
                        "intent_recorded_at": "2026-12-10T07:05:00Z",
                        "updated_at": "2026-12-10T07:05:00Z",
                    }
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    _git(node_a, "add", ".agents/lock.json", ".agents/project-state.json")
    _git(node_a, "commit", "-m", "chore: expired lease and unknown writeback")
    _git(node_a, "push", "origin", "dev/auto-dev")

    buf2 = io.StringIO()
    with redirect_stdout(buf2):
        rc2 = proto.cmd_recover_preclaim(node_b, workspace_mode="cross_node", as_json=True)
    assert rc2 == 0
    out2 = json.loads(buf2.getvalue())
    assert out2["remote_fencing_token"] == 10
    assert out2["lease_expired"] is True
    assert out2["can_attempt_cas_takeover"] is True
    assert out2["side_effect_guard_blocked"] is True
    assert out2["block_blind_repost"] is True
    assert out2["unconfirmed_writebacks"][0]["id"] == "wb-unknown-2"

    # Case 3: Broken origin remote -> git fetch fails -> non-zero exit & remote_fetch_failed
    _git(node_b, "remote", "set-url", "origin", str(tmp_path / "does-not-exist.git"))
    buf3 = io.StringIO()
    with redirect_stdout(buf3):
        rc3 = proto.cmd_recover_preclaim(node_b, workspace_mode="cross_node", as_json=True)
    assert rc3 == 1
    out3 = json.loads(buf3.getvalue())
    assert out3["status"] == "remote_fetch_failed"
    assert out3["remote_fetched"] is False
