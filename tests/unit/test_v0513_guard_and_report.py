"""Unit tests for Goal V513-C4: stateless forge guard & read-only status brief/HTML report."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PROTO_PATH = REPO_ROOT / "runtime/scripts/proto.py"
FORGE_LIB_DIR = REPO_ROOT / "runtime/scripts/forge_lib"
MANIFEST_PATH = REPO_ROOT / "runtime/manifest.json"


def _run_git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )


def _run_proto(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(PROTO_PATH), "--repo-root", str(repo_root), *args],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )


def _init_plain_git_repo(tmp_path: Path, branch: str = "feature/custom-app") -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _run_git(repo, "init", "-b", branch)
    _run_git(repo, "config", "user.email", "test@example.com")
    _run_git(repo, "config", "user.name", "Test User")
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _run_git(repo, "add", "app.py")
    _run_git(repo, "commit", "-m", "initial commit")
    return repo


# contract: V513-C4
def test_guard_init_is_stateless_and_never_touches_agents_or_branch(tmp_path: Path) -> None:
    repo = _init_plain_git_repo(tmp_path, branch="feature/my-service")
    res = _run_proto(repo, "guard", "init", "--with-ci", "--verify-cmd", "python3 -c 'print(1)'", "--json")
    assert res.returncode == 0, res.stderr
    payload = json.loads(res.stdout)
    assert payload["ok"] is True
    assert payload["touched_agents_dir"] is False
    assert payload["branch"] == "feature/my-service"
    assert (repo / ".forge-guard/config.json").is_file()
    assert (repo / ".github/workflows/forge-guard.yml").is_file()

    # Must NEVER create .agents/ or switch to dev/auto-dev
    assert not (repo / ".agents").exists()
    assert _run_git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "feature/my-service"

    # Re-running init without --force skips existing files
    res2 = _run_proto(repo, "guard", "init", "--with-ci", "--json")
    assert res2.returncode == 0, res2.stderr
    payload2 = json.loads(res2.stdout)
    assert ".forge-guard/config.json" in payload2["skipped_files"]
    assert ".github/workflows/forge-guard.yml" in payload2["skipped_files"]


# contract: V513-C4
def test_guard_verify_and_check_happy_path_and_stale_rejection(tmp_path: Path) -> None:
    repo = _init_plain_git_repo(tmp_path, branch="main")
    assert _run_proto(repo, "guard", "init").returncode == 0

    # 1. Verify passes and check passes
    v_res = _run_proto(
        repo,
        "guard",
        "verify",
        "--cmd",
        f"{sys.executable} -c \"print('ok')\"",
        "--session-id",
        "impl-sess-1",
        "--actor",
        "worker-a",
        "--json",
    )
    assert v_res.returncode == 0, v_res.stderr
    v_data = json.loads(v_res.stdout)
    assert v_data["passed"] is True
    assert v_data["exit_code"] == 0
    assert v_data["candidate_sha"] == _run_git(repo, "rev-parse", "HEAD").stdout.strip()
    assert not (repo / ".agents").exists()

    c_res = _run_proto(repo, "guard", "check", "--json")
    assert c_res.returncode == 0, c_res.stderr
    assert json.loads(c_res.stdout)["ok"] is True

    # 2. Mutating working tree makes receipt STALE
    (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    stale_tree = _run_proto(repo, "guard", "check", "--json")
    assert stale_tree.returncode == 1
    assert "STALE_RECEIPT_TREE_DIRTY" in json.loads(stale_tree.stdout)["reason_codes"]

    # 3. Committing advances HEAD, receipt STALE by HEAD mismatch
    _run_git(repo, "add", "app.py")
    _run_git(repo, "commit", "-m", "advance head")
    stale_head = _run_proto(repo, "guard", "check", "--json")
    assert stale_head.returncode == 1
    assert "STALE_RECEIPT_HEAD_MISMATCH" in json.loads(stale_head.stdout)["reason_codes"]

    # 4. Failing verify command writes failed receipt and check rejects it
    fail_v = _run_proto(repo, "guard", "verify", "--cmd", f"{sys.executable} -c \"import sys; sys.exit(3)\"", "--json")
    assert fail_v.returncode == 3
    fail_c = _run_proto(repo, "guard", "check", "--json")
    assert fail_c.returncode == 1
    assert "RECEIPT_FAILED" in json.loads(fail_c.stdout)["reason_codes"]


# contract: V513-C4
def test_guard_rejects_self_review_and_accepts_independent_review(tmp_path: Path) -> None:
    repo = _init_plain_git_repo(tmp_path, branch="feature/review-gate")
    v_res = _run_proto(
        repo,
        "guard",
        "verify",
        "--cmd",
        f"{sys.executable} -c \"print('verified')\"",
        "--session-id",
        "sess-impl-42",
        "--actor",
        "alice",
        "--json",
    )
    assert v_res.returncode == 0, v_res.stderr
    head_sha = _run_git(repo, "rev-parse", "HEAD").stdout.strip()

    # Missing review when --require-review is passed
    miss_rev = _run_proto(repo, "guard", "check", "--require-review", "--json")
    assert miss_rev.returncode == 1
    assert "MISSING_REVIEW_FILE" in json.loads(miss_rev.stdout)["reason_codes"]

    # Same-session self-review rejected
    same_sess_file = tmp_path / "same_session_review.json"
    same_sess_file.write_text(
        json.dumps(
            {
                "verdict": "PASS",
                "candidate_sha": head_sha,
                "reviewer_session_id": "sess-impl-42",
                "reviewer": "bob",
                "findings": [],
            }
        ),
        encoding="utf-8",
    )
    sr = _run_proto(repo, "guard", "check", "--review-file", str(same_sess_file), "--json")
    assert sr.returncode == 1
    assert "SAME_SESSION_SELF_REVIEW" in json.loads(sr.stdout)["reason_codes"]

    # Same-actor self-review rejected (no distinct session)
    same_actor_file = tmp_path / "same_actor_review.json"
    same_actor_file.write_text(
        json.dumps(
            {
                "verdict": "PASS",
                "candidate_sha": head_sha,
                "reviewer": "Alice",
                "findings": [],
            }
        ),
        encoding="utf-8",
    )
    sa = _run_proto(repo, "guard", "check", "--review-file", str(same_actor_file), "--json")
    assert sa.returncode == 1
    assert "SAME_ACTOR_SELF_REVIEW" in json.loads(sa.stdout)["reason_codes"]

    # Stale review SHA rejected
    stale_rev_file = tmp_path / "stale_review.json"
    stale_rev_file.write_text(
        json.dumps(
            {
                "verdict": "PASS",
                "candidate_sha": "0" * 40,
                "reviewer_session_id": "sess-rev-99",
                "reviewer": "bob",
                "findings": [],
            }
        ),
        encoding="utf-8",
    )
    st = _run_proto(repo, "guard", "check", "--review-file", str(stale_rev_file), "--json")
    assert st.returncode == 1
    assert "STALE_REVIEW_HEAD_MISMATCH" in json.loads(st.stdout)["reason_codes"]

    # Open P1 finding rejected
    blocker_rev_file = tmp_path / "blocker_review.json"
    blocker_rev_file.write_text(
        json.dumps(
            {
                "verdict": "PASS",
                "candidate_sha": head_sha,
                "reviewer_session_id": "sess-rev-99",
                "reviewer": "bob",
                "findings": [{"severity": "P1", "status": "open", "message": "missing edge case"}],
            }
        ),
        encoding="utf-8",
    )
    bl = _run_proto(repo, "guard", "check", "--review-file", str(blocker_rev_file), "--json")
    assert bl.returncode == 1
    assert "REVIEW_BLOCKING_FINDINGS" in json.loads(bl.stdout)["reason_codes"]

    # Independent passing review succeeds
    ok_rev_file = tmp_path / "ok_review.json"
    ok_rev_file.write_text(
        json.dumps(
            {
                "verdict": "PASS",
                "candidate_sha": head_sha,
                "reviewer_session_id": "sess-rev-99",
                "reviewer": "bob",
                "findings": [{"severity": "P3", "status": "open", "message": "minor style nit"}],
            }
        ),
        encoding="utf-8",
    )
    ok = _run_proto(repo, "guard", "check", "--review-file", str(ok_rev_file), "--json")
    assert ok.returncode == 0, ok.stdout
    ok_data = json.loads(ok.stdout)
    assert ok_data["ok"] is True
    assert ok_data["review_checked"] is True
    assert ok_data["review_verdict"] == "PASS"


# contract: V513-C4
def test_status_brief_and_zero_cdn_html_report(tmp_path: Path) -> None:
    brief_res = _run_proto(REPO_ROOT, "status", "--brief")
    assert brief_res.returncode == 0, brief_res.stderr
    lines = [ln for ln in brief_res.stdout.splitlines() if ln.strip()]
    assert 2 <= len(lines) <= 6
    assert "Goal:" in brief_res.stdout
    assert "Tasks:" in brief_res.stdout
    assert "Lock:" in brief_res.stdout
    assert "Next:" in brief_res.stdout

    html_out = tmp_path / "reports" / "forge-status.html"
    html_res = _run_proto(REPO_ROOT, "status", "--html", "--out", str(html_out))
    assert html_res.returncode == 0, html_res.stderr
    assert html_out.is_file()
    html_text = html_out.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in html_text
    assert "<style>" in html_text
    assert "Forge Status" in html_text

    # Strict zero-CDN / zero-external-resource check
    for forbidden in ("http://", "https://", "<script src=", "rel=\"stylesheet\"", "@import", "cdn."):
        assert forbidden not in html_text.lower(), f"External/CDN reference {forbidden!r} found in HTML report"

    # Also test HTML escaping on untrusted text via report_ops directly
    sys.path.insert(0, str(REPO_ROOT / "runtime/scripts"))
    from forge_lib import report_ops

    escaped_html = report_ops.render_status_html(
        {
            "generated_at": "2026-12-25T00:00:00Z",
            "goal_id": "<script>alert(1)</script>",
            "branch": {"current": "main", "expected": "main", "ok": True},
            "lock": {"status": "unlocked", "owner": "", "task_id": "", "fencing_token": 1},
            "tasks": {"DONE": 1},
            "task_summary": {"total": 1, "done": 1, "completion_pct": 100.0},
            "next_action": {"project_action": "DONE", "execution_mode": "STOP", "reason": "<b>safe</b>"},
            "guard": {"present": False},
        }
    )
    assert "<script>alert(1)</script>" not in escaped_html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in escaped_html


# contract: V513-C4
def test_guard_and_report_manifest_line_budgets_and_stdlib_only() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    registered = {entry.get("dst") for entry in manifest.get("runtime_assets", []) if isinstance(entry, dict)}
    for mod_name in ("guard_ops.py", "report_ops.py"):
        assert f".agents/scripts/forge_lib/{mod_name}" in registered
        path = FORGE_LIB_DIR / mod_name
        assert path.is_file()
        assert len(path.read_text(encoding="utf-8").splitlines()) <= 2000

    assert len(PROTO_PATH.read_text(encoding="utf-8").splitlines()) <= 800
    assert len((FORGE_LIB_DIR / "cli_router.py").read_text(encoding="utf-8").splitlines()) <= 2000

    stdlib = sys.stdlib_module_names
    local_mods = {p.stem for p in FORGE_LIB_DIR.glob("*.py")} | {"forge_lib", "proto"}
    for mod_name in ("guard_ops.py", "report_ops.py"):
        path = FORGE_LIB_DIR / mod_name
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top in stdlib or top in local_mods, f"Non-stdlib import {top!r} in {mod_name}"
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0 or not node.module:
                    continue
                top = node.module.split(".")[0]
                assert top in stdlib or top in local_mods, f"Non-stdlib import {top!r} in {mod_name}"
