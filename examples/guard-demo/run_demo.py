#!/usr/bin/env python3
"""5-minute zero-network runnable demo & counterexample for `forge guard`.

Demonstrates stateless Forge Guard enforcement in an isolated temporary Git repo:
  1. `guard init` never creates coordination.json, GOAL.md, or TASKS.yaml.
  2. `guard verify --cmd ...` creates a candidate-bound receipt.
  3. Counterexample A — same-session self-review is REJECTED (exit != 0).
  4. Counterexample B — stale receipt after editing a file is REJECTED (exit != 0).
  5. Happy path — fresh receipt + independent reviewer session PASSES (exit 0).

Stdlib-only. Zero API keys. Zero network calls. Leaves the caller repo untouched.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PROTO_PY = REPO_ROOT / "runtime" / "scripts" / "proto.py"


def _run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def _git_init(repo: Path) -> None:
    for args in (
        ["git", "init", "-b", "main"],
        ["git", "config", "user.name", "Forge Demo"],
        ["git", "config", "user.email", "demo@example.invalid"],
    ):
        proc = _run(args, repo)
        if proc.returncode != 0:
            raise RuntimeError(f"git setup failed ({args}): {proc.stderr or proc.stdout}")
    (repo / "app.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    (repo / "test_app.py").write_text(
        "from app import add\nassert add(2, 3) == 5\nprint('ok')\n",
        encoding="utf-8",
    )
    _run(["git", "add", "app.py", "test_app.py"], repo)
    proc = _run(["git", "commit", "-m", "init: demo repo"], repo)
    if proc.returncode != 0:
        raise RuntimeError(f"git commit failed: {proc.stderr or proc.stdout}")


def _guard(repo: Path, *args: str) -> tuple[int, dict[str, object]]:
    proc = _run([sys.executable, str(PROTO_PY), "--repo-root", str(repo), "guard", *args, "--json"], repo)
    payload: dict[str, object] = {}
    if proc.stdout.strip():
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError:
            payload = {"raw_stdout": proc.stdout.strip()}
    if proc.stderr.strip() and "raw_stderr" not in payload:
        payload.setdefault("stderr", proc.stderr.strip())
    return proc.returncode, payload


def run_demo() -> dict[str, object]:
    """Execute all guard demo scenarios inside an ephemeral temp Git repository."""
    with tempfile.TemporaryDirectory(prefix="forge-guard-demo-") as tmp:
        demo_repo = Path(tmp) / "repo"
        demo_repo.mkdir()
        review_dir = Path(tmp) / "reviews"
        review_dir.mkdir()
        _git_init(demo_repo)

        init_rc, init_out = _guard(demo_repo, "init")
        stateless_ok = not any(
            (demo_repo / rel).exists()
            for rel in (
                ".agents/coordination.json",
                ".agents/current/GOAL.md",
                ".agents/current/TASKS.yaml",
            )
        )
        branch_proc = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"], demo_repo)
        branch_unchanged = branch_proc.stdout.strip() == "main"

        head_sha = _run(["git", "rev-parse", "HEAD"], demo_repo).stdout.strip()

        verify_rc, verify_out = _guard(
            demo_repo,
            "verify",
            "--cmd",
            f"{sys.executable} test_app.py",
            "--session-id",
            "session-impl-01",
        )

        # Counterexample A: same-session self-review must be rejected
        self_review = review_dir / "self-review.json"
        self_review.write_text(
            json.dumps(
                {
                    "verdict": "PASS",
                    "candidate_sha": head_sha,
                    "reviewer_session_id": "session-impl-01",
                    "findings": [],
                }
            )
            + "\n",
            encoding="utf-8",
        )
        self_rc, self_out = _guard(demo_repo, "check", "--review-file", str(self_review))

        # Happy path: independent reviewer session must pass
        indep_review = review_dir / "indep-review.json"
        indep_review.write_text(
            json.dumps(
                {
                    "verdict": "PASS",
                    "candidate_sha": head_sha,
                    "reviewer_session_id": "session-review-02",
                    "findings": [],
                }
            )
            + "\n",
            encoding="utf-8",
        )
        pass_rc, pass_out = _guard(demo_repo, "check", "--review-file", str(indep_review))

        # Counterexample B: stale receipt after mutating source must be rejected
        (demo_repo / "app.py").write_text("def add(a: int, b: int) -> int:\n    return a + b + 1\n", encoding="utf-8")
        stale_rc, stale_out = _guard(demo_repo, "check", "--review-file", str(indep_review))

        summary: dict[str, object] = {
            "init": {"exit_code": init_rc, "stateless_ok": stateless_ok, "branch_unchanged": branch_unchanged, "output": init_out},
            "verify": {"exit_code": verify_rc, "output": verify_out},
            "counterexample_self_review": {"exit_code": self_rc, "rejected": self_rc != 0, "output": self_out},
            "happy_path_independent_review": {"exit_code": pass_rc, "passed": pass_rc == 0, "output": pass_out},
            "counterexample_stale_receipt": {"exit_code": stale_rc, "rejected": stale_rc != 0, "output": stale_out},
        }
        summary["all_assertions_passed"] = bool(
            init_rc == 0
            and stateless_ok
            and branch_unchanged
            and verify_rc == 0
            and self_rc != 0
            and pass_rc == 0
            and stale_rc != 0
        )
        return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zero-network Forge Guard counterexample demo.")
    parser.add_argument("--json", action="store_true", help="Emit full JSON summary.")
    args = parser.parse_args(argv)

    summary = run_demo()
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print("Forge Guard 5-minute Zero-Network Demo")
        print(f"  1. init stateless & branch intact: {summary['init']['stateless_ok'] and summary['init']['branch_unchanged']}")  # type: ignore[index]
        print(f"  2. verify receipt exit_code:       {summary['verify']['exit_code']}")  # type: ignore[index]
        print(f"  3. self-review rejected:           {summary['counterexample_self_review']['rejected']} (exit {summary['counterexample_self_review']['exit_code']})")  # type: ignore[index]
        print(f"  4. independent review passed:      {summary['happy_path_independent_review']['passed']} (exit {summary['happy_path_independent_review']['exit_code']})")  # type: ignore[index]
        print(f"  5. stale receipt rejected:         {summary['counterexample_stale_receipt']['rejected']} (exit {summary['counterexample_stale_receipt']['exit_code']})")  # type: ignore[index]
        print(f"Result: {'PASS' if summary['all_assertions_passed'] else 'FAIL'}")

    return 0 if summary["all_assertions_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
