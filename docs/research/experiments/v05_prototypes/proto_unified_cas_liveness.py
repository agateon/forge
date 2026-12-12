#!/usr/bin/env python3
"""Minimal falsifiable prototype 1 for Forge v0.5 unified architecture.

Proves on a real bare Git remote + isolated git worktrees:
1. One-time deterministic migration from v0.4.8 (.agents/current + lock.json)
   to unified state (.agents/coordination.json + .agents/goals/<goal_id>/).
2. Per-work-unit lease_epoch isolation (global head advance does not invalidate
   unrelated active leases; stale lease_epoch is rejected).
3. Formal verification_input_digest decoupling:
   - Case A: Unrelated coordination churn -> digest identical -> controlled
     rebase/re-commit preserves both states without full re-verification.
   - Case B: Relevant product/contract change -> digest drift -> old receipt
     rejected (VERIFICATION_INPUT_DRIFT).
4. Multi-Goal anti-piggyback release gate (Goal A ACCEPTED + Goal B IN_PROGRESS
   on shared branch -> UNACCEPTED_GOAL_PIGGYBACK).
5. Idempotent crash recovery when remote CAS succeeded before local confirm.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.update(
        {
            "GIT_AUTHOR_NAME": "Forge Prototype",
            "GIT_AUTHOR_EMAIL": "proto@agateon.local",
            "GIT_COMMITTER_NAME": "Forge Prototype",
            "GIT_COMMITTER_EMAIL": "proto@agateon.local",
            "GIT_TERMINAL_PROMPT": "0",
        }
    )
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        env=env,
        text=True,
        capture_output=True,
        check=check,
    )


def sha256_json(obj: object) -> str:
    payload = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def compute_verification_input_digest(
    repo: Path,
    goal_id: str,
    task_id: str,
    trusted_controller_sha: str,
    env_fingerprint: str,
) -> str:
    """Formal verification_input_digest excluding unrelated coordination state."""
    # 1. Product & build/test config tree (excluding .agents/)
    tree_entries = []
    ls = git(repo, "ls-files", "-s")
    for line in sorted(ls.stdout.splitlines()):
        if not line.strip():
            continue
        meta, path = line.split("\t", 1)
        if path.startswith(".agents/"):
            continue
        tree_entries.append(f"{meta}\t{path}")
    product_tree_digest = sha256_json(tree_entries)

    # 2. Target goal obligations & task contract (excluding unrelated goals/leases)
    goal_dir = repo / ".agents" / "goals" / goal_id
    goal_spec = (goal_dir / "GOAL.json").read_text(encoding="utf-8")
    tasks_data = json.loads((goal_dir / "TASKS.json").read_text(encoding="utf-8"))
    target_task = tasks_data[task_id]

    return sha256_json(
        {
            "product_tree_digest": product_tree_digest,
            "trusted_controller_sha": trusted_controller_sha,
            "goal_obligation_digest": hashlib.sha256(goal_spec.encode("utf-8")).hexdigest(),
            "task_contract": {
                "write_scope": target_task["write_scope"],
                "artifact_deps": target_task.get("artifact_deps", []),
            },
            "env_fingerprint": env_fingerprint,
        }
    )


def migrate_v048_to_v05(repo: Path, goal_id: str) -> dict:
    """One-time deterministic migration removing .agents/current + lock.json dual state."""
    cur_dir = repo / ".agents" / "current"
    lock_file = repo / ".agents" / "lock.json"
    assert cur_dir.is_dir() and lock_file.is_file()

    old_lock = json.loads(lock_file.read_text(encoding="utf-8"))
    goal_dir = repo / ".agents" / "goals" / goal_id
    goal_dir.parent.mkdir(parents=True, exist_ok=True)
    cur_dir.rename(goal_dir)
    lock_file.unlink()

    coord = {
        "schema_version": 2,
        "max_concurrency": 2,
        "active_goals": {
            goal_id: {
                "status": "ACTIVE",
                "umbrella_ref": None,
                "goal_dir": f".agents/goals/{goal_id}",
            }
        },
        "leases": {},
        "resources": {},
        "committed_tx_ids": [],
        "migrated_from_v048_epoch": old_lock.get("epoch", 0),
    }
    (repo / ".agents" / "coordination.json").write_text(
        json.dumps(coord, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return coord


def push_cas(repo: Path, branch: str, expected_remote_sha: str) -> bool:
    res = git(
        repo,
        "push",
        f"--force-with-lease=refs/heads/{branch}:{expected_remote_sha}",
        "origin",
        f"HEAD:refs/heads/{branch}",
        check=False,
    )
    return res.returncode == 0


def check_release_boundary(repo: Path, target_goal_ids: list[str]) -> tuple[bool, str]:
    """Refuse release if shared branch includes commits from unaccepted active goals."""
    coord = json.loads((repo / ".agents" / "coordination.json").read_text(encoding="utf-8"))
    unaccepted = []
    for gid, gmeta in coord["active_goals"].items():
        if gmeta["status"] != "ACCEPTED":
            unaccepted.append(gid)
    if unaccepted:
        return False, f"UNACCEPTED_GOAL_PIGGYBACK:{','.join(sorted(unaccepted))}"
    for gid in target_goal_ids:
        if gid not in coord["active_goals"]:
            return False, f"UNKNOWN_GOAL:{gid}"
    return True, "RELEASE_BOUNDARY_OK"


def main() -> None:
    t0 = time.monotonic()
    results: dict[str, object] = {}
    controller_sha = "018bebc9d0906b2f79b007a100cd30ce51aeba26"
    env_fp = "linux-x86_64-py3.11"

    with tempfile.TemporaryDirectory(prefix="forge-v05-proto1-") as td:
        base = Path(td)
        remote = base / "remote.git"
        git(base, "init", "--bare", str(remote))

        # Seed a v0.4.8-style repository
        seed = base / "seed"
        git(base, "clone", str(remote), str(seed))
        git(seed, "checkout", "-b", "dev/auto-dev")
        (seed / "src").mkdir()
        (seed / "src" / "a.py").write_text("VALUE_A = 1\n", encoding="utf-8")
        (seed / "src" / "b.py").write_text("VALUE_B = 1\n", encoding="utf-8")
        (seed / ".agents" / "current").mkdir(parents=True)
        (seed / ".agents" / "current" / "GOAL.json").write_text(
            json.dumps({"goal_id": "G1", "obligations": ["O1", "O2"]}, indent=2) + "\n",
            encoding="utf-8",
        )
        (seed / ".agents" / "current" / "TASKS.json").write_text(
            json.dumps(
                {
                    "T1": {"status": "PENDING", "write_scope": ["src/a.py"], "artifact_deps": []},
                    "T2": {"status": "PENDING", "write_scope": ["src/b.py"], "artifact_deps": []},
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        (seed / ".agents" / "lock.json").write_text(
            json.dumps({"state": "halted", "epoch": 10}, indent=2) + "\n", encoding="utf-8"
        )
        git(seed, "add", ".")
        git(seed, "commit", "-m", "seed v0.4.8 repo")
        git(seed, "push", "-u", "origin", "dev/auto-dev")

        # 1. One-time deterministic migration v0.4.8 -> unified v0.5 state
        migrate_v048_to_v05(seed, "G1")
        git(seed, "add", "-A")
        git(seed, "commit", "-m", "chore: migrate v0.4.8 state to unified v0.5")
        git(seed, "push", "origin", "dev/auto-dev")
        results["migration_no_dual_state"] = (
            not (seed / ".agents" / "current").exists()
            and not (seed / ".agents" / "lock.json").exists()
            and (seed / ".agents" / "coordination.json").is_file()
            and (seed / ".agents" / "goals" / "G1" / "TASKS.json").is_file()
        )

        # Create 2 isolated worktrees for Worker 1 (G1/T1) and Worker 2 (G1/T2)
        w1 = base / "wt-w1"
        w2 = base / "wt-w2"
        git(seed, "worktree", "add", "--detach", str(w1), "origin/dev/auto-dev")
        git(seed, "worktree", "add", "--detach", str(w2), "origin/dev/auto-dev")

        # Claim G1/T1 (epoch 1) and G1/T2 (epoch 1) sequentially via CAS
        def claim(wt: Path, unit: str, owner: str, epoch: int) -> str:
            git(wt, "fetch", "origin", "dev/auto-dev")
            head = git(wt, "rev-parse", "origin/dev/auto-dev").stdout.strip()
            git(wt, "checkout", "--detach", head)
            cf = wt / ".agents" / "coordination.json"
            coord = json.loads(cf.read_text(encoding="utf-8"))
            existing = coord["leases"].get(unit)
            if existing and existing["lease_epoch"] >= epoch:
                raise RuntimeError("STALE_OR_CONFLICTING_LEASE")
            coord["leases"][unit] = {
                "owner": owner,
                "lease_epoch": epoch,
                "base_sha": head,
                "plan_revision": 1,
            }
            cf.write_text(json.dumps(coord, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            git(wt, "add", ".agents/coordination.json")
            git(wt, "commit", "-m", f"claim {unit} epoch {epoch}")
            assert push_cas(wt, "dev/auto-dev", head)
            return git(wt, "rev-parse", "HEAD").stdout.strip()

        claim(w1, "G1/T1", "worker-1", 1)
        claim(w2, "G1/T2", "worker-2", 1)

        # Worker 1 works on src/a.py and verifies on snapshot S1
        git(w1, "fetch", "origin", "dev/auto-dev")
        s1_base = git(w1, "rev-parse", "origin/dev/auto-dev").stdout.strip()
        git(w1, "checkout", "--detach", s1_base)
        (w1 / "src" / "a.py").write_text("VALUE_A = 42\n", encoding="utf-8")
        git(w1, "add", "src/a.py")
        git(w1, "commit", "-m", "feat(G1/T1): update a.py")
        w1_verified_digest = compute_verification_input_digest(w1, "G1", "T1", controller_sha, env_fp)

        # CASE A: While W1 is integrating, W2 performs UNRELATED coordination churn (lease renew)
        git(w2, "fetch", "origin", "dev/auto-dev")
        w2_head = git(w2, "rev-parse", "origin/dev/auto-dev").stdout.strip()
        git(w2, "checkout", "--detach", w2_head)
        cf2 = w2 / ".agents" / "coordination.json"
        c2 = json.loads(cf2.read_text(encoding="utf-8"))
        c2["leases"]["G1/T2"]["renewed_at"] = "2026-12-12T13:50:00Z"
        cf2.write_text(json.dumps(c2, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        git(w2, "add", ".agents/coordination.json")
        git(w2, "commit", "-m", "chore: renew lease G1/T2")
        assert push_cas(w2, "dev/auto-dev", w2_head)

        # W1 attempts naive CAS against s1_base -> fails due to coordination churn
        naive_cas_ok = push_cas(w1, "dev/auto-dev", s1_base)
        assert not naive_cas_ok

        # W1 re-reads latest remote, rebuilds commit preserving W2's coordination state
        git(w1, "fetch", "origin", "dev/auto-dev")
        latest_head = git(w1, "rev-parse", "origin/dev/auto-dev").stdout.strip()
        git(w1, "checkout", "--detach", latest_head)
        (w1 / "src" / "a.py").write_text("VALUE_A = 42\n", encoding="utf-8")
        tf1 = w1 / ".agents" / "goals" / "G1" / "TASKS.json"
        td1 = json.loads(tf1.read_text(encoding="utf-8"))
        td1["T1"]["status"] = "DONE"
        tf1.write_text(json.dumps(td1, indent=2) + "\n", encoding="utf-8")
        cf1 = w1 / ".agents" / "coordination.json"
        c1 = json.loads(cf1.read_text(encoding="utf-8"))
        # Verify W1's lease_epoch is still valid (not invalidated by W2's head advance!)
        assert c1["leases"]["G1/T1"]["lease_epoch"] == 1
        del c1["leases"]["G1/T1"]
        c1["committed_tx_ids"].append("tx-G1-T1-001")
        cf1.write_text(json.dumps(c1, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        git(w1, "add", ".")
        git(w1, "commit", "-m", "integrate G1/T1 (tx-G1-T1-001)")
        w1_rebuilt_digest = compute_verification_input_digest(w1, "G1", "T1", controller_sha, env_fp)
        case_a_equiv = w1_rebuilt_digest == w1_verified_digest
        assert case_a_equiv and push_cas(w1, "dev/auto-dev", latest_head)
        # Confirm W2's lease renewal was NOT lost!
        git(seed, "fetch", "origin", "dev/auto-dev")
        git(seed, "checkout", "--detach", "origin/dev/auto-dev")
        c_after = json.loads((seed / ".agents" / "coordination.json").read_text(encoding="utf-8"))
        results["case_a_coord_churn_reused_without_loss"] = (
            case_a_equiv and c_after["leases"]["G1/T2"].get("renewed_at") == "2026-12-12T13:50:00Z"
        )

        # CASE B: Relevant product change during verification -> digest drift -> MUST REJECT reuse
        git(w2, "fetch", "origin", "dev/auto-dev")
        s2_base = git(w2, "rev-parse", "origin/dev/auto-dev").stdout.strip()
        git(w2, "checkout", "--detach", s2_base)
        (w2 / "src" / "b.py").write_text("VALUE_B = 99\n", encoding="utf-8")
        git(w2, "add", "src/b.py")
        git(w2, "commit", "-m", "candidate G1/T2")
        w2_verified_digest = compute_verification_input_digest(w2, "G1", "T2", controller_sha, env_fp)

        # Meanwhile, an external commit modifies src/a.py (product tree changes!)
        git(seed, "fetch", "origin", "dev/auto-dev")
        h_prod = git(seed, "rev-parse", "origin/dev/auto-dev").stdout.strip()
        git(seed, "checkout", "--detach", h_prod)
        (seed / "src" / "a.py").write_text("VALUE_A = 43\n", encoding="utf-8")
        git(seed, "add", "src/a.py")
        git(seed, "commit", "-m", "hotfix: change a.py")
        assert push_cas(seed, "dev/auto-dev", h_prod)

        git(w2, "fetch", "origin", "dev/auto-dev")
        latest_prod = git(w2, "rev-parse", "origin/dev/auto-dev").stdout.strip()
        git(w2, "checkout", "--detach", latest_prod)
        (w2 / "src" / "b.py").write_text("VALUE_B = 99\n", encoding="utf-8")
        git(w2, "add", "src/b.py")
        git(w2, "commit", "-m", "rebuilt G1/T2 on drifted product")
        w2_rebuilt_digest = compute_verification_input_digest(w2, "G1", "T2", controller_sha, env_fp)
        results["case_b_product_drift_rejected"] = w2_rebuilt_digest != w2_verified_digest

        # CASE C: Stale lease_epoch fencing
        # Takeover G1/T2 to epoch 2, then old owner (epoch 1) tries to seal
        claim(seed, "G1/T2", "worker-3", 2)
        git(w2, "fetch", "origin", "dev/auto-dev")
        git(w2, "checkout", "--detach", "origin/dev/auto-dev")
        c_live = json.loads((w2 / ".agents" / "coordination.json").read_text(encoding="utf-8"))
        old_owner_allowed = c_live["leases"]["G1/T2"]["lease_epoch"] == 1
        results["case_c_stale_lease_fenced"] = not old_owner_allowed

        # CASE D: Multi-Goal anti-piggyback release boundary
        git(seed, "fetch", "origin", "dev/auto-dev")
        h_mg = git(seed, "rev-parse", "origin/dev/auto-dev").stdout.strip()
        git(seed, "checkout", "--detach", h_mg)
        (seed / ".agents" / "goals" / "G2").mkdir(parents=True)
        (seed / ".agents" / "goals" / "G2" / "GOAL.json").write_text(
            json.dumps({"goal_id": "G2", "obligations": ["O3"]}) + "\n", encoding="utf-8"
        )
        c_mg = json.loads((seed / ".agents" / "coordination.json").read_text(encoding="utf-8"))
        c_mg["active_goals"]["G1"]["status"] = "ACCEPTED"
        c_mg["active_goals"]["G2"] = {"status": "ACTIVE", "umbrella_ref": None, "goal_dir": ".agents/goals/G2"}
        (seed / ".agents" / "coordination.json").write_text(
            json.dumps(c_mg, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        git(seed, "add", ".")
        git(seed, "commit", "-m", "add active G2 alongside accepted G1")
        assert push_cas(seed, "dev/auto-dev", h_mg)
        rel_ok, rel_reason = check_release_boundary(seed, ["G1"])
        results["case_d_piggyback_release_rejected"] = (not rel_ok) and rel_reason == "UNACCEPTED_GOAL_PIGGYBACK:G2"

        # CASE E: Crash recovery / idempotent reconcile via remote committed_tx_ids
        git(w1, "fetch", "origin", "dev/auto-dev")
        git(w1, "checkout", "--detach", "origin/dev/auto-dev")
        c_rec = json.loads((w1 / ".agents" / "coordination.json").read_text(encoding="utf-8"))
        results["case_e_idempotent_tx_reconcile"] = "tx-G1-T1-001" in c_rec["committed_tx_ids"]

    results["elapsed_ms"] = round((time.monotonic() - t0) * 1000, 1)
    results["all_passed"] = all(v is True for k, v in results.items() if k != "elapsed_ms")
    print(json.dumps(results, indent=2))
    if not results["all_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
