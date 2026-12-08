# Creative Video Engine (`creative-video-engine`)

Model-agnostic, open-source video prompt compiler, provider capability registry, compliance auditor, and multi-provider adapter suite.

## Core Design

1. **Canonical Brief (Source of Truth):** Provider-neutral JSON validated against Draft 2020-12 schemas (`schemas/canonical_brief.schema.json`), paired with reusable brand configs (`core/master_brand.template.json`) and 7 scene patterns (`templates/01_*.json`–`07_*.json`).
2. **Per-Model Capability Registry (`providers/`):** Explicit capabilities, conditional rules, and verification status for `veo-3.1` (`verified`), `kling-3.0` (`aggregator_verified`), `seedance-2.0` (`aggregator_verified`), and `gemini-omni` (`unverified`).
3. **Deterministic Planner (`tools/planner.py`):** Snaps or splits shots strictly into allowed durations and conditional rules (e.g., `veo-3.1` at `1080p`/`4K` forces `8s` clips), rebases overlays per clip to `0.0s`, and isolates shot-level `vo_line` without duplicating scripts.
4. **Five-Part Prompt Renderer (`tools/renderers.py`):** Compiles `[Cinematography] + [Subject] + [Action] + [Context] + [Style & Ambiance]` plus audio cues, converting `forbidden_elements` into positive exclusion guidance when `supports_negative_prompt` is false.
5. **Data-Driven Compliance (`profiles/tiktok_shop.json`):** Exits `4` on synthetic voice, fabricated testimonials (`02`), missing `real_footage`, missing AI disclosure, or unsubstantiated AI before/after or compatibility claims.
6. **Optional Dry-Run Adapters (`adapters/`):** `kie_adapter.py` (unified `createTask`/`recordInfo`, backoff, 20 req/10s guard, 14-day media warning), `higgsfield_adapter.py` (submit/status/cancel/delete), and `manual_handoff.py` (`gemini-omni` & `nych.ai`).
7. **FastMCP Server (`tools/mcp_server.py`):** Exposes `compile_video_plan`, `validate_video_json`, and `audit_compliance`.

## 60-Second Demo Walkthrough

See [`docs/DEMO_WALKTHROUGH.md`](docs/DEMO_WALKTHROUGH.md) for the step-by-step walkthrough (pre-render exit code `4` compliance block -> multi-provider compilation -> dry-run adapter dispatch), or run it live in Windows PowerShell 5.1:

```powershell
powershell -ExecutionPolicy Bypass -File .\examples\demo_walkthrough.ps1
```

## Quick Start (Windows PowerShell 5.1)

```powershell
python scripts/validate.py
python tools/compiler.py compile --brand examples/sample_brand.json --template templates/06_problem_solution_narrative.json --vars examples/sample_vars_06_narrative.json --provider veo-3.1 --profile tiktok_shop --out out/veo31_plan.json
```

## Community & Governance

- Contributing guidelines: [`CONTRIBUTING.md`](CONTRIBUTING.md)
- Code of Conduct: [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md)
- Security & private disclosure: [`SECURITY.md`](SECURITY.md)
- Windows PowerShell 5.1 SOP: [`POWERSHELL_SOP.md`](POWERSHELL_SOP.md)
- Issue & PR guardrails: `.github/PULL_REQUEST_TEMPLATE.md`, `.github/ISSUE_TEMPLATE/`, and `.github/dependabot.yml`
