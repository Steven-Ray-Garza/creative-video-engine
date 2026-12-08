# Contributing to `creative-video-engine`

## Contribution Rules

1. **No Undocumented Provider Parameters:** When adding or updating `providers/<id>.json`, attach a `source_url`, `last_verified` date, and accurate `status` (`verified`, `aggregator_verified`, or `unverified`). Mark unknown fields explicitly as `"unverified"`.
2. **Keep Core Zero-Dependency & Zero-Network:** Do not add third-party imports or HTTP clients inside `tools/common.py`, `tools/compliance.py`, `tools/planner.py`, `tools/renderers.py`, or `tools/compiler.py`.
3. **Sync Derived Artifacts:** After modifying templates, providers, profiles, or skills, run:
   ```powershell
   python scripts/build_adapters.py
   python scripts/validate.py
   ```
4. **Follow `agentskills.io` Spec:** Every skill folder under `skills/<name>/SKILL.md` must match its YAML frontmatter `name` (1–64 lowercase alphanumeric/hyphen chars).
