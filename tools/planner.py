"""Provider-aware shot planner: duration snapping/splitting, conditional rules, overlay rebasing, per-clip VO isolation."""

from __future__ import annotations

import copy
import math
from typing import Any

from tools.common import ProviderConstraintError


def evaluate_provider_constraints(
    brief: dict[str, Any],
    provider: dict[str, Any],
) -> dict[str, Any]:
    """Validate aspect ratio, resolution, reference counts, and resolve conditional rules."""
    export_specs = copy.deepcopy(brief.get("export_specs", {}))
    pid = provider["provider_id"]
    warnings: list[str] = []
    applied_rules: list[str] = []

    ar = export_specs.get("aspect_ratio")
    allowed_ar = provider.get("aspect_ratios", [])
    if ar not in allowed_ar:
        raise ProviderConstraintError(
            f"Aspect ratio {ar!r} is not supported by provider '{pid}'. Allowed: {allowed_ar}."
        )

    res = export_specs.get("resolution")
    allowed_res = provider.get("resolutions", [])
    if res not in allowed_res:
        raise ProviderConstraintError(
            f"Resolution {res!r} is not supported by provider '{pid}'. Allowed: {allowed_res}."
        )

    ref_count = int(export_specs.get("reference_images_count", 0))
    ref_max = provider.get("reference_images_max")
    if ref_count > 0:
        if isinstance(ref_max, int) and ref_count > ref_max:
            raise ProviderConstraintError(
                f"Provider '{pid}' supports at most {ref_max} reference image(s), requested {ref_count}."
            )
        if ref_max == "unverified":
            warnings.append(f"Provider '{pid}' reference_images_max is unverified.")

    use_ext = bool(export_specs.get("use_video_extension", False))
    forced_duration: float | None = None
    forced_resolution: str | None = None

    for rule in provider.get("conditional_rules", []):
        when = rule.get("when", {})
        enforce = rule.get("enforce", {})
        triggered = False
        if when.get("always"):
            triggered = True
        if "resolution_in" in when and res in when["resolution_in"]:
            triggered = True
        if "reference_images_count_gt" in when and ref_count > int(when["reference_images_count_gt"]):
            triggered = True
        if "use_video_extension" in when and use_ext is bool(when["use_video_extension"]):
            triggered = True

        if triggered:
            applied_rules.append(str(rule["id"]))
            if "force_duration_s" in enforce:
                forced_duration = float(enforce["force_duration_s"])
            if "force_resolution" in enforce:
                forced_resolution = str(enforce["force_resolution"])
                if res != forced_resolution:
                    warnings.append(
                        f"Rule '{rule['id']}' overrides resolution {res} -> {forced_resolution}."
                    )
                    res = forced_resolution
                    export_specs["resolution"] = forced_resolution
            if "retention_days" in enforce:
                warnings.append(
                    f"Provider '{pid}' retention window under '{rule['id']}': {enforce['retention_days']} day(s)."
                )

    raw_durations = provider["allowed_durations_s"]
    if forced_duration is not None:
        effective_mode = "discrete"
        effective_durations: Any = [forced_duration]
    elif isinstance(raw_durations, list):
        effective_mode = "discrete"
        effective_durations = sorted(float(d) for d in raw_durations)
    elif isinstance(raw_durations, dict) and "min_s" in raw_durations and "max_s" in raw_durations:
        effective_mode = "range"
        effective_durations = {"min_s": float(raw_durations["min_s"]), "max_s": float(raw_durations["max_s"])}
    else:
        raise ProviderConstraintError(f"Malformed allowed_durations_s on provider '{pid}'.")

    export_specs["applied_conditional_rules"] = applied_rules
    return {
        "export_specs": export_specs,
        "duration_mode": effective_mode,
        "effective_durations": effective_durations,
        "warnings": warnings,
    }


def _plan_discrete_durations(
    requested_s: float,
    allowed: list[float],
    strict_durations: bool,
) -> tuple[list[float], str | None]:
    allowed_sorted = sorted(float(x) for x in allowed)
    max_d = allowed_sorted[-1]

    if requested_s in allowed_sorted:
        return [requested_s], None

    if strict_durations:
        raise ProviderConstraintError(
            f"Requested duration {requested_s}s is not in allowed discrete durations {allowed_sorted}."
        )

    if requested_s <= max_d:
        # Snap upward to smallest allowed duration >= requested_s
        for cand in allowed_sorted:
            if cand >= requested_s - 1e-9:
                return [cand], f"snapped {requested_s}s -> {cand}s to satisfy allowed durations {allowed_sorted}"
        return [max_d], f"snapped {requested_s}s -> {max_d}s"

    # Split > max_d strictly into allowed discrete durations
    chunks: list[float] = []
    remaining = round(requested_s, 3)
    while remaining > 1e-6:
        if remaining >= max_d:
            chunks.append(max_d)
            remaining = round(remaining - max_d, 3)
        else:
            snapped = next((c for c in allowed_sorted if c >= remaining - 1e-9), max_d)
            chunks.append(snapped)
            remaining = 0.0
    return chunks, f"split/snapped {requested_s}s -> {chunks} to satisfy allowed durations {allowed_sorted}"


def _plan_range_durations(
    requested_s: float,
    bounds: dict[str, float],
    strict_durations: bool,
) -> tuple[list[float], str | None]:
    min_s = bounds["min_s"]
    max_s = bounds["max_s"]

    if min_s <= requested_s <= max_s:
        return [round(requested_s, 3)], None

    if strict_durations:
        raise ProviderConstraintError(
            f"Requested duration {requested_s}s outside allowed range [{min_s}s, {max_s}s]."
        )

    if requested_s < min_s:
        return [min_s], f"snapped {requested_s}s -> {min_s}s (provider minimum {min_s}s)"

    count = math.ceil(requested_s / max_s)
    base = round(requested_s / count, 3)
    chunks: list[float] = []
    rem = round(requested_s, 3)
    for i in range(count):
        if i == count - 1:
            d = round(max(min_s, min(max_s, rem)), 3)
        else:
            d = round(max(min_s, min(max_s, base)), 3)
            rem = round(rem - d, 3)
        chunks.append(d)
    return chunks, f"split {requested_s}s -> {chunks} within [{min_s}s, {max_s}s]"


def _rebase_overlays(
    overlays: list[dict[str, Any]],
    window_start_s: float,
    window_end_s: float,
    clip_duration_s: float,
) -> list[dict[str, Any]]:
    rebased: list[dict[str, Any]] = []
    for ov in overlays:
        ov_start = float(ov["start_s"])
        ov_end = float(ov["end_s"])
        if ov_end <= window_start_s or ov_start >= window_end_s:
            continue
        new_start = round(max(0.0, ov_start - window_start_s), 3)
        new_end = round(min(clip_duration_s, ov_end - window_start_s), 3)
        if new_end <= new_start:
            continue
        item = copy.deepcopy(ov)
        item["start_s"] = new_start
        item["end_s"] = new_end
        rebased.append(item)
    return rebased


def plan_shots(
    brief: dict[str, Any],
    brand: dict[str, Any],
    provider: dict[str, Any],
    strict_durations: bool = False,
) -> dict[str, Any]:
    """Plan all shots into provider-compliant clips with rebased overlays & per-shot VO isolation."""
    constraints = evaluate_provider_constraints(brief, provider)
    duration_mode = constraints["duration_mode"]
    effective_durations = constraints["effective_durations"]

    lighting_lock = brand["visual_signature"]["lighting_signature"]
    palette_lock = brand["brand_identity"]["color_palette"]

    planned_clips: list[dict[str, Any]] = []
    timeline_cursor = 0.0

    for shot in brief["shots"]:
        req_dur = float(shot["duration_s"])
        if shot["source_type"] == "real_footage":
            # Real footage is edited externally; preserve requested duration without AI model clipping,
            # unless strict_durations is requested for uniform provider packaging.
            clip_durs = [round(req_dur, 3)]
            adj_reason = None
        elif duration_mode == "discrete":
            clip_durs, adj_reason = _plan_discrete_durations(req_dur, effective_durations, strict_durations)
        else:
            clip_durs, adj_reason = _plan_range_durations(req_dur, effective_durations, strict_durations)

        sub_total = len(clip_durs)
        local_cursor = 0.0
        for sub_idx, cdur in enumerate(clip_durs, start=1):
            win_start = round(local_cursor, 3)
            win_end = round(local_cursor + cdur, 3)
            local_cursor = win_end

            t_start = round(timeline_cursor, 3)
            t_end = round(timeline_cursor + cdur, 3)
            timeline_cursor = t_end

            # Assign shot-level vo_line ONLY to its first sub-clip (never duplicate across clips)
            clip_vo = str(shot.get("vo_line", "")) if sub_idx == 1 else ""
            rebased_overlays = _rebase_overlays(shot.get("overlays", []), win_start, win_end, cdur)

            planned_clips.append({
                "source_shot": copy.deepcopy(shot),
                "source_shot_id": shot["shot_id"],
                "sub_clip_index": sub_idx,
                "sub_clip_total": sub_total,
                "source_type": shot["source_type"],
                "intent": shot["intent"],
                "duration_s": cdur,
                "duration_adjustment": adj_reason,
                "timeline_start_s": t_start,
                "timeline_end_s": t_end,
                "audio_intent": shot["audio_intent"],
                "vo_line": clip_vo,
                "overlays": rebased_overlays,
                "lighting_lock": copy.deepcopy(lighting_lock),
                "color_palette_lock": copy.deepcopy(palette_lock),
            })

    total_clips = len(planned_clips)
    pid = provider["provider_id"]
    for idx, clip in enumerate(planned_clips, start=1):
        clip_id = f"{pid}_clip_{idx:02d}"
        prev_id = f"{pid}_clip_{idx - 1:02d}" if idx > 1 else None
        next_id = f"{pid}_clip_{idx + 1:02d}" if idx < total_clips else None
        if clip["source_type"] == "real_footage":
            handoff = "external_real_footage_splice"
        elif idx == 1:
            handoff = "initial_anchor_clip"
        elif provider.get("first_last_frame") is True:
            handoff = "last_frame_reference_extend"
        else:
            handoff = "editorial_match_cut"

        clip["clip_id"] = clip_id
        clip["clip_index"] = idx
        clip["total_clips"] = total_clips
        clip["continuity_bridge"] = {
            "previous_clip_id": prev_id,
            "next_clip_id": next_id,
            "handoff_strategy": handoff,
            "lighting_lock": clip.pop("lighting_lock"),
            "color_palette_lock": clip.pop("color_palette_lock"),
        }

    return {
        "export_specs": constraints["export_specs"],
        "warnings": constraints["warnings"],
        "total_duration_s": round(timeline_cursor, 3),
        "clips": planned_clips,
    }
