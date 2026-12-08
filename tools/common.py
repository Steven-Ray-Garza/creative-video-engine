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


def load_provider(provider_id_or_path: str | Path) -> dict[str, Any]:
    p = Path(provider_id_or_path)
    if p.is_file():
        return load_json_file(p)
    stem = str(provider_id_or_path).removesuffix(".json")
    candidate = PROVIDERS_DIR / f"{stem}.json"
    if not candidate.is_file():
        avail = [x.stem for x in sorted(PROVIDERS_DIR.glob("*.json"))]
        raise ProviderConstraintError(f"Unknown provider {provider_id_or_path!r}. Available: {avail}")
    return load_json_file(candidate)


def load_compliance_profile(profile_id_or_path: str | Path) -> dict[str, Any]:
    p = Path(profile_id_or_path)
    if p.is_file():
        return load_json_file(p)
    stem = str(profile_id_or_path).removesuffix(".json")
    candidate = PROFILES_DIR / f"{stem}.json"
    if not candidate.is_file():
        avail = [x.stem for x in sorted(PROFILES_DIR.glob("*.json"))]
        raise ProviderConstraintError(f"Unknown compliance profile {profile_id_or_path!r}. Available: {avail}")
    return load_json_file(candidate)
