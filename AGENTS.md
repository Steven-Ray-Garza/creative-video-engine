# AGENTS.md — Creative Video Engine (Auto-Generated)

> Generated deterministically by `scripts/build_adapters.py`. Do not edit by hand.

## Entry Points

- Intent & Provider Router: `core/router.md`
- Technical & Compliance Guardrails: `core/guardrails.md`
- Master Brand Template: `core/master_brand.template.json`
- Compiler CLI: `python tools/compiler.py --help`
- FastMCP Server: `python tools/mcp_server.py`
- Unified Validation Suite: `python scripts/validate.py`

## Registered Agent Skills (`agentskills.io`)

- **`brand-architect`** (`skills/brand-architect/SKILL.md`): Build, audit, and lock a reusable MASTER_BRAND_TEMPLATE_V1 JSON brand config with strict Draft 2020-12 hex color, lighting, camera, audio, and forbidden-element rules across all video models.
- **`compliance-auditor`** (`skills/compliance-auditor/SKILL.md`): Audit canonical video briefs against data-driven commerce compliance profiles such as TikTok Shop to block synthetic voice, fabricated testimonials, missing real footage, and unsubstantiated AI claims.
- **`hook-generator`** (`skills/hook-generator/SKILL.md`): Rapidly compile scroll-stopping short-form video hooks (Templates 01 and 03) into five-part provider-native prompts with positive exclusion phrasing and strict aspect-ratio locks.
- **`review-miner`** (`skills/review-miner/SKILL.md`): Synthesize 1-3 star and 4-5 star customer reviews into structured pain points, defect and return risks, 5 original hooks written in fresh wording, buyer objections, and claims to avoid with zero verbatim copying.
- **`shot-planner`** (`skills/shot-planner/SKILL.md`): Decompose multi-scene creative briefs into provider-compliant clip plans that enforce per-model duration rules, conditional constraints, rebased per-clip overlays, and isolated shot-level voice-over lines.

## Provider Capability Registry

| Provider | Status | Durations | Aspect Ratios | Resolutions | Negative Prompt |
| --- | --- | --- | --- | --- | --- |
| `gemini-omni` | `unverified` | `{'min_s': 4, 'max_s': 10}` | `16:9, 9:16` | `720p, 1080p, 4K` | `unverified` |
| `kling-3.0` | `aggregator_verified` | `{'min_s': 3, 'max_s': 15}` | `16:9, 9:16, 1:1` | `720p, 1080p` | `True` |
| `seedance-2.0` | `aggregator_verified` | `{'min_s': 4, 'max_s': 15}` | `21:9, 16:9, 4:3, 1:1, 3:4, 9:16` | `480p, 720p, 1080p, 4K` | `unverified` |
| `veo-3.1` | `verified` | `[4, 6, 8]` | `16:9, 9:16` | `720p, 1080p, 4K` | `False` |

## Canonical Templates

| Template | `prompt_type` | Shots | Nominal Duration |
| --- | --- | --- | --- |
| `templates/01_problem_agitation_hook.json` | `problem_agitation_hook` | 1 | 6.0s |
| `templates/02_customer_testimonial.json` | `customer_testimonial` | 1 | 8.0s |
| `templates/03_social_media_hook.json` | `social_media_hook` | 1 | 4.0s |
| `templates/04_cinematic_product_reveal.json` | `cinematic_product_reveal` | 2 | 12.0s |
| `templates/05_brand_origin_story.json` | `brand_origin_story` | 3 | 16.0s |
| `templates/06_problem_solution_narrative.json` | `problem_solution_narrative` | 5 | 30.0s |
| `templates/07_educational_explainer.json` | `educational_explainer` | 7 | 64.0s |
