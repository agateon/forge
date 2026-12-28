"""Regression & E2E verification suite for Recteon h6nzol independent review findings.

Covers:
- P0-1: Single authoritative production release gate across check_invariants(require_release=True),
        validate_candidate_acceptance_at_ref, build_delivery_projection, verify_delivery_projection,
        verify_diff, and conditional_land_projection (rejects T1=TODO, missing T999, missing results /
        required_evidence identically).
- P0-2: Archive-only delivery provenance binding (rejects fabricated UNDELIVERED archive-only commits
        with fake top-level PASS or non-delivered source candidate, rejects byte-mismatched archives,
        and accepts legitimate delivered archive-only commits).
- P1:   Unified concrete branch resolution across production entrypoints (cmd_claim_unit / cmd_release_unit
        with remote="origin" and NO manual --branch on dev/goal/<id> without dev/auto-dev; hosting;
        dispatch_ops; writeback_ops; auto-pr.yml dev/goal/** support).
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "tests" / "unit"))

import proto  # noqa: E402
from forge_lib import branch_ops, config_policy, coordination, hosting, release_ops  # noqa: E402
import test_wf0ew6_m2_dual_branch_e2e as m2  # noqa: E402


def test_h6nzol_p0_1_single_authoritative_release_gate_rejects_incomplete_candidate(tmp_path: Path) -> None:
    """Exact h6nzol P0-1 repro: T1=TODO, T999 missing, ACCEPTANCE.json has required_evidence,
    RELEASE.json has top-level verdict=PASS without `results`.
    Every single gate (check_invariants, validate_candidate_acceptance_at_ref, build_delivery_projection,
    verify_delivery_projection, verify_diff, conditional_land_projection) MUST reject identically.
    """
    bare, repo, m0 = m2._init_main_only_repo_with_bare_remote(tmp_path)
    wt_a = tmp_path / "wt-A"
    assert branch_ops.start_goal_branch(repo, "A", base_branch="main", remote="origin", worktree_path=wt_a)["ok"] is True

    # Construct the exact incomplete candidate described in h6nzol P0-1
    assert coordination.register_goal(wt_a, goal_id="A", status="ACCEPTED", obligations_required=["A1-C1"], obligations_accepted=["A1-C1"])["ok"] is True
    gdir = wt_a / ".agents/goals/A"
    gdir.mkdir(parents=True, exist_ok=True)
    (gdir / "GOAL.md").write_text("# Goal A\n\n- `A1-C1`: Deliver feature A\n", encoding="utf-8")
    (gdir / "TASKS.yaml").write_text(
        "goal_id: A\ntasks:\n  - id: T1\n    title: Unfinished task\n    status: TODO\n    depends_on: []\n    verify_cmd: \"true\"\n",
        encoding="utf-8",
    )
    (gdir / "ACCEPTANCE.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "goal_id": "A",
                "obligations": {
                    "A1-C1": {
                        "criterion": "Deliver feature A",
                        "applicability": "REQUIRED",
                        "environment": "TARGET",
                        "required_evidence": [{"kind": "pytest_json", "min_passed": 1}],
                    }
                },
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    (gdir / "PROGRESS.jsonl").write_text(
        json.dumps({"ts": "2026-12-28T00:00:00Z", "node": "wt", "epoch": 1, "task_id": "T000", "action": "bootstrap", "commit": "none", "verify_exit": 0, "summary": "init"}) + "\n",
        encoding="utf-8",
    )
    (gdir / "HANDOFF.md").write_text("# Handoff A\n", encoding="utf-8")
    (wt_a / "src/a.py").write_text("A = 1\n", encoding="utf-8")
    m2._git(wt_a, "add", ".")
    m2._git(wt_a, "commit", "-m", "feat(A): incomplete work with T1=TODO and no T999")
    pre_sha = m2._git(wt_a, "rev-parse", "HEAD").stdout.strip()

    rel_path = gdir / "RELEASE.json"
    rel_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "goal_id": "A",
                "candidate": pre_sha,
                "verdict": "PASS",
                "obligations": {"A1-C1": {"status": "PASS"}},
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    m2._git(wt_a, "add", str(rel_path.relative_to(wt_a)))
    m2._git(wt_a, "commit", "-m", "chore(A): hand-written PASS without results or T999")
    bad_c = m2._git(wt_a, "rev-parse", "HEAD").stdout.strip()

    # 1. Production release gate rejects
    prod_errs = proto.check_invariants(wt_a, require_release=True, require_verify_proof=True)
    assert prod_errs, "Expected check_invariants(require_release=True) to reject"
    assert any("T999" in e for e in prod_errs), prod_errs
    assert any("unfinished tasks" in e for e in prod_errs), prod_errs

    # 2. validate_candidate_acceptance_at_ref rejects with the exact same authoritative errors
    val = branch_ops.validate_candidate_acceptance_at_ref(wt_a, "A", bad_c, base_ref=m0)
    assert val["ok"] is False and val["code"] == "RELEASE_GATE_FAILED", val
    assert any("T999" in e for e in val["errors"]), val["errors"]
    assert any("unfinished tasks" in e for e in val["errors"]), val["errors"]

    # 3. build_delivery_projection rejects
    bdp = branch_ops.build_delivery_projection(wt_a, "A", base_ref="origin/main", source_ref=bad_c)
    assert bdp["ok"] is False and bdp["code"] == "RELEASE_GATE_FAILED", bdp

    # 4. Even a manually forged projection commit P referencing bad_c MUST be rejected by
    #    verify_delivery_projection, verify_diff, and conditional_land_projection
    rel_raw = rel_path.read_bytes()
    c_digest = branch_ops.compute_product_tree_digest(wt_a, bad_c)
    neutral_blob = branch_ops._hash_object_blob(
        wt_a, (json.dumps(branch_ops.build_neutral_coordination_payload(), indent=2, sort_keys=True) + "\n").encode("utf-8")
    )
    with tempfile.TemporaryDirectory() as td:
        env = {"GIT_INDEX_FILE": str(Path(td) / "idx")}
        branch_ops._git(wt_a, "read-tree", bad_c, env=env)
        to_rm = [p for p in branch_ops._list_tree_entries(wt_a, bad_c) if branch_ops.is_branch_mutable_path(p)]
        branch_ops._git(wt_a, "update-index", "--force-remove", "--stdin", env=env, input_bytes=("\n".join(to_rm) + "\n").encode())
        branch_ops._git(wt_a, "update-index", "--index-info", env=env, input_bytes=f"100644 {neutral_blob}\t.agents/coordination.json\n".encode())
        fake_tree = branch_ops._git(wt_a, "write-tree", env=env).stdout.decode().strip()
    fake_msg = (
        "forge: forged projection for incomplete candidate\n\n"
        f"Forge-Delivery-Projection: v1\n"
        f"Forge-Goal-Id: A\n"
        f"Forge-Base-Sha: {m0}\n"
        f"Forge-Candidate-Sha: {bad_c}\n"
        f"Forge-Product-Tree-Digest: {c_digest}\n"
        f"Forge-Evidence-Digest: {hashlib.sha256(rel_raw).hexdigest()}\n"
        f"Forge-Projection-Tree: {fake_tree}\n"
    )
    fake_p = branch_ops._git(wt_a, "commit-tree", fake_tree, "-p", m0, "-p", bad_c, input_bytes=fake_msg.encode()).stdout.decode().strip()

    assert branch_ops.verify_delivery_projection(wt_a, fake_p, expected_base_ref=m0, expected_goal_id="A")["ok"] is False
    assert proto.verify_diff(wt_a, base_ref=m0, target_ref=fake_p) != []
    assert branch_ops.conditional_land_projection(wt_a, fake_p, target_branch="main", expected_base_sha=m0, remote="origin")["ok"] is False


def test_h6nzol_p0_2_archive_only_requires_delivered_provenance_and_exact_blobs(tmp_path: Path) -> None:
    """Exact h6nzol P0-2 repro: fabricated archive-only commit for UNDELIVERED Goal with
    top-level verdict=PASS MUST be rejected by verify_archive_only_commit and verify_diff.
    Legitimate archive-only sync for an actually delivered & accepted Goal MUST pass,
    while tampering any archived blob MUST fail with ARCHIVE_ONLY_CONTENT_MISMATCH.
    """
    bare, repo, m0 = m2._init_main_only_repo_with_bare_remote(tmp_path)

    # 1. Fabricated UNDELIVERED archive-only commit WITHOUT Forge-Source-Candidate -> REJECT
    u_dir = repo / ".agents/archive/UNDELIVERED"
    u_dir.mkdir(parents=True, exist_ok=True)
    (u_dir / "RELEASE.json").write_text('{"schema_version": 1, "goal_id": "UNDELIVERED", "verdict": "PASS"}\n', encoding="utf-8")
    m2._git(repo, "add", ".agents/archive/UNDELIVERED/RELEASE.json")
    m2._git(repo, "commit", "-m", "forge: fake undelivered archive\n\nForge-Archive-Only: v1\nForge-Goal-Id: UNDELIVERED\n")
    fake_arch_1 = m2._git(repo, "rev-parse", "HEAD").stdout.strip()

    va1 = branch_ops.verify_archive_only_commit(repo, m0, fake_arch_1)
    assert va1["ok"] is False and any("ARCHIVE_ONLY_MISSING_SOURCE_CANDIDATE" in e for e in va1["errors"]), va1
    assert proto.verify_diff(repo, base_ref=m0, target_ref=fake_arch_1) != []

    # 2. Fabricated UNDELIVERED archive-only commit pointing to an UNDELIVERED branch commit -> REJECT
    m2._git(repo, "reset", "--hard", m0)
    wt_u = tmp_path / "wt-U"
    assert branch_ops.start_goal_branch(repo, "U", base_branch="main", remote="origin", worktree_path=wt_u)["ok"] is True
    m2._seed_goal_in_worktree(wt_u, "U", product_file="src/u.py", product_content="U = 1\n")
    c_u = m2._accept_goal_in_worktree(wt_u, "U")

    # Even though c_u is formally accepted on dev/goal/U, it was NEVER delivered to main!
    # archive_goal_to_main MUST refuse with ARCHIVE_SOURCE_NOT_DELIVERED
    arch_undel = branch_ops.archive_goal_to_main(wt_u, "U", source_ref=c_u, target_branch="main", remote="origin")
    assert arch_undel["ok"] is False and arch_undel["code"] == "ARCHIVE_SOURCE_NOT_DELIVERED", arch_undel

    # And a hand-crafted archive-only commit referencing c_u MUST also be rejected by verify_archive_only_commit & verify_diff
    (repo / ".agents/archive/U").mkdir(parents=True, exist_ok=True)
    (repo / ".agents/archive/U/RELEASE.json").write_bytes((wt_u / ".agents/goals/U/RELEASE.json").read_bytes())
    m2._git(repo, "add", ".agents/archive/U/RELEASE.json")
    m2._git(
        repo,
        "commit",
        "-m",
        f"forge: fake archive pointing to undelivered U\n\nForge-Archive-Only: v1\nForge-Goal-Id: U\nForge-Source-Candidate: {c_u}\n",
    )
    fake_arch_2 = m2._git(repo, "rev-parse", "HEAD").stdout.strip()
    va2 = branch_ops.verify_archive_only_commit(repo, m0, fake_arch_2)
    assert va2["ok"] is False and any("ARCHIVE_ONLY_SOURCE_NOT_DELIVERED" in e for e in va2["errors"]), va2
    assert proto.verify_diff(repo, base_ref=m0, target_ref=fake_arch_2) != []

    # 3. Legitimate delivered Goal A (landed without archive_on_projection, then followed up by archive_goal_to_main) -> PASS
    m2._git(repo, "reset", "--hard", m0)
    wt_a = tmp_path / "wt-A"
    assert branch_ops.start_goal_branch(repo, "A", base_branch="main", remote="origin", worktree_path=wt_a)["ok"] is True
    m2._seed_goal_in_worktree(wt_a, "A", product_file="src/a.py", product_content="A = 1\n")
    c_a = m2._accept_goal_in_worktree(wt_a, "A")
    proj_a = branch_ops.build_delivery_projection(wt_a, "A", base_ref="origin/main", source_ref=c_a, archive_on_projection=False)
    assert proj_a["ok"] is True, proj_a
    land_a = branch_ops.conditional_land_projection(wt_a, proj_a["projection_sha"], target_branch="main", expected_base_sha=m0, remote="origin")
    assert land_a["ok"] is True, land_a
    m1 = land_a["new_main_sha"]

    arch_ok = branch_ops.archive_goal_to_main(wt_a, "A", source_ref=c_a, target_branch="main", remote="origin")
    assert arch_ok["ok"] is True and arch_ok["idempotent_noop"] is False, arch_ok
    m2_arch = arch_ok["new_main_sha"]
    assert branch_ops.verify_archive_only_commit(wt_a, m1, m2_arch)["ok"] is True
    assert proto.verify_diff(wt_a, base_ref=m1, target_ref=m2_arch) == []

    # 4. Tampering a single byte of archived HANDOFF.md in a follow-up archive-only commit -> REJECT (CONTENT_MISMATCH)
    m2._git(repo, "fetch", "origin", "main")
    m2._git(repo, "reset", "--hard", m1)
    (repo / ".agents/archive/A").mkdir(parents=True, exist_ok=True)
    (repo / ".agents/archive/A/HANDOFF.md").write_text("# TAMPERED HANDOFF\n", encoding="utf-8")
    m2._git(repo, "add", ".agents/archive/A/HANDOFF.md")
    m2._git(
        repo,
        "commit",
        "-m",
        f"forge: tampered archive\n\nForge-Archive-Only: v1\nForge-Goal-Id: A\nForge-Source-Candidate: {c_a}\n",
    )
    tampered_arch = m2._git(repo, "rev-parse", "HEAD").stdout.strip()
    va_tamp = branch_ops.verify_archive_only_commit(repo, m1, tampered_arch)
    assert va_tamp["ok"] is False and any("ARCHIVE_ONLY_CONTENT_MISMATCH" in e for e in va_tamp["errors"]), va_tamp


def test_h6nzol_p1_normal_entrypoints_resolve_dev_goal_branch_without_manual_branch_flag(tmp_path: Path) -> None:
    """Exact h6nzol P1 repro: in a main + dev/goal/A bare-remote repo (NO dev/auto-dev),
    calling release_ops.cmd_claim_unit / cmd_release_unit with remote='origin' and NO manual --branch
    MUST succeed against origin/dev/goal/A instead of failing with REMOTE_FETCH_FAILED on dev/auto-dev.
    """
    bare, repo, m0 = m2._init_main_only_repo_with_bare_remote(tmp_path)
    wt_a = tmp_path / "wt-A"
    assert branch_ops.start_goal_branch(repo, "A", base_branch="main", remote="origin", worktree_path=wt_a)["ok"] is True
    m2._seed_goal_in_worktree(wt_a, "A", product_file="src/a.py", product_content="A = 1\n")
    m2._git(wt_a, "push", "origin", "dev/goal/A")

    # Confirm zero dev/auto-dev branch exists locally or remotely
    assert "dev/auto-dev" not in m2._git(repo, "branch", "-a").stdout

    # Shared helper resolves concrete branch dev/goal/A
    assert config_policy.resolve_effective_integration_branch(wt_a) == "dev/goal/A"
    assert hosting.detect_git_authority(wt_a)["integration_branch"] == "dev/goal/A"

    # Normal production entrypoint cmd_claim_unit with remote='origin' and NO branch argument
    rc_claim = release_ops.cmd_claim_unit(
        wt_a,
        goal_id="A",
        task_id="T1",
        owner="worker-a",
        remote="origin",
        as_json=True,
    )
    assert rc_claim == 0, "cmd_claim_unit with remote='origin' and no --branch must succeed on dev/goal/A"

    # Normal production entrypoint cmd_release_unit with remote='origin' and NO branch argument
    rc_rel = release_ops.cmd_release_unit(
        wt_a,
        goal_id="A",
        task_id="T1",
        owner="worker-a",
        reason="done",
        remote="origin",
        as_json=True,
    )
    assert rc_rel == 0, "cmd_release_unit with remote='origin' and no --branch must succeed on dev/goal/A"

    # auto-pr workflows guard raw dev/goal/* branches (no raw push trigger, refuse direct auto-merge, never --delete-branch)
    for wf_rel in [".github/workflows/auto-pr.yml", "templates/.github/workflows/auto-pr.yml"]:
        wf_text = (REPO_ROOT / wf_rel).read_text(encoding="utf-8")
        assert '"dev/goal/**"' not in wf_text, f"{wf_rel} must not auto-trigger raw dev/goal/** push merges"
        assert "Forge-Delivery-Projection: v1" in wf_text, f"{wf_rel} missing projection guard"
        assert 'DEL_FLAG=""' in wf_text, f"{wf_rel} missing --delete-branch guard for dev/goal/*"
