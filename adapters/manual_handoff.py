#!/usr/bin/env python3
"""Zero-network manual handoff exporter for gemini-omni (direct) and nych.ai web workflows."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.common import dumps_rfc8259, load_json_file

SUPPORTED_TARGETS = ("gemini-omni", "nych.ai")


def export_handoff_bundle(plan: dict[str, Any], target_ui: str = "gemini-omni") -> dict[str, Any]:
    if target_ui not in SUPPORTED_TARGETS:
        raise ValueError(f"Unsupported manual handoff target {target_ui!r}. Supported: {SUPPORTED_TARGETS}")

    cards: list[dict[str, Any]] = []
    for clip in plan.get("clips", []):
        if clip.get("source_type") != "ai_generated":
            cards.append({
                "clip_id": clip["clip_id"],
                "action": "INSERT_REAL_FOOTAGE",
                "duration_s": clip["duration_s"],
                "vo_line": clip["vo_line"],
                "overlays": clip["overlays"],
            })
            continue
        cards.append({
            "clip_id": clip["clip_id"],
            "target_ui": target_ui,
            "copy_paste_prompt": clip["rendered_prompt"],
            "ui_settings": {
                "aspect_ratio": clip["api_parameters"].get("aspect_ratio"),
                "resolution": clip["api_parameters"].get("resolution"),
                "duration_s": clip["duration_s"],
            },
            "handoff_strategy": clip["continuity_bridge"]["handoff_strategy"],
            "previous_clip_id": clip["continuity_bridge"]["previous_clip_id"],
            "vo_line": clip["vo_line"],
            "overlays": clip["overlays"],
        })

    return {
        "adapter": "manual_handoff",
        "mode": "dry_run_offline",
        "target_ui": target_ui,
        "provider_id": plan["provider_id"],
        "template_id": plan["template_id"],
        "disclosure": plan["disclosure"],
        "clip_count": len(cards),
        "cards": cards,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export clean manual handoff bundle for gemini-omni or nych.ai")
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--target", default="gemini-omni", choices=list(SUPPORTED_TARGETS))
    parser.add_argument("--dry-run", action="store_true", default=True)
    parser.add_argument("--out", required=False, type=Path)
    args = parser.parse_args(argv)

    plan = load_json_file(args.plan)
    bundle = export_handoff_bundle(plan, target_ui=args.target)
    rendered = dumps_rfc8259(bundle)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered, encoding="utf-8", newline="\n")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
