#!/usr/bin/env python3
"""FastMCP Server for creative-video-engine.

Exposes three deterministic MCP tools:
  - compile_video_plan
  - validate_video_json
  - audit_compliance
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import compiler as cve_compiler
from tools.common import (
    EngineError,
    ProviderConstraintError,
    SCHEMAS_DIR,
    TEMPLATES_DIR,
    dumps_rfc8259,
    find_unresolved_variables,
    load_compliance_profile,
    load_json_file,
    loads_rfc8259,
    validate_brand_config,
)
from tools.compliance import audit_brief_compliance

try:
    from jsonschema import Draft202012Validator
except ImportError:
    Draft202012Validator = None  # type: ignore[assignment]

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:
    FastMCP = None  # type: ignore[assignment]


def _coerce_json_dict(value: dict[str, Any] | str, label: str) -> dict[str, Any]:
    """Safely parse a JSON dict from a dict, inline JSON string (any size), or short file path."""
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        raise ProviderConstraintError(f"{label} must be a JSON object or JSON string.")

    stripped = value.strip()
    loaded: Any = None
    if (
        len(stripped) < 260
        and "\n" not in stripped
        and "\r" not in stripped
        and not stripped.startswith(("{", "["))
    ):
        try:
            candidate = Path(stripped)
            if candidate.is_file():
                loaded = load_json_file(candidate)
        except OSError:
            loaded = None

    if loaded is None:
        loaded = loads_rfc8259(value)

    if not isinstance(loaded, dict):
        raise ProviderConstraintError(f"{label} must decode to a JSON object.")
    return loaded


def _resolve_template(ref: dict[str, Any] | str) -> dict[str, Any]:
    if isinstance(ref, dict):
        return ref
    if not isinstance(ref, str):
        raise ProviderConstraintError("template_name_or_json must be a template ID, file path, or JSON string.")

    stripped = ref.strip()
    if stripped.startswith("{"):
        return _coerce_json_dict(stripped, "template")

    if len(stripped) < 260 and "\n" not in stripped and "\r" not in stripped:
        try:
            direct = Path(stripped)
            if direct.is_file():
                return load_json_file(direct)
        except OSError:
            pass

    stem = stripped.removesuffix(".json")
    candidate = TEMPLATES_DIR / f"{stem}.json"
    if candidate.is_file():
        return load_json_file(candidate)

    for tf in sorted(TEMPLATES_DIR.glob("*.json")):
        data = load_json_file(tf)
        if data.get("prompt_type") == stem or data.get("template_id") == stem:
            return data

    avail = [p.stem for p in sorted(TEMPLATES_DIR.glob("*.json"))]
    raise ProviderConstraintError(f"Unknown template {ref!r}. Available: {avail}")


def compile_video_plan_impl(
    brand_config: dict[str, Any] | str,
    template_name_or_json: dict[str, Any] | str,
    provider_id: str = "veo-3.1",
    variables: dict[str, Any] | str | None = None,
    compliance_profile: str | None = None,
    strict_durations: bool = False,
) -> str:
    brand = _coerce_json_dict(brand_config, "brand_config")
    tpl = _resolve_template(template_name_or_json)
    vmap = _coerce_json_dict(variables, "variables") if variables is not None else {}
    plan = cve_compiler.compile_video_plan(
        brand=brand,
        template_or_brief=tpl,
        provider_id_or_dict=provider_id,
        variables=vmap,
        compliance_profile=compliance_profile or None,
        strict_durations=strict_durations,
    )
    return dumps_rfc8259(plan)


def validate_video_json_impl(
    payload: dict[str, Any] | str,
    schema_name: str = "auto",
) -> str:
    errors: list[str] = []
    warnings: list[str] = []
    schema_checked = "none"

    try:
        obj = _coerce_json_dict(payload, "payload")
    except EngineError as exc:
        return dumps_rfc8259({"valid": False, "schema_checked": schema_checked, "errors": [str(exc)], "warnings": warnings})

    unresolved = find_unresolved_variables(obj)
    if unresolved:
        errors.append(f"Unresolved template variable(s): {unresolved}")

    schema_file: Path | None = None
    if schema_name == "auto":
        if "clips" in obj and "compiler_version" in obj:
            schema_file = SCHEMAS_DIR / "compiled_render_plan.schema.json"
        elif obj.get("template_type") == "brand_foundation":
            schema_file = SCHEMAS_DIR / "master_brand.schema.json"
        elif "shots" in obj and "export_specs" in obj:
            schema_file = SCHEMAS_DIR / "canonical_brief.schema.json"
    else:
        fname = schema_name if schema_name.endswith(".json") else f"{schema_name}.schema.json"
        cand = SCHEMAS_DIR / fname
        if cand.is_file():
            schema_file = cand
        else:
            errors.append(f"Schema {schema_name!r} not found.")

    if schema_file is not None and schema_file.is_file():
        schema_checked = schema_file.name
        if Draft202012Validator is not None:
            schema = load_json_file(schema_file)
            for err in sorted(Draft202012Validator(schema).iter_errors(obj), key=lambda e: list(e.absolute_path)):
                loc = ".".join(str(p) for p in err.absolute_path) or "$"
                errors.append(f"[{schema_checked} @ {loc}] {err.message}")
        else:
            warnings.append("jsonschema not installed; skipped Draft 2020-12 validation.")

    if obj.get("template_type") == "brand_foundation":
        try:
            validate_brand_config(obj)
        except EngineError as exc:
            errors.append(str(exc))

    return dumps_rfc8259({
        "valid": len(errors) == 0,
        "schema_checked": schema_checked,
        "errors": errors,
        "warnings": warnings,
    })


def audit_compliance_impl(
    brief: dict[str, Any] | str,
    profile_id: str = "tiktok_shop",
) -> str:
    brief_obj = _coerce_json_dict(brief, "brief")
    prof_obj = load_compliance_profile(profile_id)
    report = audit_brief_compliance(brief_obj, prof_obj, raise_on_violation=False)
    return dumps_rfc8259(report)


mcp = FastMCP("creative-video-engine") if FastMCP is not None else None

if mcp is not None:

    @mcp.tool()
    def compile_video_plan(
        brand_config: str,
        template_name_or_json: str,
        provider_id: str = "veo-3.1",
        variables: str = "{}",
        compliance_profile: str = "",
        strict_durations: bool = False,
    ) -> str:
        """Compile a brand config and canonical template into a provider-specific render plan."""
        return compile_video_plan_impl(
            brand_config=brand_config,
            template_name_or_json=template_name_or_json,
            provider_id=provider_id,
            variables=variables,
            compliance_profile=compliance_profile or None,
            strict_durations=strict_durations,
        )

    @mcp.tool()
    def validate_video_json(payload: str, schema_name: str = "auto") -> str:
        """Validate a brand config, canonical brief, or compiled render plan against Draft 2020-12 schemas."""
        return validate_video_json_impl(payload=payload, schema_name=schema_name)

    @mcp.tool()
    def audit_compliance(brief: str, profile_id: str = "tiktok_shop") -> str:
        """Audit a canonical brief against a data-driven compliance profile (e.g. tiktok_shop)."""
        return audit_compliance_impl(brief=brief, profile_id=profile_id)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Creative Video Engine FastMCP Server")
    parser.add_argument("--check", action="store_true", help="Verify server imports and tool handlers")
    args = parser.parse_args(argv)
    if args.check:
        print("[PASS] tools/mcp_server.py handlers loaded cleanly.")
        return 0
    if mcp is None:
        sys.stderr.write("[ERROR] Optional dependency 'mcp' not installed. Run: python -m pip install -r requirements.txt\n")
        return 1
    mcp.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
