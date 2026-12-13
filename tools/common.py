"""Zero-dependency shared helpers, strict RFC-8259 JSON, and exception hierarchy."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

COMPILER_VERSION = "2.0.0"
REPO_ROOT = Path(__file__).resolve().parent.parent
PROVIDERS_DIR = REPO_ROOT / "providers"
PROFILES_DIR = REPO_ROOT / "profiles"
TEMPLATES_DIR = REPO_ROOT / "templates"
SCHEMAS_DIR = REPO_ROOT / "schemas"

VAR_PATTERN = re.compile(r"\{\{([^{}]+)\}\}")
HEX_COLOR_PATTERN = re.compile(r"^#[0-9A-Fa-f]{6}$")
SAFE_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")


class EngineError(Exception):
    """Base error for creative-video-engine."""
    exit_code: int = 1


class UnresolvedVariableError(EngineError):
    """Raised when any {{VARIABLE}} placeholder survives compilation."""
    exit_code: int = 2

    def __init__(self, missing: list[tuple[str, str]]) -> None:
        self.missing = missing
        details = "; ".join(f"{path}: {{{{{name}}}}}" for path, name in missing)
        super().__init__(f"Unresolved template variable(s): {details}")


class ProviderConstraintError(EngineError):
    """Raised when a brief violates a provider's capabilities or conditional rules."""
    exit_code: int = 3


class ComplianceViolationError(EngineError):
    """Raised when a brief violates a data-driven compliance profile."""
    exit_code: int = 4

    def __init__(self, profile_id: str, violations: list[str]) -> None:
        self.profile_id = profile_id
        self.violations = violations
        joined = "; ".join(violations)
        super().__init__(f"Compliance profile '{profile_id}' violation(s): {joined}")


def dumps_rfc8259(obj: Any, indent: int = 2) -> str:
    """Serialize strictly to RFC-8259 JSON (rejecting NaN / Infinity)."""
    try:
        return json.dumps(obj, indent=indent, ensure_ascii=False, allow_nan=False) + "\n"
    except (TypeError, ValueError) as exc:
        raise ProviderConstraintError(f"RFC-8259 JSON serialization failed: {exc}") from exc


def loads_rfc8259(raw: str) -> Any:
    """Parse strictly as RFC-8259 JSON (rejecting NaN / Infinity)."""

    def _reject(token: str) -> Any:
        raise ProviderConstraintError(f"Non-RFC-8259 JSON constant rejected: {token}")

    try:
        return json.loads(raw, parse_constant=_reject)
    except json.JSONDecodeError as exc:
        raise ProviderConstraintError(f"Invalid RFC-8259 JSON: {exc}") from exc


def load_json_file(path: Path) -> Any:
    return loads_rfc8259(path.read_text(encoding="utf-8"))


def resolve_confined_json_path(
    base_dir: Path,
    item_id: str,
    label: str,
    *,
    suffix: str = ".json",
) -> Path:
    """Validate an allowlisted ID and resolve strictly inside base_dir (blocks path traversal)."""
    if not isinstance(item_id, str) or not item_id.strip():
        raise ProviderConstraintError(f"Invalid {label}: expected a non-empty identifier.")
    raw = item_id.strip()
    if "/" in raw or "\\" in raw or ".." in raw or "\x00" in raw:
        raise ProviderConstraintError(f"Blocked invalid {label} containing path traversal characters: {item_id!r}")
    stem = raw.removesuffix(suffix)
    if not stem or not SAFE_ID_PATTERN.match(stem):
        raise ProviderConstraintError(
            f"Invalid {label} {item_id!r}: allowed characters are [A-Za-z0-9._-]."
        )
    base_resolved = base_dir.resolve()
    candidate = (base_resolved / f"{stem}{suffix}").resolve()
    if not candidate.is_relative_to(base_resolved):
        raise ProviderConstraintError(f"Blocked path traversal for {label}: {item_id!r}")
    return candidate


def find_unresolved_variables(obj: Any, prefix: str = "$") -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    if isinstance(obj, str):
        for m in VAR_PATTERN.finditer(obj):
            found.append((prefix, m.group(1)))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                for m in VAR_PATTERN.finditer(k):
                    found.append((f"{prefix}.<key:{k}>", m.group(1)))
            found.extend(find_unresolved_variables(v, f"{prefix}.{k}"))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            found.extend(find_unresolved_variables(item, f"{prefix}[{idx}]"))
    return found


def list_template_variables(template_data: Any) -> list[str]:
    return sorted({name for _, name in find_unresolved_variables(template_data)})


def validate_brand_config(brand: dict[str, Any]) -> None:
    if not isinstance(brand, dict):
        raise ProviderConstraintError("Brand config must be a JSON object.")
    unresolved = find_unresolved_variables(brand)
    if unresolved:
        raise UnresolvedVariableError(unresolved)
    for req in (
        "template_id", "template_type", "brand_identity",
        "visual_signature", "audio_signature", "camera_signature",
    ):
        if req not in brand:
            raise ProviderConstraintError(f"Brand config missing required key: {req}")
    palette = brand["brand_identity"].get("color_palette", {})
    for slot in ("primary", "secondary", "accent", "neutral"):
        val = palette.get(slot, "")
        if not isinstance(val, str) or not HEX_COLOR_PATTERN.match(val):
            raise ProviderConstraintError(f"Brand color_palette.{slot} invalid hex color: {val!r}")


def extract_brand_defaults(brand: dict[str, Any]) -> dict[str, str]:
    bi = brand["brand_identity"]
    vs = brand["visual_signature"]
    pal = bi["color_palette"]
    name = str(bi["brand_name"])
    return {
        "YOUR_BRAND_NAME": name,
        "BRAND_NAME": name,
        "COMPANY_NAME": name,
        "BRAND_ACCENT_COLOR": str(pal["accent"]),
        "BRAND_COLOR": str(pal["primary"]),
        "BRAND_COLORS": f"{pal['primary']}, {pal['secondary']}, {pal['accent']}, {pal['neutral']}",
        "BRAND_STYLE": f"{bi['mood_signature']} ({pal['primary']} / {pal['accent']})",
        "LIGHTING_TYPE": str(vs["lighting_signature"]["type"]),
        "COLOR": str(pal["accent"]),
    }


def resolve_variables(obj: Any, lookup: dict[str, Any]) -> Any:
    if isinstance(obj, str):
        def _sub(match: re.Match[str]) -> str:
            key = match.group(1)
            if key in lookup:
                return str(lookup[key])
            return match.group(0)
        resolved = VAR_PATTERN.sub(_sub, obj)
        return re.sub(r"##([0-9A-Fa-f]{6})\b", r"#\1", resolved)
    if isinstance(obj, list):
        return [resolve_variables(x, lookup) for x in obj]
    if isinstance(obj, dict):
        return {
            (resolve_variables(k, lookup) if isinstance(k, str) else k): resolve_variables(v, lookup)
            for k, v in obj.items()
        }
    return obj


def load_template_by_id(template_id: str) -> dict[str, Any]:
    """Load a canonical template strictly by allowlisted ID inside TEMPLATES_DIR."""
    candidate = resolve_confined_json_path(TEMPLATES_DIR, template_id, "template_id")
    if not candidate.is_file():
        avail = [x.stem for x in sorted(TEMPLATES_DIR.glob("*.json"))]
        raise ProviderConstraintError(f"Unknown template_id {template_id!r}. Available: {avail}")
    data = load_json_file(candidate)
    if not isinstance(data, dict) or not isinstance(data.get("template_id"), str):
        raise ProviderConstraintError(f"Invalid template artifact at {candidate.name}.")
    return data


def resolve_schema_path(schema_name: str) -> Path:
    """Resolve a schema filename strictly inside SCHEMAS_DIR."""
    if not isinstance(schema_name, str) or not schema_name.strip():
        raise ProviderConstraintError("Invalid schema_name: expected a non-empty identifier.")
    raw = schema_name.strip()
    if raw.endswith(".schema.json"):
        base_id, suffix = raw[: -len(".schema.json")], ".schema.json"
    elif raw.endswith(".json"):
        base_id, suffix = raw[: -len(".json")], ".json"
    else:
        base_id, suffix = raw, ".schema.json"
    return resolve_confined_json_path(SCHEMAS_DIR, base_id, "schema_name", suffix=suffix)


def load_provider(
    provider_id_or_path: str | Path,
    *,
    allow_file_path: bool = False,
) -> dict[str, Any]:
    if allow_file_path:
        p = Path(provider_id_or_path)
        if p.is_file():
            data = load_json_file(p)
            if not isinstance(data, dict) or not isinstance(data.get("provider_id"), str):
                raise ProviderConstraintError(f"File {p} is not a valid provider specification.")
            return data
    candidate = resolve_confined_json_path(PROVIDERS_DIR, str(provider_id_or_path), "provider_id")
    if not candidate.is_file():
        avail = [x.stem for x in sorted(PROVIDERS_DIR.glob("*.json"))]
        raise ProviderConstraintError(f"Unknown provider {provider_id_or_path!r}. Available: {avail}")
    data = load_json_file(candidate)
    if not isinstance(data, dict) or not isinstance(data.get("provider_id"), str):
        raise ProviderConstraintError(f"Provider file {candidate.name} is missing 'provider_id'.")
    return data


def load_compliance_profile(
    profile_id_or_path: str | Path,
    *,
    allow_file_path: bool = False,
) -> dict[str, Any]:
    if allow_file_path:
        p = Path(profile_id_or_path)
        if p.is_file():
            data = load_json_file(p)
            if not isinstance(data, dict) or not isinstance(data.get("profile_id"), str) or not data["profile_id"].strip():
                raise ProviderConstraintError(f"File {p} is not a valid compliance profile (missing 'profile_id').")
            return data
    candidate = resolve_confined_json_path(PROFILES_DIR, str(profile_id_or_path), "compliance_profile")
    if not candidate.is_file():
        avail = [x.stem for x in sorted(PROFILES_DIR.glob("*.json"))]
        raise ProviderConstraintError(f"Unknown compliance profile {profile_id_or_path!r}. Available: {avail}")
    data = load_json_file(candidate)
    if not isinstance(data, dict) or not isinstance(data.get("profile_id"), str) or not data["profile_id"].strip():
        raise ProviderConstraintError(f"Compliance profile {candidate.name} is missing 'profile_id'.")
    return data
