"""Regression suite covering every P0 and P1 finding from Recteon t8ktkt independent review."""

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
from forge_lib import branch_ops, coordination  # noqa: E402
import test_wf0ew6_m2_dual_branch_e2e as m2  # noqa: E402


def _forge_raw_projection(repo: Path, gid: str, m_sha: str, c_sha: str, *, extra_archive_rel: str = "", extra_archive_bytes: bytes = b"", tamper_archive_rel: str = "", tamper_bytes: bytes = b"") -> str:
    rel_raw = branch_ops._read_blob_at_ref(repo, c_sha, f".agents/goals/{gid}/RELEASE.json") or b"{}"
    c_digest = branch_ops.compute_product_tree_digest(repo, c_sha)
    neutral_blob = branch_ops._hash_object_blob(
        repo, (json.dumps(branch_ops.build_neutral_coordination_payload(), indent=2, sort_keys=True) + "\n").encode("utf-8")
    )
    m_archives = branch_ops._list_tree_entries(repo, m_sha, ".agents/archive")
    c_goal_entries = branch_ops._list_tree_entries(repo, c_sha, f".agents/goals/{gid}")
    with tempfile.TemporaryDirectory() as td:
        env = {"GIT_INDEX_FILE": str(Path(td) / "idx")}
        branch_ops._git(repo, "read-tree", c_sha, env=env)
        to_rm = [p for p in branch_ops._list_tree_entries(repo, c_sha) if branch_ops.is_branch_mutable_path(p)]
        if to_rm:
            branch_ops._git(repo, "update-index", "--force-remove", "--stdin", env=env, input_bytes=("\n".join(to_rm) + "\n").encode())
        ui_lines = [f"100644 {neutral_blob}\t.agents/coordination.json"]
        for rel, (mode, bsha) in sorted(m_archives.items()):
            ui_lines.append(f"{mode} {bsha}\t{rel}")
        goal_prefix = f".agents/goals/{gid}/"
        for rel, (mode, bsha) in sorted(c_goal_entries.items()):
            if rel.startswith(goal_prefix):
                arch_rel = f".agents/archive/{gid}/{rel[len(goal_prefix):]}"
                if tamper_archive_rel and arch_rel == tamper_archive_rel:
                    bsha = branch_ops._hash_object_blob(repo, tamper_bytes)
                ui_lines.append(f"{mode} {bsha}\t{arch_rel}")
        if extra_archive_rel:
            eb = branch_ops._hash_object_blob(repo, extra_archive_bytes)
            ui_lines.append(f"100644 {eb}\t{extra_archive_rel}")
        branch_ops._git(repo, "update-index", "--index-info", env=env, input_bytes=("\n".join(ui_lines) + "\n").encode())
        tree_sha = branch_ops._git(repo, "write-tree", env=env).stdout.decode().strip()
    msg = (
        f"forge: forged projection {gid}\n\n"
        f"Forge-Delivery-Projection: v1\n"
        f"Forge-Goal-Id: {gid}\n"
        f"Forge-Base-Sha: {m_sha}\n"
        f"Forge-Candidate-Sha: {c_sha}\n"
        f"Forge-Product-Tree-Digest: {c_digest}\n"
        f"Forge-Evidence-Digest: {hashlib.sha256(rel_raw).hexdigest()}\n"
        f"Forge-Projection-Tree: {tree_sha}\n"
    )
    return branch_ops._git(repo, "commit-tree", tree_sha, "-p", m_sha, "-p", c_sha, input_bytes=msg.encode()).stdout.decode().strip()


def test_t8ktkt_p0_1_projection_rejects_candidate_failing_verify_history(tmp_path: Path) -> None:
    """Even when final check_invariants(require_release=True) passes, a candidate that
    flipped T1/T998 to DONE before recording verify receipts (failing verify_history(M, C))
    MUST be rejected identically by build, verify, verify-diff, and conditional_land_projection.
    """
    bare, repo, m0 = m2._init_main_only_repo_with_bare_remote(tmp_path)
    wt_a = tmp_path / "wt-A"
    assert branch_ops.start_goal_branch(repo, "A", base_branch="main", remote="origin", worktree_path=wt_a)["ok"] is True
    m2._seed_goal_in_worktree(wt_a, "A", product_file="src/a.py", product_content="A = 1\n")

    # Illegally mark all tasks DONE BEFORE running verify (mirrors old flawed M2 fixture)
    gdir = wt_a / ".agents/goals/A"
    tp = gdir / "TASKS.yaml"
    tp.write_text(tp.read_text(encoding="utf-8").replace("status: TODO", "status: DONE"), encoding="utf-8")
    assert coordination.register_goal(wt_a, goal_id="A", status="ACCEPTED", obligations_required=["A1-C1"], obligations_accepted=["A1-C1"])["ok"] is True
    m2._git(wt_a, "add", ".agents/coordination.json", str(tp.relative_to(wt_a)))
    m2._git(wt_a, "commit", "-m", "chore(A): illegally mark DONE before verify")
    cand_sha = m2._git(wt_a, "rev-parse", "HEAD").stdout.strip()

    # Backfill real T998 receipt & RELEASE.json AFTER DONE
    assert proto.cmd_run_verify(wt_a, task_id="T998") == 0
    ev_path = gdir / "evidence/verify-T998.json"
    ev_bytes = ev_path.read_bytes()
    ev_rel = str(ev_path.relative_to(wt_a)).replace("\\", "/")
    t998_cmd = next(t["verify_cmd"] for t in proto.parse_tasks_yaml(tp.read_text(encoding="utf-8"))["tasks"] if t["id"] == "T998")
    (gdir / "RELEASE.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "goal_id": "A",
                "candidate": cand_sha,
                "verdict": "PASS",
                "results": {
                    "A1-C1": {
                        "execution": "OBSERVED",
                        "verdict": "PASS",
                        "environment": "TARGET",
                        "entrypoint": t998_cmd,
                        "observation": "Backfilled after DONE",
                        "producer": "worker-impl",
                        "verifier": "independent-qa",
                        "artifact": ev_rel,
                        "sha256": hashlib.sha256(ev_bytes).hexdigest(),
                    }
                },
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    m2._git(wt_a, "add", str((gdir / "RELEASE.json").relative_to(wt_a)), ev_rel)
    m2._git(wt_a, "commit", "-m", "chore(A): backfill receipt and RELEASE after DONE")
    bad_c = m2._git(wt_a, "rev-parse", "HEAD").stdout.strip()

    # Confirm final state gate alone passes while history gate fails
    assert proto.check_invariants(wt_a, require_release=True, require_verify_proof=True) == []
    assert proto.verify_history(wt_a, base_ref=m0, head_ref=bad_c) != []

    # Now ALL projection gates MUST reject with HISTORY_GATE_FAILED
    val = branch_ops.validate_candidate_acceptance_at_ref(wt_a, "A", bad_c, base_ref=m0)
    assert val["ok"] is False and val["code"] == "HISTORY_GATE_FAILED", val
    bdp = branch_ops.build_delivery_projection(wt_a, "A", base_ref="origin/main", source_ref=bad_c)
    assert bdp["ok"] is False and bdp["code"] == "HISTORY_GATE_FAILED", bdp

    fake_p = _forge_raw_projection(wt_a, "A", m0, bad_c)
    assert branch_ops.verify_delivery_projection(wt_a, fake_p, expected_base_ref=m0, expected_goal_id="A")["ok"] is False
    assert proto.verify_diff(wt_a, base_ref=m0, target_ref=fake_p) != []
    assert branch_ops.conditional_land_projection(wt_a, fake_p, target_branch="main", expected_base_sha=m0, remote="origin")["ok"] is False


def test_t8ktkt_p0_2_projection_rejects_foreign_and_tampered_archives(tmp_path: Path) -> None:
    """A projection MUST reject any foreign/UNRELATED archive added on C or P,
    and any tampered/mismatched blob inside P's newly added Goal archive.
    """
    bare, repo, m0 = m2._init_main_only_repo_with_bare_remote(tmp_path)
    wt_a = tmp_path / "wt-A"
    assert branch_ops.start_goal_branch(repo, "A", base_branch="main", remote="origin", worktree_path=wt_a)["ok"] is True
    m2._seed_goal_in_worktree(wt_a, "A", product_file="src/a.py", product_content="A = 1\n")
    c_a = m2._accept_goal_in_worktree(wt_a, "A")

    # 1. Forged projection P carrying foreign UNRELATED archive -> REJECT
    bad_foreign_p = _forge_raw_projection(
        wt_a, "A", m0, c_a,
        extra_archive_rel=".agents/archive/UNRELATED/RELEASE.json",
        extra_archive_bytes=b'{"verdict": "PASS"}\n',
    )
    vf = branch_ops.verify_delivery_projection(wt_a, bad_foreign_p, expected_base_ref=m0, expected_goal_id="A")
    assert vf["ok"] is False and any("PROJECTION_FOREIGN_ARCHIVE_ADDED" in e for e in vf["errors"]), vf
    assert proto.verify_diff(wt_a, base_ref=m0, target_ref=bad_foreign_p) != []
    assert branch_ops.conditional_land_projection(wt_a, bad_foreign_p, target_branch="main", expected_base_sha=m0, remote="origin")["ok"] is False

    # 2. Forged projection P tampering a single archived file of A -> REJECT
    bad_tamp_p = _forge_raw_projection(
        wt_a, "A", m0, c_a,
        tamper_archive_rel=".agents/archive/A/HANDOFF.md",
        tamper_bytes=b"# TAMPERED ARCHIVE\n",
    )
    vt = branch_ops.verify_delivery_projection(wt_a, bad_tamp_p, expected_base_ref=m0, expected_goal_id="A")
    assert vt["ok"] is False and any("PROJECTION_ARCHIVE_CONTENT_MISMATCH" in e for e in vt["errors"]), vt

    # 3. Source branch C adding an unauthorized UNRELATED archive -> build_delivery_projection REJECTS
    u_dir = wt_a / ".agents/archive/UNRELATED"
    u_dir.mkdir(parents=True, exist_ok=True)
    (u_dir / "RELEASE.json").write_text('{"verdict": "PASS"}\n', encoding="utf-8")
    m2._git(wt_a, "add", ".agents/archive/UNRELATED/RELEASE.json")
    m2._git(wt_a, "commit", "-m", "chore(A): sneak in unrelated archive")
    c_dirty_arch = m2._git(wt_a, "rev-parse", "HEAD").stdout.strip()
    bdp_u = branch_ops.build_delivery_projection(wt_a, "A", base_ref="origin/main", source_ref=c_dirty_arch)
    assert bdp_u["ok"] is False and bdp_u["code"] in {"PROJECTION_UNEXPECTED_SOURCE_ARCHIVE", "HISTORY_GATE_FAILED", "RELEASE_GATE_FAILED"}, bdp_u


def test_t8ktkt_p1_auto_pr_refuses_raw_goal_branch_auto_merge_and_deletion() -> None:
    """auto-pr.yml and template must never auto-trigger raw dev/goal/** push merges or delete Goal branches."""
    for wf_rel in (".github/workflows/auto-pr.yml", "templates/.github/workflows/auto-pr.yml"):
        txt = (REPO_ROOT / wf_rel).read_text(encoding="utf-8")
        assert '"dev/goal/**"' not in txt, f"{wf_rel} must not auto-trigger on raw dev/goal/** pushes"
        assert "dev/goal/*)" in txt, f"{wf_rel} missing explicit dev/goal/* raw-branch rejection guard"
        assert "Forge-Delivery-Projection: v1" in txt, f"{wf_rel} must direct Goal delivery through projection"
        assert 'DEL_FLAG=""' in txt, f"{wf_rel} must prevent --delete-branch on dev/goal/*"
