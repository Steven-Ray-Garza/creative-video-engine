# Creative Video Engine — Technical & Compliance Guardrails

## 1. Zero-Drift Compiler Invariants

1. **Canonical JSON as Source of Truth:** All briefs conform to `schemas/canonical_brief.schema.json` (Draft 2020-12). Provider-native text prompts and API parameter dicts are derived artifacts produced by `tools/renderers.py`.
2. **Loud Unresolved-Variable Rejection (Exit Code `2`):** Any surviving `{{VARIABLE}}` placeholder anywhere in keys, strings, or nested arrays aborts compilation immediately.
3. **Strict Provider Capability & Conditional Rules (Exit Code `3`):**
   - Aspect ratios, resolutions, and durations are validated strictly against `providers/<id>.json`.
   - On `veo-3.1`, `1080p`, `4K`, `reference_images` (max 3), and `video_extension` force `duration_s = 8`. `video_extension` additionally forces `720p` (`+7s` extension, 2-day media retention).
   - Never invent undocumented API parameters; unknown provider fields remain explicitly `"unverified"`.
4. **Positive Exclusion Phrasing:** When `supports_negative_prompt` is `false` or `"unverified"`, `forbidden_elements` are converted into positive exclusion guidance inside the rendered prompt text rather than emitted as a `negative_prompt` parameter.
5. **Per-Clip Isolation:**
   - Every clip receives only its own shot-level `vo_line` (never a duplicated full script).
   - Every clip's `overlays[]` timestamps are rebased relative to `0.0s` of that clip.
6. **Strict RFC-8259 JSON:** Rejects `NaN` and `Infinity` on both parse and serialize.

## 2. Compliance Enforcement (Exit Code `4`)

When a compliance profile such as `profiles/tiktok_shop.json` is applied:
- Synthetic voice / AI dialogue (`audio_intent == "synthetic_vo"`) is blocked.
- Fabricated testimonials (`02_customer_testimonial`) and invented credentials/metrics are blocked.
- AI-generated `is_before_after: true` product-effect claims and unsubstantiated compatibility claims are blocked unless `source_type == "real_footage"` with a non-empty `evidence_ref`.
- At least one `real_footage` segment and explicit AI-disclosure metadata are required.

## 3. Zero-Network Core Boundary

- `core/`, `templates/`, `schemas/`, `providers/`, `profiles/`, and `tools/` perform **zero outbound network requests** and require only the Python 3.10+ standard library for compilation.
- Optional API adapters live exclusively under `adapters/`, default to `--dry-run`, require explicit `--live` for HTTP calls, and read credentials exclusively from environment variables.
