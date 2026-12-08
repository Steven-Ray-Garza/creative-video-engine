# 60-Second End-to-End Demo Walkthrough

This walkthrough demonstrates the core value of `creative-video-engine` in under one minute: **catching compliance and provider errors before a single render credit is burned**, compiling one canonical brief across multiple video models, and generating zero-network dry-run payloads for external APIs or manual web handoffs.

## Run the Automated Demo (Windows PowerShell 5.1)

From the repository root, execute:

```powershell
powershell -ExecutionPolicy Bypass -File .\examples\demo_walkthrough.ps1
```

Or step through each stage manually below.

---

## Step 1: Catch a Non-Compliant Ad Before Rendering (Exit Code `4`)

Suppose someone tries to compile `templates/02_customer_testimonial.json` (a synthetic AI testimonial re-enactment with `synthetic_vo` and unverified metrics) for **TikTok Shop**:

```powershell
python tools/compiler.py compile --brand examples/sample_brand.json --template templates/02_customer_testimonial.json --provider veo-3.1 --profile tiktok_shop
```

* If variables are missing, the compiler fails loudly with **exit code `2`** (`UnresolvedVariableError`).
* Once resolved, auditing a synthetic testimonial or AI before/after claim against `profiles/tiktok_shop.json` fails loudly with **exit code `4`** (`ComplianceViolationError`)—preventing wasted render credits and account flags.

---

## Step 2: Compile One Compliant Brief Across Two Models (`veo-3.1` & `kling-3.0`)

Now compile `templates/06_problem_solution_narrative.json` (which mixes AI illustrative hooks with `real_footage` product demos, external human VO, evidence references, and explicit AI disclosure) using the same brand and variables:

**Target A — Google Veo 3.1 (`1080p` forces `8s` AI clips, positive exclusion phrasing, zero `negative_prompt` parameter):**

```powershell
python tools/compiler.py compile --brand examples/sample_brand.json --template templates/06_problem_solution_narrative.json --vars examples/sample_vars_06_narrative.json --provider veo-3.1 --profile tiktok_shop --out out/demo_veo31.json
```

**Target B — Kling 3.0 (native `3-15s` range preserves shot durations cleanly and emits `negative_prompt`):**

```powershell
python tools/compiler.py compile --brand examples/sample_brand.json --template templates/06_problem_solution_narrative.json --vars examples/sample_vars_06_narrative.json --provider kling-3.0 --profile tiktok_shop --out out/demo_kling30.json
```

Inspect what changed automatically between the two outputs:
- Every AI clip receives a structured five-part prompt (`[Cinematography]`, `[Subject]`, `[Action]`, `[Context]`, `[Style & Ambiance]`, `[Audio]`).
- Each clip carries **only its own shot-level `vo_line`** (never duplicating the full script across clips).
- `real_footage` segments (`act_03_solution`, `act_04_transformation`) are cleanly separated from AI API render queues.

---

## Step 3: Dry-Run Multi-Provider Dispatch (Zero Network Calls)

Generate ready-to-inspect request payloads without spending credits or making outbound HTTP calls:

```powershell
python adapters/kie_adapter.py --plan out/demo_veo31.json --dry-run
python adapters/higgsfield_adapter.py --action submit --plan out/demo_kling30.json --dry-run
python adapters/manual_handoff.py --plan out/demo_veo31.json --target gemini-omni --out out/demo_manual_handoff.json
```

---

## 60-Second Screen Recording Beat Sheet (For README GIF / Launch Video)

1. **0:00–0:15 (The Trap):** Run `examples/demo_walkthrough.ps1` and highlight the red `exit 4` compliance block catching a synthetic testimonial / AI before-after claim before rendering.
2. **0:15–0:35 (One Brief -> Two Models):** Show the `veo-3.1` vs `kling-3.0` summary table printed by the script (exact clip counts, `8s` conditional snapping on `veo-3.1`, positive exclusion phrasing vs `negative_prompt`).
3. **0:35–0:50 (Zero-Markup Dry-Run Dispatch):** Show the prepared `kie_adapter.py` payload (`model: "veo-3-1"`, 20 req/10s rate guard, 14-day media warning) and `manual_handoff.py` copy-paste cards.
4. **0:50–1:00 (Confidence Close):** Run `python scripts/validate.py` showing all 9 gates green (`exit code 0`).
