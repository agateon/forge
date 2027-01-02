"""Read-only status reporting helpers (`--brief` and self-contained `--html`) for Goal V513-C4.

Produces concise terminal summaries and zero-CDN, single-file HTML5 reports
without mutating any `.agents/` state or Git refs.
100% Python stdlib-only (zero third-party runtime dependencies).
"""

from __future__ import annotations

import html
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

if __package__:
    from . import guard_ops
else:
    import importlib.util as _importlib_util

    _p = Path(__file__).resolve().with_name("guard_ops.py")
    _spec = _importlib_util.spec_from_file_location("forge_lib_guard_ops", _p)
    if _spec is None or _spec.loader is None:
        raise ImportError(f"Unable to load guard_ops from {_p}")
    guard_ops = _importlib_util.module_from_spec(_spec)
    _spec.loader.exec_module(guard_ops)


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_guard_summary(repo_root: Path) -> dict[str, Any]:
    receipt_path = repo_root / guard_ops.GUARD_RECEIPT_REL
    if not receipt_path.is_file():
        return {"present": False, "passed": None, "fresh": None, "candidate_sha": "", "cmd": ""}
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"present": True, "passed": False, "fresh": False, "candidate_sha": "", "cmd": ""}
    if not isinstance(receipt, dict):
        return {"present": True, "passed": False, "fresh": False, "candidate_sha": "", "cmd": ""}
    cand = guard_ops.get_git_candidate(repo_root)
    cur_digest = guard_ops.compute_tree_digest(repo_root)
    fresh = (
        str(receipt.get("candidate_sha") or "") == cand["candidate_sha"]
        and bool(receipt.get("tree_digest"))
        and str(receipt.get("tree_digest")) == cur_digest
    )
    return {
        "present": True,
        "passed": bool(receipt.get("passed")) and receipt.get("exit_code") == 0,
        "fresh": fresh,
        "candidate_sha": str(receipt.get("candidate_sha") or ""),
        "cmd": str(receipt.get("cmd") or ""),
    }


def build_status_report_data(
    repo_root: Path,
    *,
    base_status: dict[str, Any],
) -> dict[str, Any]:
    """Normalize a read-only `status` payload into a report model."""
    repo_root = Path(repo_root).resolve()
    tasks = dict(base_status.get("tasks") or {})
    total = sum(int(v) for v in tasks.values() if isinstance(v, (int, float)))
    done = int(tasks.get("DONE", 0) or 0)
    pct = round((done / total) * 100, 1) if total > 0 else 0.0
    return {
        "generated_at": _utc_now_iso(),
        "goal_id": str(base_status.get("goal_id") or "-"),
        "branch": dict(base_status.get("branch") or {}),
        "lock": dict(base_status.get("lock") or {}),
        "tasks": tasks,
        "task_summary": {
            "total": total,
            "done": done,
            "in_progress": int(tasks.get("IN_PROGRESS", 0) or 0),
            "in_review": int(tasks.get("IN_REVIEW", 0) or 0),
            "todo": int(tasks.get("TODO", 0) or 0),
            "blocked": int(tasks.get("BLOCKED", 0) or 0),
            "completion_pct": pct,
        },
        "next_action": dict(base_status.get("next_action") or {}),
        "local_loop_running": bool(base_status.get("local_loop_running", False)),
        "guard": _load_guard_summary(repo_root),
    }


def render_status_brief(data: dict[str, Any]) -> str:
    """Render a concise, human-readable brief status summary."""
    branch = data.get("branch") or {}
    lock = data.get("lock") or {}
    ts = data.get("task_summary") or {}
    na = data.get("next_action") or {}
    guard = data.get("guard") or {}

    b_cur = branch.get("current") or "detached"
    b_exp = branch.get("expected") or "-"
    b_is_detached = not branch.get("current") or b_cur == "detached"
    b_mismatch = (not branch.get("ok")) or b_is_detached
    b_state = "OK" if not b_mismatch else f"NON-INTEGRATION(expected {b_exp})"
    lock_line = (
        f"{lock.get('status', 'unknown')}"
        f"(owner={lock.get('owner') or '-'}, task={lock.get('task_id') or '-'}, epoch={lock.get('fencing_token', 0)})"
    )
    prog_line = f"{ts.get('done', 0)}/{ts.get('total', 0)} DONE ({ts.get('completion_pct', 0.0)}%)"
    next_line = f"{na.get('project_action', '-')} [{na.get('execution_mode', '-')}]"
    if na.get("reason"):
        next_line += f" — {na['reason']}"

    lines = []
    if b_mismatch:
        lines.append(f"[NOTICE] Read-only view on branch '{b_cur}' (configured integration_branch='{b_exp}').")
    lines.extend([
        f"Goal: {data.get('goal_id') or '-'} | Branch: {b_cur} [{b_state}]",
        f"Tasks: {prog_line} | Lock: {lock_line}",
        f"Next: {next_line}",
    ])
    if guard.get("present"):
        g_status = "PASS" if guard.get("passed") else "FAIL"
        g_fresh = "fresh" if guard.get("fresh") else "stale"
        lines.append(
            f"Guard: {g_status} ({g_fresh}, sha={str(guard.get('candidate_sha') or '')[:12] or '-'})"
        )
    return "\n".join(lines) + "\n"


def render_status_html(data: dict[str, Any]) -> str:
    """Render a self-contained, zero-CDN HTML5 status report."""
    esc = html.escape
    goal_id = esc(str(data.get("goal_id") or "-"))
    generated_at = esc(str(data.get("generated_at") or ""))
    branch = data.get("branch") or {}
    lock = data.get("lock") or {}
    ts = data.get("task_summary") or {}
    tasks = data.get("tasks") or {}
    na = data.get("next_action") or {}
    guard = data.get("guard") or {}

    b_cur = esc(str(branch.get("current") or "detached"))
    b_exp = esc(str(branch.get("expected") or "-"))
    b_ok = bool(branch.get("ok")) and bool(branch.get("current")) and b_cur != "detached"
    b_badge_cls = "badge-ok" if b_ok else "badge-warn"
    b_badge_txt = "OK" if b_ok else "READ-ONLY BRANCH"
    branch_notice_html = (
        ""
        if b_ok
        else (
            f'<div class="notice" role="status">'
            f'<strong>Read-only branch notice:</strong> current branch <code>{b_cur}</code> '
            f'differs from configured integration_branch <code>{b_exp}</code>. '
            f'Inspection succeeded; switch to <code>{b_exp}</code> before write or claim operations.'
            f'</div>'
        )
    )

    lock_status = esc(str(lock.get("status") or "unknown"))
    lock_owner = esc(str(lock.get("owner") or "-"))
    lock_task = esc(str(lock.get("task_id") or "-"))
    lock_epoch = esc(str(lock.get("fencing_token", 0)))

    total = int(ts.get("total", 0))
    done = int(ts.get("done", 0))
    pct = float(ts.get("completion_pct", 0.0))

    if guard.get("present"):
        g_txt = f"{'PASS' if guard.get('passed') else 'FAIL'} ({'fresh' if guard.get('fresh') else 'stale'})"
        g_cls = "badge-ok" if (guard.get("passed") and guard.get("fresh")) else "badge-warn"
        g_sub = f"sha: {esc(str(guard.get('candidate_sha') or '')[:12] or '-')}"
    else:
        g_txt = "NOT RUN"
        g_cls = "badge-muted"
        g_sub = "Run forge guard verify"

    rows_html = []
    if tasks:
        for st_name in sorted(tasks.keys()):
            rows_html.append(
                f"<tr><td>{esc(str(st_name))}</td><td class=\"num\">{int(tasks[st_name])}</td></tr>"
            )
    else:
        rows_html.append("<tr><td colspan=\"2\" class=\"muted\">No tasks found</td></tr>")

    na_action = esc(str(na.get("project_action") or "-"))
    na_mode = esc(str(na.get("execution_mode") or "-"))
    na_reason = esc(str(na.get("reason") or ""))

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Forge Status — {goal_id}</title>
<style>
  :root {{
    color-scheme: light dark;
    --bg: #f6f8fa;
    --card: #ffffff;
    --fg: #1f2328;
    --muted: #656d76;
    --border: #d0d7de;
    --ok-bg: #dafbe1;
    --ok-fg: #1a7f37;
    --warn-bg: #fff8c5;
    --warn-fg: #9a6700;
    --muted-bg: #eaeef2;
    --accent: #0969da;
  }}
  @media (prefers-color-scheme: dark) {{
    :root {{
      --bg: #0d1117;
      --card: #161b22;
      --fg: #e6edf3;
      --muted: #8b949e;
      --border: #30363d;
      --ok-bg: #12261e;
      --ok-fg: #3fb950;
      --warn-bg: #272115;
      --warn-fg: #d29922;
      --muted-bg: #21262d;
      --accent: #58a6ff;
    }}
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 24px;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
    background: var(--bg);
    color: var(--fg);
    line-height: 1.5;
  }}
  .wrap {{ max-width: 920px; margin: 0 auto; }}
  header {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 20px;
    border-bottom: 1px solid var(--border);
    padding-bottom: 12px;
  }}
  header h1 {{ margin: 0; font-size: 1.4rem; }}
  .meta {{ color: var(--muted); font-size: 0.875rem; }}
  .notice {{ background: var(--warn-bg); color: var(--warn-fg); border: 1px solid var(--border); border-radius: 8px; padding: 10px 14px; margin-bottom: 16px; font-size: 0.9rem; }}
  .grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
    gap: 12px;
    margin-bottom: 20px;
  }}
  .card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 14px 16px;
  }}
  .label {{ font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); margin-bottom: 6px; }}
  .value {{ font-size: 1.15rem; font-weight: 600; }}
  .sub {{ font-size: 0.82rem; color: var(--muted); margin-top: 4px; }}
  .badge {{
    display: inline-block;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 0.75rem;
    font-weight: 600;
  }}
  .badge-ok {{ background: var(--ok-bg); color: var(--ok-fg); }}
  .badge-warn {{ background: var(--warn-bg); color: var(--warn-fg); }}
  .badge-muted {{ background: var(--muted-bg); color: var(--muted); }}
  .bar {{
    height: 8px;
    background: var(--muted-bg);
    border-radius: 999px;
    overflow: hidden;
    margin-top: 8px;
  }}
  .bar-fill {{
    height: 100%;
    background: var(--accent);
    width: {pct:.1f}%;
  }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 8px; }}
  th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); font-size: 0.9rem; }}
  td.num, th.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .muted {{ color: var(--muted); }}
</style>
</head>
<body>
<div class="wrap">
  {branch_notice_html}
  <header>
    <h1>Forge Status &mdash; {goal_id}</h1>
    <div class="meta">Generated {generated_at} &middot; read-only snapshot</div>
  </header>

  <section class="grid">
    <div class="card">
      <div class="label">Branch</div>
      <div class="value">{b_cur}</div>
      <div class="sub"><span class="badge {b_badge_cls}">{b_badge_txt}</span> expected: {b_exp}</div>
    </div>
    <div class="card">
      <div class="label">Lock</div>
      <div class="value">{lock_status}</div>
      <div class="sub">owner: {lock_owner} &middot; task: {lock_task} &middot; epoch: {lock_epoch}</div>
    </div>
    <div class="card">
      <div class="label">Task Progress</div>
      <div class="value">{done} / {total} DONE ({pct:.1f}%)</div>
      <div class="bar"><div class="bar-fill"></div></div>
    </div>
    <div class="card">
      <div class="label">Guard Receipt</div>
      <div class="value"><span class="badge {g_cls}">{g_txt}</span></div>
      <div class="sub">{g_sub}</div>
    </div>
  </section>

  <section class="card" style="margin-bottom: 16px;">
    <div class="label">Next Action</div>
    <div class="value">{na_action} <span class="badge badge-muted">{na_mode}</span></div>
    <div class="sub">{na_reason}</div>
  </section>

  <section class="card">
    <div class="label">Task Breakdown</div>
    <table>
      <thead><tr><th>Status</th><th class="num">Count</th></tr></thead>
      <tbody>
        {''.join(rows_html)}
      </tbody>
    </table>
  </section>
</div>
</body>
</html>
"""


def write_status_html(data: dict[str, Any], out_path: Path) -> Path:
    """Write self-contained HTML report to `out_path`, creating parent directories."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_status_html(data), encoding="utf-8")
    return out_path
