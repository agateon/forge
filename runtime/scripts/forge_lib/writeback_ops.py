"""Project state/policy, GitHub discovery, triage, harness context check, and writeback execution."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

if __package__:
    from . import auto_exec, config_policy, coordination, hosting, research_evidence, state_store
else:
    import importlib.util as _importlib_util
    from pathlib import Path as _Path

    def _load_sibling(_name: str):
        _p = _Path(__file__).resolve().with_name(f'{_name}.py')
        _spec = _importlib_util.spec_from_file_location(f'forge_lib_{_name}', _p)
        if _spec is None or _spec.loader is None:
            raise ImportError(f'Unable to load {_name} from {_p}')
        _mod = _importlib_util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        return _mod

    auto_exec = _load_sibling('auto_exec')
    config_policy = _load_sibling('config_policy')
    coordination = _load_sibling('coordination')
    hosting = _load_sibling('hosting')
    research_evidence = _load_sibling('research_evidence')
    state_store = _load_sibling('state_store')

_PROTO: Any = None


def bind_facade(facade: Any) -> None:
    global _PROTO
    _PROTO = facade


def _f(name: str) -> Any:
    if _PROTO is None:
        raise RuntimeError(f"{__name__} facade not bound before accessing {name}")
    return getattr(_PROTO, name)


def load_project_state(repo_root: Path) -> dict[str, Any]:
    """Load minimal `.agents/project-state.json` index (never duplicates full Issues/Tasks/locks)."""
    return config_policy.load_project_state(repo_root)

def save_project_state(repo_root: Path, state: dict[str, Any]) -> Path:
    return config_policy.save_project_state(repo_root, state)

def _load_project_policy(repo_root: Path) -> dict[str, Any]:
    return config_policy.load_project_policy(repo_root)

_GITHUB_USER_AGENT = (
    "Mozilla/5.0 (compatible; Google-Agent; "
    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
)

def _resolve_repo_path(repo_root: Path, raw_path: str | Path) -> Path:
    p = Path(raw_path)
    if p.is_absolute():
        return p
    candidate = repo_root / p
    if candidate.exists():
        return candidate
    if p.exists():
        return p
    return candidate

def _parse_github_origin_slug(repo_root: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return ""
    if proc.returncode != 0:
        return ""
    url = proc.stdout.strip()
    m = re.search(r"github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?/?$", url)
    return m.group(1) if m else ""

def _github_api_get_page(
    repo_root: Path, endpoint: str
) -> tuple[Any | None, str | None, list[str]]:
    """Fetch a single GitHub API page and extract Link rel="next" if present."""
    errors: list[str] = []
    clean_endpoint = endpoint.lstrip("/")
    if shutil.which("gh"):
        try:
            proc = subprocess.run(
                ["gh", "api", "--hostname", "github.com", "-i", clean_endpoint],
                cwd=repo_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                raw_out = proc.stdout
                sep = "\r\n\r\n" if "\r\n\r\n" in raw_out else "\n\n"
                if sep in raw_out and raw_out.lstrip().startswith("HTTP/"):
                    hdr_block, body_block = raw_out.split(sep, 1)
                    next_ep = None
                    for ln in hdr_block.splitlines():
                        if ln.lower().startswith("link:"):
                            next_ep = config_policy.parse_link_next(ln.split(":", 1)[1])
                            break
                    return json.loads(body_block), next_ep, errors
                return json.loads(raw_out), None, errors
            err_txt = (proc.stderr or proc.stdout).strip()
            if err_txt:
                errors.append(f"github(gh): {err_txt[:200]}")
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            errors.append(f"github(gh): {exc}")

    api_url = f"https://api.github.com/{clean_endpoint}"
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": _GITHUB_USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            link_hdr = resp.headers.get("Link", "") if hasattr(resp, "headers") and resp.headers else ""
            next_ep = config_policy.parse_link_next(link_hdr)
            return json.loads(resp.read().decode("utf-8", errors="replace")), next_ep, errors
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        errors.append(f"github(http): {exc}")
        return None, None, errors

def _github_api_get_json(repo_root: Path, endpoint: str) -> tuple[Any | None, list[str]]:
    data, _next_ep, errors = _PROTO._github_api_get_page(repo_root, endpoint)
    return data, errors

_DEFAULT_GITHUB_API_GET_JSON = _github_api_get_json

_DEFAULT_GITHUB_API_GET_PAGE = _github_api_get_page

def _github_api_get_paginated(
    repo_root: Path, endpoint: str, *, max_pages: int = 20
) -> tuple[list[Any] | None, dict[str, Any], list[str]]:
    _cur_get_json = getattr(_PROTO._github_api_get_json, "__wrapped__", _PROTO._github_api_get_json)
    _cur_get_page = getattr(_PROTO._github_api_get_page, "__wrapped__", _PROTO._github_api_get_page)
    if _cur_get_json is not _DEFAULT_GITHUB_API_GET_JSON and _cur_get_page is _DEFAULT_GITHUB_API_GET_PAGE:
        def _compat_fetch(ep: str) -> tuple[Any | None, str | None, list[str]]:
            data, errs = _PROTO._github_api_get_json(repo_root, ep)
            return data, None, errs

        return config_policy.fetch_github_paginated(_compat_fetch, endpoint, max_pages=max_pages)

    return config_policy.fetch_github_paginated(
        lambda ep: _PROTO._github_api_get_page(repo_root, ep),
        endpoint,
        max_pages=max_pages,
    )

def _fetch_github_inputs(
    repo_root: Path,
    *,
    include_prs: bool = False,
    include_comments: bool = False,
    max_pages: int = 20,
    trusted_publishers: set[str] | None = None,
    github_repo: str | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    errors: list[str] = []
    pstate = load_project_state(repo_root)
    policy = _load_project_policy(repo_root)
    configured_repo = str((policy.get("input_sources") or {}).get("github_repo") or "").strip()
    slug = (github_repo or "").strip() or configured_repo or _PROTO._parse_github_origin_slug(repo_root)
    if not slug:
        return [], [
            "github: unable to determine GitHub owner/repo from project_policy.input_sources.github_repo or git origin remote"
        ]
    all_trusted = (trusted_publishers or set()) | config_policy.trusted_github_publishers(policy)
    cursors = pstate.get("github_cursors") if isinstance(pstate.get("github_cursors"), dict) else {}

    discovered: list[dict[str, Any]] = []

    issues_ep = f"repos/{slug}/issues?state=open&per_page=30"
    raw_issues, _issues_meta, issue_errors = _github_api_get_paginated(repo_root, issues_ep, max_pages=max_pages)
    errors.extend(issue_errors)
    if isinstance(raw_issues, list):
        for item in raw_issues:
            if not isinstance(item, dict) or "number" not in item:
                continue
            if "pull_request" in item:
                continue
            num = item["number"]
            title = str(item.get("title") or "").strip()
            body = str(item.get("body") or "").strip()
            updated_at = str(item.get("updated_at") or "").strip()
            discovered.append(
                {
                    "source_id": f"issue:{slug}#{num}",
                    "source_type": "github_issue",
                    "revision": config_policy.compute_semantic_revision("github_issue", item),
                    "source_ref": str(item.get("html_url") or ""),
                    "title": title,
                    "body": body,
                    "updated_at": updated_at,
                }
            )

    pulls_ep = f"repos/{slug}/pulls?state=open&per_page=30"
    raw_pulls, _pulls_meta, pull_errors = _github_api_get_paginated(repo_root, pulls_ep, max_pages=max_pages)
    errors.extend(pull_errors)
    review_source_type = "github_pr_review" if (include_prs or include_comments) else "pr_review"
    if isinstance(raw_pulls, list):
        for pr in raw_pulls:
            if not isinstance(pr, dict) or "number" not in pr:
                continue
            pr_num = pr["number"]
            pr_title = str(pr.get("title") or "").strip()
            pr_html_url = str(pr.get("html_url") or "")
            pr_updated_at = str(pr.get("updated_at") or "").strip()
            if include_prs:
                discovered.append(
                    {
                        "source_id": f"pr:{slug}#{pr_num}",
                        "source_type": "github_pr",
                        "revision": config_policy.compute_semantic_revision("github_pr", pr),
                        "source_ref": pr_html_url,
                        "title": pr_title,
                        "body": str(pr.get("body") or "").strip(),
                        "head_sha": str((pr.get("head") or {}).get("sha") or "") if isinstance(pr.get("head"), dict) else "",
                        "updated_at": pr_updated_at,
                    }
                )

            raw_reviews, _rev_meta, rev_errors = _github_api_get_paginated(
                repo_root, f"repos/{slug}/pulls/{pr_num}/reviews?per_page=30", max_pages=max_pages
            )
            errors.extend(rev_errors)
            if isinstance(raw_reviews, list):
                for review in raw_reviews:
                    if not isinstance(review, dict) or "id" not in review:
                        continue
                    state = str(review.get("state") or "").strip().upper()
                    body = str(review.get("body") or "").strip()
                    if state == "PENDING":
                        continue
                    if state not in {"CHANGES_REQUESTED", "COMMENTED"} and not body:
                        continue
                    review_id = review["id"]
                    commit_id = str(review.get("commit_id") or "").strip()
                    title = (
                        f"PR #{pr_num} review ({state}): {pr_title}"
                        if pr_title
                        else f"PR #{pr_num} review ({state})"
                    )
                    updated_at = str(review.get("submitted_at") or pr_updated_at).strip()
                    source_ref = str(review.get("html_url") or pr_html_url)
                    discovered.append(
                        {
                            "source_id": f"pr_review:{slug}#{pr_num}:{review_id}",
                            "source_type": review_source_type,
                            "revision": config_policy.compute_semantic_revision(review_source_type, review),
                            "commit_id": commit_id,
                            "state": state,
                            "source_ref": source_ref,
                            "title": title,
                            "body": body,
                            "updated_at": updated_at,
                        }
                    )

            if include_comments:
                raw_rc, _rc_meta, rc_errors = _github_api_get_paginated(
                    repo_root, f"repos/{slug}/pulls/{pr_num}/comments?per_page=100", max_pages=max_pages
                )
                errors.extend(rc_errors)
                if isinstance(raw_rc, list):
                    for rcomment in raw_rc:
                        if not isinstance(rcomment, dict) or "id" not in rcomment:
                            continue
                        cid = rcomment["id"]
                        cbody = str(rcomment.get("body") or "").strip()
                        cpath = str(rcomment.get("path") or "").strip()
                        ccommit = str(rcomment.get("commit_id") or "").strip()
                        discovered.append(
                            {
                                "source_id": f"pr_review_comment:{slug}#{pr_num}:{cid}",
                                "source_type": "github_pr_review_comment",
                                "revision": config_policy.compute_semantic_revision("github_pr_review_comment", rcomment),
                                "commit_id": ccommit,
                                "path": cpath,
                                "source_ref": str(rcomment.get("html_url") or pr_html_url),
                                "title": f"PR #{pr_num} inline comment on {cpath}" if cpath else f"PR #{pr_num} inline comment",
                                "body": cbody,
                                "updated_at": str(rcomment.get("updated_at") or "").strip(),
                            }
                        )

    if include_comments:
        since_q = f"&since={cursors['issues_comments_since']}" if cursors.get("issues_comments_since") else ""
        raw_ic, _ic_meta, ic_errors = _github_api_get_paginated(
            repo_root, f"repos/{slug}/issues/comments?per_page=100{since_q}", max_pages=max_pages
        )
        errors.extend(ic_errors)
        if isinstance(raw_ic, list):
            for ic in raw_ic:
                if not isinstance(ic, dict) or "id" not in ic:
                    continue
                cid = ic["id"]
                issue_url = str(ic.get("issue_url") or "")
                m_num = re.fullmatch(r"https://api\.github\.com/repos/([^/]+/[^/]+)/issues/([1-9][0-9]*)", issue_url)
                inum = m_num[2] if m_num else "0"
                if m_num and m_num[1].lower() == slug.lower():
                    is_own, _why = config_policy.is_trusted_own_writeback(
                        ic, pstate=pstate, target=f"{slug.lower()}#{inum}", trusted_publishers=all_trusted
                    )
                    if is_own:
                        continue
                discovered.append(
                    {
                        "source_id": f"issue_comment:{slug}#{inum}:{cid}",
                        "source_type": "github_issue_comment",
                        "revision": config_policy.compute_semantic_revision("github_issue_comment", ic),
                        "source_ref": str(ic.get("html_url") or issue_url),
                        "title": f"Issue #{inum} comment #{cid}",
                        "body": str(ic.get("body") or "").strip(),
                        "updated_at": str(ic.get("updated_at") or "").strip(),
                    }
                )

    return discovered, errors

def discover_inputs(
    repo_root: Path,
    inputs_file: str | Path | None = None,
    fetch_github: bool | None = None,
) -> dict[str, Any]:
    """Discover multi-source inputs (in-repo design docs, external feed, optional live GitHub).

    Compares each discovered item against `.agents/project-state.json["sources"]` to classify
    `status` as `new`, `updated`, or `unchanged` and annotates `allowed` against `allowed_sources`.
    """
    policy = _load_project_policy(repo_root)
    pstate = load_project_state(repo_root)
    allowed_sources = set(policy.get("allowed_sources") or [])
    input_sources = policy.get("input_sources") or {}
    errors: list[str] = []
    by_id: dict[str, dict[str, Any]] = {}

    # 1. In-repo design / roadmap files matching design_globs
    design_globs = input_sources.get("design_globs") or []
    if design_globs:
        matched_paths: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(repo_root):
            dirnames[:] = sorted(d for d in dirnames if d not in {".git", ".agents", "__pycache__", ".tmp"})
            base_dir = Path(dirpath)
            for fname in sorted(filenames):
                full_p = base_dir / fname
                try:
                    rel_posix = full_p.relative_to(repo_root).as_posix()
                except ValueError:
                    continue
                if any(_PROTO._matches_glob(rel_posix, g) for g in design_globs):
                    matched_paths.append(full_p)
        for full_p in sorted(matched_paths, key=lambda p: p.relative_to(repo_root).as_posix()):
            rel_path = full_p.relative_to(repo_root).as_posix()
            try:
                raw_bytes = full_p.read_bytes()
                mtime = _PROTO._format_iso_utc(datetime.fromtimestamp(full_p.stat().st_mtime, tz=UTC))
            except OSError as exc:
                errors.append(f"design_doc({rel_path}): {exc}")
                continue
            text = raw_bytes.decode("utf-8", errors="replace")
            title = full_p.name
            for line in text.splitlines():
                s = line.strip()
                if s.startswith("#"):
                    title = s.lstrip("#").strip() or title
                    break
            sid = f"doc:{rel_path}"
            by_id[sid] = {
                "source_id": sid,
                "source_type": "design_doc",
                "revision": hashlib.sha256(raw_bytes.replace(b"\r\n", b"\n").replace(b"\r", b"\n") if b"\x00" not in raw_bytes else raw_bytes).hexdigest()[:16],
                "source_ref": rel_path,
                "title": title,
                "body": "",
                "updated_at": mtime,
            }

    # 2. External Issue / PR Review feed from --inputs-file or project_policy.input_sources.external_feed
    raw_feed_ref = inputs_file if inputs_file is not None else (input_sources.get("external_feed") or None)
    if raw_feed_ref:
        feed_path = _resolve_repo_path(repo_root, raw_feed_ref)
        if not feed_path.is_file():
            errors.append(f"external_feed({feed_path}): file not found")
        else:
            try:
                loaded = json.loads(feed_path.read_text(encoding="utf-8"))
                raw_list = loaded.get("items") if isinstance(loaded, dict) else loaded
                if not isinstance(raw_list, list):
                    errors.append(f"external_feed({feed_path}): expected JSON list or {{'items': [...]}}")
                else:
                    for entry in raw_list:
                        if not isinstance(entry, dict):
                            continue
                        sid = str(entry.get("source_id") or entry.get("id") or "").strip()
                        if not sid:
                            continue
                        stype = str(entry.get("source_type") or "github_issue").strip()
                        title = str(entry.get("title") or "").strip()
                        body = str(entry.get("body") or "").strip()
                        updated_at = str(entry.get("updated_at") or "").strip()
                        rev = str(entry.get("revision") or "").strip()
                        if not rev:
                            seed = json.dumps(
                                {"title": title, "body": body, "updated_at": updated_at},
                                sort_keys=True,
                                ensure_ascii=False,
                            ).encode("utf-8")
                            rev = hashlib.sha256(seed).hexdigest()[:16]
                        sref = str(entry.get("source_ref") or entry.get("url") or "").strip()
                        by_id[sid] = {
                            "source_id": sid,
                            "source_type": stype,
                            "revision": rev,
                            "source_ref": sref,
                            "title": title,
                            "body": body,
                            "updated_at": updated_at,
                        }
            except (OSError, json.JSONDecodeError) as exc:
                errors.append(f"external_feed({feed_path}): {exc}")

    # 3. Optional live GitHub Issues / PRs / PR Reviews / Comments discovery
    effective_fetch_github = (
        bool(input_sources.get("github_enabled", False))
        if fetch_github is None
        else bool(fetch_github)
    )
    configured_github_repo = str(input_sources.get("github_repo") or "").strip()
    if effective_fetch_github:
        gh_items, gh_errors = _fetch_github_inputs(
            repo_root,
            include_prs=True,
            include_comments=True,
            github_repo=configured_github_repo or None,
        )
        errors.extend(gh_errors)
        for item in gh_items:
            by_id[item["source_id"]] = item

    # 4. Optional live Gitea Issues discovery (Forge v0.4.6 I-C2)
    gitea_enabled = bool(input_sources.get("gitea_enabled", False))
    configured_gitea_url = str(input_sources.get("gitea_url") or "").strip()
    configured_gitea_repo = str(input_sources.get("gitea_repo") or "").strip()
    if gitea_enabled:
        gitea_token = os.environ.get("FORGE_GITEA_TOKEN", "").strip()
        if not configured_gitea_url or "/" not in configured_gitea_repo:
            errors.append(
                "gitea: gitea_enabled is true but input_sources.gitea_url or "
                "input_sources.gitea_repo (owner/repo) is missing/invalid"
            )
        elif not gitea_token:
            errors.append("gitea: FORGE_GITEA_TOKEN is not set")
        else:
            g_owner, g_repo = configured_gitea_repo.split("/", 1)
            if not g_owner.strip() or not g_repo.strip():
                errors.append(
                    f"gitea: invalid gitea_repo {configured_gitea_repo!r}; expected owner/repo"
                )
            else:
                try:
                    gitea_client = hosting.GiteaClient(configured_gitea_url, gitea_token)
                    g_items = gitea_client.fetch_issues(g_owner.strip(), g_repo.strip())
                    for item in g_items:
                        sid = str(item.get("source_id") or "").strip()
                        if not sid:
                            continue
                        title = str(item.get("title") or "").strip()
                        body = str(item.get("body") or "").strip()
                        rev = str(item.get("revision") or "").strip()
                        if not rev:
                            seed = json.dumps(
                                {"title": title, "body": body, "source_id": sid},
                                sort_keys=True,
                                ensure_ascii=False,
                            ).encode("utf-8")
                            rev = hashlib.sha256(seed).hexdigest()[:16]
                        by_id[sid] = {
                            "source_id": sid,
                            "source_type": str(item.get("source_type") or "gitea_issue"),
                            "provider": "gitea",
                            "revision": rev,
                            "source_ref": str(item.get("url") or "").strip(),
                            "title": title,
                            "body": body,
                            "updated_at": str(item.get("revision") or "").strip(),
                        }
                except Exception as exc:
                    errors.append(f"gitea({configured_gitea_repo}): {exc}")

    known_sources = pstate.get("sources") or {}
    items: list[dict[str, Any]] = []
    counts = {
        "total": 0,
        "new": 0,
        "updated": 0,
        "unchanged": 0,
        "actionable": 0,
        "disallowed": 0,
    }
    for sid in sorted(by_id.keys()):
        entry = dict(by_id[sid])
        existing = known_sources.get(sid)
        if isinstance(existing, dict) and str(existing.get("revision") or ""):
            prev_rev = str(existing.get("revision") or "")
            prev_disp = str(existing.get("disposition") or "")
            status = "unchanged" if prev_rev == entry["revision"] else "updated"
        else:
            prev_rev = ""
            prev_disp = ""
            status = "new"
        allowed = (
            (not allowed_sources)
            or (entry["source_type"] in allowed_sources)
            or (entry["source_type"] == "github_pr_review" and "pr_review" in allowed_sources)
        )
        entry["status"] = status
        entry["allowed"] = allowed
        entry["previous_revision"] = prev_rev
        entry["previous_disposition"] = prev_disp
        items.append(entry)
        counts["total"] += 1
        counts[status] += 1
        if not allowed:
            counts["disallowed"] += 1
        elif status in {"new", "updated"}:
            counts["actionable"] += 1

    actionable = [
        item for item in items if item["status"] in {"new", "updated"} and item["allowed"]
    ]
    source_error = bool(errors)
    discovery_status = "ERROR" if source_error else ("EMPTY" if not items else "OK")
    return {
        "items": items,
        "actionable": actionable,
        "counts": counts,
        "errors": errors,
        "source_error": source_error,
        "discovery_status": discovery_status,
        "github_discovery_effective": effective_fetch_github,
        "configured_github_repo": configured_github_repo,
        "gitea_discovery_effective": gitea_enabled,
        "configured_gitea_repo": configured_gitea_repo,
    }

def compute_project_decision(
    repo_root: Path,
    *,
    capabilities: set[str] | None = None,
    pending_inputs_count: int = 0,
    inputs_file: str | Path | None = None,
    fetch_github: bool | None = None,
    allow_any_branch: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    policy = _load_project_policy(repo_root)
    input_sources = policy.get("input_sources") or {}
    effective_fetch_github = (
        bool(input_sources.get("github_enabled", False))
        if fetch_github is None
        else bool(fetch_github)
    )
    configured_github_repo = str(input_sources.get("github_repo") or "").strip()
    res = _compute_project_decision_core(
        repo_root,
        capabilities=capabilities,
        pending_inputs_count=pending_inputs_count,
        inputs_file=inputs_file,
        fetch_github=effective_fetch_github,
        allow_any_branch=allow_any_branch,
        now=now,
    )
    lock_view_pd, _ = _PROTO._load_lock_state(repo_root, now=now)
    lock_status = str(lock_view_pd.get("status", "")) if isinstance(lock_view_pd, dict) else ""
    anomaly = _PROTO.detect_pre_claim_anomaly(repo_root) if res.get("project_action") not in {"WRONG_BRANCH", "STOP_REVOKED"} else None
    exec_mode, auto_actions = auto_exec.classify_execution_mode(
        res,
        pre_claim_anomaly=anomaly,
        lock_status=lock_status,
    )
    res["execution_mode"] = exec_mode
    res["auto_actions"] = auto_actions
    res["github_discovery_effective"] = effective_fetch_github
    res["configured_github_repo"] = configured_github_repo
    pd_cfg = _PROTO.load_config(repo_root)
    pd_exp_branch = config_policy.resolve_effective_integration_branch(repo_root, pd_cfg)
    pd_tasks_path = _PROTO._resolve_goal_dir(repo_root) / "TASKS.yaml"
    pd_goal_id = str(lock_view_pd.get("goal_id") or "") if isinstance(lock_view_pd, dict) else ""
    if not pd_goal_id and pd_tasks_path.is_file():
        pd_goal_id = str(_PROTO.parse_tasks_yaml(pd_tasks_path.read_text(encoding="utf-8")).get("goal_id") or "")
    pd_nxt = res.get("next") if isinstance(res.get("next"), dict) else {}
    _pd_prog_rt = config_policy.resolve_program_runtime(repo_root)
    _pd_proto_cmd = _pd_prog_rt["proto_cmd"] or config_policy.resolve_runtime_command(repo_root, "proto")
    pd_caps = config_policy.probe_capabilities(
        repo_root,
        check_remote=False,
        custom_harness_cmd=os.environ.get("FORGE_HARNESS_CMD", ""),
    )
    pd_runtime_resolution = pd_caps.get("runtime_resolution") if isinstance(pd_caps, dict) else {}
    res["runtime_resolution"] = pd_runtime_resolution
    res["next_action"] = _PROTO._build_next_action(
        repo_root,
        project_action=str(res.get("project_action") or "ERROR"),
        execution_mode=exec_mode,
        reason=str(res.get("reason") or ""),
        active_goal_id=pd_goal_id,
        expected_branch=pd_exp_branch,
        task_id=str(pd_nxt.get("task_id") or ""),
        pre_claim_anomaly=anomaly,
        local_loop_running=_PROTO._is_local_loop_running(repo_root),
        runtime_resolution=pd_runtime_resolution,
    )
    return res

def _compute_project_decision_core(
    repo_root: Path,
    *,
    capabilities: set[str] | None = None,
    pending_inputs_count: int = 0,
    inputs_file: str | Path | None = None,
    fetch_github: bool | None = None,
    allow_any_branch: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compute project-level operational decision following v0.3-product-baseline §5A priority order.

    Priority order:
      1. WRONG_BRANCH (when branch guard fails)
      2. STOP_REVOKED (explicit_stop or authorization_revoked — overrides completed/halted wake)
      3. WAIT_ACTIVE_LEASE (unexpired active lease held by a node)
      4. RELEASE_OR_RECOVER (READY_TO_RELEASE or RECOVER_RELEASE)
      5. EXECUTE_SLICE (active Goal has claimable task)
      6. BLOCKED_GOAL (BLOCKED_ALL or SKIP_CAPABILITY)
      7. RETRY_WRITEBACK (pending/failed external writeback when Goal is delivered/dormant)
      8. ROLLOVER_ARCHIVE_AND_TRIAGE (Goal completed + bounded_continuous authorization active)
      9. TRIAGE_AND_INIT_GOAL / WAIT_FOR_WORK (dormant halted + bounded_continuous authorization active)
     10. STOP_GOAL_COMPLETED (single_goal delivered or no continuous authorization)
    """
    caps = capabilities or set()
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    policy = _load_project_policy(repo_root)
    pstate = load_project_state(repo_root)

    if not allow_any_branch:
        br_ok, cur_br, exp_br = _PROTO.check_integration_branch(repo_root)
        _pd_cfg_br = _PROTO.load_config(repo_root)
        _def_br = str(_pd_cfg_br.get("default_branch") or "main").strip()
        _cur_gids_pd = state_store.list_current_goal_ids(state_store.load_coordination(repo_root))
        if not br_ok and cur_br == _def_br and state_store.is_unified_state(repo_root) and not _cur_gids_pd:
            return {
                "project_action": "IDLE",
                "mode": policy["mode"],
                "authorization_ref": policy["authorization_ref"],
                "reason": f"On neutral default branch {_def_br!r} with no active Goal; ready to start an on-demand Goal branch (dev/goal/<goal_id>).",
                "next": {
                    "decision": "IDLE",
                    "current_branch": cur_br,
                    "expected_branch": cur_br,
                    "reason": "Idle neutral main; start a Goal branch on demand.",
                },
            }
        if not br_ok:
            reason_br = f"Current branch {cur_br!r} != configured integration_branch {exp_br!r}."
            return {
                "project_action": "WRONG_BRANCH",
                "mode": policy["mode"],
                "authorization_ref": policy["authorization_ref"],
                "reason": reason_br,
                "next": {
                    "decision": "WRONG_BRANCH",
                    "current_branch": cur_br,
                    "expected_branch": exp_br,
                    "reason": reason_br,
                },
            }

    # 1. Explicit stop or authorization revocation ALWAYS wins (even over completed/halted wake)
    if policy["explicit_stop"] or policy["authorization_revoked"]:
        why = "explicit_stop" if policy["explicit_stop"] else "authorization_revoked"
        return {
            "project_action": "STOP_REVOKED",
            "mode": policy["mode"],
            "authorization_ref": policy["authorization_ref"],
            "reason": f"Project operation stopped ({why}); no claim, init-goal, release, or external writeback permitted.",
            "next": None,
        }

    lock, is_unified_pd = _PROTO._load_lock_state(repo_root, now=now_utc)
    lock_status = str(lock.get("status", "unlocked"))
    expire_dt = _PROTO._parse_iso_utc(str(lock.get("expire_at", "")))
    is_expired = expire_dt is None or now_utc >= expire_dt
    max_conc_pd = int(lock.get("max_concurrency", 1) or 1) if is_unified_pd else 1
    active_cnt_pd = int(lock.get("active_lease_count", 0) or 0) if is_unified_pd else 0

    # 2. Active unexpired lease
    if lock_status == "locked" and not is_expired and (not is_unified_pd or active_cnt_pd >= max_conc_pd):
        return {
            "project_action": "WAIT_ACTIVE_LEASE",
            "mode": policy["mode"],
            "authorization_ref": policy["authorization_ref"],
            "reason": f"Active lease held by {lock.get('owner', '')} on {lock.get('task_id', '')} until {lock.get('expire_at', '')}.",
            "next": None,
        }

    nxt = _PROTO.compute_next(repo_root, capabilities=caps, now=now_utc, allow_any_branch=allow_any_branch)
    dec = str(nxt.get("decision", "ERROR"))

    # 3. Release or recovery
    if dec in {"READY_TO_RELEASE", "RECOVER_RELEASE"}:
        return {
            "project_action": "RELEASE_OR_RECOVER",
            "mode": policy["mode"],
            "authorization_ref": policy["authorization_ref"],
            "reason": str(nxt.get("reason") or f"Goal requires {dec} handling."),
            "next": nxt,
        }

    # 4. Active Goal executable work
    if dec == "CLAIM":
        return {
            "project_action": "EXECUTE_SLICE",
            "mode": policy["mode"],
            "authorization_ref": policy["authorization_ref"],
            "reason": f"Active Goal has claimable slice {nxt.get('task_id')} ({nxt.get('mode')}).",
            "next": nxt,
        }

    # 5. Active Goal temporarily blocked
    if dec in {"BLOCKED_ALL", "SKIP_CAPABILITY"}:
        block_kind = "capability_blocked" if dec == "SKIP_CAPABILITY" else "defect_or_evidence_blocked"
        return {
            "project_action": "BLOCKED_GOAL",
            "block_kind": block_kind,
            "mode": policy["mode"],
            "authorization_ref": policy["authorization_ref"],
            "reason": str(nxt.get("reason") or f"Active Goal blocked ({dec})."),
            "next": nxt,
        }

    # 6. Pending external writeback retry (idempotent, without re-developing or re-releasing)
    pending_wbs = [
        wb for wb in pstate.get("pending_writebacks", [])
        if isinstance(wb, dict) and wb.get("status") in {"pending", "failed"}
    ]
    if pending_wbs and lock_status in {"completed", "halted"}:
        return {
            "project_action": "RETRY_WRITEBACK",
            "mode": policy["mode"],
            "authorization_ref": policy["authorization_ref"],
            "pending_writebacks": [wb.get("id") for wb in pending_wbs],
            "reason": f"{len(pending_wbs)} external writeback(s) pending/failed; retry writeback idempotently without re-developing.",
            "next": nxt,
        }

    continuous_active = (
        policy["mode"] == "bounded_continuous" and bool(policy["authorization_ref"])
    )

    # 7. Goal delivered & continuous authorization active -> archive and triage next Goal
    if lock_status == "completed" and continuous_active:
        return {
            "project_action": "ROLLOVER_ARCHIVE_AND_TRIAGE",
            "mode": policy["mode"],
            "authorization_ref": policy["authorization_ref"],
            "reason": "Current Goal delivered under active bounded_continuous authorization; archive and evaluate remaining inputs/objectives.",
            "next": nxt,
        }

    # 8. Dormant / no active Goal & continuous authorization active
    tasks_path = _PROTO._resolve_goal_dir(repo_root) / "TASKS.yaml"
    tasks_doc = _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8")) if tasks_path.is_file() else {"tasks": []}
    has_active_tasks = bool(tasks_doc.get("tasks"))
    if continuous_active and (lock_status == "halted" or not has_active_tasks):
        input_sources = policy.get("input_sources") or {}
        effective_fetch_github = (
            bool(input_sources.get("github_enabled", False))
            if fetch_github is None
            else bool(fetch_github)
        )
        queued_sources = [
            sid for sid, rec in pstate.get("sources", {}).items()
            if isinstance(rec, dict)
            and rec.get("disposition") == "queued_next"
            and not rec.get("awaiting_clarification")
            and not rec.get("blocked")
        ]
        discovery = discover_inputs(
            repo_root,
            inputs_file=inputs_file,
            fetch_github=effective_fetch_github,
        )
        actionable_discovered = discovery["actionable"]
        discovery_errors = list(discovery.get("errors") or [])
        source_error = bool(discovery.get("source_error", False))
        if queued_sources or pending_inputs_count > 0 or actionable_discovered:
            return {
                "project_action": "TRIAGE_AND_INIT_GOAL",
                "mode": policy["mode"],
                "authorization_ref": policy["authorization_ref"],
                "queued_sources": sorted(queued_sources),
                "pending_inputs_count": pending_inputs_count,
                "discovered_inputs": actionable_discovered,
                "source_error": source_error,
                "discovery_errors": discovery_errors,
                "reason": "Bounded continuous authorization active with actionable queued/pending/discovered inputs; triage and initialize next Goal.",
                "next": nxt,
            }
        if source_error and effective_fetch_github:
            return {
                "project_action": "ERROR",
                "mode": policy["mode"],
                "authorization_ref": policy["authorization_ref"],
                "discovered_inputs": [],
                "source_error": True,
                "discovery_errors": discovery_errors,
                "reason": (
                    f"GitHub input discovery failed ({'; '.join(discovery_errors)}); "
                    "refusing to collapse source error into idle WAIT_FOR_WORK."
                ),
                "next": nxt,
            }
        return {
            "project_action": "WAIT_FOR_WORK",
            "mode": policy["mode"],
            "authorization_ref": policy["authorization_ref"],
            "discovered_inputs": [],
            "source_error": source_error,
            "discovery_errors": discovery_errors,
            "reason": "No active Goal and no actionable inputs; idle exit awaiting next authorized wake.",
            "next": nxt,
        }

    # 9. Single-Goal delivered or no continuous authorization
    return {
        "project_action": "STOP_GOAL_COMPLETED",
        "mode": policy["mode"],
        "authorization_ref": policy["authorization_ref"],
        "reason": str(nxt.get("reason") or "Single-Goal completed or continuous authorization not granted; awaiting new user authorization."),
        "next": nxt,
    }

def cmd_triage_input(
    repo_root: Path,
    *,
    source_id: str,
    source_type: str,
    revision: str,
    disposition: str,
    source_ref: str = "",
    candidate: str = "",
    goal_id: str = "",
    rationale: str = "",
    as_json: bool = False,
    now: datetime | None = None,
) -> int:
    policy = _load_project_policy(repo_root)
    if policy["explicit_stop"] or policy["authorization_revoked"]:
        print("[proto] FAIL: Cannot triage inputs while project is explicitly stopped or authorization is revoked.")
        return 1
    if disposition not in _PROTO.VALID_SOURCE_DISPOSITIONS:
        print(f"[proto] FAIL: Invalid disposition {disposition!r}; expected one of {sorted(_PROTO.VALID_SOURCE_DISPOSITIONS)}.")
        return 1
    if (
        policy["allowed_sources"]
        and source_type not in policy["allowed_sources"]
        and disposition not in {"out_of_scope", "rejected_invalid"}
    ):
        print(
            f"[proto] FAIL: Source type {source_type!r} is not in allowed_sources {policy['allowed_sources']}; "
            "only out_of_scope or rejected_invalid dispositions are permitted."
        )
        return 1

    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    pstate = load_project_state(repo_root)
    pstate["authorization_ref"] = policy["authorization_ref"] or pstate.get("authorization_ref", "")
    existing = pstate["sources"].get(source_id)
    deduplicated = False
    reopened = False

    clarification_eval = evaluate_single_clarification_resume(
        existing if isinstance(existing, dict) else ({"revision": revision, "disposition": disposition} if disposition == "needs_clarification" else None),
        incoming_revision=revision,
        clarification_resolved=(disposition != "needs_clarification"),
    )
    clarification_action = str(clarification_eval.get("action") or "PROCEED_NEW")

    if isinstance(existing, dict):
        if clarification_action == "WAIT_WITHOUT_REASK" and disposition == "needs_clarification":
            deduplicated = True
        elif existing.get("revision") == revision and existing.get("disposition") == disposition:
            deduplicated = True
        elif existing.get("revision") != revision:
            reopened = True

    if not deduplicated:
        is_needs_clarification = disposition == "needs_clarification"
        prev_asked = bool(isinstance(existing, dict) and existing.get("clarification_asked"))
        pstate["sources"][source_id] = {
            "source_type": source_type,
            "revision": revision,
            "source_ref": source_ref,
            "candidate": candidate,
            "disposition": disposition,
            "goal_id": goal_id,
            "rationale": rationale,
            "awaiting_clarification": is_needs_clarification,
            "clarification_asked": True if (is_needs_clarification and (clarification_eval.get("ask_clarification") or prev_asked)) else (False if clarification_eval.get("auto_resume") else prev_asked),
            "updated_at": _PROTO._format_iso_utc(now_utc),
        }
        save_project_state(repo_root, pstate)

    result = {
        "source_id": source_id,
        "revision": revision,
        "disposition": disposition,
        "deduplicated": deduplicated,
        "reopened_by_new_revision": reopened,
        "clarification_action": clarification_action,
        "ask_clarification": bool(clarification_eval.get("ask_clarification")),
        "auto_resume": bool(clarification_eval.get("auto_resume")),
    }
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] triage-input {source_id}@{revision} -> {disposition} "
            f"(deduplicated={deduplicated}, reopened={reopened})"
        )
    return 0

def cmd_record_writeback(
    repo_root: Path,
    *,
    wb_id: str,
    source_id: str,
    goal_id: str,
    candidate: str,
    delivery_state: str,
    status: str,
    source_ref: str = "",
    error: str = "",
    as_json: bool = False,
    now: datetime | None = None,
) -> int:
    if delivery_state not in _PROTO.VALID_DELIVERY_STATES:
        print(f"[proto] FAIL: Invalid delivery_state {delivery_state!r}; expected {sorted(_PROTO.VALID_DELIVERY_STATES)}.")
        return 1
    if status not in _PROTO.VALID_WRITEBACK_STATES:
        print(f"[proto] FAIL: Invalid writeback status {status!r}; expected {sorted(_PROTO.VALID_WRITEBACK_STATES)}.")
        return 1

    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    pstate = load_project_state(repo_root)
    items: list[dict[str, Any]] = pstate["pending_writebacks"]
    existing = next((item for item in items if isinstance(item, dict) and item.get("id") == wb_id), None)
    if existing and existing.get("writeback_target"):
        print("[proto] FAIL: A prepared GitHub writeback intent cannot be overwritten.")
        return 1
    if existing is None:
        record = {
            "id": wb_id,
            "source_id": source_id,
            "source_ref": source_ref,
            "goal_id": goal_id,
            "candidate": candidate,
            "delivery_state": delivery_state,
            "status": status,
            "attempts": 1 if status in {"completed", "failed"} else 0,
            "last_error": error,
            "updated_at": _PROTO._format_iso_utc(now_utc),
        }
        items.append(record)
    else:
        if status in {"completed", "failed"}:
            existing["attempts"] = int(existing.get("attempts", 0)) + 1
        existing["source_id"] = source_id
        existing["source_ref"] = source_ref or existing.get("source_ref", "")
        existing["goal_id"] = goal_id
        existing["candidate"] = candidate
        existing["delivery_state"] = delivery_state
        existing["status"] = status
        existing["last_error"] = error
        existing["updated_at"] = _PROTO._format_iso_utc(now_utc)
        record = existing

    save_project_state(repo_root, pstate)
    if as_json:
        print(json.dumps(record, ensure_ascii=False, indent=2))
    else:
        print(f"[proto] record-writeback {wb_id} ({delivery_state}) -> {status} (attempts={record['attempts']})")
    return 0

class WritebackPrecheckError(OSError):
    """Raised when remote writeback pre-check fails or returns unknown/truncated state."""

def _writeback_marker(wb_id: str) -> str:
    return f"<!-- forge-writeback-id: {wb_id} -->"

def _github_authenticated_json(repo_root: Path, *args: str) -> dict[str, Any]:
    proc = subprocess.run(
        ["gh", "api", "--hostname", "github.com", *args],
        cwd=repo_root, capture_output=True, text=True,
        encoding="utf-8",
        errors="replace", timeout=15, check=False,
    )
    if proc.returncode != 0:
        raise OSError((proc.stderr or "Authenticated GitHub API request failed.").strip())
    data = json.loads(proc.stdout)
    if not isinstance(data, dict):
        raise ValueError("Expected a GitHub API object.")
    return data

def cmd_check_harness_context(repo_root: Path) -> int:
    """Keep GitHub API credentials out of AGENT contexts that share a writeback deployment."""
    policy = _load_project_policy(repo_root)
    if policy["input_sources"]["writeback_sink"] != "github":
        return 0

    token_variables = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")
    credential_detected = any(os.environ.get(name) for name in token_variables)
    gh = shutil.which("gh")
    if gh and not credential_detected:
        try:
            status = subprocess.run(
                [gh, "auth", "status", "--hostname", "github.com"],
                cwd=repo_root, capture_output=True, text=True,
                encoding="utf-8",
                errors="replace", timeout=5, check=False,
            )
            credential_detected = "You are not logged into any GitHub hosts" not in status.stderr
        except (OSError, subprocess.SubprocessError):
            credential_detected = True
    if credential_detected:
        print(
            "[proto] FAIL: GitHub API credentials are present or their absence could not be verified. "
            "Run AGENT turns without GitHub API credentials in a separate executor from the publisher.",
            file=sys.stderr,
        )
        return 1
    return 0

def _github_writeback_head(repo_root: Path, expected: str = "") -> str:
    """Require the integration checkout to match the live, named authority."""
    branch = auto_exec._git_current_branch(repo_root)
    configured_branch = config_policy.resolve_effective_integration_branch(repo_root)
    head = auto_exec._git_head_sha(repo_root)
    if not head or not branch or branch != configured_branch or (expected and head != expected):
        raise WritebackPrecheckError("WRITEBACK_AUTHORITY_CONFLICT: expected the current integration HEAD.")
    remote = auto_exec._git_cmd(repo_root, "ls-remote", "--exit-code", "origin", f"refs/heads/{branch}")
    if remote.returncode or remote.stdout.split()[:1] != [head]:
        raise WritebackPrecheckError("WRITEBACK_AUTHORITY_CONFLICT: live integration HEAD differs or is unavailable.")
    return head

def _github_durable_writeback(repo_root: Path, head: str, wb_id: str) -> dict[str, Any] | None:
    state = auto_exec._read_json_from_git_ref(repo_root, head, ".agents/project-state.json")
    return next(
        (item for item in state.get("pending_writebacks", []) if isinstance(item, dict) and item.get("id") == wb_id),
        None,
    )

def _prepare_github_writeback(
    repo_root: Path, intent: dict[str, Any], body: str, policy: dict[str, Any],
) -> tuple[str, set[str]]:
    inputs = policy["input_sources"]
    if not policy["authorization_ref"] or inputs["writeback_sink"] != "github" or not inputs["github_repo"]:
        raise WritebackPrecheckError("GitHub writeback requires committed authorization, a repository and a GitHub sink.")
    head = _github_writeback_head(repo_root)
    state_rel = state_store.resolve_lock_rel(repo_root)
    for path in (".agents/config.json", state_rel):
        committed = auto_exec._git_cmd(repo_root, "show", f"{head}:{path}")
        if committed.returncode or committed.stdout != (repo_root / path).read_text(encoding="utf-8"):
            raise WritebackPrecheckError(f"GitHub writeback requires committed {path}.")
    lock, _ = _PROTO._load_lock_state(repo_root)
    if lock.get("status") not in {"completed", "halted"}:
        raise WritebackPrecheckError("GitHub writeback requires a closed delivery lease.")
    committed_state = auto_exec._git_cmd(repo_root, "show", f"{head}:.agents/project-state.json")
    state_path = repo_root / ".agents/project-state.json"
    if committed_state.returncode or committed_state.stdout != state_path.read_text(encoding="utf-8"):
        raise WritebackPrecheckError("GitHub writeback requires a delivery record already committed to origin.")
    if _github_durable_writeback(repo_root, head, intent["id"]) != intent:
        raise WritebackPrecheckError("GitHub writeback must execute the authoritative pending delivery record.")
    candidate = str(intent["candidate"])
    if not re.fullmatch(r"[0-9a-f]{40}", candidate) or auto_exec._git_cmd(
        repo_root, "merge-base", "--is-ancestor", candidate, head
    ).returncode != 0:
        raise WritebackPrecheckError("GitHub writeback candidate must be a committed ancestor of integration HEAD.")
    target = config_policy.github_writeback_target(intent["source_id"], intent.get("source_ref", ""))
    if target.rsplit("#", 1)[0] != str(inputs["github_repo"]).lower():
        raise WritebackPrecheckError("GitHub writeback target is outside the authorized repository.")
    wb_id = str(intent["id"])
    if not re.fullmatch(r"[A-Za-z0-9_.:-]+", wb_id) or config_policy.WRITEBACK_MARKER_RE.search(body):
        raise ValueError("Invalid GitHub writeback identity or body already containing a writeback marker.")
    publishers = config_policy.trusted_github_publishers(policy)
    publisher = _PROTO._github_authenticated_json(repo_root, "user")
    login = config_policy.github_publisher_login(publisher)
    user_id = publisher.get("id")
    if login not in publishers or not isinstance(user_id, int) or user_id < 1:
        raise WritebackPrecheckError("Authenticated GitHub identity is not an authorized writeback publisher.")
    marker = _writeback_marker(wb_id)
    canonical_body = body.replace("\r\n", "\n").rstrip()
    bindings = {
        "publisher": login,
        "publisher_id": user_id,
        "writeback_target": target,
        "writeback_body": canonical_body,
        "writeback_marked_body": f"{canonical_body}\n\n{marker}" if canonical_body else marker,
        "writeback_authorization": policy["authorization_ref"],
        "writeback_epoch": lock.get("fencing_token"),
    }
    for key, value in bindings.items():
        if key in intent and intent[key] != value:
            raise WritebackPrecheckError(f"Writeback intent changed {key}; reconcile the original intent before retrying.")
    intent.update(bindings)
    return head, publishers

def _write_github_comment(
    repo_root: Path, intent: dict[str, Any], *, expected_head: str, trusted_publishers: set[str],
    project_state: dict[str, Any],
) -> dict[str, Any]:
    target = intent["writeback_target"]
    slug, number = target.rsplit("#", 1)
    endpoint = f"repos/{slug}/issues/{number}/comments"
    comments, scan, errors = _github_api_get_paginated(repo_root, f"{endpoint}?per_page=100")
    if errors or scan.get("truncated") or scan.get("source_error") or not isinstance(comments, list):
        raise WritebackPrecheckError("WRITEBACK_PRECHECK_UNKNOWN: GitHub comment scan failed or was incomplete.")
    issue_url = f"https://api.github.com/repos/{slug}/issues/{number}"
    if any(
        not isinstance(comment, dict) or not isinstance(comment.get("id"), int) or comment["id"] < 1
        or not isinstance(comment.get("body"), str) or str(comment.get("issue_url") or "").lower() != issue_url
        for comment in comments
    ):
        raise WritebackPrecheckError("WRITEBACK_PRECHECK_UNKNOWN: GitHub returned an incomplete or mismatched comment.")
    matches = [
        comment for comment in comments
        if isinstance(comment, dict)
        and config_policy.github_comment_matches_intent(
            comment, intent, target=target, trusted_publishers=trusted_publishers
        )
    ]
    if len(matches) > 1:
        raise WritebackPrecheckError("WRITEBACK_PRECHECK_UNKNOWN: multiple comments match the durable intent.")
    _github_writeback_head(repo_root, expected_head)
    if _github_durable_writeback(repo_root, expected_head, intent["id"]) != intent:
        raise WritebackPrecheckError("WRITEBACK_AUTHORITY_CONFLICT: durable intent does not match this executor.")
    receipt_head = expected_head
    if matches:
        comment = matches[0]
    else:
        if intent.get("post_attempt_id"):
            raise WritebackPrecheckError("WRITEBACK_PRECHECK_UNKNOWN: prior POST may have succeeded; reconcile without reposting.")
        intent["post_attempt_id"] = uuid.uuid4().hex
        save_project_state(repo_root, project_state)
        claim = auto_exec.persist_writeback_intent_to_git(repo_root, wb_id=intent["id"], expected_head=expected_head)
        if not claim.get("intent_pushed_remote"):
            raise WritebackPrecheckError(f"WRITEBACK_AUTHORITY_CONFLICT: {claim.get('error') or 'POST reservation was not pushed'}")
        receipt_head = _github_writeback_head(repo_root, claim["intent_commit_sha"])
        if _github_durable_writeback(repo_root, receipt_head, intent["id"]) != intent:
            raise WritebackPrecheckError("WRITEBACK_AUTHORITY_CONFLICT: POST reservation belongs to a different executor.")
        comment = _PROTO._github_authenticated_json(
            repo_root, "--method", "POST", endpoint, "-f", f"body={intent['writeback_marked_body']}"
        )
        if not config_policy.github_comment_matches_intent(
            comment, intent, target=target, trusted_publishers=trusted_publishers
        ):
            raise OSError("GitHub POST response could not verify the writeback identity and content.")
    return {
        "reconciled_from_remote": bool(matches), "scanned_pages": scan["pages_fetched"],
        "writeback_head": receipt_head,
        "remote_comment_id": comment["id"], "remote_comment_url": str(comment.get("html_url") or ""),
    }

def cmd_execute_writeback(
    repo_root: Path,
    *,
    wb_id: str,
    body: str,
    sink: str | Path | None = None,
    source_id: str = "",
    source_ref: str = "",
    goal_id: str = "",
    candidate: str = "",
    delivery_state: str = "",
    persist_intent: bool = False,
    dry_run: bool = False,
    as_json: bool = False,
    now: datetime | None = None,
) -> int:
    """Execute an idempotent external writeback against a configured sink and persist result."""
    policy = _load_project_policy(repo_root)
    if policy["explicit_stop"] or policy["authorization_revoked"]:
        why = "explicit_stop" if policy["explicit_stop"] else "authorization_revoked"
        payload = {
            "wb_id": wb_id,
            "status": "blocked",
            "error": f"STOP_REVOKED ({why}): external writeback blocked.",
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"[proto] FAIL: STOP_REVOKED ({why}) — cannot execute external writeback.")
        return 1

    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    written_at = _PROTO._format_iso_utc(now_utc)
    pstate = load_project_state(repo_root)
    items: list[dict[str, Any]] = pstate["pending_writebacks"]
    existing = next((item for item in items if isinstance(item, dict) and item.get("id") == wb_id), None)

    raw_sink = str(sink).strip() if sink is not None and str(sink).strip() else str(
        policy["input_sources"].get("writeback_sink") or ""
    ).strip()
    if existing and (raw_sink == "github" or existing.get("writeback_target")):
        supplied = {
            "source_id": source_id, "source_ref": source_ref, "goal_id": goal_id,
            "candidate": candidate, "delivery_state": delivery_state,
        }
        changed_body = "writeback_body" in existing and body.replace("\r\n", "\n").rstrip() != existing["writeback_body"]
        if (
            (existing.get("writeback_target") and raw_sink != "github") or changed_body
            or any(value and value != existing.get(key, "") for key, value in supplied.items())
        ):
            msg = "GitHub writeback identity, target and delivery are immutable for a retry."
            print(json.dumps({"wb_id": wb_id, "status": "failed", "last_error": msg}) if as_json else msg)
            return 1

    if existing is not None and existing.get("status") == "completed":
        result = {
            "wb_id": wb_id,
            "status": "completed",
            "skipped_already_completed": True,
            "attempts": int(existing.get("attempts", 0)),
            "last_error": "",
        }
        if as_json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"[proto] execute-writeback {wb_id} skipped (already completed, attempts={result['attempts']})")
        return 0

    if existing is None:
        if not (source_id and goal_id and candidate and delivery_state):
            msg = (
                f"Writeback {wb_id!r} not found in pending_writebacks; provide "
                "--source-id, --goal-id, --candidate, and --delivery-state to register+execute atomically."
            )
            if as_json:
                print(json.dumps({"wb_id": wb_id, "status": "error", "error": msg}, ensure_ascii=False, indent=2))
            else:
                print(f"[proto] FAIL: {msg}")
            return 1
        if delivery_state not in _PROTO.VALID_DELIVERY_STATES:
            msg = f"Invalid delivery_state {delivery_state!r}; expected {sorted(_PROTO.VALID_DELIVERY_STATES)}."
            if as_json:
                print(json.dumps({"wb_id": wb_id, "status": "error", "error": msg}, ensure_ascii=False, indent=2))
            else:
                print(f"[proto] FAIL: {msg}")
            return 1
        record: dict[str, Any] = {
            "id": wb_id,
            "source_id": source_id,
            "source_ref": source_ref,
            "goal_id": goal_id,
            "candidate": candidate,
            "delivery_state": delivery_state,
            "status": "pending",
            "attempts": 0,
            "last_error": "",
            "updated_at": written_at,
        }
        if not dry_run:
            items.append(record)
    else:
        if delivery_state and delivery_state not in _PROTO.VALID_DELIVERY_STATES:
            msg = f"Invalid delivery_state {delivery_state!r}; expected {sorted(_PROTO.VALID_DELIVERY_STATES)}."
            if as_json:
                print(json.dumps({"wb_id": wb_id, "status": "error", "error": msg}, ensure_ascii=False, indent=2))
            else:
                print(f"[proto] FAIL: {msg}")
            return 1
        record = existing
        if source_id:
            record["source_id"] = source_id
        if source_ref:
            record["source_ref"] = source_ref
        if goal_id:
            record["goal_id"] = goal_id
        if candidate:
            record["candidate"] = candidate
        if delivery_state:
            record["delivery_state"] = delivery_state

    host_backend = resolve_host_neutral_backend(
        repo_root,
        offline=(not raw_sink or raw_sink.lower() in {"offline", "none"}),
    )
    pr_closure_eval: dict[str, Any] | None = None
    src_meta = pstate["sources"].get(record["source_id"]) if isinstance(pstate.get("sources"), dict) else None
    if isinstance(src_meta, dict) and ("merged_to_branch" in src_meta or "authorized_target_branch" in src_meta):
        pr_closure_eval = evaluate_pr_native_closure(
            pr_merged=bool(src_meta.get("pr_merged", False)),
            merged_to_branch=str(src_meta.get("merged_to_branch") or ""),
            authorized_target_branch=str(src_meta.get("authorized_target_branch") or config_policy.resolve_effective_integration_branch(repo_root, policy) or ""),
            checks_passed=bool(src_meta.get("checks_passed", False)),
            pre_authorized_merge=bool(src_meta.get("pre_authorized_merge", False)),
            branch_protection_allows_auto_merge=bool(src_meta.get("branch_protection_allows_auto_merge", False)),
            has_existing_pr=bool(src_meta.get("has_existing_pr", False)),
            is_review_feedback=bool(src_meta.get("is_review_feedback", False)),
        )
        if record["delivery_state"] in {"merged", "completed"} and not pr_closure_eval["can_close_source"]:
            msg = f"PREMATURE_SOURCE_CLOSE_BLOCKED: {pr_closure_eval['reason']}"
            payload = {
                "wb_id": wb_id,
                "status": "blocked",
                "host_backend": host_backend,
                "pr_closure_eval": pr_closure_eval,
                "error": msg,
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2) if as_json else f"[proto] FAIL: {msg}")
            return 1

    delivery_record = {
        "wb_id": wb_id,
        "source_id": record["source_id"],
        "source_ref": record.get("source_ref", ""),
        "goal_id": record["goal_id"],
        "candidate": record["candidate"],
        "delivery_state": record["delivery_state"],
        "host_backend": host_backend,
        "body": body,
        "written_at": written_at,
    }
    if pr_closure_eval is not None:
        delivery_record["pr_closure_eval"] = pr_closure_eval

    if dry_run:
        preview = {
            "wb_id": wb_id,
            "dry_run": True,
            "skipped_already_completed": False,
            "sink": raw_sink,
            "host_backend": host_backend,
            "record": delivery_record,
        }
        if as_json:
            print(json.dumps(preview, ensure_ascii=False, indent=2))
        else:
            print(f"[proto] DRY-RUN execute-writeback {wb_id} -> {raw_sink or '<unconfigured>'}")
        return 0

    trusted_publishers: set[str] = set()
    verified_head = ""
    if raw_sink == "github":
        try:
            verified_head, trusted_publishers = _prepare_github_writeback(repo_root, record, body, policy)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            failure = {
                "wb_id": wb_id, "status": "failed", "aborted_before_side_effect": True,
                "intent_persisted_in_git": False, "intent_pushed_remote": False,
                "failure_classification": auto_exec.classify_failure(str(exc), exit_code=1, context="execute_writeback"),
                "last_error": str(exc),
            }
            print(json.dumps(failure, ensure_ascii=False, indent=2) if as_json else f"[proto] FAIL: {exc}")
            return 1

    # Intent-first persistence: record pending writeback intent in project-state.json BEFORE external side effects
    record["writeback_id"] = wb_id
    if not record.get("intent_recorded_at"):
        record["intent_recorded_at"] = written_at
    if record.get("status") not in {"pending", "failed"}:
        record["status"] = "pending"
    record["updated_at"] = written_at
    save_project_state(repo_root, pstate)

    extra_meta: dict[str, Any] = {
        "intent_persisted_in_git": False,
        "intent_commit_sha": "",
        "intent_pushed_remote": False,
    }
    if raw_sink == "github" or persist_intent:
        git_intent = auto_exec.persist_writeback_intent_to_git(repo_root, wb_id=wb_id, expected_head=verified_head)
        if not git_intent.get("ok"):
            fclass = git_intent.get("failure_classification") or auto_exec.classify_failure(
                str(git_intent.get("error") or "writeback intent git persistence failed"),
                exit_code=1,
                context="execute_writeback_intent_git",
            )
            record["status"] = "failed"
            record["precheck_state"] = "FAILED"
            record["retry_state"] = "RETRY_PENDING"
            record["failure_class"] = fclass["failure_class"]
            record["attempts"] = int(record.get("attempts", 0)) + 1
            record["last_error"] = str(git_intent.get("error") or "writeback intent git persistence failed")
            record["updated_at"] = written_at
            save_project_state(repo_root, pstate)
            abort_res = {
                "wb_id": wb_id,
                "status": "failed",
                "aborted_before_side_effect": True,
                "intent_persisted_in_git": False,
                "intent_commit_sha": str(git_intent.get("intent_commit_sha") or ""),
                "intent_pushed_remote": False,
                "precheck_state": record["precheck_state"],
                "retry_state": "RETRY_PENDING",
                "failure_classification": fclass,
                "skipped_already_completed": False,
                "attempts": record["attempts"],
                "last_error": record["last_error"],
                "sink": raw_sink,
            }
            if as_json:
                print(json.dumps(abort_res, ensure_ascii=False, indent=2))
            else:
                print(
                    f"[proto] FAIL: execute-writeback {wb_id} aborted before external side effect: "
                    f"{record['last_error']}"
                )
            return 1
        extra_meta["intent_persisted_in_git"] = bool(git_intent.get("intent_persisted_in_git", False))
        extra_meta["intent_commit_sha"] = str(git_intent.get("intent_commit_sha") or "")
        extra_meta["intent_pushed_remote"] = bool(git_intent.get("intent_pushed_remote", False))
    try:
        gitea_target = hosting.parse_gitea_source_id(
            str(record.get("target") or "")
        ) or hosting.parse_gitea_source_id(
            str(record.get("source_id") or "")
        )
        is_gitea_wb = (
            raw_sink == "gitea"
            or str(record.get("provider") or "").strip().lower() == "gitea"
            or gitea_target is not None
        )
        if not is_gitea_wb and not raw_sink:
            raise OSError("No writeback sink configured (--sink or project_policy.input_sources.writeback_sink).")
        if is_gitea_wb:
            if gitea_target is None:
                raise ValueError(
                    "Gitea writeback requires source_id or target in 'gitea:owner/repo#num' format; "
                    f"got {record.get('source_id')!r}"
                )
            g_owner, g_repo, g_issue_num = gitea_target
            gitea_url = str(policy["input_sources"].get("gitea_url") or "").strip()
            if not gitea_url and raw_sink.startswith(("http://", "https://")):
                gitea_url = raw_sink
            if not gitea_url:
                sref = str(record.get("source_ref") or "").strip()
                if sref.startswith(("http://", "https://")):
                    parsed_u = urllib.parse.urlparse(sref)
                    port_s = f":{parsed_u.port}" if parsed_u.port else ""
                    gitea_url = f"{parsed_u.scheme}://{parsed_u.hostname or ''}{port_s}"
            if not gitea_url:
                raise ValueError(
                    "Gitea writeback requires project_policy.input_sources.gitea_url or --sink <url>."
                )
            gitea_token = os.environ.get("FORGE_GITEA_TOKEN", "").strip()
            if not gitea_token:
                raise ValueError("FORGE_GITEA_TOKEN is not set for Gitea writeback.")
            cand_short = str(record.get("candidate") or "").strip()[:12]
            marker = f"forge-wb:{wb_id}:{cand_short}" if cand_short else f"forge-wb:{wb_id}"
            g_client = hosting.GiteaClient(gitea_url, gitea_token)
            g_res = g_client.post_issue_comment_idempotent(
                g_owner,
                g_repo,
                g_issue_num,
                body=body,
                marker=marker,
            )
            g_status = str(g_res.get("status") or "")
            if g_status not in {"POSTED", "ALREADY_POSTED"}:
                raise RuntimeError(f"Unexpected Gitea writeback status: {g_res!r}")
            record["remote_comment_id"] = g_res.get("comment_id")
            extra_meta["provider"] = "gitea"
            extra_meta["gitea_status"] = g_status
            extra_meta["remote_comment_id"] = g_res.get("comment_id")
            extra_meta["marker"] = marker
            extra_meta["reconciled_from_sink"] = g_status == "ALREADY_POSTED"
            sink_label = f"gitea:{g_owner}/{g_repo}#{g_issue_num}"
        elif raw_sink == "github":
            gh_meta = _write_github_comment(
                repo_root, record, expected_head=extra_meta["intent_commit_sha"],
                trusted_publishers=trusted_publishers, project_state=pstate,
            )
            record["remote_comment_id"] = gh_meta["remote_comment_id"]
            extra_meta.update(gh_meta)
            sink_label = "github"
        else:
            sink_path = Path(raw_sink) if Path(raw_sink).is_absolute() else (repo_root / raw_sink)
            if sink_path.exists() and sink_path.is_dir():
                raise IsADirectoryError(f"Writeback sink path is a directory: {sink_path}")
            sink_path.parent.mkdir(parents=True, exist_ok=True)
            if sink_path.suffix.lower() == ".json":
                existing_entries: list[Any] = []
                if sink_path.is_file():
                    raw_txt = sink_path.read_text(encoding="utf-8").strip()
                    if raw_txt:
                        loaded = json.loads(raw_txt)
                        if not isinstance(loaded, list):
                            raise ValueError(f"JSON writeback sink must contain a list: {sink_path}")
                        existing_entries = loaded
                already_in_sink = any(
                    isinstance(entry, dict) and entry.get("wb_id") == record["id"]
                    for entry in existing_entries
                )
                if not already_in_sink:
                    existing_entries.append(delivery_record)
                    sink_path.write_text(
                        json.dumps(existing_entries, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8",
                    )
                extra_meta["reconciled_from_sink"] = already_in_sink
            else:
                already_in_sink = False
                if sink_path.is_file():
                    for raw_line in sink_path.read_text(encoding="utf-8").splitlines():
                        line = raw_line.strip()
                        if not line:
                            continue
                        try:
                            entry = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(entry, dict) and entry.get("wb_id") == record["id"]:
                            already_in_sink = True
                            break
                if not already_in_sink:
                    with sink_path.open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps(delivery_record, ensure_ascii=False) + "\n")
                extra_meta["reconciled_from_sink"] = already_in_sink
            sink_label = str(sink_path)
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError, subprocess.SubprocessError) as exc:
        is_precheck_unknown = isinstance(exc, WritebackPrecheckError)
        fclass = auto_exec.classify_failure(str(exc), exit_code=1, context="execute_writeback")
        record["status"] = "failed"
        record["precheck_state"] = "UNKNOWN" if is_precheck_unknown else "FAILED"
        record["retry_state"] = "RETRY_PENDING"
        record["failure_class"] = fclass["failure_class"]
        record["attempts"] = int(record.get("attempts", 0)) + 1
        record["last_error"] = str(exc)
        record["updated_at"] = written_at
        if raw_sink != "github":
            save_project_state(repo_root, pstate)
        fail_res = {
            "wb_id": wb_id,
            "status": "failed",
            "aborted_before_side_effect": bool(is_precheck_unknown),
            "precheck_state": record["precheck_state"],
            "retry_state": "RETRY_PENDING",
            "failure_classification": fclass,
            "skipped_already_completed": False,
            "attempts": record["attempts"],
            "last_error": record["last_error"],
            "sink": raw_sink,
            **extra_meta,
        }
        if as_json:
            print(json.dumps(fail_res, ensure_ascii=False, indent=2))
        else:
            print(
                f"[proto] FAIL: execute-writeback {wb_id} failed (attempts={record['attempts']}): "
                f"{record['last_error']}"
            )
        return 1

    record["status"] = "completed"
    record["attempts"] = int(record.get("attempts", 0)) + 1
    record["last_error"] = ""
    record["updated_at"] = written_at
    save_project_state(repo_root, pstate)
    if raw_sink == "github":
        receipt = auto_exec.persist_writeback_intent_to_git(repo_root, wb_id=wb_id, expected_head=gh_meta["writeback_head"])
        if not receipt.get("intent_pushed_remote"):
            msg = receipt.get("error") or "GitHub writeback receipt was not pushed."
            failure = {"wb_id": wb_id, "status": "failed", "last_error": msg, **extra_meta}
            print(json.dumps(failure, ensure_ascii=False, indent=2) if as_json else f"[proto] FAIL: {msg}")
            return 1
    ok_res = {
        "wb_id": wb_id,
        "status": "completed",
        "skipped_already_completed": False,
        "attempts": record["attempts"],
        "last_error": "",
        "sink": sink_label,
        "record": delivery_record,
        **extra_meta,
    }
    if as_json:
        print(json.dumps(ok_res, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] execute-writeback {wb_id} ({record['delivery_state']}) -> completed "
            f"(attempts={record['attempts']}, sink={sink_label})"
        )
    return 0

# ==============================================================================
# V517-C3: PR-native closure, autonomous merge, clarification, and host neutrality
# ==============================================================================

_HOST_ADAPTER_MODES = ("github", "gitea", "bare_git", "offline")


def evaluate_pr_native_closure(
    *,
    pr_merged: bool,
    merged_to_branch: str,
    authorized_target_branch: str,
    checks_passed: bool = False,
    pre_authorized_merge: bool = False,
    branch_protection_allows_auto_merge: bool = False,
    has_existing_pr: bool = False,
    is_review_feedback: bool = False,
) -> dict[str, Any]:
    """Evaluate PR-native delivery, in-place review feedback, autonomous merge, and closing eligibility.

    Strictly forbids emitting closing keywords/state until verified merge into the authorized target branch.
    Allows autonomous merge without extra fixed human approval when pre-authorized, checks pass,
    and branch protection allows it.
    """
    target = str(authorized_target_branch or "").strip()
    merged_br = str(merged_to_branch or "").strip()
    verified_target_merge = bool(pr_merged and target and merged_br == target)

    if verified_target_merge:
        return {
            "can_close_source": True,
            "can_auto_merge": False,
            "delivery_action": "CLOSE_AFTER_VERIFIED_MERGE",
            "in_place_pr_update": False,
            "reason": f"PR verified merged to authorized target branch {target!r}.",
        }

    if is_review_feedback and has_existing_pr:
        return {
            "can_close_source": False,
            "can_auto_merge": False,
            "delivery_action": "UPDATE_EXISTING_PR_IN_PLACE",
            "in_place_pr_update": True,
            "reason": "Address PR review feedback in-place on the existing PR branch/thread without opening a duplicate PR.",
        }

    if pre_authorized_merge and checks_passed and branch_protection_allows_auto_merge and not pr_merged:
        return {
            "can_close_source": False,
            "can_auto_merge": True,
            "delivery_action": "AUTO_MERGE_AUTHORIZED_PR",
            "in_place_pr_update": has_existing_pr,
            "reason": "Pre-authorized autonomous merge allowed: checks passed and branch protection permits merge.",
        }

    return {
        "can_close_source": False,
        "can_auto_merge": False,
        "delivery_action": "AWAIT_MERGE_OR_AUTHORIZATION",
        "in_place_pr_update": has_existing_pr,
        "reason": "Source must remain open until PR is verified merged into the authorized target branch.",
    }


def evaluate_single_clarification_resume(
    source_record: dict[str, Any] | None,
    *,
    incoming_revision: str,
    clarification_resolved: bool = False,
) -> dict[str, Any]:
    """Ensure blocked demands ask at most one focused clarification and auto-resume on new revision."""
    if not isinstance(source_record, dict):
        return {"action": "PROCEED_NEW", "ask_clarification": False, "auto_resume": False}
    prev_rev = str(source_record.get("revision") or "").strip()
    new_rev = str(incoming_revision or "").strip()
    awaiting = bool(source_record.get("awaiting_clarification") or source_record.get("disposition") == "needs_clarification")
    already_asked = bool(source_record.get("clarification_asked"))

    if awaiting:
        if clarification_resolved or (new_rev and new_rev != prev_rev):
            return {"action": "AUTO_RESUME", "ask_clarification": False, "auto_resume": True}
        if already_asked:
            return {"action": "WAIT_WITHOUT_REASK", "ask_clarification": False, "auto_resume": False}
        return {"action": "ASK_SINGLE_CLARIFICATION", "ask_clarification": True, "auto_resume": False}

    if prev_rev and new_rev == prev_rev:
        return {"action": "DEDUPLICATE", "ask_clarification": False, "auto_resume": False}
    return {"action": "PROCEED_UPDATED", "ask_clarification": False, "auto_resume": False}


def resolve_host_neutral_backend(repo_root: Path, *, offline: bool = False) -> str:
    """Detect hosting backend neutrally across github, gitea, bare_git, and offline."""
    if offline:
        return "offline"
    policy = _load_project_policy(repo_root)
    input_sources = policy.get("input_sources") or {}
    if isinstance(input_sources, dict):
        if input_sources.get("github_enabled") or _parse_github_origin_slug(repo_root):
            return "github"
        if input_sources.get("gitea_enabled") or input_sources.get("gitea_repo"):
            return "gitea"
    orig_proc = subprocess.run(
        ["git", "config", "--get", "remote.origin.url"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    orig_url = (orig_proc.stdout or "").strip() if orig_proc.returncode == 0 else ""
    if not orig_url:
        return "offline"
    if "github.com" in orig_url.lower():
        return "github"
    if "gitea" in orig_url.lower():
        return "gitea"
    return "bare_git"
