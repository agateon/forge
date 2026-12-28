"""Hosting-neutral Git authority, bare-repo controlled integration, and thin Gitea adapter.

Stdlib-only, zero external dependencies (Forge v0.4.5 I-C1 & I-C2).
Never inspects environment credential files or prints secrets.
"""
from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

if __package__:
    from . import config_policy
else:
    import importlib.util as _iu
    from pathlib import Path as _P
    _s = _iu.spec_from_file_location('forge_lib_config_policy', _P(__file__).resolve().with_name('config_policy.py'))
    config_policy = _iu.module_from_spec(_s)
    _s.loader.exec_module(config_policy)

_GITEA_SOURCE_ID_RE = re.compile(r"^gitea:([^/\s]+)/([^#\s]+)#(\d+)$")


def parse_gitea_source_id(raw: str) -> tuple[str, str, int] | None:
    """Parse 'gitea:owner/repo#number' into (owner, repo, issue_number)."""
    m = _GITEA_SOURCE_ID_RE.fullmatch(str(raw or "").strip())
    if not m:
        return None
    return m.group(1), m.group(2), int(m.group(3))


def _run_git(cwd: Path, *args: str, check: bool = True, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", "credential.helper=", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=check,
        env=env,
    )


def detect_git_authority(repo_root: Path, *, remote: str = "origin", config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Inspect real Git remote URL & config to classify authority without brand guessing."""
    cfg = config if isinstance(config, dict) else {}
    authority_cfg = cfg.get("authority") if isinstance(cfg.get("authority"), dict) else {}
    target_remote = str(authority_cfg.get("remote") or remote or "origin").strip()
    default_branch = str(cfg.get("default_branch") or "main").strip()
    integration_branch = str(cfg.get("integration_branch") or "dev/auto-dev").strip()
    _cur_hp = subprocess.run(["git", "symbolic-ref", "--quiet", "--short", "HEAD"], cwd=repo_root, capture_output=True, text=True, check=False)
    _cur_hbr = _cur_hp.stdout.strip() if _cur_hp.returncode == 0 else ""
    if _cur_hbr and config_policy.extract_goal_id_from_branch(_cur_hbr, config_policy.get_integration_branch_patterns(cfg)):
        integration_branch = _cur_hbr

    p = _run_git(repo_root, "remote", "get-url", target_remote, check=False)
    raw_url = p.stdout.strip() if p.returncode == 0 else ""

    provider = "none"
    transport = "none"
    instance_url = ""
    repo_slug = ""

    if raw_url:
        # Strip embedded credentials from parsed display URL
        if raw_url.startswith("http://") or raw_url.startswith("https://"):
            parsed = urllib.parse.urlparse(raw_url)
            transport = parsed.scheme
            host = parsed.hostname or ""
            port = f":{parsed.port}" if parsed.port else ""
            instance_url = f"{parsed.scheme}://{host}{port}"
            repo_slug = parsed.path.lstrip("/").removesuffix(".git")
            if host.lower() == "github.com":
                provider = "github"
            elif "gitlab" in host.lower():
                provider = "gitlab"
            elif "gitee" in host.lower():
                provider = "gitee"
            elif str(authority_cfg.get("provider") or "").strip():
                provider = str(authority_cfg["provider"]).strip().lower()
            else:
                provider = "generic_git"
        elif raw_url.startswith("file://") or raw_url.startswith("/") or raw_url.startswith("./") or raw_url.startswith("../"):
            transport = "file"
            provider = "bare_local"
            instance_url = raw_url
            repo_slug = Path(raw_url.removeprefix("file://")).name.removesuffix(".git")
        elif "@" in raw_url and ":" in raw_url:
            transport = "ssh"
            host_part, path_part = raw_url.split("@", 1)[1].split(":", 1)
            instance_url = f"ssh://{host_part}"
            repo_slug = path_part.lstrip("/").removesuffix(".git")
            if host_part.lower() == "github.com":
                provider = "github"
            elif "gitlab" in host_part.lower():
                provider = "gitlab"
            elif "gitee" in host_part.lower():
                provider = "gitee"
            elif str(authority_cfg.get("provider") or "").strip():
                provider = str(authority_cfg["provider"]).strip().lower()
            else:
                provider = "generic_git"
        else:
            transport = "unknown"
            provider = "generic_git"
            instance_url = raw_url

    return {
        "remote": target_remote,
        "has_remote": bool(raw_url),
        "provider": provider,
        "transport": transport,
        "instance_url": instance_url,
        "repo_slug": repo_slug,
        "default_branch": default_branch,
        "integration_branch": integration_branch,
    }


def install_bare_receive_hook(bare_repo: Path, *, default_branch: str = "main") -> Path:
    """Install a pre-receive hook on a bare Git authority blocking unverified direct pushes to default_branch."""
    hooks_dir = bare_repo / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_path = hooks_dir / "pre-receive"
    hook_script = f"""#!/bin/sh
# Forge v0.4.5 bare Git authority pre-receive guard.
# Blocks direct unprivileged worker pushes to refs/heads/{default_branch}
# and non-fast-forward force pushes on integration refs.
set -eu
PROTECTED="refs/heads/{default_branch}"
while read oldrev newrev refname; do
  if [ "$refname" = "$PROTECTED" ]; then
    if [ "${{FORGE_TRUSTED_INTEGRATOR:-0}}" != "1" ]; then
      echo "[forge:hook] REJECTED: Direct worker push to $PROTECTED is forbidden; use controlled integration." >&2
      exit 1
    fi
  fi
  if [ "$oldrev" != "0000000000000000000000000000000000000000" ] && [ "$newrev" != "0000000000000000000000000000000000000000" ]; then
    if ! git merge-base --is-ancestor "$oldrev" "$newrev" 2>/dev/null; then
      echo "[forge:hook] REJECTED: Non-fast-forward force push to $refname is forbidden." >&2
      exit 1
    fi
  fi
done
exit 0
"""
    hook_path.write_text(hook_script, encoding="utf-8")
    hook_path.chmod(hook_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return hook_path


def controlled_bare_integrate(
    bare_repo: Path,
    *,
    source_ref: str,
    target_branch: str = "main",
    expected_old_sha: str,
) -> dict[str, Any]:
    """Atomically advance target_branch on a bare Git authority via git update-ref expected-old CAS."""
    target_ref = f"refs/heads/{target_branch}"
    cur_sha = _run_git(bare_repo, "rev-parse", "--verify", target_ref).stdout.strip()
    if cur_sha != expected_old_sha:
        raise ValueError(
            f"CAS_MISMATCH: {target_ref} is at {cur_sha}, expected {expected_old_sha}"
        )
    new_sha = _run_git(bare_repo, "rev-parse", "--verify", source_ref).stdout.strip()
    # Enforce fast-forward lineage (no force overwrite)
    anc = _run_git(bare_repo, "merge-base", "--is-ancestor", expected_old_sha, new_sha, check=False)
    if anc.returncode != 0:
        raise ValueError(
            f"NON_FAST_FORWARD: {expected_old_sha} is not an ancestor of {new_sha}"
        )
    _run_git(bare_repo, "update-ref", target_ref, new_sha, expected_old_sha)
    confirmed = _run_git(bare_repo, "rev-parse", "--verify", target_ref).stdout.strip()
    if confirmed != new_sha:
        raise RuntimeError(f"POST_UPDATE_READBACK_MISMATCH: {confirmed} != {new_sha}")
    return {
        "status": "INTEGRATED",
        "target_ref": target_ref,
        "old_sha": expected_old_sha,
        "new_sha": new_sha,
        "confirmed_sha": confirmed,
    }


class GiteaClient:
    """Thin stdlib-only Gitea REST API v1 adapter (Issues, PRs, Reviews, Status, Merge, Writeback)."""

    def __init__(self, base_url: str, token: str, *, timeout: int = 15) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _req(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        url = f"{self.base_url}/api/v1{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {
            "Authorization": f"token {self.token}",
            "Accept": "application/json",
            "User-Agent": "Forge-Hosting-Adapter/0.4.5",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Gitea API {method} {path} failed ({exc.code}): {err_body}") from exc

    def version(self) -> dict[str, Any]:
        return self._req("GET", "/version")

    def create_repo(self, name: str, *, private: bool = False, auto_init: bool = False) -> dict[str, Any]:
        return self._req("POST", "/user/repos", {"name": name, "private": private, "auto_init": auto_init, "default_branch": "main"})

    def add_collaborator(self, owner: str, repo: str, username: str, permission: str = "write") -> Any:
        return self._req("PUT", f"/repos/{owner}/{repo}/collaborators/{username}", {"permission": permission})

    def create_issue(self, owner: str, repo: str, *, title: str, body: str) -> dict[str, Any]:
        return self._req("POST", f"/repos/{owner}/{repo}/issues", {"title": title, "body": body})

    def fetch_issues(self, owner: str, repo: str, *, state: str = "open") -> list[dict[str, Any]]:
        raw = self._req("GET", f"/repos/{owner}/{repo}/issues?state={urllib.parse.quote(state)}&type=issues")
        items: list[dict[str, Any]] = []
        for it in raw if isinstance(raw, list) else []:
            num = it.get("number")
            items.append({
                "provider": "gitea",
                "instance": self.base_url,
                "repo": f"{owner}/{repo}",
                "source_type": "gitea_issue",
                "source_id": f"gitea:{owner}/{repo}#{num}",
                "number": num,
                "revision": str(it.get("updated_at") or ""),
                "title": str(it.get("title") or ""),
                "body": str(it.get("body") or ""),
                "url": str(it.get("html_url") or ""),
            })
        return items

    def create_pull_request(self, owner: str, repo: str, *, head: str, base: str, title: str, body: str) -> dict[str, Any]:
        return self._req("POST", f"/repos/{owner}/{repo}/pulls", {"head": head, "base": base, "title": title, "body": body})

    def create_commit_status(
        self,
        owner: str,
        repo: str,
        sha: str,
        *,
        state: str,
        context: str,
        description: str,
    ) -> dict[str, Any]:
        return self._req(
            "POST",
            f"/repos/{owner}/{repo}/statuses/{sha}",
            {"state": state, "context": context, "description": description},
        )

    def submit_pr_review(self, owner: str, repo: str, pr_number: int, *, event: str, body: str) -> dict[str, Any]:
        return self._req(
            "POST",
            f"/repos/{owner}/{repo}/pulls/{pr_number}/reviews",
            {"event": event, "body": body},
        )

    def merge_pull_request(self, owner: str, repo: str, pr_number: int, *, head_sha: str, method: str = "merge") -> dict[str, Any]:
        last_err: RuntimeError | None = None
        actual_head = ""
        for attempt in range(8):
            pr = self._req("GET", f"/repos/{owner}/{repo}/pulls/{pr_number}")
            actual_head = str(((pr.get("head") or {}).get("sha")) or "")
            if actual_head != head_sha:
                raise ValueError(f"PR_HEAD_MISMATCH: expected {head_sha}, actual {actual_head}")
            try:
                self._req(
                    "POST",
                    f"/repos/{owner}/{repo}/pulls/{pr_number}/merge",
                    {"Do": method, "head_commit_id": head_sha},
                )
                last_err = None
                break
            except RuntimeError as exc:
                if "(405)" in str(exc) and "Please try again later" in str(exc) and attempt < 7:
                    last_err = exc
                    time.sleep(0.5)
                    continue
                raise
        if last_err is not None:
            raise last_err
        merged_pr = self._req("GET", f"/repos/{owner}/{repo}/pulls/{pr_number}")
        return {
            "merged": bool(merged_pr.get("merged")),
            "merge_commit_sha": str(merged_pr.get("merge_commit_sha") or ""),
            "head_sha": actual_head,
            "number": pr_number,
        }

    def list_issue_comments(self, owner: str, repo: str, issue_number: int) -> list[dict[str, Any]]:
        raw = self._req("GET", f"/repos/{owner}/{repo}/issues/{issue_number}/comments")
        return raw if isinstance(raw, list) else []

    def post_issue_comment_idempotent(
        self,
        owner: str,
        repo: str,
        issue_number: int,
        *,
        body: str,
        marker: str,
    ) -> dict[str, Any]:
        """Idempotent writeback: scan existing comments for marker before posting."""
        existing = self.list_issue_comments(owner, repo, issue_number)
        for c in existing:
            if marker and marker in str(c.get("body") or ""):
                return {"status": "ALREADY_POSTED", "comment_id": c.get("id"), "marker": marker}
        full_body = body if marker in body else f"{body}\n\n<!-- {marker} -->"
        created = self._req("POST", f"/repos/{owner}/{repo}/issues/{issue_number}/comments", {"body": full_body})
        return {"status": "POSTED", "comment_id": created.get("id"), "marker": marker}
