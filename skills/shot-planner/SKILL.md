---
name: shot-planner
description: Decompose multi-scene creative briefs into provider-compliant clip plans that enforce per-model duration rules, conditional constraints, rebased per-clip overlays, and isolated shot-level voice-over lines.
---

# Shot Planner

Transform provider-neutral canonical briefs (`templates/04_*.json` through `07_*.json`) into deterministic clip schedules tailored to any registered model in `providers/`.

## Workflow
1. Select the target provider from `providers/<id>.json` (`veo-3.1`, `kling-3.0`, `seedance-2.0`, `gemini-omni`).
2. Check conditional rules (e.g., on `veo-3.1`, `1080p`/`4K`, reference images, and video extension force `8s` clip durations; extension also forces `720p`).
3. Ensure every shot explicitly defines `source_type` (`ai_generated` vs `real_footage`), `audio_intent`, shot-local `vo_line`, `overlays[]`, and `claims[]`.
4. Run `python tools/compiler.py compile --brand ... --template ... --provider ...` and inspect rebased overlay timestamps and continuity bridges.
