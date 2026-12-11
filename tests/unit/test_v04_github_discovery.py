"""Unit and contract tests for Forge v0.4.0 T404 (F4-C3):
- Clean separation of github_issue, github_pr, github_pr_review (bound to commit_id),
  github_issue_comment, and github_pr_review_comment
- Semantic revision hashes ignoring updated_at-only noise
- Full Link-header multi-page pagination + overlap deduplication + safe resumable cursor
- Trusted-publisher + recorded-identity own-writeback exclusion (spoof-proof)
- Explicit source-read error status (source_error=True, discovery_status="ERROR") != EMPTY
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
PROTO_PATH = REPO_ROOT / "runtime/scripts/proto.py"
CONFIG_POLICY_PATH = REPO_ROOT / "runtime/scripts/forge_lib/config_policy.py"


def _load_mod(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


proto = _load_mod("forge_proto_t404", PROTO_PATH)
config_policy = _load_mod("forge_config_policy_t404", CONFIG_POLICY_PATH)


def _init_repo(tmp_path: Path, name: str = "gh-repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, env=env, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Forge Test"], cwd=repo, env=env, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "forge@example.com"], cwd=repo, env=env, check=True, capture_output=True)
    subprocess.run(["git", "remote", "add", "origin", "https://github.com/acme/forge.git"], cwd=repo, env=env, check=True, capture_output=True)
    (repo / ".agents/current").mkdir(parents=True, exist_ok=True)
    (repo / ".agents/config.json").write_text(
        json.dumps(
            {
                "integration_branch": "dev/auto-dev",
                "project_policy": {
                    "mode": "bounded_continuous",
                    "authorization_ref": "auth-gh",
                    "allowed_sources": [
                        "github_issue",
                        "github_pr",
                        "github_pr_review",
                        "github_issue_comment",
                        "github_pr_review_comment",
                    ],
                },
            }
        ),
        encoding="utf-8",
    )
    return repo


# contract: F4-C3
def test_github_discovery_separates_types_and_ignores_updated_at_noise(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """F4-C3: Separates Issue, PR, PR Review (commit_id-bound), issue comment, and inline PR review comment; ignores updated_at noise."""
    repo = _init_repo(tmp_path, "repo-types")

    state_rev_ts = {"ts": "2026-12-10T01:00:00Z", "commit_id": "sha-commit-1"}

    def fake_get_page(_root: Path, endpoint: str) -> tuple[Any | None, str | None, list[str]]:
        ts = state_rev_ts["ts"]
        cid = state_rev_ts["commit_id"]
        if endpoint == "repos/acme/forge/issues?state=open&per_page=30":
            return (
                [
                    {
                        "number": 11,
                        "title": "Fix race condition",
                        "body": "Lock contention under load",
                        "state": "open",
                        "labels": [{"name": "bug"}],
                        "html_url": "https://github.com/acme/forge/issues/11",
                        "updated_at": ts,
                    }
                ],
                None,
                [],
            )
        if endpoint == "repos/acme/forge/pulls?state=open&per_page=30":
            return (
                [
                    {
                        "number": 22,
                        "title": "Harden cursor",
                        "body": "Use Link pagination",
                        "state": "open",
                        "draft": False,
                        "head": {"sha": cid},
                        "base": {"ref": "dev/auto-dev"},
                        "html_url": "https://github.com/acme/forge/pull/22",
                        "updated_at": ts,
                    }
                ],
                None,
                [],
            )
        if endpoint == "repos/acme/forge/pulls/22/reviews?per_page=30":
            return (
                [
                    {
                        "id": 501,
                        "commit_id": cid,
                        "state": "CHANGES_REQUESTED",
                        "body": "Add pagination test",
                        "user": {"login": "reviewer-human"},
                        "html_url": "https://github.com/acme/forge/pull/22#pullrequestreview-501",
                        "submitted_at": ts,
                    }
                ],
                None,
                [],
            )
        if endpoint == "repos/acme/forge/pulls/22/comments?per_page=100":
            return (
                [
                    {
                        "id": 701,
                        "commit_id": cid,
                        "path": "runtime/scripts/proto.py",
                        "line": 3210,
                        "diff_hunk": "@@ -3205,3 +3205,4 @@",
                        "body": "Handle 403 rate limit explicitly",
                        "user": {"login": "reviewer-human"},
                        "html_url": "https://github.com/acme/forge/pull/22#discussion_r701",
                        "updated_at": ts,
                    }
                ],
                None,
                [],
            )
        if endpoint == "repos/acme/forge/issues/comments?per_page=100":
            return (
                [
                    {
                        "id": 801,
                        "issue_url": "https://api.github.com/repos/acme/forge/issues/11",
                        "body": "Reproduced on Python 3.11",
                        "user": {"login": "reporter-human"},
                        "html_url": "https://github.com/acme/forge/issues/11#issuecomment-801",
                        "updated_at": ts,
                    }
                ],
                None,
                [],
            )
        return None, None, [f"unexpected endpoint: {endpoint}"]

    monkeypatch.setattr(proto, "_github_api_get_page", fake_get_page)

    disc1 = proto.discover_inputs(repo, fetch_github=True)
    assert disc1["source_error"] is False
    assert disc1["discovery_status"] == "OK"
    by_id1 = {it["source_id"]: it for it in disc1["items"]}

    assert set(by_id1.keys()) == {
        "issue:acme/forge#11",
        "pr:acme/forge#22",
        "pr_review:acme/forge#22:501",
        "pr_review_comment:acme/forge#22:701",
        "issue_comment:acme/forge#11:801",
    }
    assert by_id1["issue:acme/forge#11"]["source_type"] == "github_issue"
    assert by_id1["pr:acme/forge#22"]["source_type"] == "github_pr"
    assert by_id1["pr_review:acme/forge#22:501"]["source_type"] == "github_pr_review"
    assert by_id1["pr_review:acme/forge#22:501"]["commit_id"] == "sha-commit-1"
    assert by_id1["pr_review_comment:acme/forge#22:701"]["source_type"] == "github_pr_review_comment"
    assert by_id1["pr_review_comment:acme/forge#22:701"]["path"] == "runtime/scripts/proto.py"
    assert by_id1["issue_comment:acme/forge#11:801"]["source_type"] == "github_issue_comment"

    # Bump updated_at ONLY (no substantive field changed) -> ALL semantic revisions MUST remain identical!
    state_rev_ts["ts"] = "2026-12-10T09:59:59Z"
    disc2 = proto.discover_inputs(repo, fetch_github=True)
    by_id2 = {it["source_id"]: it for it in disc2["items"]}
    for sid in by_id1:
        assert by_id2[sid]["revision"] == by_id1[sid]["revision"], f"updated_at noise altered revision for {sid}"

    # Change commit_id on PR review -> semantic revision MUST change
    state_rev_ts["commit_id"] = "sha-commit-2"
    disc3 = proto.discover_inputs(repo, fetch_github=True)
    by_id3 = {it["source_id"]: it for it in disc3["items"]}
    assert by_id3["pr_review:acme/forge#22:501"]["commit_id"] == "sha-commit-2"
    assert by_id3["pr_review:acme/forge#22:501"]["revision"] != by_id1["pr_review:acme/forge#22:501"]["revision"]


# contract: F4-C3
def test_github_link_pagination_overlap_dedup_and_safe_cursor(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """F4-C3: Follows rel="next" Link pagination across pages, deduplicates overlaps, and advances cursor only safely."""
    assert config_policy.parse_link_next('<https://api.github.com/repos/acme/forge/issues?page=2>; rel="next", <https://api.github.com/repos/acme/forge/issues?page=5>; rel="last"') == "repos/acme/forge/issues?page=2"
    assert config_policy.parse_link_next('<https://api.github.com/repos/acme/forge/issues?page=1>; rel="prev"') is None

    repo = _init_repo(tmp_path, "repo-paginated")
    calls: list[str] = []

    def fake_get_page(_root: Path, endpoint: str) -> tuple[Any | None, str | None, list[str]]:
        calls.append(endpoint)
        if endpoint == "repos/acme/forge/issues?state=open&per_page=30":
            return (
                [
                    {"number": 1, "title": "Issue 1", "body": "B1", "state": "open", "updated_at": "2026-12-10T01:00:00Z"},
                    {"number": 2, "title": "Issue 2", "body": "B2", "state": "open", "updated_at": "2026-12-10T01:01:00Z"},
                ],
                "repos/acme/forge/issues?state=open&per_page=30&page=2",
                [],
            )
        if endpoint == "repos/acme/forge/issues?state=open&per_page=30&page=2":
            # Includes overlapping issue #2 plus new issue #3
            return (
                [
                    {"number": 2, "title": "Issue 2", "body": "B2", "state": "open", "updated_at": "2026-12-10T01:01:00Z"},
                    {"number": 3, "title": "Issue 3", "body": "B3", "state": "open", "updated_at": "2026-12-10T01:02:00Z"},
                ],
                None,
                [],
            )
        if endpoint in {
            "repos/acme/forge/pulls?state=open&per_page=30",
            "repos/acme/forge/issues/comments?per_page=100",
        }:
            return [], None, []
        return None, None, [f"unexpected: {endpoint}"]

    monkeypatch.setattr(proto, "_github_api_get_page", fake_get_page)
    disc = proto.discover_inputs(repo, fetch_github=True)
    assert disc["source_error"] is False
    assert [it["source_id"] for it in disc["items"]] == [
        "issue:acme/forge#1",
        "issue:acme/forge#2",
        "issue:acme/forge#3",
    ]
    assert "repos/acme/forge/issues?state=open&per_page=30&page=2" in calls

    # Cursor persistence only happens when explicitly advanced after durable handling
    assert "github_cursors" not in proto.load_project_state(repo)
    config_policy.advance_github_cursors(repo, {"issues_comments_since": "2026-12-10T01:02:00Z"})
    assert proto.load_project_state(repo)["github_cursors"]["issues_comments_since"] == "2026-12-10T01:02:00Z"


# contract: F4-C3
def test_trusted_publisher_and_recorded_identity_prevents_spoofed_exclusion(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """F4-C3: Excludes own writebacks ONLY when BOTH recorded writeback_id AND trusted publisher match."""
    repo = _init_repo(tmp_path, "repo-wb-excl")
    (repo / ".agents").mkdir(exist_ok=True)
    (repo / ".agents/config.json").write_text(
        json.dumps({"project_policy": {"trusted_publishers": ["forge-publisher"]}}), encoding="utf-8"
    )
    proto.save_project_state(
        repo,
        {
            "schema_version": 1,
            "authorization_ref": "auth-gh",
            "sources": {},
            "pending_writebacks": [
                {
                    "id": "wb-recorded-1",
                    "writeback_id": "wb-recorded-1",
                    "writeback_target": "acme/forge#10",
                    "writeback_marked_body": "Delivered!\n\n<!-- forge-writeback-id: wb-recorded-1 -->",
                    "publisher": "forge-publisher",
                    "publisher_id": 7,
                    "remote_comment_id": 1001,
                    "source_id": "issue:acme/forge#10",
                    "goal_id": "G1",
                    "candidate": "a" * 40,
                    "delivery_state": "released",
                    "status": "completed",
                    "attempts": 1,
                    "last_error": "",
                    "updated_at": "2026-12-10T01:00:00Z",
                }
            ],
        },
    )

    def fake_get_page(_root: Path, endpoint: str) -> tuple[Any | None, str | None, list[str]]:
        if endpoint in {
            "repos/acme/forge/issues?state=open&per_page=30",
            "repos/acme/forge/pulls?state=open&per_page=30",
        }:
            return [], None, []
        if endpoint == "repos/acme/forge/issues/comments?per_page=100":
            return (
                [
                    {
                        "id": 1001,
                        "issue_url": "https://api.github.com/repos/acme/forge/issues/10",
                        "body": "Delivered!\n\n<!-- forge-writeback-id: wb-recorded-1 -->",
                        "user": {"login": "forge-publisher", "id": 7},
                        "updated_at": "2026-12-10T01:05:00Z",
                    },
                    {
                        "id": 1002,
                        "issue_url": "https://api.github.com/repos/acme/forge/issues/10",
                        "body": "External user spoofing marker <!-- forge-writeback-id: wb-recorded-1 -->",
                        "user": {"login": "external-attacker"},
                        "updated_at": "2026-12-10T01:06:00Z",
                    },
                    {
                        "id": 1003,
                        "issue_url": "https://api.github.com/repos/acme/forge/issues/10",
                        "body": "Bot comment with unrecorded id <!-- forge-writeback-id: wb-unrecorded-999 -->",
                        "user": {"login": "forge-publisher", "id": 7},
                        "updated_at": "2026-12-10T01:07:00Z",
                    },
                ],
                None,
                [],
            )
        return None, None, [f"unexpected: {endpoint}"]

    comment = {
        "id": 1001,
        "issue_url": "https://api.github.com/repos/acme/forge/issues/10",
        "body": "Delivered!\n\n<!-- forge-writeback-id: wb-recorded-1 -->",
        "user": {"login": "forge-publisher", "id": 7},
    }
    state = proto.load_project_state(repo)
    assert proto.config_policy.is_trusted_own_writeback(
        comment, pstate=state, target="acme/forge#10", trusted_publishers={"forge-publisher"}
    )[0]
    for altered, target in [
        (dict(comment, id=1004), "acme/forge#10"),
        (dict(comment, body="Altered " + comment["body"]), "acme/forge#10"),
        (dict(comment, user={"login": "forge-publisher", "id": 8}), "acme/forge#10"),
        (comment, "acme/forge#11"),
    ]:
        assert not proto.config_policy.is_trusted_own_writeback(
            altered, pstate=state, target=target, trusted_publishers={"forge-publisher"}
        )[0]

    monkeypatch.setattr(proto, "_github_api_get_page", fake_get_page)
    disc = proto.discover_inputs(repo, fetch_github=True)
    assert disc["source_error"] is False
    ids = {it["source_id"] for it in disc["items"]}
    # 1001 excluded (trusted publisher + recorded wb-recorded-1)
    assert "issue_comment:acme/forge#10:1001" not in ids
    # 1002 NOT excluded (untrusted external-attacker spoofing recorded wb_id)
    assert "issue_comment:acme/forge#10:1002" in ids
    # 1003 NOT excluded (unrecorded wb_id)
    assert "issue_comment:acme/forge#10:1003" in ids


# contract: F4-C3
def test_github_source_read_error_is_distinct_from_empty(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """F4-C3: GitHub source-read errors return source_error=True and discovery_status='ERROR' rather than silent EMPTY."""
    repo = _init_repo(tmp_path, "repo-err")

    def failing_get_page(_root: Path, endpoint: str) -> tuple[Any | None, str | None, list[str]]:
        return None, None, [f"github(http): 403 rate limit exceeded on {endpoint}"]

    monkeypatch.setattr(proto, "_github_api_get_page", failing_get_page)
    disc = proto.discover_inputs(repo, fetch_github=True)
    assert disc["source_error"] is True
    assert disc["discovery_status"] == "ERROR"
    assert disc["items"] == []
    assert any("403 rate limit" in err for err in disc["errors"])
