---
name: review-miner
description: Synthesize 1-3 star and 4-5 star customer reviews into structured pain points, defect and return risks, 5 original hooks written in fresh wording, buyer objections, and claims to avoid with zero verbatim copying.
---

# Review Miner

Convert raw customer feedback across 1–3 star and 4–5 star reviews into compliant creative intelligence for `creative-video-engine` briefs.

## Hard Rules
1. **Zero Verbatim Copying:** Never copy, quote verbatim, or lightly paraphrase review sentences into hooks, overlays, or `vo_line` fields. Synthesize underlying patterns in completely original wording.
2. **Evidence-Grounded Claims Only:** Flag any recurring defect, sizing mismatch, or unverified medical/efficacy claim in `claims_to_avoid` so downstream briefs never trigger compliance failures.

## Required Output Structure
1. **Pain Points (from 1–3 star & 4–5 star contrast):** Concrete functional frustrations buyers wanted solved.
2. **Defect & Return Risks (from 1–3 star reviews):** Recurring failure modes, packaging/leak issues, or mismatched expectations to address transparently with `real_footage`.
3. **5 Original Hooks (Own Words):** Five net-new scroll-stopping opening concepts (under 12 words each) mapped to `templates/01_problem_agitation_hook.json` or `templates/03_social_media_hook.json`.
4. **Top Buyer Objections:** Skepticism points to resolve via real product demonstration (`source_type: "real_footage"`).
5. **Claims to Avoid:** Any before/after exaggerations, universal compatibility promises, or unverified metrics excluded under `profiles/tiktok_shop.json`.
