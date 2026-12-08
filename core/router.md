# Creative Video Engine — Model-Agnostic Intent & Provider Router

This router maps business goals, distribution channels, compliance regimes, and target video models to canonical templates in `templates/`, capability specs in `providers/`, compliance profiles in `profiles/`, and skills in `skills/`.

## 1. Workflow Decision Tree

1. **No locked brand config yet?**
   - Use `skills/brand-architect/SKILL.md` to fill `core/master_brand.template.json` and validate against `schemas/master_brand.schema.json`.
2. **Need customer language / hook angles from reviews?**
   - Use `skills/review-miner/SKILL.md` to extract pain points, defect risks, original hooks, and claim exclusions (zero verbatim review copying).
3. **Speed & Volume (short hooks, pattern interrupts, A/B testing)?**
   - Use `skills/hook-generator/SKILL.md` with Templates `01`–`03`.
4. **Multi-Shot Narratives (reveals, origin stories, 30s ads, 75s explainers)?**
   - Use `skills/shot-planner/SKILL.md` with Templates `04`–`07`.
5. **Publishing to TikTok Shop or regulated commerce channels?**
   - Run `skills/compliance-auditor/SKILL.md` with `--profile profiles/tiktok_shop.json` before rendering.

## 2. Canonical Scene Pattern Matrix

| ID | Template | `prompt_type` | Tier | Nominal Runtime | TikTok Shop Eligible |
| --- | --- | --- | --- | --- | --- |
| 01 | `templates/01_problem_agitation_hook.json` | `problem_agitation_hook` | Speed & Volume | 6s | Yes (with real footage + disclosure) |
| 02 | `templates/02_customer_testimonial.json` | `customer_testimonial` | Speed & Volume | 8s | **Blocked** (fabricated testimonials prohibited) |
| 03 | `templates/03_social_media_hook.json` | `social_media_hook` | Speed & Volume | 4s | Yes (with real footage + disclosure) |
| 04 | `templates/04_cinematic_product_reveal.json` | `cinematic_product_reveal` | Quality & Complexity | 12s | Yes (with real footage + disclosure) |
| 05 | `templates/05_brand_origin_story.json` | `brand_origin_story` | Quality & Complexity | 16s | Yes (with real footage + disclosure) |
| 06 | `templates/06_problem_solution_narrative.json` | `problem_solution_narrative` | Advanced Narrative | 30s | Yes (with real footage + evidence + disclosure) |
| 07 | `templates/07_educational_explainer.json` | `educational_explainer` | Advanced Narrative | 64s | Yes (with real footage + disclosure) |

## 3. Provider Selection Guide

| Provider ID | Status | Durations | Aspect Ratios | Resolutions | Negative Prompt | Routing |
| --- | --- | --- | --- | --- | --- | --- |
| `veo-3.1` | `verified` | `[4, 6, 8]` (1080p/4K/refs/ext force `8s`) | `16:9`, `9:16` | `720p`, `1080p`, `4K` | `false` (positive exclusion) | Direct or `adapters/kie_adapter.py` |
| `kling-3.0` | `aggregator_verified` | `3–15s` | `16:9`, `9:16`, `1:1` | `720p`, `1080p` | `true` | `adapters/kie_adapter.py` / `adapters/higgsfield_adapter.py` |
| `seedance-2.0` | `aggregator_verified` | `4–15s` | `21:9`, `16:9`, `4:3`, `1:1`, `3:4`, `9:16` | `480p`, `720p`, `1080p`, `4K` | `unverified` | `adapters/kie_adapter.py` / `adapters/higgsfield_adapter.py` |
| `gemini-omni` | `unverified` | `4–10s` (optional `kie`) | `16:9`, `9:16` | `720p`, `1080p`, `4K` | `unverified` | `adapters/manual_handoff.py` or optional `adapters/kie_adapter.py` |
