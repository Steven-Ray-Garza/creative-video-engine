---
name: brand-architect
description: Build, audit, and lock a reusable MASTER_BRAND_TEMPLATE_V1 JSON brand config with strict Draft 2020-12 hex color, lighting, camera, audio, and forbidden-element rules across all video models.
---

# Brand Architect

Create the canonical brand foundation once and reuse it across Veo 3.1, Kling 3.0, Seedance 2.0, and Gemini Omni renders.

## Workflow
1. Copy `core/master_brand.template.json`.
2. Populate `brand_identity` (4 strict `#RRGGBB` hex colors, personality traits, voice characteristics, `forbidden_elements`), `visual_signature` (`WARM`/`COOL`/`NEUTRAL` color temperature, `HIGH`/`MEDIUM`/`LOW` negative space), `audio_signature`, and `camera_signature`.
3. Validate via `validate_video_json` or `python scripts/validate.py` against `schemas/master_brand.schema.json`.
4. Confirm zero `{{...}}` placeholders remain before compiling campaigns.
