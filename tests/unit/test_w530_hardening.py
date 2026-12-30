"""Counterexample unit tests for W530 hardening (evidence contract, digest integrity, harness probe, test cleanup)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

RUNTIME_SCRIPTS = Path(__file__).resolve().parents[2] / "runtime" / "scripts"
if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))

from forge_lib import auto_exec, config_policy, verify_signals


@pytest.mark.contract("W530-C1")
def test_evidence_contract_enforces_empty_missing_format_and_verify_proxy(tmp_path: Path) -> None:
    """evidence_contract must behave strictly like required_evidence and block empty/incomplete/proxy artifacts."""
    cand = "a" * 40
    obligation = {
        "criterion": "Prove counterexamples",
        "applicability": "REQUIRED",
        "environment": "TARGET",
        "independent": True,
        "evidence_contract": {
            "format": "json",
            "required_keys": ["goal_id", "obligation_id", "candidate_sha", "counterexamples", "verdict"],
        },
    }

    # 1. Empty artifact path rejected
    err_empty_path = verify_signals.validate_structured_evidence_contract(
        tmp_path, obligation, {"artifact": ""}, expected_candidate_sha=cand
    )
    assert err_empty_path is not None and "missing artifact" in err_empty_path

    # 2. Missing file rejected
    err_missing_file = verify_signals.validate_structured_evidence_contract(
        tmp_path, obligation, {"artifact": "evidence/missing.json"}, expected_candidate_sha=cand
    )
    assert err_missing_file is not None and "does not exist" in err_missing_file

    # 3. Non-JSON file rejected when format == 'json'
    log_p = tmp_path / "evidence" / "out.txt"
    log_p.parent.mkdir(parents=True, exist_ok=True)
    log_p.write_text("ok\n", encoding="utf-8")
    err_non_json = verify_signals.validate_structured_evidence_contract(
        tmp_path, obligation, {"artifact": "evidence/out.txt"}, expected_candidate_sha=cand
    )
    assert err_non_json is not None and "JSON" in err_non_json

    # 4. verify-*.json proxy substitution rejected
    proxy_p = tmp_path / "evidence" / "verify-T101.json"
    proxy_p.write_text(json.dumps({"verdict": "PASS"}), encoding="utf-8")
    err_proxy = verify_signals.validate_structured_evidence_contract(
        tmp_path, obligation, {"artifact": "evidence/verify-T101.json"}, expected_candidate_sha=cand
    )
    assert err_proxy is not None and "verify receipt proxy" in err_proxy

    # 5. Empty JSON object {} rejected
    empty_json = tmp_path / "evidence" / "empty.json"
    empty_json.write_text("{}", encoding="utf-8")
    err_empty_json = verify_signals.validate_structured_evidence_contract(
        tmp_path, obligation, {"artifact": "evidence/empty.json"}, expected_candidate_sha=cand
    )
    assert err_empty_json is not None and "empty" in err_empty_json

    # 6. Missing required_keys rejected
    partial_json = tmp_path / "evidence" / "partial.json"
    partial_json.write_text(
        json.dumps({"goal_id": "W530", "obligation_id": "W530-C1", "candidate_sha": cand, "verdict": "PASS"}),
        encoding="utf-8",
    )
    err_partial = verify_signals.validate_structured_evidence_contract(
        tmp_path, obligation, {"artifact": "evidence/partial.json"}, expected_candidate_sha=cand
    )
    assert err_partial is not None and "counterexamples" in err_partial

    # 7. Contradictory FAIL verdict rejected
    fail_json = tmp_path / "evidence" / "fail.json"
    fail_json.write_text(
        json.dumps(
            {
                "goal_id": "W530",
                "obligation_id": "W530-C1",
                "candidate_sha": cand,
                "counterexamples": ["ce1"],
                "verdict": "FAIL",
            }
        ),
        encoding="utf-8",
    )
    err_fail = verify_signals.validate_structured_evidence_contract(
        tmp_path, obligation, {"artifact": "evidence/fail.json"}, expected_candidate_sha=cand
    )
    assert err_fail is not None and "contradicts OBSERVED/PASS" in err_fail

    # 8. Complete PASS artifact accepted
    ok_json = tmp_path / "evidence" / "ok.json"
    ok_json.write_text(
        json.dumps(
            {
                "goal_id": "W530",
                "obligation_id": "W530-C1",
                "candidate_sha": cand,
                "counterexamples": ["ce1"],
                "verdict": "PASS",
            }
        ),
        encoding="utf-8",
    )
    assert (
        verify_signals.validate_structured_evidence_contract(
            tmp_path, obligation, {"artifact": "evidence/ok.json"}, expected_candidate_sha=cand
        )
        is None
    )


@pytest.mark.contract("W530-C2")
def test_compute_product_tree_digest_tracks_git_tracked_tmp_files_and_rejects_unsafe_prefixes(
    tmp_path: Path,
) -> None:
    """Git-tracked files under .tmp/ or custom local_tmp_dir MUST remain digested; untracked scratch stays excluded."""
    repo = tmp_path / "tracked-tmp-repo"
    repo.mkdir()

    def _git(*args: str) -> str:
        res = subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)
        return res.stdout.strip()

    _git("init", "-b", "main")
    _git("config", "user.email", "test@example.com")
    _git("config", "user.name", "Test")

    # Track a product file inside .tmp/ AND a file inside custom local_tmp_dir
    (repo / ".tmp").mkdir()
    tracked_tmp = repo / ".tmp" / "keep.txt"
    tracked_tmp.write_text("v1\n", encoding="utf-8")

    (repo / "scratch").mkdir()
    tracked_custom = repo / "scratch" / "tracked.txt"
    tracked_custom.write_text("c1\n", encoding="utf-8")

    (repo / ".agents").mkdir()
    (repo / ".agents" / "config.json").write_text(
        json.dumps({"local_tmp_dir": "scratch"}) + "\n", encoding="utf-8"
    )
    _git("add", ".tmp/keep.txt", "scratch/tracked.txt")
    _git("commit", "-m", "init with tracked files under tmp dirs")

    base_ref_digest = auto_exec.compute_product_tree_digest(repo, "HEAD")
    assert auto_exec.compute_product_tree_digest(repo) == base_ref_digest

    # Untracked scratch files under .tmp/ and custom scratch/ must NOT alter digest
    (repo / ".tmp" / "ephemeral.log").write_text("noise\n", encoding="utf-8")
    (repo / "scratch" / "temp.log").write_text("noise\n", encoding="utf-8")
    assert auto_exec.compute_product_tree_digest(repo) == base_ref_digest

    # Modifying a Git-tracked file under .tmp/ MUST change the WORKTREE digest!
    tracked_tmp.write_text("v2-modified\n", encoding="utf-8")
    assert auto_exec.compute_product_tree_digest(repo) != base_ref_digest

    # Restore .tmp/keep.txt, then modify tracked file under custom local_tmp_dir -> MUST change digest!
    tracked_tmp.write_text("v1\n", encoding="utf-8")
    assert auto_exec.compute_product_tree_digest(repo) == base_ref_digest
    tracked_custom.write_text("c2-modified\n", encoding="utf-8")
    assert auto_exec.compute_product_tree_digest(repo) != base_ref_digest

    # Unsafe local_tmp_dir values (., .., absolute path) must be rejected
    for bad_prefix in (".", "..", "../escape", "/tmp/abs", "a/../b"):
        (repo / ".agents" / "config.json").write_text(
            json.dumps({"local_tmp_dir": bad_prefix}) + "\n", encoding="utf-8"
        )
        prefixes = auto_exec._excluded_product_prefixes(repo)
        assert bad_prefix not in prefixes
        assert ".." not in prefixes
        assert "." not in prefixes


@pytest.mark.contract("W530-C3")
def test_probe_capabilities_checks_selected_custom_harness_even_when_native_cli_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When FORGE_HARNESS_CMD is set, probe_capabilities must probe custom cmd even if codex is in PATH."""
    repo = tmp_path / "probe-repo"
    (repo / ".agents" / "scripts").mkdir(parents=True)
    (repo / ".agents" / "scripts" / "proto.py").write_text("# proto\n", encoding="utf-8")
    (repo / ".agents" / "scripts" / "forge-loop.py").write_text("# loop\n", encoding="utf-8")
    (repo / ".agents" / "scripts" / "forge-loop.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)

    # 1. Missing custom executable while native `codex` IS in PATH -> must be BLOCKED (not UNVERIFIED/VERSION_ONLY)
    res_missing = config_policy.probe_capabilities(
        repo,
        custom_harness_cmd="nonexistent-custom-harness --run",
        which_fn=lambda name: "/usr/bin/" + name if name in {"git", "codex", "crontab"} else None,
        run_cmd_fn=lambda cmd, cwd, timeout=5.0: subprocess.CompletedProcess(cmd, 0, "ok\n", ""),
        verify_harness=True,
    )
    assert res_missing["runtime_resolution"]["selected_harness"] == "custom"
    assert res_missing["capability_matrix"]["harness"]["status"] == "BLOCKED"
    assert res_missing["current_runnable_tier"] in {"tier_3", "tier_4"}

    # 2. Custom executable exists as non-executable file on POSIX -> must be BLOCKED
    if os.name != "nt":
        nonexec = tmp_path / "custom-nonexec"
        nonexec.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
        nonexec.chmod(0o644)
        res_nonexec = config_policy.probe_capabilities(
            repo,
            custom_harness_cmd=str(nonexec),
            which_fn=lambda name: "/usr/bin/" + name if name in {"git", "codex", "crontab"} else None,
            run_cmd_fn=lambda cmd, cwd, timeout=5.0: subprocess.CompletedProcess(cmd, 0, "ok\n", ""),
            verify_harness=True,
        )
        assert res_nonexec["capability_matrix"]["harness"]["status"] == "BLOCKED"

    # 3. Executable custom harness with verify_harness=True runs probe against custom cmd (NOT codex)
    probed_cmds: list[list[str]] = []

    def _rec_runner(cmd: list[str], cwd: Path, timeout: float = 5.0) -> subprocess.CompletedProcess[str]:
        probed_cmds.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "custom-1.0\n", "")

    good_exec = tmp_path / "custom-good"
    good_exec.write_text("#!/bin/sh\necho custom-1.0\n", encoding="utf-8")
    good_exec.chmod(0o755)
    res_good = config_policy.probe_capabilities(
        repo,
        custom_harness_cmd=f"{good_exec} --batch",
        which_fn=lambda name: "/usr/bin/" + name if name in {"git", "codex", "crontab"} else None,
        run_cmd_fn=_rec_runner,
        verify_harness=True,
    )
    assert res_good["runtime_resolution"]["selected_harness"] == "custom"
    assert res_good["capability_matrix"]["harness"]["component_present"] is True
    assert res_good["capability_matrix"]["harness"]["version_checked"] is False
    assert res_good["capability_matrix"]["harness"]["status"] == "UNVERIFIED"
    assert ["codex", "--version"] not in probed_cmds


@pytest.mark.contract("W530-C4")
def test_w530_c4_no_hardcoded_0525_pin_in_w529_closure_tests() -> None:
    """One-off VERSION == '0.5.25' pin must be removed from permanent closure tests."""
    p = Path(__file__).resolve().parent / "test_w529_ld82dm_closure.py"
    txt = p.read_text(encoding="utf-8")
    assert 'assert version == "0.5.25"' not in txt
