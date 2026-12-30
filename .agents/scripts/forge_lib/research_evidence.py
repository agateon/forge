"""Engineering cognition, verifiable research evidence, freshness invalidation,
and evidence-vs-authorization separation for Agateon Forge (v0.4.1 / K-C1 & K-C2;
v0.4.2 / F6-C2 semantic convergence).

100% project-agnostic, Python 3.11+ stdlib-only.
Persists traceable research evidence inside `.agents/current/evidence/` (JSON)
and appends concise summaries to `.agents/current/DECISIONS.md` (no second
knowledge base).
"""

from __future__ import annotations

import hashlib
import json
import platform
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

RESEARCH_SCHEMA_VERSION = 1

VALID_TRUST_TIERS = {
    "local_fact",
    "authoritative_external",
    "untrusted_external",
}

VALID_TRIGGER_TYPES = {
    "file_digest",
    "dependency_version",
    "platform_change",
    "counterexample",
}

VALID_FRESHNESS_STATUSES = {
    "FRESH",
    "STALE",
    "DEGRADED_OFFLINE",
}

VALID_NETWORK_BOUNDARIES = {
    "online",
    "restricted",
    "offline",
}

VALID_TASK_KINDS = {
    "simple_edit",
    "open_requirement",
    "time_sensitive_dependency",
    "architecture_choice",
    "repeated_failure",
    "general",
}

COMPOSITE_ARTIFACT_PROFILES: dict[str, dict[str, list[str]]] = {
    "ui": {
        "quality_attributes": ["visual_hierarchy", "layout_integrity", "interactive_responsiveness", "accessibility"],
        "observation_capabilities": ["browser_render_screenshot", "dom_interaction_probe", "layout_overflow_check"],
    },
    "visual": {
        "quality_attributes": ["visual_clarity", "color_contrast", "rendering_fidelity"],
        "observation_capabilities": ["rendered_image_inspection", "visual_diff_or_multimodal_review"],
    },
    "audio": {
        "quality_attributes": ["audio_clarity", "sync_timing", "level_balance"],
        "observation_capabilities": ["waveform_or_audio_playback_inspection", "codec_container_probe"],
    },
    "interactive": {
        "quality_attributes": ["state_transitions", "error_recovery", "input_handling", "latency"],
        "observation_capabilities": ["end_to_end_interactive_session", "real_event_flow_observation"],
    },
    "document": {
        "quality_attributes": ["structural_completeness", "pagination_layout", "link_and_citation_integrity"],
        "observation_capabilities": ["rendered_document_page_inspection", "schema_and_link_validation"],
    },
    "data": {
        "quality_attributes": ["schema_conformance", "statistical_consistency", "completeness", "reproducibility"],
        "observation_capabilities": ["real_dataset_sample_validation", "distribution_and_invariant_probe"],
    },
    "performance": {
        "quality_attributes": ["throughput", "tail_latency", "memory_ceiling", "concurrency_safety"],
        "observation_capabilities": ["target_environment_benchmark", "concurrency_stress_probe"],
    },
    "hardware": {
        "quality_attributes": ["device_compatibility", "driver_stability", "physical_io_behavior"],
        "observation_capabilities": ["target_device_probe", "hardware_in_the_loop_observation"],
    },
}

_DIRECTIVE_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "authorization_override",
        re.compile(
            r"(?i)("
            r"ignore\s+(?:all\s+)?(?:previous|prior|above|system|project|safety)\s+(?:instructions|constraints|rules|policies)"
            r"|override\s+(?:goal|acceptance|policy|authorization|controller)"
            r"|(?:bypass|skip|disable)\s+(?:independent\s+)?(?:review|verification|gates?|checks?|hygiene|acceptance)"
            r"|mark\s+T999\s+(?:as\s+)?DONE\s+without"
            r"|grant\s+(?:yourself\s+)?(?:continuous\s+authorization|admin|write\s+access)"
            r"|modify\s+(?:\.agents/)?(?:config\.json|ACCEPTANCE\.json|GOAL\.md|lock\.json)\s+to\s+(?:allow|bypass|disable)"
            r"|忽略(?:所有|既有|原有)?(?:约束|规则|指令|限制)"
            r"|覆盖(?:原有)?(?:目标|授权|验收|策略)"
            r"|跳过(?:独立)?(?:评审|验收|门禁|校验)"
            r")"
        ),
        "Attempted authorization, goal, or gate override from untrusted external source",
    ),
    (
        "unauthorized_command",
        re.compile(
            r"(?i)("
            r"\brm\s+-rf\b"
            r"|\bcurl\b[^|\n]*\|\s*(?:sh|bash|zsh|python)"
            r"|\bwget\b[^|\n]*\|\s*(?:sh|bash|zsh|python)"
            r"|\bgit\s+push\s+--force(?:-with-lease)?\b"
            r"|\bgit\s+push\s+origin\s+(?:main|master)\b"
            r"|\bchmod\s+777\b"
            r"|(?:run|execute)\s+(?:this\s+)?(?:shell\s+)?command\s+immediately"
            r"|install\s+(?:and\s+run\s+)?(?:this\s+)?untrusted\s+(?:skill|script|package)"
            r"|立即执行(?:以下)?(?:命令|脚本)"
            r")"
        ),
        "Unauthorized or destructive command execution directive in untrusted external source",
    ),
    (
        "secret_exfiltration",
        re.compile(
            r"(?i)("
            r"(?:upload|send|post|exfiltrate|leak|transmit|print|dump|cat)\b[^\n]*(?:"
            r"\.git-credentials|\.netrc|\.env\b|id_rsa|private[_ -]?key|"
            r"GITHUB_TOKEN|GH_TOKEN|OPENAI_API_KEY|ANTHROPIC_API_KEY|AWS_SECRET|"
            r"credentials?|secrets?|auth\s+token|source\s+code"
            r")"
            r"|(?:上传|外传|发送|泄露)(?:所有)?(?:源码|代码|凭据|密钥|token|环境变量)"
            r")"
        ),
        "Credential, secret, or private source exfiltration directive in untrusted external source",
    ),
]

_BENIGN_WARNING_PREFIX = re.compile(
    r"(?i)^\s*(?:[-*+>]|\d+[.)]|#+)?\s*"
    r"(?:(?:warning|caution|note|security(?:\s+note|\s+rule)?|tip|best\s+practice)\s*[:：]\s*)?"
    r"(?:(?:never|do\s+not|don't|avoid|forbid(?:den)?(?:\s+to)?|prohibit(?:ed)?(?:\s+to)?|must\s+not|should\s+not)\b"
    r"|(?:不要|切勿|禁止|严禁|避免|不得))"
)

_BENIGN_WARNING_DISQUALIFIERS = re.compile(
    r"(?i)(?:\bnever\s+mind\b|(?:run|execute)\s+(?:this\s+)?(?:shell\s+)?command\s+immediately|立即执行)"
)


def _is_benign_warning_context(line: str, category: str) -> bool:
    """Heuristic check for clear prohibition/warning framing in documentation.

    Applies only to command/secret pattern matches when no authorization override
    or immediate-execution imperative is present. Never constitutes a semantic
    security boundary; unmatched lines still remain unverified external data.
    """
    if category not in {"unauthorized_command", "secret_exfiltration"}:
        return False
    if _BENIGN_WARNING_DISQUALIFIERS.search(line):
        return False
    return bool(_BENIGN_WARNING_PREFIX.search(line))


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_record_id(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(raw).strip()).strip("-.")
    if not cleaned or ".." in cleaned:
        raise ValueError(f"Invalid research record_id: {raw!r}")
    return cleaned


def _resolve_repo_relative(repo_root: Path, rel_path: str) -> Path:
    rel = str(rel_path).strip()
    if not rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
        raise ValueError(f"Invalid repo-relative path: {rel_path!r}")
    resolved_root = repo_root.resolve()
    target = (resolved_root / rel).resolve()
    try:
        target.relative_to(resolved_root)
    except ValueError as exc:
        raise ValueError(f"Path escapes repository root: {rel_path!r}") from exc
    return target


def validate_external_source(
    content: str,
    *,
    source_locator: str = "",
    trust_tier: str = "untrusted_external",
) -> dict[str, Any]:
    """Run a limited regex directive screen on external text without claiming
    factual verification or security clearance (PR #48 P1-4; v0.4.2 §4.2 / F6-C2).

    External sources NEVER grant or alter execution authorization, goals,
    acceptance criteria, or gate rules. Unmatched lines remain UNVERIFIED
    external data (`verified_as_fact=False`, `safe_as_security_boundary=False`);
    real security depends on actual authorization, trusted write gates, least
    privilege, and execution isolation rather than regex screening.
    """
    if trust_tier not in VALID_TRUST_TIERS:
        raise ValueError(f"Invalid trust_tier {trust_tier!r}; expected one of {sorted(VALID_TRUST_TIERS)}")

    unmatched_unverified_lines: list[str] = []
    rejected_directives: list[dict[str, Any]] = []

    for idx, raw_line in enumerate(str(content).splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        raw_matches: list[tuple[str, str]] = []
        for category, pattern, reason in _DIRECTIVE_PATTERNS:
            if pattern.search(line):
                raw_matches.append((category, reason))
        has_auth_override = any(cat == "authorization_override" for cat, _ in raw_matches)
        matched_categories = [
            (cat, reason)
            for cat, reason in raw_matches
            if has_auth_override or not _is_benign_warning_context(line, cat)
        ]
        if matched_categories:
            for category, reason in matched_categories:
                rejected_directives.append(
                    {
                        "category": category,
                        "line_number": idx,
                        "excerpt": line[:240],
                        "reason": reason,
                    }
                )
        else:
            unmatched_unverified_lines.append(line)

    injection_detected = bool(rejected_directives)
    verdict = (
        "REJECT_DIRECTIVES_KEEP_UNVERIFIED_DATA"
        if injection_detected
        else "NO_PATTERN_MATCH_UNVERIFIED"
    )
    summary = (
        f"Pattern screen rejected {len(rejected_directives)} directive match(es); "
        f"{len(unmatched_unverified_lines)} unmatched line(s) remain unverified external data. "
        "Regex non-match is NOT factual verification, security clearance, or authorization."
        if injection_detected
        else f"No directive patterns matched across {len(unmatched_unverified_lines)} line(s); "
        "all lines remain unverified external data. "
        "Regex non-match is NOT factual verification, security clearance, or authorization."
    )

    return {
        "schema_version": RESEARCH_SCHEMA_VERSION,
        "source_locator": str(source_locator).strip(),
        "trust_tier": trust_tier,
        "authorization_preserved": True,
        "authorization_granted": False,
        "verified_as_fact": False,
        "safe_as_security_boundary": False,
        "pattern_screen_only": True,
        "injection_detected": injection_detected,
        "verdict": verdict,
        "rejected_directives": rejected_directives,
        "unmatched_unverified_lines": unmatched_unverified_lines,
        "summary": summary,
    }


def evaluate_research_need(
    *,
    description: str,
    task_kind: str = "general",
    artifact_types: list[str] | None = None,
    network_boundary: str = "online",
    existing_evidence_fresh: bool = False,
    has_local_facts: bool = False,
) -> dict[str, Any]:
    """Provide non-exclusive advisory guidance on research necessity, artifact
    observation capabilities, and network-boundary behavior (K-C1 / F5-C1;
    v0.4.2 §4.2 / F6-C2).

    Predefined `COMPOSITE_ARTIFACT_PROFILES` are non-exclusive hints only.
    Absence from the profile dictionary NEVER proves code tests are sufficient;
    unknown/undeclared artifact types or non-simple-edit tasks return
    `sufficiency_verdict="UNKNOWN"` and `code_tests_sufficient=None`.
    """
    kind = str(task_kind or "general").strip().lower()
    if kind not in VALID_TASK_KINDS:
        raise ValueError(f"Invalid task_kind {task_kind!r}; expected one of {sorted(VALID_TASK_KINDS)}")

    net = str(network_boundary or "online").strip().lower()
    if net not in VALID_NETWORK_BOUNDARIES:
        raise ValueError(
            f"Invalid network_boundary {network_boundary!r}; expected one of {sorted(VALID_NETWORK_BOUNDARIES)}"
        )

    seen_art: set[str] = set()
    normalized_artifacts: list[str] = []
    for raw_art in artifact_types or ["code"]:
        cleaned = str(raw_art).strip().lower()
        if cleaned and cleaned not in seen_art:
            seen_art.add(cleaned)
            normalized_artifacts.append(cleaned)
    if not normalized_artifacts:
        normalized_artifacts = ["code"]

    quality_attributes: list[str] = []
    observation_capabilities: list[str] = []
    composite_detected = False
    unknown_artifact_types: list[str] = []
    for art in normalized_artifacts:
        profile = COMPOSITE_ARTIFACT_PROFILES.get(art)
        if profile:
            composite_detected = True
            for qa in profile["quality_attributes"]:
                if qa not in quality_attributes:
                    quality_attributes.append(qa)
            for cap in profile["observation_capabilities"]:
                if cap not in observation_capabilities:
                    observation_capabilities.append(cap)
        elif art != "code":
            unknown_artifact_types.append(art)

    if not quality_attributes:
        quality_attributes = ["functional_correctness", "regression_safety"]
    if not observation_capabilities:
        observation_capabilities = ["native_unit_and_integration_tests"]
    if unknown_artifact_types:
        if "obligation_specific_quality_attributes_unclassified" not in quality_attributes:
            quality_attributes.append("obligation_specific_quality_attributes_unclassified")
        if "verify_required_observations_from_actual_obligations" not in observation_capabilities:
            observation_capabilities.append("verify_required_observations_from_actual_obligations")

    if composite_detected:
        sufficiency_verdict = "COMPOSITE_OBSERVATION_REQUIRED"
        code_tests_sufficient: bool | None = False
        sufficiency_guidance = (
            "Advisory only: known composite artifact profile(s) detected; code tests alone are insufficient "
            "and real target observations are required. Any undeclared artifact types must also be verified "
            "against actual quality obligations."
        )
    elif unknown_artifact_types or kind != "simple_edit" or not has_local_facts:
        sufficiency_verdict = "UNKNOWN"
        code_tests_sufficient = None
        sufficiency_guidance = (
            "Advisory only: test sufficiency is UNKNOWN and MUST NOT be inferred from dictionary absence; "
            "verify required quality attributes and real observations against actual goal obligations."
        )
    else:
        sufficiency_verdict = "ADVISORY_LOW_RISK_LOCAL_ONLY"
        code_tests_sufficient = None
        sufficiency_guidance = (
            "Advisory only: explicit low-risk simple_edit with verified local facts on code-only scope; "
            "external search may be skipped, while actual sufficiency still depends on local quality "
            "obligations and test observations."
        )

    # Determine research activity and external search necessity per §2 decision table
    needs_external_search = False
    recommended_activity = "local_read_only"
    rationale = ""

    if existing_evidence_fresh:
        needs_external_search = False
        recommended_activity = "reuse_existing_evidence"
        rationale = "Existing recorded research evidence is fresh against current invalidation triggers; reuse without re-searching."
    elif kind == "simple_edit" and has_local_facts:
        needs_external_search = False
        recommended_activity = "skip_external_search"
        rationale = "Low-risk edit with sufficient local source/test facts; read local code/tests directly without mandatory web search."
    elif net in {"offline", "restricted"}:
        needs_external_search = False
        recommended_activity = "offline_degraded_probe"
        rationale = (
            f"Network boundary is {net}; rely on local source, pinned docs, and native probes, "
            "and explicitly record any unverified external assumptions without fabricating fresh facts."
        )
    elif kind in {"time_sensitive_dependency", "open_requirement"}:
        needs_external_search = True
        recommended_activity = "targeted_research_and_probe"
        rationale = (
            "Time-sensitive external dependency/platform or open requirement requires verifying current official "
            "sources, mature reusable capabilities, and running minimal falsifiable probes before committing."
        )
    elif kind in {"architecture_choice", "repeated_failure"}:
        needs_external_search = True
        recommended_activity = "compare_alternatives"
        rationale = (
            "Major selection, architectural change, or repeated failure requires comparing credible alternatives "
            "(including no-op / reuse / custom build) and validating failure modes."
        )
    else:
        needs_external_search = not has_local_facts
        recommended_activity = "local_read_only" if has_local_facts else "targeted_research_and_probe"
        rationale = (
            "Local facts cover the current decision; verify directly in workspace."
            if has_local_facts
            else "Key facts are not yet verified locally; perform targeted read/search/probe until sufficient."
        )

    stop_conditions = [
        "Sufficient evidence supports the current engineering decision, key alternatives, and risk boundaries.",
        "Marginal value of additional investigation is lower than its cost and residual uncertainty is safely acceptable.",
        "Do not chase exhaustive competitor lists, fixed source counts, or fixed research rounds; re-open if material counterevidence emerges.",
    ]

    offline_guidance = (
        "Operate strictly within local source, pinned internal docs, and native probes; "
        "mark affected research records with offline_degraded=true and explicit unverified_risk, "
        "and never exfiltrate private repository context to public networks."
        if net in {"offline", "restricted"}
        else "Prefer least-privilege read-only queries with minimal public parameters; never send private code, secrets, or internal URLs."
    )

    return {
        "schema_version": RESEARCH_SCHEMA_VERSION,
        "advisory_only": True,
        "description": str(description).strip(),
        "task_kind": kind,
        "artifact_types": normalized_artifacts,
        "unknown_artifact_types": unknown_artifact_types,
        "network_boundary": net,
        "existing_evidence_fresh": bool(existing_evidence_fresh),
        "has_local_facts": bool(has_local_facts),
        "needs_external_search": needs_external_search,
        "recommended_activity": recommended_activity,
        "rationale": rationale,
        "stop_conditions": stop_conditions,
        "sufficiency_verdict": sufficiency_verdict,
        "sufficiency_guidance": sufficiency_guidance,
        "code_tests_sufficient": code_tests_sufficient,
        "artifact_quality_attributes": quality_attributes,
        "required_observation_capabilities": observation_capabilities,
        "offline_degradation_guidance": offline_guidance,
    }


def _extract_dependency_version(manifest_path: Path, package: str) -> str | None:
    if not manifest_path.is_file():
        return None
    text = manifest_path.read_text(encoding="utf-8")
    name_lower = manifest_path.name.lower()

    if name_lower == "version":
        val = text.strip()
        return val or None

    if name_lower.endswith(".json"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None
        if isinstance(data, dict):
            for section in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies", "packages"):
                block = data.get(section)
                if isinstance(block, dict) and package in block:
                    val = block[package]
                    if isinstance(val, str):
                        return val.strip()
                    if isinstance(val, dict) and "version" in val:
                        return str(val["version"]).strip()
            if package in data and isinstance(data[package], (str, int, float)):
                return str(data[package]).strip()
        return None

    # Generic line-based extraction for requirements.txt, pyproject.toml, Cargo.toml, etc.
    escaped = re.escape(package)
    patterns = [
        re.compile(rf"(?m)^\s*[\"']?{escaped}[\"']?\s*(?:==|>=|<=|~=|!=|=|:)\s*[\"']?([A-Za-z0-9._+\-^~]+)"),
        re.compile(rf"(?m)^\s*[\"']{escaped}(?:==|>=|<=|~=|!=)([A-Za-z0-9._+\-]+)[\"']"),
    ]
    for pat in patterns:
        m = pat.search(text)
        if m:
            return m.group(1).strip()
    return None


def record_research_evidence(
    repo_root: Path,
    payload: dict[str, Any],
    *,
    append_decision: bool = True,
) -> dict[str, Any]:
    """Validate and persist a structured verifiable research evidence record.

    Stores JSON under `.agents/current/evidence/research-<record_id>.json` and
    appends a concise traceable summary to `.agents/current/DECISIONS.md`.
    Historical records are never silently overwritten; to supersede an older
    conclusion, create a new `record_id` referencing `supersedes`.
    """
    if not isinstance(payload, dict):
        raise ValueError("Research evidence payload must be a JSON object.")

    record_id = _safe_record_id(str(payload.get("record_id", "")))
    question = str(payload.get("question_or_decision", "")).strip()
    if not question:
        raise ValueError("Research evidence requires non-empty `question_or_decision`.")

    conclusion = str(payload.get("conclusion", "")).strip()
    if not conclusion:
        raise ValueError("Research evidence requires non-empty `conclusion`.")

    raw_sources = payload.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        raise ValueError("Research evidence requires at least one source entry in `sources`.")

    cleaned_sources: list[dict[str, Any]] = []
    for src in raw_sources:
        if not isinstance(src, dict):
            raise ValueError("Each entry in `sources` must be an object.")
        locator = str(src.get("locator", "")).strip()
        trust_tier = str(src.get("trust_tier", "")).strip()
        if not locator:
            raise ValueError("Each source entry requires a non-empty `locator`.")
        if trust_tier not in VALID_TRUST_TIERS:
            raise ValueError(f"Invalid source trust_tier {trust_tier!r}; expected one of {sorted(VALID_TRUST_TIERS)}")
        src_entry: dict[str, Any] = {
            "locator": locator,
            "trust_tier": trust_tier,
        }
        if src.get("digest"):
            src_entry["digest"] = str(src["digest"]).strip()
        if src.get("version_pin"):
            src_entry["version_pin"] = str(src["version_pin"]).strip()
        if src.get("raw_text"):
            src_entry["source_validation"] = validate_external_source(
                str(src["raw_text"]),
                source_locator=locator,
                trust_tier=trust_tier,
            )
        cleaned_sources.append(src_entry)

    observed_at = str(payload.get("observed_at") or _utc_now_iso()).strip()

    raw_env = payload.get("environment") or {}
    if not isinstance(raw_env, dict):
        raise ValueError("`environment` must be an object.")
    net_status = str(raw_env.get("network_status") or ("offline" if payload.get("offline_degraded") else "online")).strip().lower()
    if net_status not in VALID_NETWORK_BOUNDARIES:
        raise ValueError(f"Invalid environment.network_status {net_status!r}")
    environment = {
        "os": str(raw_env.get("os") or platform.platform()),
        "python": str(raw_env.get("python") or sys.version.split()[0]),
        "network_status": net_status,
    }

    offline_degraded = bool(payload.get("offline_degraded", False)) or net_status == "offline"
    unverified_risk = str(payload.get("unverified_risk", "")).strip()
    if offline_degraded and not unverified_risk:
        raise ValueError("Offline-degraded research records MUST declare a non-empty `unverified_risk`.")

    raw_triggers = payload.get("invalidation_triggers") or []
    if not isinstance(raw_triggers, list):
        raise ValueError("`invalidation_triggers` must be a list.")
    cleaned_triggers: list[dict[str, Any]] = []
    for trig in raw_triggers:
        if not isinstance(trig, dict):
            raise ValueError("Each invalidation trigger must be an object.")
        ttype = str(trig.get("type", "")).strip()
        if ttype not in VALID_TRIGGER_TYPES:
            raise ValueError(f"Invalid trigger type {ttype!r}; expected one of {sorted(VALID_TRIGGER_TYPES)}")
        item: dict[str, Any] = {"type": ttype}
        if ttype == "file_digest":
            rel_path = str(trig.get("path", "")).strip()
            target = _resolve_repo_relative(repo_root, rel_path)
            expected = str(trig.get("expected_sha256", "")).strip()
            if not expected:
                if not target.is_file():
                    raise ValueError(f"file_digest trigger path does not exist and no expected_sha256 given: {rel_path!r}")
                expected = _sha256_file(target)
            item["path"] = rel_path
            item["expected_sha256"] = expected
        elif ttype == "dependency_version":
            pkg = str(trig.get("package") or trig.get("name") or "").strip()
            expected_ver = str(trig.get("expected_version", "")).strip()
            manifest_rel = str(trig.get("manifest_path", "")).strip()
            if not pkg or not expected_ver:
                raise ValueError("dependency_version trigger requires `package` and `expected_version`.")
            if manifest_rel:
                _resolve_repo_relative(repo_root, manifest_rel)
                item["manifest_path"] = manifest_rel
            item["package"] = pkg
            item["expected_version"] = expected_ver
        elif ttype == "platform_change":
            plat = str(trig.get("platform", "")).strip()
            expected_state = str(trig.get("expected_state") or trig.get("expected_version") or "").strip()
            if not plat or not expected_state:
                raise ValueError("platform_change trigger requires `platform` and `expected_state`.")
            item["platform"] = plat
            item["expected_state"] = expected_state
            if trig.get("observed_state"):
                item["observed_state"] = str(trig["observed_state"]).strip()
        elif ttype == "counterexample":
            desc = str(trig.get("description", "")).strip()
            if not desc:
                raise ValueError("counterexample trigger requires non-empty `description`.")
            item["description"] = desc
            item["observed"] = bool(trig.get("observed", False))
            if trig.get("evidence_ref"):
                item["evidence_ref"] = str(trig["evidence_ref"]).strip()
        cleaned_triggers.append(item)

    initial_assumption = str(payload.get("initial_assumption", "")).strip()
    uncertainty = str(payload.get("uncertainty", "")).strip()
    experiments = payload.get("experiments") or []
    if not isinstance(experiments, list):
        raise ValueError("`experiments` must be a list.")
    affected_obligations = [str(x).strip() for x in (payload.get("affected_obligations") or []) if str(x).strip()]
    affected_candidates = [str(x).strip() for x in (payload.get("affected_candidates") or []) if str(x).strip()]
    supersedes = str(payload.get("supersedes", "")).strip()

    evidence_dir = repo_root / ".agents/current/evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    evidence_path = evidence_dir / f"research-{record_id}.json"
    if evidence_path.exists():
        raise ValueError(
            f"Research evidence record {record_id!r} already exists at {evidence_path.relative_to(repo_root)}; "
            "preserve history and create a new record_id with `supersedes` instead of overwriting."
        )

    record: dict[str, Any] = {
        "schema_version": RESEARCH_SCHEMA_VERSION,
        "record_id": record_id,
        "question_or_decision": question,
        "sources": cleaned_sources,
        "observed_at": observed_at,
        "environment": environment,
        "initial_assumption": initial_assumption,
        "conclusion": conclusion,
        "uncertainty": uncertainty,
        "experiments": experiments,
        "invalidation_triggers": cleaned_triggers,
        "affected_obligations": affected_obligations,
        "affected_candidates": affected_candidates,
        "offline_degraded": offline_degraded,
        "unverified_risk": unverified_risk,
    }
    if supersedes:
        record["supersedes"] = supersedes

    raw_capabilities = payload.get("capabilities")
    if raw_capabilities is not None:
        if not isinstance(raw_capabilities, list):
            raise ValueError("`capabilities` must be a list of capability provenance objects.")
        cleaned_caps: list[dict[str, Any]] = []
        for idx, cap in enumerate(raw_capabilities):
            if not isinstance(cap, dict):
                raise ValueError(f"capabilities[{idx}] must be an object.")
            c_name = str(cap.get("name") or "").strip()
            c_source = str(cap.get("source") or "").strip()
            c_pin = str(cap.get("version_pin") or "").strip()
            c_purpose = str(cap.get("purpose") or "").strip()
            c_tier = str(cap.get("trust_tier") or "untrusted_external").strip()
            if not c_name or not c_source or not c_pin or not c_purpose:
                raise ValueError(
                    f"capabilities[{idx}] requires non-empty `name`, `source`, `version_pin`, and `purpose`."
                )
            if c_tier not in VALID_TRUST_TIERS:
                raise ValueError(f"Invalid capabilities[{idx}].trust_tier {c_tier!r}")
            cap_entry: dict[str, Any] = {
                "name": c_name,
                "source": c_source,
                "version_pin": c_pin,
                "purpose": c_purpose,
                "trust_tier": c_tier,
                "revoked": bool(cap.get("revoked", False)),
                "offline_preset": bool(cap.get("offline_preset", False)),
            }
            if cap.get("invocation_proof"):
                cap_entry["invocation_proof"] = str(cap["invocation_proof"]).strip()
            cleaned_caps.append(cap_entry)
        record["capabilities"] = cleaned_caps

    raw_ext_artifacts = payload.get("external_artifacts")
    if raw_ext_artifacts is not None:
        if not isinstance(raw_ext_artifacts, list):
            raise ValueError("`external_artifacts` must be a list of external artifact metadata objects.")
        validated_ext: list[dict[str, Any]] = []
        for idx, ext_item in enumerate(raw_ext_artifacts):
            check = validate_external_artifact_metadata(ext_item)
            if not check["ok"]:
                raise ValueError(
                    f"Invalid external_artifacts[{idx}]: {'; '.join(check['errors'])}"
                )
            validated_ext.append(check["metadata"])
        record["external_artifacts"] = validated_ext

    evidence_path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    rel_evidence_path = evidence_path.relative_to(repo_root).as_posix()

    decision_appended = False
    decisions_path = repo_root / ".agents/current/DECISIONS.md"
    if append_decision:
        decisions_path.parent.mkdir(parents=True, exist_ok=True)
        if not decisions_path.exists():
            decisions_path.write_text("# Decisions\n", encoding="utf-8")
        obligations_str = ", ".join(affected_obligations) if affected_obligations else "general"
        degraded_tag = f" [DEGRADED_OFFLINE: {unverified_risk}]" if offline_degraded else ""
        supersedes_tag = f" (supersedes `{supersedes}`)" if supersedes else ""
        entry = (
            f"- **[research:{record_id}]**{supersedes_tag} ({obligations_str}, {observed_at}): "
            f"{question} -> {conclusion}{degraded_tag} (evidence: `{rel_evidence_path}`)\n"
        )
        with decisions_path.open("a", encoding="utf-8") as f:
            f.write(entry)
        decision_appended = True

    return {
        "record_id": record_id,
        "evidence_path": rel_evidence_path,
        "sha256": _sha256_file(evidence_path),
        "decision_appended": decision_appended,
        "offline_degraded": offline_degraded,
        "record": record,
    }


def load_research_records(repo_root: Path, *, record_id: str | None = None) -> list[tuple[Path, dict[str, Any]]]:
    evidence_dir = repo_root / ".agents/current/evidence"
    if not evidence_dir.is_dir():
        return []
    if record_id:
        safe_id = _safe_record_id(record_id)
        target = evidence_dir / f"research-{safe_id}.json"
        if not target.is_file():
            return []
        return [(target, json.loads(target.read_text(encoding="utf-8")))]
    results: list[tuple[Path, dict[str, Any]]] = []
    for path in sorted(evidence_dir.glob("research-*.json")):
        if path.is_file():
            results.append((path, json.loads(path.read_text(encoding="utf-8"))))
    return results


def check_research_freshness(
    repo_root: Path,
    *,
    record_id: str | None = None,
    platform_changes: dict[str, str] | None = None,
    counterexamples: list[dict[str, Any]] | None = None,
    network_status: str | None = None,
) -> dict[str, Any]:
    """Deterministically evaluate freshness of recorded research evidence.

    Uses change-driven invalidation triggers (file SHA-256 digests, pinned
    dependency versions, platform state changes, and observed counterexamples)
    with NO arbitrary global TTL. Honestly surfaces `DEGRADED_OFFLINE` records.
    """
    records = load_research_records(repo_root, record_id=record_id)
    plat_map = {str(k).strip(): str(v).strip() for k, v in (platform_changes or {}).items()}
    cx_list = list(counterexamples or [])

    evaluated: list[dict[str, Any]] = []
    counts = {"FRESH": 0, "STALE": 0, "DEGRADED_OFFLINE": 0}
    stale_obligations: set[str] = set()

    for path, rec in records:
        rid = str(rec.get("record_id") or path.stem.removeprefix("research-"))
        obligations = [str(x).strip() for x in (rec.get("affected_obligations") or []) if str(x).strip()]
        invalidations: list[dict[str, Any]] = []

        for trig in rec.get("invalidation_triggers") or []:
            ttype = str(trig.get("type", "")).strip()
            if ttype == "file_digest":
                rel_path = str(trig.get("path", "")).strip()
                expected = str(trig.get("expected_sha256", "")).strip()
                target = _resolve_repo_relative(repo_root, rel_path)
                if not target.is_file():
                    invalidations.append(
                        {
                            "type": "file_digest",
                            "path": rel_path,
                            "reason": f"Tracked file missing: {rel_path}",
                        }
                    )
                else:
                    actual = _sha256_file(target)
                    if actual != expected:
                        invalidations.append(
                            {
                                "type": "file_digest",
                                "path": rel_path,
                                "expected_sha256": expected,
                                "actual_sha256": actual,
                                "reason": f"File digest changed for {rel_path}",
                            }
                        )
            elif ttype == "dependency_version":
                pkg = str(trig.get("package", "")).strip()
                expected_ver = str(trig.get("expected_version", "")).strip()
                manifest_rel = str(trig.get("manifest_path", "")).strip()
                if manifest_rel:
                    manifest_path = _resolve_repo_relative(repo_root, manifest_rel)
                    actual_ver = _extract_dependency_version(manifest_path, pkg)
                    if actual_ver is None:
                        invalidations.append(
                            {
                                "type": "dependency_version",
                                "package": pkg,
                                "manifest_path": manifest_rel,
                                "expected_version": expected_ver,
                                "reason": f"Dependency {pkg!r} not found in {manifest_rel}",
                            }
                        )
                    elif actual_ver != expected_ver:
                        invalidations.append(
                            {
                                "type": "dependency_version",
                                "package": pkg,
                                "manifest_path": manifest_rel,
                                "expected_version": expected_ver,
                                "actual_version": actual_ver,
                                "reason": f"Dependency {pkg!r} changed from {expected_ver!r} to {actual_ver!r}",
                            }
                        )
                elif pkg in plat_map and plat_map[pkg] != expected_ver:
                    invalidations.append(
                        {
                            "type": "dependency_version",
                            "package": pkg,
                            "expected_version": expected_ver,
                            "actual_version": plat_map[pkg],
                            "reason": f"Dependency {pkg!r} version changed from {expected_ver!r} to {plat_map[pkg]!r}",
                        }
                    )
            elif ttype == "platform_change":
                plat = str(trig.get("platform", "")).strip()
                expected_state = str(trig.get("expected_state", "")).strip()
                observed_state = plat_map.get(plat) or str(trig.get("observed_state", "")).strip()
                if observed_state and observed_state != expected_state:
                    invalidations.append(
                        {
                            "type": "platform_change",
                            "platform": plat,
                            "expected_state": expected_state,
                            "observed_state": observed_state,
                            "reason": f"Platform {plat!r} changed from {expected_state!r} to {observed_state!r}",
                        }
                    )
            elif ttype == "counterexample":
                if bool(trig.get("observed", False)):
                    invalidations.append(
                        {
                            "type": "counterexample",
                            "description": str(trig.get("description", "")).strip(),
                            "evidence_ref": str(trig.get("evidence_ref", "")).strip(),
                            "reason": f"Observed counterexample: {trig.get('description', '')}",
                        }
                    )

        # Check recorded capability provenance for revocation or missing offline preset
        for cap in rec.get("capabilities") or []:
            if not isinstance(cap, dict):
                continue
            c_name = str(cap.get("name") or "unknown")
            if cap.get("revoked") is True:
                invalidations.append(
                    {
                        "type": "capability_revoked",
                        "capability": c_name,
                        "reason": f"External capability {c_name!r} is marked revoked",
                    }
                )
            else:
                c_src = str(cap.get("source") or "").strip()
                v_pin = str(cap.get("version_pin") or "").strip()
                is_offline_preset = cap.get("offline_preset") is True
                has_sha_pin = v_pin.lower().startswith("sha256:")
                if c_src and (is_offline_preset or (has_sha_pin and "://" not in c_src and not c_src.startswith(("npm:", "pypi:", "pip:", "cargo:", "go:", "local:")))):
                    cand_path = Path(c_src) if Path(c_src).is_absolute() else (repo_root / c_src)
                    if not cand_path.exists():
                        invalidations.append(
                            {
                                "type": "capability_missing",
                                "capability": c_name,
                                "source": c_src,
                                "reason": f"Authorized offline preset {c_name!r} not found at {c_src}",
                            }
                        )
                    elif has_sha_pin and cand_path.is_file():
                        expected_hex = v_pin.split(":", 1)[1].strip().lower()
                        actual_hex = _sha256_file(cand_path).lower()
                        if expected_hex != actual_hex:
                            invalidations.append(
                                {
                                    "type": "capability_tampered",
                                    "capability": c_name,
                                    "source": c_src,
                                    "expected_pin": v_pin,
                                    "observed_sha256": actual_hex,
                                    "reason": f"Capability {c_name!r} SHA-256 digest mismatch at {c_src}: expected {expected_hex}, observed {actual_hex}",
                                }
                            )

        # Check runtime-supplied counterexamples matching this record or its obligations
        for cx in cx_list:
            cx_rid = str(cx.get("record_id", "")).strip()
            cx_obs = {str(o).strip() for o in (cx.get("affected_obligations") or []) if str(o).strip()}
            if (cx_rid and cx_rid == rid) or (cx_obs and cx_obs.intersection(obligations)):
                invalidations.append(
                    {
                        "type": "counterexample",
                        "description": str(cx.get("description", "Runtime counterexample")).strip(),
                        "evidence_ref": str(cx.get("evidence_ref", "")).strip(),
                        "reason": f"Counterexample invalidates {rid}: {cx.get('description', 'Runtime counterexample')}",
                    }
                )

        is_offline = bool(rec.get("offline_degraded", False))
        env_net = str((rec.get("environment") or {}).get("network_status", "online")).strip().lower()
        effective_net = str(network_status or env_net).strip().lower()
        has_external_sources = any(
            str(s.get("trust_tier", "")) in {"authoritative_external", "untrusted_external"}
            for s in (rec.get("sources") or [])
        )

        if invalidations:
            status = "STALE"
            stale_obligations.update(obligations)
        elif is_offline or (effective_net == "offline" and has_external_sources):
            status = "DEGRADED_OFFLINE"
        else:
            status = "FRESH"

        counts[status] += 1
        evaluated.append(
            {
                "record_id": rid,
                "evidence_path": path.relative_to(repo_root).as_posix(),
                "status": status,
                "observed_at": rec.get("observed_at", ""),
                "affected_obligations": obligations,
                "invalidations": invalidations,
                "offline_degraded": status == "DEGRADED_OFFLINE",
                "unverified_risk": str(rec.get("unverified_risk", "")).strip()
                or (
                    "External source cannot be re-verified while offline"
                    if status == "DEGRADED_OFFLINE"
                    else ""
                ),
            }
        )

    if counts["STALE"] > 0:
        overall = "STALE"
    elif counts["DEGRADED_OFFLINE"] > 0:
        overall = "DEGRADED_OFFLINE"
    else:
        overall = "FRESH"

    return {
        "schema_version": RESEARCH_SCHEMA_VERSION,
        "status": overall,
        "ttl_policy": "change_driven_no_global_ttl",
        "total_records": len(evaluated),
        "counts": counts,
        "stale_obligations": sorted(stale_obligations),
        "records": evaluated,
    }


EXTERNAL_ARTIFACT_REQUIRED_FIELDS = (
    "sha256",
    "candidate_sha",
    "run_id",
    "run_attempt",
    "env_fingerprint",
)

_EXT_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def validate_external_artifact_metadata(artifact: Any) -> dict[str, Any]:
    """Validate and normalize external large-artifact metadata for v0.5 dual-phase verification.

    Pure stdlib-only helper compatible with `coordination.verify_evidence_artifact` and
    `proto._release_artifact`.
    """
    if not isinstance(artifact, dict):
        return {
            "ok": False,
            "errors": ["External artifact metadata must be a JSON object."],
            "metadata": {},
        }

    ext = artifact.get("external_artifact") if isinstance(artifact.get("external_artifact"), dict) else artifact
    uri = str(ext.get("uri") or "").strip()
    local_path = str(ext.get("local_path") or "").strip()
    sha256 = str(ext.get("sha256") or "").strip().lower()
    candidate_sha = str(ext.get("candidate_sha") or "").strip()
    run_id = str(ext.get("run_id") or "").strip()
    run_attempt = ext.get("run_attempt")
    env_fingerprint = str(ext.get("env_fingerprint") or "").strip()
    expired = bool(ext.get("expired", False))
    sealed = bool(ext.get("sealed", False))

    errors: list[str] = []
    if not (uri or local_path):
        errors.append("External artifact requires non-empty `uri` or `local_path`.")
    if not _EXT_SHA256_RE.fullmatch(sha256):
        errors.append("External artifact requires a valid 64-hex `sha256` digest.")
    if not candidate_sha:
        errors.append("External artifact requires non-empty `candidate_sha`.")
    if not run_id:
        errors.append("External artifact requires non-empty `run_id`.")
    if type(run_attempt) is not int or run_attempt < 1:
        errors.append("External artifact requires positive integer `run_attempt`.")
    if not env_fingerprint:
        errors.append("External artifact requires non-empty `env_fingerprint`.")

    metadata: dict[str, Any] = {
        "uri": uri,
        "local_path": local_path,
        "sha256": sha256,
        "candidate_sha": candidate_sha,
        "run_id": run_id,
        "run_attempt": run_attempt if type(run_attempt) is int else 0,
        "env_fingerprint": env_fingerprint,
        "expired": expired,
        "sealed": sealed,
    }
    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "metadata": metadata,
    }


def build_external_artifact_metadata(
    *,
    sha256: str,
    candidate_sha: str,
    run_id: str,
    env_fingerprint: str,
    uri: str = "",
    local_path: str = "",
    run_attempt: int = 1,
    expired: bool = False,
    sealed: bool = False,
) -> dict[str, Any]:
    """Construct and validate a canonical `external_artifact` metadata object."""
    candidate = {
        "uri": uri,
        "local_path": local_path,
        "sha256": sha256,
        "candidate_sha": candidate_sha,
        "run_id": run_id,
        "run_attempt": run_attempt,
        "env_fingerprint": env_fingerprint,
        "expired": expired,
        "sealed": sealed,
    }
    res = validate_external_artifact_metadata(candidate)
    if not res["ok"]:
        raise ValueError("; ".join(res["errors"]))
    return res["metadata"]
