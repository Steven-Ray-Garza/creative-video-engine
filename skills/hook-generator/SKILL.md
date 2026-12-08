---
name: hook-generator
description: Rapidly compile scroll-stopping short-form video hooks (Templates 01 and 03) into five-part provider-native prompts with positive exclusion phrasing and strict aspect-ratio locks.
---

# Hook Generator

Produce high-velocity A/B hook variants for vertical (`9:16`) and widescreen (`16:9`) placements without drifting from brand specs.

## Workflow
1. Inspect template variables with `python tools/compiler.py list-vars --template templates/01_problem_agitation_hook.json`.
2. Pair problem agitation (`01`) or quick-hit pattern interrupts (`03`) with original audience angles (or outputs from `skills/review-miner/SKILL.md`).
3. Compile for your target model; verify that providers with `supports_negative_prompt: false` convert `forbidden_elements` into positive visual-discipline phrasing.
4. Generate 3–5 angle variations while holding `master_brand_id` constant.
