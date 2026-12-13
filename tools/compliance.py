"""Data-driven compliance auditor for canonical video briefs."""

from __future__ import annotations

from typing import Any

from tools.common import (
    ComplianceViolationError,
    ProviderConstraintError,
    UnresolvedVariableError,
    find_unresolved_variables,
)

_INVALID_EVIDENCE_PLACEHOLDERS = frozenset({
    "tbd", "todo", "n/a", "na", "none", "null",
    "pending", "placeholder", "test", "xxx", "unverified",
})


def _is_valid_evidence_ref(ev_ref: Any) -> bool:
    """Reject empty or placeholder evidence_ref values (e.g. 'TBD', 'N/A')."""
    if not isinstance(ev_ref, str):
        return False
    cleaned = ev_ref.strip()
    return len(cleaned) >= 4 and cleaned.lower() not in _INVALID_EVIDENCE_PLACEHOLDERS


def _has_verified_shot_evidence(shot: dict[str, Any]) -> bool:
    return any(
        isinstance(claim, dict) and _is_valid_evidence_ref(claim.get("evidence_ref"))
        for claim in shot.get("claims", [])
    )


def audit_brief_compliance(
    brief: dict[str, Any],
    profile: dict[str, Any],
    raise_on_violation: bool = True,
) -> dict[str, Any]:
    """Audit a resolved canonical brief against a data-driven compliance profile."""
    if not isinstance(profile, dict):
        raise ProviderConstraintError("Compliance profile must be a JSON object.")
    raw_profile_id = profile.get("profile_id")
    if not isinstance(raw_profile_id, str) or not raw_profile_id.strip() or raw_profile_id.strip().lower() == "unknown":
        raise ProviderConstraintError("Compliance profile must define a non-empty 'profile_id'.")

    unresolved = find_unresolved_variables(brief)
    if unresolved:
        raise UnresolvedVariableError(unresolved)

    profile_id = raw_profile_id.strip()
    violations: list[str] = []

    template_id = str(brief.get("template_id", ""))
    prompt_type = str(brief.get("prompt_type", ""))
    blocked_templates = set(profile.get("blocked_templates", []))
    if template_id in blocked_templates or prompt_type in blocked_templates:
        violations.append(
            f"Blocked template/prompt_type detected ('{template_id}' / '{prompt_type}') under profile '{profile_id}'."
        )

    if profile.get("block_fabricated_credentials", False):
        cred = brief.get("credibility_markers")
        if isinstance(cred, dict):
            if cred.get("fabricated_or_reenacted", False) or not _is_valid_evidence_ref(cred.get("evidence_ref")):
                violations.append(
                    "Fabricated or unsubstantiated testimonial credibility_markers are prohibited."
                )

    if profile.get("require_ai_disclosure", False):
        disclosure = brief.get("disclosure", {})
        if not isinstance(disclosure, dict) or not disclosure.get("ai_generated_disclosure"):
            violations.append("Explicit disclosure.ai_generated_disclosure=true is required.")
        elif not str(disclosure.get("disclosure_text", "")).strip():
            violations.append("Non-empty disclosure.disclosure_text is required.")

    shots = brief.get("shots", [])
    allowed_audio = set(profile.get("allowed_audio_intents", []))
    real_footage_count = 0
    compat_keywords = [str(kw).lower() for kw in profile.get("compatibility_keywords", []) if str(kw).strip()]
    prohibited_phrases = [str(p).lower() for p in profile.get("prohibited_phrases", []) if str(p).strip()]
    block_compat = bool(profile.get("block_unsubstantiated_compatibility_claims", False))

    for shot in shots:
        sid = str(shot.get("shot_id", "unknown"))
        src_type = str(shot.get("source_type", ""))
        if src_type == "real_footage":
            real_footage_count += 1

        audio_intent = str(shot.get("audio_intent", ""))
        if allowed_audio and audio_intent not in allowed_audio:
            violations.append(
                f"Shot '{sid}' uses disallowed audio_intent '{audio_intent}' "
                f"(allowed: {sorted(allowed_audio)})."
            )

        shot_has_evidence = _has_verified_shot_evidence(shot)

        for idx, claim in enumerate(shot.get("claims", [])):
            claim_text = str(claim.get("text", ""))
            has_evidence = _is_valid_evidence_ref(claim.get("evidence_ref"))

            if profile.get("block_ai_before_after", False) and claim.get("is_before_after", False):
                if src_type != "real_footage" or not has_evidence:
                    violations.append(
                        f"Shot '{sid}' claim[{idx}] marks is_before_after=true without "
                        "source_type=='real_footage' and a valid evidence_ref."
                    )

            if block_compat:
                is_compat = bool(claim.get("is_compatibility_claim", False)) or any(
                    kw in claim_text.lower() for kw in compat_keywords
                )
                if is_compat and (src_type != "real_footage" or not has_evidence):
                    violations.append(
                        f"Shot '{sid}' claim[{idx}] makes an unsubstantiated compatibility/efficacy claim "
                        f"({claim_text!r}) without real_footage and a valid evidence_ref."
                    )

        # Audit voice-over and on-screen overlays (closes AUD-04 blind spot)
        text_surfaces: list[tuple[str, str]] = []
        vo_line = str(shot.get("vo_line") or "").strip()
        if vo_line:
            text_surfaces.append(("vo_line", vo_line))
        for oidx, overlay in enumerate(shot.get("overlays", [])):
            if isinstance(overlay, dict) and str(overlay.get("text") or "").strip():
                text_surfaces.append((f"overlays[{oidx}].text", str(overlay["text"]).strip()))

        for field_label, surface_text in text_surfaces:
            low = surface_text.lower()
            for phrase in prohibited_phrases:
                if phrase in low:
                    violations.append(f"Shot '{sid}' {field_label} contains prohibited phrase {phrase!r}.")
            if block_compat:
                matched_kw = next((kw for kw in compat_keywords if kw in low), None)
                if matched_kw and (src_type != "real_footage" or not shot_has_evidence):
                    violations.append(
                        f"Shot '{sid}' {field_label} contains unsubstantiated compatibility/efficacy keyword "
                        f"{matched_kw!r} without real_footage and a valid evidence_ref."
                    )

    min_real = int(profile.get("require_min_real_footage_shots", 0))
    if real_footage_count < min_real:
        violations.append(
            f"Profile '{profile_id}' requires at least {min_real} shot(s) with source_type=='real_footage' "
            f"(found {real_footage_count})."
        )

    report = {
        "profile_id": profile_id,
        "passed": len(violations) == 0,
        "real_footage_shots": real_footage_count,
        "violation_count": len(violations),
        "violations": violations,
    }
    if violations and raise_on_violation:
        raise ComplianceViolationError(profile_id, violations)
    return report
