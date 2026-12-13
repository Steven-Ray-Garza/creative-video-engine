"""Provider-native prompt renderer supporting structured five-part and clean prose modes.

Structured order: [Cinematography] + [Subject] + [Action] + [Context] + [Style & Ambiance] (+ [Audio] + positive exclusion phrasing).
Prose mode: natural color names, zero bracket tags, and no positive-prompt negative lists.
"""

from __future__ import annotations

from typing import Any

from tools.prompt_hygiene import clean_video_prompt

VALID_PROMPT_FORMATS = ("structured", "prose")


def _format_cinematography(shot: dict[str, Any], brand: dict[str, Any]) -> str:
    cine = shot["cinematography"]
    lens = cine.get("lens") or brand["camera_signature"]["lens_characteristics"]
    return (
        f"{cine['shot_type']}, {cine['camera_movement']}, "
        f"shot on {lens}, {cine['lighting']}"
    )


def _format_audio(shot: dict[str, Any], brand: dict[str, Any], clip_vo: str) -> str:
    intent = shot["audio_intent"]
    cues = str(shot.get("audio_cues", "")).strip()
    if intent == "none":
        return "Silent video track; no generated audio."
    if intent == "human_vo_external":
        base = cues or brand["audio_signature"]["music_genre"]
        return f"Subtle ambient underscore ({base}); leave clean headroom for external human voice-over."
    if intent == "music":
        base = cues or f"{brand['audio_signature']['music_genre']} at {brand['audio_signature']['tempo']}"
        return f"Musical score: {base}. No spoken dialogue."
    if intent == "sfx":
        base = cues or brand["audio_signature"]["sound_design"]
        return f"Crisp diegetic sound effects: {base}. No spoken dialogue."
    if intent == "synthetic_vo":
        spoken = f' Spoken dialogue: "{clip_vo}".' if clip_vo else ""
        base = cues or brand["audio_signature"]["voice_over_style"]
        return f"Natural voice delivery ({base}).{spoken}"
    return cues or "Clean balanced soundscape."


def render_clip_for_provider(
    planned_clip: dict[str, Any],
    export_specs: dict[str, Any],
    brand: dict[str, Any],
    provider: dict[str, Any],
    *,
    prompt_format: str = "structured",
) -> dict[str, Any]:
    """Render a single planned clip into a provider-native text prompt + API parameters."""
    if prompt_format not in VALID_PROMPT_FORMATS:
        raise ValueError(f"Unsupported prompt_format {prompt_format!r}. Choose: {', '.join(VALID_PROMPT_FORMATS)}.")
    shot = planned_clip["source_shot"]
    forbidden = [str(x).strip() for x in brand["brand_identity"].get("forbidden_elements", []) if str(x).strip()]
    supports_neg = provider.get("supports_negative_prompt")

    # Real footage segments are not sent to AI generation APIs
    if planned_clip["source_type"] == "real_footage":
        return {
            "rendered_prompt": None,
            "prompt_parts": None,
            "api_parameters": {
                "execution_mode": "real_footage_capture_or_broll",
                "duration_s": planned_clip["duration_s"],
                "aspect_ratio": export_specs["aspect_ratio"],
                "resolution": export_specs["resolution"],
            },
        }

    palette = brand["brand_identity"]["color_palette"]
    part_cine = _format_cinematography(shot, brand)
    part_subj = shot["subject"]
    part_action = shot["action"]
    if planned_clip["sub_clip_total"] > 1:
        part_action = (
            f"{part_action} (beat segment {planned_clip['sub_clip_index']} of {planned_clip['sub_clip_total']})"
        )
    part_ctx = (
        f"{shot['context']}. Brand palette anchors: primary {palette['primary']}, "
        f"accent {palette['accent']}, neutral {palette['neutral']}."
    )
    part_style = (
        f"{shot['style_ambiance']}; brand mood: {brand['brand_identity']['mood_signature']}; "
        f"pacing: {brand['visual_signature']['pacing']}."
    )
    part_audio = _format_audio(shot, brand, planned_clip["vo_line"])

    exclusion_guidance = ""
    if forbidden and supports_neg is not True:
        joined = ", ".join(forbidden)
        exclusion_guidance = (
            f"Maintain clean, disciplined visual composition completely free of {joined}."
        )

    prompt_segments = [
        f"[Cinematography] {part_cine}.",
        f"[Subject] {part_subj}.",
        f"[Action] {part_action}.",
        f"[Context] {part_ctx}",
        f"[Style & Ambiance] {part_style}",
        f"[Audio] {part_audio}",
    ]
    if exclusion_guidance:
        prompt_segments.append(f"[Visual Discipline] {exclusion_guidance}")

    structured_text = " ".join(prompt_segments)
    rendered_text = clean_video_prompt(structured_text) if prompt_format == "prose" else structured_text

    api_params: dict[str, Any] = {
        "model": provider["provider_id"],
        "aspect_ratio": export_specs["aspect_ratio"],
        "resolution": export_specs["resolution"],
        "duration_s": planned_clip["duration_s"],
    }

    if provider.get("native_audio") is True:
        api_params["generate_audio"] = planned_clip["audio_intent"] != "none"

    if export_specs.get("reference_images_count", 0) > 0:
        api_params["reference_images_count"] = export_specs["reference_images_count"]
    if export_specs.get("use_video_extension"):
        api_params["video_extension"] = True
    if export_specs.get("first_last_frame") and provider.get("first_last_frame") is True:
        api_params["first_last_frame"] = True

    if supports_neg is True and forbidden:
        api_params["negative_prompt"] = ", ".join(forbidden)

    if provider.get("status") == "unverified":
        api_params["routing_note"] = "unverified_direct_api_use_manual_handoff_or_kie"

    return {
        "rendered_prompt": rendered_text,
        "prompt_parts": {
            "cinematography": part_cine,
            "subject": part_subj,
            "action": part_action,
            "context": part_ctx,
            "style_ambiance": part_style,
            "audio": part_audio,
            "exclusion_guidance": exclusion_guidance,
        },
        "api_parameters": api_params,
    }
