## Summary

<!-- Briefly describe what this PR changes and why. -->

## Category

- [ ] Bug fix
- [ ] New provider capability spec (`providers/<id>.json`)
- [ ] New or updated compliance profile (`profiles/<id>.json`)
- [ ] Compiler / planner / renderer / MCP server enhancement (`tools/`)
- [ ] Optional execution adapter update (`adapters/`)
- [ ] Agent skill or documentation update (`skills/`, `docs/`, `README.md`)

## Engineering & Compliance Checklist

- [ ] **Zero-Network Core Preserved:** No third-party imports or outbound network calls added under `core/` or `tools/` (outside optional MCP/schema handling).
- [ ] **No Undocumented Provider Parameters:** Any new or edited `providers/<id>.json` includes `source_url`, `last_verified`, accurate `status` (`verified`, `aggregator_verified`, or `unverified`), and explicitly marks unknown capabilities as `"unverified"`.
- [ ] **Dry-Run Default Maintained:** Any changes in `adapters/` default to `--dry-run` with zero network I/O and read API keys exclusively from environment variables.
- [ ] **Derived Artifacts Synchronized:** Ran `python scripts/build_adapters.py` and verified zero drift with `python scripts/build_adapters.py --check`.
- [ ] **All Verification Gates Passed:** Ran `python scripts/validate.py` locally and confirmed exit code `0`.
- [ ] **Line Endings & Hygiene:** All files are UTF-8 without BOM, LF (`\n`) line endings, with zero secrets or hardcoded local user paths.

## AI-Assisted Contribution Disclosure

- [ ] This PR was authored or substantially assisted by an AI coding agent, and I have personally reviewed the diff and executed `python scripts/validate.py`.

## Verification Output

```text
<!-- Paste the passing output of `python scripts/validate.py` here -->
```
