---
name: compliance-auditor
description: Audit canonical video briefs against data-driven commerce compliance profiles such as TikTok Shop to block synthetic voice, fabricated testimonials, missing real footage, and unsubstantiated AI claims.
---

# Compliance Auditor

Enforce platform and regulatory standards before a single frame is generated.

## Workflow
1. Load the active profile (e.g., `profiles/tiktok_shop.json`).
2. Run `python tools/compiler.py audit --brief <brief.json> --profile tiktok_shop` (exits `4` on any violation).
3. Verify:
   - Zero blocked templates (`02_customer_testimonial`).
   - Zero synthetic voice (`audio_intent` strictly in `none`, `music`, `sfx`, `human_vo_external`).
   - At least one `real_footage` segment and explicit `disclosure.ai_generated_disclosure: true`.
   - Zero AI-generated `is_before_after: true` claims or unsubstantiated compatibility claims lacking `real_footage` + `evidence_ref`.
