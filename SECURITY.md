# Security Policy

## Supported Versions

| Version | Supported |
| --- | --- |
| 2.x | Yes |

## Security Boundaries

1. **Zero-Network Core:** `core/`, `templates/`, `schemas/`, `providers/`, `profiles/`, and `tools/` perform zero network I/O and rely exclusively on the Python standard library for compilation.
2. **Dry-Run Adapter Default:** All files under `adapters/` default to `--dry-run`. Outbound HTTPS calls require explicit `--live` and read credentials exclusively from environment variables (`KIE_API_KEY`, `HIGGSFIELD_API_KEY`). Never hardcode keys in repository files.
3. **Strict RFC-8259 JSON & Secret Hygiene:** `scripts/validate.py` rejects `NaN`/`Infinity`, forbidden extensions (`.env`, `.pem`, `.key`), secret patterns, and hardcoded local user paths.
4. **Honest Commercial Content:** Use `profiles/tiktok_shop.json` to block fabricated testimonials, synthetic voice impersonations, and unsubstantiated AI before/after claims.

## Reporting a Vulnerability

Report security issues privately to the repository maintainers with reproduction details and affected paths. Do not disclose active vulnerabilities in public issues.
