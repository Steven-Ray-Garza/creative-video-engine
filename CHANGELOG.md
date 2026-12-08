# Changelog

All notable changes to `creative-video-engine` are documented in this file.

## [2.0.0] - 2026-12-08
### Added
- Provider-neutral Canonical Brief schema (`schemas/canonical_brief.schema.json`) and Compiled Render Plan schema (`schemas/compiled_render_plan.schema.json`) in Draft 2020-12.
- Per-model capability registry (`providers/veo-3.1.json`, `kling-3.0.json`, `seedance-2.0.json`, `gemini-omni.json`) with conditional duration/resolution rules.
- Shot planner (`tools/planner.py`) enforcing discrete/range durations, conditional rules, per-clip overlay rebasing, and per-shot VO isolation.
- Five-part prompt renderer (`tools/renderers.py`) with automatic positive exclusion phrasing when `supports_negative_prompt` is false or unverified.
- Data-driven compliance engine (`tools/compliance.py`, `profiles/tiktok_shop.json`) exiting `4` on violations.
- Optional dry-run-first adapters (`adapters/kie_adapter.py`, `adapters/higgsfield_adapter.py`, `adapters/manual_handoff.py`).
- Hardened FastMCP server (`tools/mcp_server.py`) safe for 20 KB+ inline JSON payloads.
- Five `agentskills.io`-compliant skills (`brand-architect`, `shot-planner`, `hook-generator`, `compliance-auditor`, `review-miner`).
- Deterministic root `AGENTS.md` + `dist/` builder (`scripts/build_adapters.py`) and unified test gate (`scripts/validate.py`).
