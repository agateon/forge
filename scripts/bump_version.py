#!/usr/bin/env python3
"""Deterministic SemVer version & Keep a Changelog CLI for Agateon Forge.

Zero third-party dependencies (Python 3.11+ stdlib only).
Supports canonical SemVer 2.0.0 stable (MAJOR.MINOR.PATCH) and prerelease
versions (MAJOR.MINOR.PATCH-(alpha|beta|rc).N where N >= 1) with PEP 440
wheel version mapping (aN / bN / rcN).

Commands:
  - show:  Print current version, PEP 440 wheel version, prerelease flag, and Git tag.
  - check: Validate VERSION (SemVer) and CHANGELOG.md consistency (optional --tag vX.Y.Z).
  - bump:  Bump VERSION (major|minor|patch|X.Y.Z|X.Y.Z-(alpha|beta|rc).N) and promote [Unreleased].
  - notes: Extract release notes body for a specific version from CHANGELOG.md.
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
REPO_URL = "https://github.com/agateon/forge"

SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-(alpha|beta|rc)\.([1-9]\d*))?$"
)
PRERELEASE_STAGE_RANK = {"alpha": 0, "beta": 1, "rc": 2, None: 3}
PRERELEASE_PEP440_TAG = {"alpha": "a", "beta": "b", "rc": "rc"}

UNRELEASED_HEADER_RE = re.compile(r"^## \[Unreleased\]\s*$", re.MULTILINE)
SECTION_HEADER_RE = re.compile(r"^## \[([^\]]+)\](?: - (\d{4}-\d{2}-\d{2}))?\s*$", re.MULTILINE)
LINK_DEF_RE = re.compile(r"^\[([^\]]+)\]:\s*(\S+)\s*$", re.MULTILINE)


def parse_semver_full(raw: str) -> tuple[int, int, int, str | None, int]:
    """Parse canonical SemVer 2.0.0 (stable or -(alpha|beta|rc).N)."""
    m = SEMVER_RE.match(raw.strip())
    if not m:
        raise ValueError(
            f"Invalid SemVer '{raw}'; expected MAJOR.MINOR.PATCH "
            "or MAJOR.MINOR.PATCH-(alpha|beta|rc).N (e.g. 0.6.0 or 0.6.0-alpha.1)"
        )
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    stage = m.group(4)
    pre_num = int(m.group(5)) if m.group(5) is not None else 0
    return major, minor, patch, stage, pre_num


def semver_sort_key(raw: str) -> tuple[int, int, int, int, int]:
    """Strict total ordering key: alpha.1 < alpha.2 < beta.1 < rc.1 < stable."""
    major, minor, patch, stage, pre_num = parse_semver_full(raw)
    return major, minor, patch, PRERELEASE_STAGE_RANK[stage], pre_num


def parse_semver(raw: str) -> tuple[int, int, int]:
    """Return (major, minor, patch) for any valid stable or prerelease SemVer."""
    major, minor, patch, _stage, _pre_num = parse_semver_full(raw)
    return major, minor, patch


def is_prerelease(raw: str) -> bool:
    """Return True iff raw is a valid prerelease SemVer (-(alpha|beta|rc).N)."""
    return parse_semver_full(raw)[3] is not None


def semver_to_pep440(raw: str) -> str:
    """Map canonical SemVer 2.0.0 to PEP 440 (e.g. 0.6.0-alpha.1 -> 0.6.0a1)."""
    major, minor, patch, stage, pre_num = parse_semver_full(raw)
    if stage is None:
        return f"{major}.{minor}.{patch}"
    return f"{major}.{minor}.{patch}{PRERELEASE_PEP440_TAG[stage]}{pre_num}"


def read_version(repo_root: Path) -> str:
    vf = repo_root / "VERSION"
    if not vf.is_file():
        raise FileNotFoundError(f"Missing VERSION file: {vf}")
    ver = vf.read_text(encoding="utf-8").strip()
    parse_semver_full(ver)
    return ver


def compute_next_version(current: str, target: str) -> str:
    major, minor, patch, stage, _pre_num = parse_semver_full(current)
    if target == "major":
        return f"{major + 1}.0.0"
    if target == "minor":
        return f"{major}.{minor + 1}.0"
    if target == "patch":
        if stage is not None:
            return f"{major}.{minor}.{patch}"
        return f"{major}.{minor}.{patch + 1}"
    cleaned = target.strip().removeprefix("v")
    if semver_sort_key(cleaned) <= semver_sort_key(current):
        raise ValueError(f"Target version {cleaned} must be greater than current version {current}")
    return cleaned


def extract_section(changelog: str, heading: str) -> str | None:
    matches = list(SECTION_HEADER_RE.finditer(changelog))
    for idx, m in enumerate(matches):
        if m.group(1) == heading:
            start = m.end()
            if idx + 1 < len(matches):
                end = matches[idx + 1].start()
            else:
                link_m = LINK_DEF_RE.search(changelog, start)
                end = link_m.start() if link_m else len(changelog)
            return changelog[start:end].strip()
    return None


def validate_repo(repo_root: Path, expected_tag: str | None = None) -> list[str]:
    errors: list[str] = []
    try:
        version = read_version(repo_root)
    except (FileNotFoundError, ValueError) as exc:
        return [str(exc)]

    if expected_tag is not None:
        normalized = expected_tag.removeprefix("refs/tags/")
        if normalized != f"v{version}":
            errors.append(f"Tag '{normalized}' does not match VERSION 'v{version}'")

    cf = repo_root / "CHANGELOG.md"
    if not cf.is_file():
        errors.append(f"Missing CHANGELOG.md: {cf}")
        return errors

    text = cf.read_text(encoding="utf-8")
    if not UNRELEASED_HEADER_RE.search(text):
        errors.append("CHANGELOG.md: missing '## [Unreleased]' section")

    sections = {m.group(1): m.group(2) for m in SECTION_HEADER_RE.finditer(text)}
    if version not in sections:
        errors.append(f"CHANGELOG.md: missing '## [{version}] - YYYY-MM-DD' section")
    elif not sections[version]:
        errors.append(f"CHANGELOG.md: section '## [{version}]' must include ISO release date (YYYY-MM-DD)")

    links = {m.group(1): m.group(2) for m in LINK_DEF_RE.finditer(text)}
    if "Unreleased" not in links:
        errors.append("CHANGELOG.md: missing '[Unreleased]: ...' compare link")
    elif f"v{version}...HEAD" not in links["Unreleased"]:
        errors.append(f"CHANGELOG.md: '[Unreleased]' link should compare against v{version}...HEAD")

    if version not in links:
        errors.append(f"CHANGELOG.md: missing '[{version}]: ...' release/compare link")

    return errors


def bump_changelog(
    changelog: str,
    current_version: str,
    next_version: str,
    release_date: str,
    *,
    allow_empty: bool = False,
    repo_url: str = REPO_URL,
) -> str:
    if f"## [{next_version}]" in changelog:
        raise ValueError(f"CHANGELOG.md already contains section for {next_version}")

    m_unrel = UNRELEASED_HEADER_RE.search(changelog)
    if not m_unrel:
        raise ValueError("CHANGELOG.md is missing '## [Unreleased]' section")

    unreleased_body = extract_section(changelog, "Unreleased") or ""
    if not unreleased_body and not allow_empty:
        raise ValueError(
            "CHANGELOG.md '## [Unreleased]' has no entries. "
            "Add release notes under [Unreleased] first (or pass --allow-empty)."
        )

    # Replace '## [Unreleased]' with fresh '## [Unreleased]' + new release header
    replacement = f"## [Unreleased]\n\n## [{next_version}] - {release_date}"
    updated = changelog[: m_unrel.start()] + replacement + changelog[m_unrel.end() :]

    # Update reference links at bottom
    unrel_link_re = re.compile(r"^\[Unreleased\]:\s*\S+\s*$", re.MULTILINE)
    new_unrel_link = f"[Unreleased]: {repo_url}/compare/v{next_version}...HEAD"
    new_ver_link = f"[{next_version}]: {repo_url}/compare/v{current_version}...v{next_version}"

    if unrel_link_re.search(updated):
        updated = unrel_link_re.sub(f"{new_unrel_link}\n{new_ver_link}", updated, count=1)
    else:
        updated = updated.rstrip() + f"\n\n{new_unrel_link}\n{new_ver_link}\n"

    return updated


def cmd_show(args: argparse.Namespace) -> int:
    ver = read_version(Path(args.repo_root))
    pep = semver_to_pep440(ver)
    pre = "true" if is_prerelease(ver) else "false"
    print(f"version={ver} tag=v{ver} pep440={pep} prerelease={pre}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    errors = validate_repo(Path(args.repo_root), expected_tag=args.tag)
    if errors:
        for err in errors:
            print(f"[version] ERROR: {err}", file=sys.stderr)
        return 1
    ver = read_version(Path(args.repo_root))
    print(f"[version] OK: VERSION={ver} and CHANGELOG.md are valid and consistent.")
    return 0


def cmd_notes(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root)
    ver = args.version or read_version(repo_root)
    ver = ver.removeprefix("v")
    cf = repo_root / "CHANGELOG.md"
    body = extract_section(cf.read_text(encoding="utf-8"), ver)
    if body is None:
        print(f"[version] ERROR: No CHANGELOG.md section found for {ver}", file=sys.stderr)
        return 1
    print(body)
    return 0


def cmd_bump(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root)
    current = read_version(repo_root)
    nxt = compute_next_version(current, args.target)
    rel_date = args.date or date.today().isoformat()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", rel_date):
        print(f"[version] ERROR: Invalid --date '{rel_date}'; expected YYYY-MM-DD", file=sys.stderr)
        return 1

    cf = repo_root / "CHANGELOG.md"
    if not cf.is_file():
        print(f"[version] ERROR: Missing {cf}", file=sys.stderr)
        return 1

    updated_changelog = bump_changelog(
        cf.read_text(encoding="utf-8"),
        current,
        nxt,
        rel_date,
        allow_empty=args.allow_empty,
    )

    if args.dry_run:
        print(f"[version] DRY-RUN: would bump {current} -> {nxt} ({rel_date})")
        return 0

    (repo_root / "VERSION").write_text(f"{nxt}\n", encoding="utf-8")
    cf.write_text(updated_changelog, encoding="utf-8")
    print(f"[version] Bumped {current} -> {nxt} ({rel_date})")
    print(f"[version] Next: open PR -> merge to main -> git tag -a v{nxt} -m 'Release v{nxt}' -> git push origin v{nxt}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Agateon Forge SemVer & CHANGELOG CLI")
    parser.add_argument("--repo-root", default=str(REPO_ROOT), help="Repository root directory")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_show = sub.add_parser("show", help="Show current version and Git tag")
    p_show.set_defaults(func=cmd_show)

    p_check = sub.add_parser("check", help="Validate VERSION and CHANGELOG.md consistency")
    p_check.add_argument("--tag", default=None, help="Optional Git tag (e.g. v0.6.0-alpha.1) to match against VERSION")
    p_check.set_defaults(func=cmd_check)

    p_notes = sub.add_parser("notes", help="Print release notes section for a version from CHANGELOG.md")
    p_notes.add_argument("version", nargs="?", default=None, help="Version (default: current VERSION)")
    p_notes.set_defaults(func=cmd_notes)

    p_bump = sub.add_parser("bump", help="Bump VERSION and promote [Unreleased] in CHANGELOG.md")
    p_bump.add_argument("target", help="major | minor | patch | X.Y.Z | X.Y.Z-(alpha|beta|rc).N")
    p_bump.add_argument("--date", default=None, help="Release date (YYYY-MM-DD, default: today)")
    p_bump.add_argument("--allow-empty", action="store_true", help="Allow bumping when [Unreleased] has no entries")
    p_bump.add_argument("--dry-run", action="store_true", help="Validate without modifying files")
    p_bump.set_defaults(func=cmd_bump)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, FileNotFoundError) as exc:
        print(f"[version] ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
