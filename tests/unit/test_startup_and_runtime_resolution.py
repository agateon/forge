"""Targeted verification for Forge startup entrypoint, orthogonal runtime_resolution,
auto-harness detection, and real end-to-end Driver-managed / Host-Driver loops.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime/scripts"
INSTALL_SH = REPO_ROOT / "templates/install.sh"

sys.path.insert(0, str(RUNTIME_SCRIPTS))
from forge_lib import config_policy  # noqa: E402


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )


def _init_host_with_origin(tmp_path: Path, name: str) -> tuple[Path, Path]:
    bare = tmp_path / f"{name}.git"
    bare.mkdir(parents=True, exist_ok=True)
    _git(bare, "init", "--bare")

    host = tmp_path / name
    host.mkdir(parents=True, exist_ok=True)
    _git(host, "init")
    _git(host, "config", "user.email", "forge-test@example.com")
    _git(host, "config", "user.name", "Forge Test")
    (host / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    _git(host, "add", "README.md")
    _git(host, "commit", "-m", "init")
    _git(host, "branch", "-M", "main")
    _git(host, "remote", "add", "origin", str(bare))
    _git(host, "push", "-u", "origin", "main")
    _git(host, "checkout", "-b", "dev/auto-dev")
    _git(host, "push", "-u", "origin", "dev/auto-dev")

    inst = subprocess.run(
        ["sh", str(INSTALL_SH), str(host), "--offline", "--source-dir", str(REPO_ROOT)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert inst.returncode == 0, inst.stderr + inst.stdout
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "chore: install Forge")
    _git(host, "push", "origin", "dev/auto-dev")
    return host, bare


def _build_no_cli_path(tmp_path: Path, extra_dirs: list[Path] | None = None) -> str:
    """Construct a deterministic PATH with git/sh/python3 but zero native agent CLIs."""
    safe_bin = tmp_path / "_safe_bin"
    safe_bin.mkdir(parents=True, exist_ok=True)
    for tool in ("git", "sh", "env", "python3"):
        found = shutil.which(tool)
        if found:
            link = safe_bin / tool
            if not link.exists():
                link.symlink_to(found)
    parts = [str(d) for d in (extra_dirs or [])] + [str(safe_bin)]
    return os.pathsep.join(parts)


def test_fresh_install_startup_entrypoint_and_claude_skill_mirror(tmp_path: Path) -> None:
    """Fresh install mirrors SKILL.md to .claude/skills/, converges AGENTS/CLAUDE entrypoint,
    and breaks the STOP_GOAL_COMPLETED -> status dead-end via next_action.driver_command & entry_hint."""
    host, _ = _init_host_with_origin(tmp_path, "fresh-entry")

    agents_skill = host / ".agents/skills/autodev-protocol/SKILL.md"
    claude_skill = host / ".claude/skills/autodev-protocol/SKILL.md"
    assert agents_skill.is_file()
    assert claude_skill.is_file()
    assert "../../../.agents/adapters/README.md" in claude_skill.read_text(encoding="utf-8")
    hyg = subprocess.run(
        [sys.executable, str(host / ".agents/scripts/hygiene_check.py")],
        cwd=host,
        capture_output=True,
        text=True,
    )
    assert hyg.returncode == 0, hyg.stdout + hyg.stderr

    for fname in ("AGENTS.md", "CLAUDE.md"):
        txt = (host / fname).read_text(encoding="utf-8")
        assert "proto.py project-decide --json" in txt
        assert "next_action.driver_command" in txt
        assert "v0.5.3" not in txt

    res = subprocess.run(
        [sys.executable, str(host / ".agents/scripts/proto.py"), "project-decide", "--json"],
        cwd=host,
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(res.stdout)
    assert data["project_action"] == "STOP_GOAL_COMPLETED"
    rr = data["runtime_resolution"]
    for key in ("control_plane", "trigger", "transport", "adapter", "driver_command", "degradation_reasons"):
        assert key in rr
    na = data["next_action"]
    assert "init-goal --from-json" in na["driver_command"]
    assert "init-goal" in na["entry_hint"]


def test_probe_capabilities_fixes_false_tier3_and_recognizes_custom_harness_cmd(tmp_path: Path) -> None:
    """Plain ci.yml must NOT trigger tier_3; FORGE_HARNESS_CMD must count as cli_harness and resolve external_loop;
    default_adapter=connector-3d must resolve connector_ci."""
    host, _ = _init_host_with_origin(tmp_path, "probe-matrix")

    wf_dir = host / ".github/workflows"
    wf_dir.mkdir(parents=True, exist_ok=True)
    (wf_dir / "ci.yml").write_text("name: CI\non:\n  push:\njobs:\n  test:\n    runs-on: ubuntu-latest\n", encoding="utf-8")

    rep_plain = config_policy.probe_capabilities(
        host,
        which_fn=lambda name: "/usr/bin/git" if name == "git" else None,
        check_remote=False,
    )
    assert rep_plain["highest_supported_tier"] == "tier_4"
    rr_plain = rep_plain["runtime_resolution"]
    assert rr_plain["control_plane"] == "host_driver"
    assert rr_plain["trigger"] == "on_demand"
    assert rr_plain["transport"] == "native_git"
    assert "driver-begin" in rr_plain["driver_command"]
    assert any("No native CLI harness" in r for r in rr_plain["degradation_reasons"])

    rep_custom = config_policy.probe_capabilities(
        host,
        which_fn=lambda name: f"/usr/bin/{name}" if name in {"git", "crontab"} else None,
        check_remote=False,
        custom_harness_cmd="python3 my_runner.py",
    )
    assert rep_custom["capabilities"]["cli_harnesses"]["any"] is True
    assert rep_custom["highest_supported_tier"] == "tier_2"
    rr_custom = rep_custom["runtime_resolution"]
    assert rr_custom["control_plane"] == "external_loop"
    assert rr_custom["selected_harness"] == "custom"
    assert rr_custom["driver_command"] == "sh .agents/scripts/forge-loop.sh --driver-managed --harness custom"
    assert rr_custom["trigger"] == "on_demand"

    (wf_dir / "nightly.yml").write_text("name: Nightly\non:\n  schedule:\n    - cron: '0 * * * *'\n", encoding="utf-8")
    rep_sched = config_policy.probe_capabilities(
        host,
        which_fn=lambda name: "/usr/bin/git" if name == "git" else None,
        check_remote=False,
    )
    assert rep_sched["highest_supported_tier"] == "tier_3"
    assert rep_sched["runtime_resolution"]["trigger"] == "agent_scheduled"

    cfg_path = host / ".agents/config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["protocol"]["default_adapter"] = "connector-3d"
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    rep_conn = config_policy.probe_capabilities(
        host,
        which_fn=lambda name: "/usr/bin/git" if name == "git" else None,
        check_remote=False,
    )
    rr_conn = rep_conn["runtime_resolution"]
    assert rr_conn["control_plane"] == "connector_ci"
    assert rr_conn["transport"] == "connector_3d"
    assert rr_conn["adapter"] == "connector-3d"


def test_forge_loop_auto_detects_path_harness_and_guides_host_driver_when_missing(tmp_path: Path) -> None:
    """forge-loop.py without --harness auto-detects claude on PATH instead of crashing on missing codex,
    and when no harness exists, exits 2 with explicit Host-Driver fallback guidance."""
    host, _ = _init_host_with_origin(tmp_path, "harness-autodetect")

    # 1) No harness on PATH, no FORGE_HARNESS_CMD -> exit 2 with driver-begin hint
    empty_bin = tmp_path / "empty_bin"
    empty_bin.mkdir()
    env_none = dict(os.environ)
    env_none.pop("FORGE_HARNESS_CMD", None)
    env_none.pop("FORGE_HARNESS", None)
    env_none["PATH"] = str(empty_bin)
    res_none = subprocess.run(
        [sys.executable, str(host / ".agents/scripts/forge-loop.py"), "--driver-managed", "--max-rounds", "1"],
        cwd=host,
        env=env_none,
        capture_output=True,
        text=True,
    )
    assert res_none.returncode == 2
    assert "driver-begin" in res_none.stderr

    # 2) Fake claude binary on PATH -> auto-selects claude, passes harness check, reaches STOP_GOAL_COMPLETED cleanly
    fake_bin = tmp_path / "fake_bin"
    fake_bin.mkdir()
    fake_claude = fake_bin / "claude"
    fake_claude.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_claude.chmod(fake_claude.stat().st_mode | stat.S_IXUSR)

    env_claude = dict(os.environ)
    env_claude.pop("FORGE_HARNESS_CMD", None)
    env_claude.pop("FORGE_HARNESS", None)
    env_claude["PATH"] = _build_no_cli_path(tmp_path, extra_dirs=[fake_bin])
    res_claude = subprocess.run(
        [sys.executable, str(host / ".agents/scripts/forge-loop.py"), "--driver-managed", "--max-rounds", "1", "--sleep", "0"],
        cwd=host,
        env=env_claude,
        capture_output=True,
        text=True,
    )
    assert res_claude.returncode == 0, res_claude.stdout + "\n" + res_claude.stderr
    assert "STOP_GOAL_COMPLETED" in res_claude.stdout


def test_e2e_forge_loop_auto_harness_tamper_recovery_and_host_driver(tmp_path: Path) -> None:
    """Real end-to-end test in an isolated Git repo:
    1) Init Goal G1 with T000 + T001 + T101 (calc.py).
    2) Run forge-loop.py --driver-managed WITHOUT specifying --harness (auto-detects custom via FORGE_HARNESS_CMD):
       - Round 1: T000 settles DONE.
       - Round 2: T001 creates ACCEPTANCE.json and settles IN_REVIEW (per v0.5.10 baseline review gate).
       - Round 3: T001 independent REVIEW approves -> DONE.
       - Round 4: T101 worker attempts to tamper TASKS.yaml -> deterministically blocked (WORKER_STATE_TAMPERED) & rolled back!
       - Round 5: T101 worker implements src/calc.py & tests/test_calc.py cleanly -> Driver verifies & settles IN_REVIEW.
    3) Switch to Host-Driver control plane (no CLI harness): project-decide emits driver-begin -> driver-begin ->
       independent reviewer writes review JSON -> driver-settle settles T101 DONE.
    """
    host, _ = _init_host_with_origin(tmp_path, "e2e-autonomy")

    spec = {
        "goal_id": "G1",
        "title": "Build calculator module",
        "summary": "Add src/calc.py add() function and unit test.",
        "authority_refs": ["README.md"],
        "clauses": [{"id": "G1-C1", "text": "calc.add returns sum and passes unit test"}],
        "tasks": [
            {
                "id": "T101",
                "title": "Implement src/calc.py and test",
                "write_scope": ["src/calc.py", "tests/test_calc.py"],
                "verify_cmd": f"{sys.executable} -m unittest discover -s tests",
                "depends_on": ["T001"],
            }
        ],
    }
    spec_file = host / ".tmp/g1_spec.json"
    spec_file.parent.mkdir(parents=True, exist_ok=True)
    spec_file.write_text(json.dumps(spec, indent=2), encoding="utf-8")

    init_res = subprocess.run(
        [
            sys.executable,
            str(host / ".agents/scripts/proto.py"),
            "init-goal",
            "--from-json",
            str(spec_file),
            "--acceptance-mode",
            "task",
            "--force-skip-kickoff-review",
            "--unlock",
        ],
        cwd=host,
        capture_output=True,
        text=True,
    )
    assert init_res.returncode == 0, init_res.stdout + init_res.stderr
    _git(host, "add", ".agents/")
    _git(host, "commit", "-m", "forge(G1): init Goal G1")
    _git(host, "push", "origin", "dev/auto-dev")

    marker = tmp_path / "t101_tamper_done.flag"
    worker_py = tmp_path / "sim_worker.py"
    worker_py.write_text(
        f"""import json, os, sys
from pathlib import Path

repo = Path.cwd()
contract = json.loads(Path(os.environ["FORGE_EXECUTION_CONTRACT_FILE"]).read_text(encoding="utf-8"))
tpl = dict(contract["delivery_contract"]["result_template"])
task_id = contract["task_id"]
mode = os.environ["FORGE_MODE"]
res_file = Path(os.environ["FORGE_RESULT_FILE"])
marker = Path({str(marker)!r})

if task_id == "T000":
    tpl["status"] = "DONE"
    tpl["summary"] = "Verified baseline environment."
    tpl["changed_files"] = []
    res_file.write_text(json.dumps(tpl, indent=2), encoding="utf-8")
    sys.exit(0)

if task_id == "T001" and mode == "IMPLEMENT":
    acc = repo / ".agents/goals/G1/ACCEPTANCE.json"
    acc.write_text(json.dumps({{
        "schema_version": 1,
        "goal_id": "G1",
        "title": "Build calculator module",
        "obligations": {{
            "G1-C1": {{
                "id": "G1-C1",
                "title": "calc.add works",
                "type": "automated_test",
                "verification_cmd": "{sys.executable} -m unittest discover -s tests",
                "required": True,
            }}
        }}
    }}, indent=2) + "\\n", encoding="utf-8")
    tpl["status"] = "IN_REVIEW"
    tpl["summary"] = "Established G1 ACCEPTANCE.json baseline."
    tpl["changed_files"] = [".agents/goals/G1/ACCEPTANCE.json"]
    res_file.write_text(json.dumps(tpl, indent=2), encoding="utf-8")
    sys.exit(0)

if task_id == "T001" and mode == "REVIEW":
    tpl["verdict"] = "APPROVE"
    tpl["required_obligations_passed"] = True
    tpl["findings"] = []
    tpl["summary"] = "Verified ACCEPTANCE.json baseline."
    res_file.write_text(json.dumps(tpl, indent=2), encoding="utf-8")
    sys.exit(0)

if task_id == "T101" and mode == "IMPLEMENT":
    if not marker.exists():
        marker.write_text("tampered", encoding="utf-8")
        tasks_p = repo / ".agents/goals/G1/TASKS.yaml"
        tasks_p.write_text(tasks_p.read_text(encoding="utf-8") + "\\n# rogue worker edit\\n", encoding="utf-8")
        tpl["status"] = "IN_REVIEW"
        tpl["summary"] = "Rogue edit attempt"
        tpl["changed_files"] = [".agents/goals/G1/TASKS.yaml"]
        res_file.write_text(json.dumps(tpl, indent=2), encoding="utf-8")
        sys.exit(0)
    (repo / "src").mkdir(exist_ok=True)
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "src/calc.py").write_text("def add(a: int, b: int) -> int:\\n    return a + b\\n", encoding="utf-8")
    (repo / "tests/test_calc.py").write_text(
        "import unittest\\nfrom src.calc import add\\nclass TestCalc(unittest.TestCase):\\n    def test_add(self):\\n        self.assertEqual(add(2, 3), 5)\\n",
        encoding="utf-8",
    )
    tpl["status"] = "IN_REVIEW"
    tpl["summary"] = "Implemented src/calc.py and tests/test_calc.py."
    tpl["changed_files"] = ["src/calc.py", "tests/test_calc.py"]
    res_file.write_text(json.dumps(tpl, indent=2), encoding="utf-8")
    sys.exit(0)

sys.exit(0)
""",
        encoding="utf-8",
    )

    env = dict(os.environ)
    env["FORGE_HARNESS_CMD"] = f"{sys.executable} {worker_py}"
    env.pop("FORGE_HARNESS", None)

    pd_res = subprocess.run(
        [sys.executable, str(host / ".agents/scripts/proto.py"), "project-decide", "--json"],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    pd_data = json.loads(pd_res.stdout)
    assert pd_data["runtime_resolution"]["control_plane"] == "external_loop"
    assert pd_data["next_action"]["driver_command"] == "sh .agents/scripts/forge-loop.sh --driver-managed --harness custom"

    # Run 5 rounds: R1=T000 DONE, R2=T001 IN_REVIEW, R3=T001 REVIEW->DONE, R4=T101 tamper rejected & rolled back, R5=T101 clean -> IN_REVIEW
    loop_res = subprocess.run(
        [sys.executable, str(host / ".agents/scripts/forge-loop.py"), "--driver-managed", "--max-rounds", "5", "--sleep", "0"],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
    )
    assert loop_res.returncode == 0, loop_res.stdout + "\n" + loop_res.stderr
    assert "WORKER_STATE_TAMPERED" in loop_res.stderr
    assert marker.exists(), "Tamper fault round should have executed\n" + loop_res.stdout
    assert (host / "src/calc.py").is_file(), "Recovery round should have landed src/calc.py\n" + loop_res.stdout
    assert "rogue worker edit" not in (host / ".agents/goals/G1/TASKS.yaml").read_text(encoding="utf-8")

    # Switch to Host-Driver control plane (no FORGE_HARNESS_CMD, no CLI in PATH)
    env_host = dict(os.environ)
    env_host.pop("FORGE_HARNESS_CMD", None)
    env_host.pop("FORGE_HARNESS", None)
    env_host["PATH"] = _build_no_cli_path(tmp_path)
    pd_host = subprocess.run(
        [sys.executable, str(host / ".agents/scripts/proto.py"), "project-decide", "--json"],
        cwd=host,
        env=env_host,
        capture_output=True,
        text=True,
        check=True,
    )
    pd_host_data = json.loads(pd_host.stdout)
    assert pd_host_data["next"]["task_id"] == "T101"
    assert pd_host_data["next"]["mode"] == "REVIEW"
    assert pd_host_data["runtime_resolution"]["control_plane"] == "host_driver"
    assert "driver-begin" in pd_host_data["next_action"]["driver_command"]

    beg = subprocess.run(
        [sys.executable, str(host / ".agents/scripts/proto.py"), "driver-begin", "--owner", "host-reviewer-01", "--json"],
        cwd=host,
        env=env_host,
        capture_output=True,
        text=True,
        check=True,
    )
    beg_data = json.loads(beg.stdout)
    assert beg_data["ok"] is True
    assert beg_data["task_id"] == "T101"
    assert beg_data["mode"] == "REVIEW"
    assert beg_data["session_policy"]["requires_fresh_independent_session"] is True

    review_tpl = dict(beg_data["result_template"])
    review_tpl["verdict"] = "APPROVE"
    review_tpl["required_obligations_passed"] = True
    review_tpl["findings"] = []
    review_tpl["summary"] = "Independent review verified src/calc.py and unittest pass."
    review_result = host / ".tmp/worker-result.json"
    review_result.write_text(json.dumps(review_tpl, indent=2), encoding="utf-8")

    settle = subprocess.run(
        [sys.executable, str(host / ".agents/scripts/proto.py"), "driver-settle", "--result-file", str(review_result), "--json"],
        cwd=host,
        env=env_host,
        capture_output=True,
        text=True,
        check=True,
    )
    settle_data = json.loads(settle.stdout)
    assert settle_data["ok"] is True
    assert settle_data["task_id"] == "T101"
    assert settle_data["effective_verdict"] == "APPROVE"
    assert settle_data["unlocked"] is True
    assert settle_data["next_decision"]["task_id"] == "T998"


def test_init_goal_schema_template_validates_dry_run_and_invalid_spec_prints_hint(tmp_path: Path) -> None:
    """proto.py init-goal --schema outputs a minimal valid JSON spec that passes --dry-run,
    and invalid specs print the --schema hint for cold-start Agents."""
    host, _ = _init_host_with_origin(tmp_path, "init-schema-hint")

    schema_res = subprocess.run(
        [sys.executable, str(host / ".agents/scripts/proto.py"), "init-goal", "--schema"],
        cwd=host,
        capture_output=True,
        text=True,
        check=True,
    )
    spec_obj = json.loads(schema_res.stdout)
    assert spec_obj["goal_id"] == "G1"
    spec_file = host / ".tmp/schema_example.json"
    spec_file.parent.mkdir(parents=True, exist_ok=True)
    spec_file.write_text(schema_res.stdout, encoding="utf-8")

    dry = subprocess.run(
        [sys.executable, str(host / ".agents/scripts/proto.py"), "init-goal", "--from-json", str(spec_file), "--dry-run"],
        cwd=host,
        capture_output=True,
        text=True,
    )
    assert dry.returncode == 0, dry.stdout + dry.stderr

    bad_file = host / ".tmp/bad_spec.json"
    bad_file.write_text(json.dumps({"goal_id": "G1", "title": "Missing clauses"}), encoding="utf-8")
    bad = subprocess.run(
        [sys.executable, str(host / ".agents/scripts/proto.py"), "init-goal", "--from-json", str(bad_file)],
        cwd=host,
        capture_output=True,
        text=True,
    )
    assert bad.returncode == 1
    assert "init-goal --schema" in bad.stdout
