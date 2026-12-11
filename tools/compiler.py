#!/usr/bin/env python3
"""Zero-dependency canonical video prompt compiler CLI & library."""

from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.common import (
    COMPILER_VERSION,
    EngineError,
    UnresolvedVariableError,
    dumps_rfc8259,
    extract_brand_defaults,
    find_unresolved_variables,
    list_template_variables,
    load_compliance_profile,
    load_json_file,
    load_provider,
    resolve_variables,
    validate_brand_config,
)
from tools.compliance import audit_brief_compliance
from tools.planner import plan_shots
from tools.renderers import render_clip_for_provider


def resolve_brief(
    brand: dict[str, Any],
    template_or_brief: dict[str, Any],
    variables: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Merge brand defaults + variables into a canonical template and assert zero {{VAR}} remains."""
    validate_brand_config(brand)
    merged = extract_brand_defaults(brand)
    if variables:
        merged.update(variables)
    resolved = resolve_variables(copy.deepcopy(template_or_brief), merged)
    resolved["master_brand_id"] = brand["template_id"]
    unresolved = find_unresolved_variables(resolved)
    if unresolved:
        raise UnresolvedVariableError(unresolved)
    return resolved


def compile_video_plan(
    brand: dict[str, Any],
    template_or_brief: dict[str, Any],
    provider_id_or_dict: str | dict[str, Any],
    variables: dict[str, Any] | None = None,
    compliance_profile: str | dict[str, Any] | None = None,
    strict_durations: bool = False,
) -> dict[str, Any]:
    """End-to-end compile: resolve -> compliance audit -> provider plan -> five-part prompt render."""
    brief = resolve_brief(brand, template_or_brief, variables)
    provider = provider_id_or_dict if isinstance(provider_id_or_dict, dict) else load_provider(provider_id_or_dict)

    profile_name: str | None = None
    if compliance_profile is not None:
        prof_obj = (
            compliance_profile
            if isinstance(compliance_profile, dict)
            else load_compliance_profile(compliance_profile)
        )
        profile_name = str(prof_obj["profile_id"])
        audit_brief_compliance(brief, prof_obj, raise_on_violation=True)

    planned = plan_shots(brief, brand, provider, strict_durations=strict_durations)
    rendered_clips: list[dict[str, Any]] = []
    for pclip in planned["clips"]:
        rendered = render_clip_for_provider(pclip, planned["export_specs"], brand, provider)
        clip_out = {
            "clip_id": pclip["clip_id"],
            "clip_index": pclip["clip_index"],
            "total_clips": pclip["total_clips"],
            "source_shot_id": pclip["source_shot_id"],
            "sub_clip_index": pclip["sub_clip_index"],
            "sub_clip_total": pclip["sub_clip_total"],
            "source_type": pclip["source_type"],
            "intent": pclip["intent"],
            "duration_s": pclip["duration_s"],
            "duration_adjustment": pclip["duration_adjustment"],
            "timeline_start_s": pclip["timeline_start_s"],
            "timeline_end_s": pclip["timeline_end_s"],
            "audio_intent": pclip["audio_intent"],
            "vo_line": pclip["vo_line"],
            "overlays": pclip["overlays"],
            "continuity_bridge": pclip["continuity_bridge"],
            "rendered_prompt": rendered["rendered_prompt"],
            "prompt_parts": rendered["prompt_parts"],
            "api_parameters": rendered["api_parameters"],
        }
        rendered_clips.append(clip_out)

    plan = {
        "compiler_version": COMPILER_VERSION,
        "provider_id": provider["provider_id"],
        "provider_status": provider["status"],
        "master_brand_id": brief["master_brand_id"],
        "template_id": brief["template_id"],
        "prompt_type": brief["prompt_type"],
        "compliance_profile": profile_name,
        "compliance_passed": True,
        "export_specs": planned["export_specs"],
        "total_duration_s": planned["total_duration_s"],
        "clip_count": len(rendered_clips),
        "disclosure": brief["disclosure"],
        "warnings": planned["warnings"],
        "clips": rendered_clips,
    }
    # Final RFC-8259 & variable check
    rem = find_unresolved_variables(plan)
    if rem:
        raise UnresolvedVariableError(rem)
    dumps_rfc8259(plan)
    return plan


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Creative Video Engine — Model-Agnostic Video Prompt Compiler")
    sub = parser.add_subparsers(dest="cmd")

    p_comp = sub.add_parser("compile", help="Compile brand + template + vars for a target provider")
    p_comp.add_argument("--brand", required=True, type=Path)
    p_comp.add_argument("--template", required=True, type=Path)
    p_comp.add_argument("--provider", required=True, help="Provider ID (veo-3.1, kling-3.0, seedance-2.0, gemini-omni)")
    p_comp.add_argument("--vars", required=False, type=Path)
    p_comp.add_argument("--profile", required=False, help="Compliance profile ID or path (e.g. tiktok_shop)")
    p_comp.add_argument("--strict-durations", action="store_true")
    p_comp.add_argument("--out", required=False, type=Path)

    p_aud = sub.add_parser("audit", help="Audit a resolved canonical brief against a compliance profile")
    p_aud.add_argument("--brief", required=True, type=Path)
    p_aud.add_argument("--profile", required=True)

    p_vars = sub.add_parser("list-vars", help="List required {{VARIABLES}} in a template")
    p_vars.add_argument("--template", required=True, type=Path)

    args = parser.parse_args(argv)
    try:
        if args.cmd == "compile":
            brand = load_json_file(args.brand)
            tpl = load_json_file(args.template)
            vmap = load_json_file(args.vars) if args.vars else {}
            plan = compile_video_plan(
                brand=brand,
                template_or_brief=tpl,
                provider_id_or_dict=args.provider,
                variables=vmap,
                compliance_profile=args.profile,
                strict_durations=args.strict_durations,
            )
            out_text = dumps_rfc8259(plan)
            if args.out:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(out_text, encoding="utf-8", newline="\n")
            else:
                sys.stdout.write(out_text)
            return 0

        if args.cmd == "audit":
            brief = load_json_file(args.brief)
            prof = load_compliance_profile(args.profile)
            report = audit_brief_compliance(brief, prof, raise_on_violation=True)
            sys.stdout.write(dumps_rfc8259(report))
            return 0

        if args.cmd == "list-vars":
            tpl = load_json_file(args.template)
            sys.stdout.write(dumps_rfc8259({"template": str(args.template), "variables": list_template_variables(tpl)}))
            return 0

    except EngineError as exc:
        sys.stderr.write(f"[ERROR] {exc}\n")
        return exc.exit_code

    parser.print_help()
    return 1
# --- v0.2.0 prompt_hygiene wrapper ---
def _sanitize_compiled_plan_v020(plan: dict) -> dict:
    from tools.prompt_hygiene import clean_video_prompt
    clips = plan.get("clips")
    if isinstance(clips, list):
        for clip in clips:
            if not isinstance(clip, dict):
                continue
            for key in ("prompt", "compiled_prompt", "prompt_text", "final_prompt", "positive_prompt"):
                val = clip.get(key)
                if isinstance(val, str) and val.strip():
                    clip[key] = clean_video_prompt(val)
            for nested_key in ("provider_payload", "payload", "input", "request"):
                nested = clip.get(nested_key)
                if isinstance(nested, dict):
                    if isinstance(nested.get("prompt"), str) and nested["prompt"].strip():
                        nested["prompt"] = clean_video_prompt(nested["prompt"])
                    inner = nested.get("input")
                    if isinstance(inner, dict) and isinstance(inner.get("prompt"), str) and inner["prompt"].strip():
                        inner["prompt"] = clean_video_prompt(inner["prompt"])
    return plan


_orig_compile_video_plan_v020 = compile_video_plan


def compile_video_plan(*args, **kwargs):  # type: ignore[no-redef]
    plan = _orig_compile_video_plan_v020(*args, **kwargs)
    if isinstance(plan, dict):
        return _sanitize_compiled_plan_v020(plan)
    return plan


if __name__ == "__main__":
    raise SystemExit(main())
