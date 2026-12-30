"""Unit and contract tests for Forge v0.4.0 T402 (F4-C1):
- Updated README.md / README.zh-CN.md without stale v0.2.2 examples
- Self-contained runtime/skills/autodev-protocol/SKILL.md routing + 4-tier capability table + receipt
- Verifiable proto.py configure transaction & proto.py probe-capabilities (zero secret/env inspection)
- Non-destructive AGENTS.md / CLAUDE.md pointer merge in templates/install.sh with upgrade idempotency
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_SH = REPO_ROOT / "templates/install.sh"
CONFIG_POLICY_PATH = REPO_ROOT / "runtime/scripts/forge_lib/config_policy.py"


def _load_config_policy():
    spec = importlib.util.spec_from_file_location("forge_config_policy_t402", CONFIG_POLICY_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


config_policy = _load_config_policy()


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
    return host


def _install(host: Path, *extra_args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["sh", str(INSTALL_SH), str(host), "--source-dir", str(REPO_ROOT), *extra_args],
        capture_output=True,
        text=True,
        env=_clean_env(),
    )


def _host_proto(host: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", *args],
        cwd=host,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=check,
    )


# contract: F4-C1
def test_readmes_replace_stale_v022_and_document_intent_commands() -> None:
    """README.md and README.zh-CN.md drop stale v0.2.2 examples and document versioned install + intent usage."""
    en = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    zh = (REPO_ROOT / "README.zh-CN.md").read_text(encoding="utf-8")
    tag = "v" + (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()

    for name, text in (("README.md", en), ("README.zh-CN.md", zh)):
        assert "v0.2.2" not in text, f"Stale v0.2.2 reference still present in {name}"
        assert f"/agateon/forge/{tag}/templates/install.sh" in text, f"Expected pinned {tag} install URL in {name}"
        assert f"FORGE_REF={tag}" in text and f"--ref {tag}" in text
        assert "proto.py configure" in text
        assert "proto.py probe-capabilities" in text
        assert "<!-- FORGE:BEGIN -->" in text

    for intent_token in ("Install", "Configure", "Pause", "Upgrade"):
        assert intent_token in en
    for intent_token in ("接入", "配置", "暂停", "升级"):
        assert intent_token in zh


# contract: F4-C1
def test_skill_md_is_self_contained_with_4_tier_capability_table_and_receipt() -> None:
    """runtime/skills/autodev-protocol/SKILL.md is self-contained with intent routing, 4-tier table, and receipt."""
    skill = (REPO_ROOT / "runtime/skills/autodev-protocol/SKILL.md").read_text(encoding="utf-8")
    assert "ADOPTION-GUIDE.md" not in skill, "Installed SKILL.md must not depend on external ADOPTION-GUIDE.md"
    assert "3-zone workspace boundary" in skill
    assert "proto.py configure" in skill
    assert "proto.py probe-capabilities" in skill
    assert "Verifiable Setup Receipt" in skill
    for tier in ("Tier 1", "Tier 2", "Tier 3", "Tier 4"):
        assert tier in skill, f"Missing {tier} in SKILL.md 4-tier capability table"
    for keyword in ("Program event-driven", "Program scheduled", "Agent scheduled", "Interactive"):
        assert keyword in skill, f"Missing {keyword!r} in SKILL.md"
    for route in ("Adopt / install Forge", "Enable / configure / adjust Forge", "Pause / resume / stop & revoke Forge", "Upgrade Forge"):
        assert route in skill, f"Missing intent route {route!r} in SKILL.md"


# contract: F4-C1
def test_proto_configure_validation_defaults_receipt_and_stop_resume_revoke(tmp_path: Path) -> None:
    """proto.py configure validates inputs, preserves host config keys, emits setup receipt, and enforces revoke rules."""
    host = _init_host(tmp_path, "host-configure")
    assert _install(host).returncode == 0

    cfg_path = host / ".agents/config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "project_name": "MyHostApp",
                "integration_branch": "dev/auto-dev",
                "hygiene": {"ignore_globs": ["vendor/**"]},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    # 1. Dry-run defaults do not mutate file and never silently enable continuous mode
    dry = _host_proto(host, "configure", "--dry-run", "--json")
    assert dry.returncode == 0, dry.stderr + dry.stdout
    dry_rec = json.loads(dry.stdout)
    assert dry_rec["status"] == "dry_run"
    assert dry_rec["applied"] is False
    assert dry_rec["effective_mode"] == "single_goal"
    assert dry_rec["policy"]["mode"] == "single_goal"
    assert "project_policy" not in json.loads(cfg_path.read_text(encoding="utf-8"))

    # 2. Configure continuous mode + GitHub repo + max-goals + authorization_ref
    ok = _host_proto(
        host,
        "configure",
        "--mode",
        "continuous",
        "--github-repo",
        "agateon/sample-host",
        "--enable-github",
        "--authorization-ref",
        "user-auth-2026-12",
        "--max-goals",
        "3",
        "--json",
    )
    assert ok.returncode == 0, ok.stderr + ok.stdout
    rec = json.loads(ok.stdout)
    assert rec["status"] == "ok"
    assert rec["applied"] is True
    assert rec["config_path"] == ".agents/config.json"
    assert rec["effective_mode"] == "bounded_continuous"
    assert rec["policy"]["mode"] == "bounded_continuous"
    assert rec["policy"]["max_goals"] == 3
    assert rec["policy"]["input_sources"]["github_repo"] == "agateon/sample-host"
    assert rec["policy"]["input_sources"]["github_enabled"] is True
    assert "github_issue" in rec["policy"]["allowed_sources"]
    assert "pr_review" in rec["policy"]["allowed_sources"]
    assert rec["warnings"] == []

    # Host keys preserved intact
    saved = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert saved["project_name"] == "MyHostApp"
    assert saved["hygiene"]["ignore_globs"] == ["vendor/**"]

    # 3. Validation errors rejected cleanly without corrupting config
    bad_repo = _host_proto(host, "configure", "--github-repo", "not-a-repo", "--json")
    assert bad_repo.returncode == 1
    assert json.loads(bad_repo.stdout)["status"] == "error"

    bad_mode = _host_proto(host, "configure", "--mode", "turbo_unlimited", "--json")
    assert bad_mode.returncode == 1

    bad_goals = _host_proto(host, "configure", "--max-goals", "0", "--json")
    assert bad_goals.returncode == 1

    bad_conflict = _host_proto(host, "configure", "--stop", "--resume", "--json")
    assert bad_conflict.returncode == 1

    # 4. Pause (--stop) -> Resume (--resume)
    paused = _host_proto(host, "configure", "--stop", "--json")
    assert paused.returncode == 0
    assert json.loads(paused.stdout)["effective_mode"] == "stopped"

    resumed = _host_proto(host, "configure", "--resume", "--json")
    assert resumed.returncode == 0
    assert json.loads(resumed.stdout)["effective_mode"] == "bounded_continuous"

    # 5. Revoke (--revoke) -> Resume without fresh --authorization-ref MUST fail; with new ref succeeds
    revoked = _host_proto(host, "configure", "--revoke", "--json")
    assert revoked.returncode == 0
    assert json.loads(revoked.stdout)["effective_mode"] == "revoked"

    bad_resume = _host_proto(host, "configure", "--resume", "--json")
    assert bad_resume.returncode == 1
    assert "re-authorize" in bad_resume.stdout

    reauth = _host_proto(host, "configure", "--resume", "--authorization-ref", "user-auth-v2", "--json")
    assert reauth.returncode == 0
    reauth_rec = json.loads(reauth.stdout)
    assert reauth_rec["effective_mode"] == "bounded_continuous"
    assert reauth_rec["policy"]["authorization_revoked"] is False
    assert reauth_rec["policy"]["authorization_ref"] == "user-auth-v2"


# contract: F4-C1
def test_proto_probe_capabilities_honest_4_tiers_and_zero_env_reads(tmp_path: Path) -> None:
    """probe-capabilities classifies Tier 1..4 honestly and never reads environment variables for tokens/secrets."""
    # Static check: config_policy.py never touches os.environ
    tree = ast.parse(CONFIG_POLICY_PATH.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "environ":
            raise AssertionError("config_policy.py must never inspect os.environ")

    host = _init_host(tmp_path, "host-probe")
    assert _install(host).returncode == 0

    # CLI execution works cleanly
    cli_res = _host_proto(host, "probe-capabilities", "--json")
    assert cli_res.returncode == 0, cli_res.stderr + cli_res.stdout
    cli_json = json.loads(cli_res.stdout)
    assert cli_json["highest_supported_tier"] in {"tier_1", "tier_2", "tier_3", "tier_4"}
    assert isinstance(cli_json["missing_capabilities"], list)
    assert isinstance(cli_json["degradation_reason"], str) and cli_json["degradation_reason"]

    # Tier 4: only git available, no scheduler/workflows/cli harness
    t4 = config_policy.probe_capabilities(host, which_fn=lambda name: "/usr/bin/git" if name == "git" else None)
    assert t4["highest_supported_tier"] == "tier_4"
    assert t4["tier_label"] == "interactive"
    assert t4["zero_idle_model_cost"] is False

    # Tier 3: git + crontab, no CLI harness binary
    t3 = config_policy.probe_capabilities(
        host,
        which_fn=lambda name: f"/usr/bin/{name}" if name in {"git", "crontab"} else None,
    )
    assert t3["highest_supported_tier"] == "tier_3"
    assert t3["tier_label"] == "agent_scheduled"
    assert t3["zero_idle_model_cost"] is False

    # Tier 2: git + crontab + codex CLI harness
    t2 = config_policy.probe_capabilities(
        host,
        which_fn=lambda name: f"/usr/bin/{name}" if name in {"git", "crontab", "codex"} else None,
    )
    assert t2["highest_supported_tier"] == "tier_2"
    assert t2["tier_label"] == "program_scheduled"
    assert t2["zero_idle_model_cost"] is True

    # Tier 1: add verified event-trigger workflow + gh + codex
    wf_dir = host / ".github/workflows"
    wf_dir.mkdir(parents=True, exist_ok=True)
    (wf_dir / "forge-events.yml").write_text(
        "on:\n  issues:\n    types: [opened]\njobs:\n  triage:\n    steps:\n      - run: python3 .agents/scripts/proto.py project-decide --json\n",
        encoding="utf-8",
    )
    t1 = config_policy.probe_capabilities(
        host,
        which_fn=lambda name: f"/usr/bin/{name}" if name in {"git", "gh", "codex"} else None,
    )
    assert t1["highest_supported_tier"] == "tier_1"
    assert t1["tier_label"] == "program_event_driven"
    assert t1["zero_idle_model_cost"] is True


# contract: F4-C1
def test_install_sh_non_destructive_agents_and_claude_pointer_merge_idempotent(tmp_path: Path) -> None:
    """templates/install.sh merges delimited Forge pointer blocks into existing AGENTS.md/CLAUDE.md non-destructively and idempotently."""
    syn = subprocess.run(["sh", "-n", str(INSTALL_SH)], capture_output=True, text=True)
    assert syn.returncode == 0, syn.stderr

    host = _init_host(tmp_path, "host-pointer-merge")
    custom_agents = "# My Existing Project Rules\n\n- Always run `npm test` before PR.\n- Never touch legacy/ directory.\n"
    custom_claude = "# Existing Claude Instructions\n\n- Use strict TypeScript.\n"
    (host / "AGENTS.md").write_text(custom_agents, encoding="utf-8")
    (host / "CLAUDE.md").write_text(custom_claude, encoding="utf-8")

    # 1. First install appends delimited pointer block while preserving 100% of user text
    res1 = _install(host)
    assert res1.returncode == 0, res1.stderr + res1.stdout

    agents_after_1 = (host / "AGENTS.md").read_text(encoding="utf-8")
    claude_after_1 = (host / "CLAUDE.md").read_text(encoding="utf-8")
    assert custom_agents.strip() in agents_after_1
    assert custom_claude.strip() in claude_after_1
    assert agents_after_1.count("<!-- FORGE:BEGIN -->") == 1
    assert agents_after_1.count("<!-- FORGE:END -->") == 1
    assert ".agents/skills/autodev-protocol/SKILL.md" in agents_after_1
    assert claude_after_1.count("<!-- FORGE:BEGIN -->") == 1
    assert claude_after_1.count("<!-- FORGE:END -->") == 1
    assert ".agents/skills/autodev-protocol/SKILL.md" in claude_after_1

    # 2. Second install (upgrade) is 100% byte-for-byte idempotent
    res2 = _install(host)
    assert res2.returncode == 0, res2.stderr + res2.stdout
    assert (host / "AGENTS.md").read_text(encoding="utf-8") == agents_after_1
    assert (host / "CLAUDE.md").read_text(encoding="utf-8") == claude_after_1

    # 3. User text added AFTER the block + stale content INSIDE the block: upgrade refreshes only inside block
    tampered = agents_after_1.replace("Full protocol reference", "STALE_POINTER_TEXT") + "\n## Custom Footer\nKeep this footer.\n"
    (host / "AGENTS.md").write_text(tampered, encoding="utf-8")
    res3 = _install(host)
    assert res3.returncode == 0, res3.stderr + res3.stdout
    agents_after_3 = (host / "AGENTS.md").read_text(encoding="utf-8")
    assert custom_agents.strip() in agents_after_3
    assert "## Custom Footer\nKeep this footer." in agents_after_3
    assert "STALE_POINTER_TEXT" not in agents_after_3
    assert "Full protocol reference" in agents_after_3
    assert agents_after_3.count("<!-- FORGE:BEGIN -->") == 1


# contract: F4-C1
# contract: F4-C3
def test_configure_github_policy_wired_into_discover_project_decide_and_loop(tmp_path: Path, monkeypatch) -> None:
    """proto.py configure --enable-github --github-repo org/repo drives discover_inputs, project-decide, and forge-loop without --fetch-github."""
    host = _init_host(tmp_path, "host-gh-wiring")
    (host / ".agents/current").mkdir(parents=True, exist_ok=True)
    assert _install(host).returncode == 0

    # Put host in dormant halted state with NO origin remote (must use configured github_repo)
    (host / ".agents/lock.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "status": "halted",
                "owner": "",
                "task_id": "",
                "fencing_token": 5,
                "acquired_at": "",
                "heartbeat_at": "",
                "expire_at": "",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (host / ".agents/current/TASKS.yaml").write_text('goal_id: ""\ntasks: []\n', encoding="utf-8")

    # Configure continuous mode + GitHub repo + enable_github via proto.py configure
    cfg_res = _host_proto(
        host,
        "configure",
        "--mode",
        "continuous",
        "--authorization-ref",
        "AUTH-1",
        "--enable-github",
        "--github-repo",
        "org/repo",
        "--json",
    )
    assert cfg_res.returncode == 0, cfg_res.stderr + cfg_res.stdout

    # Load candidate runtime proto.py module directly to test with mocked GitHub HTTP/gh page fetcher
    proto_path = REPO_ROOT / "runtime/scripts/proto.py"
    spec = importlib.util.spec_from_file_location("forge_proto_t407", proto_path)
    assert spec and spec.loader
    proto_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(proto_mod)

    requested_endpoints: list[str] = []

    def fake_get_page(_repo_root: Path, endpoint: str):
        requested_endpoints.append(endpoint)
        if endpoint.startswith("repos/org/repo/issues?"):
            return (
                [
                    {
                        "number": 42,
                        "title": "Wire config policy",
                        "body": "Honor config.json without --fetch-github",
                        "state": "open",
                        "labels": [{"name": "bug"}],
                        "html_url": "https://github.com/org/repo/issues/42",
                        "updated_at": "2026-12-10T10:00:00Z",
                    }
                ],
                None,
                [],
            )
        return ([], None, [])

    monkeypatch.setattr(proto_mod, "_github_api_get_page", fake_get_page)

    # 1. discover_inputs with NO fetch_github argument honors config.json github_enabled=true & github_repo='org/repo'
    disc = proto_mod.discover_inputs(host)
    assert disc["github_discovery_effective"] is True
    assert disc["configured_github_repo"] == "org/repo"
    assert disc["source_error"] is False
    assert any(ep.startswith("repos/org/repo/issues?") for ep in requested_endpoints)
    assert any(item["source_id"] == "issue:org/repo#42" for item in disc["actionable"])

    # 2. compute_project_decision with NO fetch_github argument invokes GitHub discovery & returns TRIAGE_AND_INIT_GOAL
    requested_endpoints.clear()
    dec = proto_mod.compute_project_decision(host, allow_any_branch=True)
    assert dec["project_action"] == "TRIAGE_AND_INIT_GOAL"
    assert dec["github_discovery_effective"] is True
    assert dec["configured_github_repo"] == "org/repo"
    assert any(item["source_id"] == "issue:org/repo#42" for item in dec["discovered_inputs"])
    assert any(ep.startswith("repos/org/repo/issues?") for ep in requested_endpoints)

    # 3. Explicit fetch_github=False still overrides config when requested
    requested_endpoints.clear()
    dec_off = proto_mod.compute_project_decision(host, fetch_github=False, allow_any_branch=True)
    assert dec_off["github_discovery_effective"] is False
    assert dec_off["project_action"] == "WAIT_FOR_WORK"
    assert requested_endpoints == []

    # 4. GitHub source_error must NOT silently collapse into WAIT_FOR_WORK
    def failing_get_page(_repo_root: Path, endpoint: str):
        return (None, None, [f"github(http): 401 Unauthorized on {endpoint}"])

    monkeypatch.setattr(proto_mod, "_github_api_get_page", failing_get_page)
    dec_err = proto_mod.compute_project_decision(host, allow_any_branch=True)
    assert dec_err["project_action"] == "ERROR"
    assert dec_err["source_error"] is True
    assert dec_err["discovery_errors"]
    assert dec_err["github_discovery_effective"] is True


# contract: F4-C1
# contract: F4-C3
def test_probe_capabilities_3_layer_capability_matrix(tmp_path: Path) -> None:
    """probe_capabilities separates component_present, configured, and actually_usable for github, scheduler, and harness."""
    host = _init_host(tmp_path, "host-matrix")
    assert _install(host).returncode == 0

    def fake_run(auth_ok: bool, cron_ok: bool = False):
        def _runner(cmd: list[str], cwd: Path, *, timeout: float = 5.0):
            if cmd[:2] == ["git", "rev-parse"]:
                return subprocess.CompletedProcess(cmd, 0, stdout="true\n", stderr="")
            if cmd[:3] == ["git", "remote", "get-url"]:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="no origin")
            if cmd[:3] == ["gh", "auth", "status"]:
                return subprocess.CompletedProcess(cmd, 0 if auth_ok else 1, stdout="", stderr="" if auth_ok else "not logged in")
            if len(cmd) == 2 and cmd[1] == "--version":
                return subprocess.CompletedProcess(cmd, 0, stdout=f"{cmd[0]} 0.1.0\n", stderr="")
            if cmd[:2] == ["crontab", "-l"]:
                return subprocess.CompletedProcess(
                    cmd,
                    0 if cron_ok else 1,
                    stdout="*/10 * * * * sh .agents/scripts/forge-loop.sh --once\n" if cron_ok else "",
                    stderr="",
                )
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")

        return _runner

    # 1. gh present, NOT configured in config.json, NOT authenticated
    p1 = config_policy.probe_capabilities(
        host,
        which_fn=lambda name: f"/usr/bin/{name}" if name in {"git", "gh", "crontab"} else None,
        check_remote=True,
        run_cmd_fn=fake_run(auth_ok=False, cron_ok=False),
    )
    m1 = p1["capability_matrix"]
    assert m1["github"]["component_present"] is True
    assert m1["github"]["configured"] is False
    assert m1["github"]["actually_usable"] is False
    assert m1["github"]["status"] == "BLOCKED"
    assert m1["scheduler"]["component_present"] is True
    assert m1["scheduler"]["configured"] is False
    assert m1["scheduler"]["actually_usable"] is False
    assert m1["harness"]["component_present"] is False
    assert m1["harness"]["configured"] is True
    assert m1["harness"]["actually_usable"] is False

    # 2. Configure GitHub in config.json; gh still NOT authenticated -> configured=True, actually_usable=False
    cfg_res = _host_proto(
        host,
        "configure",
        "--mode",
        "continuous",
        "--authorization-ref",
        "AUTH-MATRIX",
        "--enable-github",
        "--github-repo",
        "org/repo",
        "--json",
    )
    assert cfg_res.returncode == 0
    p2 = config_policy.probe_capabilities(
        host,
        which_fn=lambda name: f"/usr/bin/{name}" if name in {"git", "gh", "crontab", "codex"} else None,
        check_remote=True,
        run_cmd_fn=fake_run(auth_ok=False, cron_ok=True),
    )
    m2 = p2["capability_matrix"]
    assert m2["github"]["component_present"] is True
    assert m2["github"]["configured"] is True
    assert m2["github"]["actually_usable"] is False
    assert m2["github"]["status"] == "BLOCKED"
    assert m2["scheduler"]["component_present"] is True
    assert m2["scheduler"]["configured"] is True
    assert m2["scheduler"]["actually_usable"] is True
    assert m2["scheduler"]["status"] == "AVAILABLE"
    assert m2["harness"]["component_present"] is True
    assert m2["harness"]["configured"] is True
    assert m2["harness"]["live_verified"] is False
    assert m2["harness"]["actually_usable"] is False
    assert m2["harness"]["status"] == "UNVERIFIED"

    # 3. gh authenticated + configured + opt-in verify_harness=True -> version check only (VERSION_ONLY, not live_verified)
    p3 = config_policy.probe_capabilities(
        host,
        which_fn=lambda name: f"/usr/bin/{name}" if name in {"git", "gh", "crontab", "codex"} else None,
        check_remote=True,
        run_cmd_fn=fake_run(auth_ok=True, cron_ok=True),
        verify_harness=True,
    )
    m3 = p3["capability_matrix"]
    assert m3["github"]["component_present"] is True
    assert m3["github"]["configured"] is True
    assert m3["github"]["actually_usable"] is True
    assert m3["github"]["status"] == "AVAILABLE"
    assert m3["harness"]["component_present"] is True
    assert m3["harness"]["version_checked"] is True
    assert m3["harness"]["live_verified"] is False
    assert m3["harness"]["actually_usable"] is False
    assert m3["harness"]["status"] == "VERSION_ONLY"
    assert p3["current_runnable_tier"] == "tier_2"
