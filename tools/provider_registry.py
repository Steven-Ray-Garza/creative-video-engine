"""Model-agnostic ProviderAdapter registry, canonical states, and request/response builders.

Zero network imports (pure stdlib inside tools/). Shared by dry-run and live adapters.
"""

from __future__ import annotations

import ipaddress
import json
import math
import re
import threading
from dataclasses import dataclass, field, replace
from typing import Any, Literal

CanonicalJobState = Literal[
    "dry_run_ready", "queued", "running", "succeeded",
    "partial_failed", "failed", "moderated", "canceled",
]
ModelAvailability = Literal["active", "deprecated", "retired", "pending_verification"]
AuthScheme = Literal["bearer_token", "key_id_secret", "manual"]

CANONICAL_JOB_STATES: tuple[str, ...] = (
    "dry_run_ready", "queued", "running", "succeeded",
    "partial_failed", "failed", "moderated", "canceled",
)
TERMINAL_JOB_STATES: frozenset[str] = frozenset({"succeeded", "partial_failed", "failed", "moderated", "canceled"})
ALLOWED_VEO_GEN_TYPES: tuple[str, ...] = ("TEXT_2_VIDEO", "REFERENCE_2_VIDEO", "FIRST_AND_LAST_FRAMES_2_VIDEO")

KIE_BASE_URL = "https://api.kie.ai"
KIE_CREATE_TASK_URL = f"{KIE_BASE_URL}/api/v1/jobs/createTask"
KIE_RECORD_INFO_URL = f"{KIE_BASE_URL}/api/v1/jobs/recordInfo"
KIE_LEGACY_VEO_GENERATE_URL = f"{KIE_BASE_URL}/api/v1/veo/generate"
KIE_LEGACY_VEO_STATUS_URL = f"{KIE_BASE_URL}/api/v1/veo/record-info"
KIE_RETENTION_HOURS = 336
HIGGSFIELD_BASE_URL = "https://api.higgsfield.ai"
HIGGSFIELD_RETENTION_HOURS = 168

_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.~")
_SAFE_MODEL_PATH_RE = re.compile(r"^/?[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+){1,5}$")
_ASCII_IDEM_RE = re.compile(r"^[!-~]{1,255}$")
_MODERATION_RE = re.compile(r"\b(nsfw|safety|content[_\s-]?policy|moderation|policy[_\s-]?violation|sensitive|prohibited)\b", re.IGNORECASE)


def pct_encode(value: str) -> str:
    return "".join(chr(b) if chr(b) in _UNRESERVED else f"%{b:02X}" for b in value.encode("utf-8"))


class ProviderRegistryError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 422, retryable: bool = False) -> None:
        super().__init__(message)
        self.code, self.message, self.status_code, self.retryable = code, message, status_code, retryable


@dataclass
class ModelSpec:
    adapter: str
    provider_id: str
    model_key: str
    tier: str | None = None
    endpoint_mode: str = "unified_market"
    availability: ModelAvailability = "active"
    supports_reference_images: bool = False
    max_reference_images: int = 0
    supports_first_last_frame: bool = False
    allowed_durations_s: tuple[int, ...] | None = None
    min_duration_s: int = 4
    max_duration_s: int = 8
    estimated_cost_micros_per_clip: int = 150_000
    cost_basis: str = "estimate"
    retention_hours: int = 0
    native_idempotency: bool = False
    retired_reason: str | None = None
    notes: str = ""
    aliases: tuple[str, ...] = ()

    def matches_identifier(self, identifier: str) -> bool:
        norm = identifier.strip().lstrip("/").lower()
        if not norm:
            return False
        candidates = (self.provider_id, self.model_key, *self.aliases)
        return any(c.strip().lstrip("/").lower() == norm for c in candidates if c)

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "adapter": self.adapter, "provider_id": self.provider_id, "model_key": self.model_key,
            "tier": self.tier, "endpoint_mode": self.endpoint_mode, "availability": self.availability,
            "supports_reference_images": self.supports_reference_images, "max_reference_images": self.max_reference_images,
            "supports_first_last_frame": self.supports_first_last_frame,
            "allowed_durations_s": list(self.allowed_durations_s) if self.allowed_durations_s else None,
            "min_duration_s": self.min_duration_s, "max_duration_s": self.max_duration_s,
            "estimated_cost_micros_per_clip": self.estimated_cost_micros_per_clip, "cost_basis": self.cost_basis,
            "retention_hours": self.retention_hours, "native_idempotency": self.native_idempotency,
            "retired_reason": self.retired_reason, "notes": self.notes, "aliases": list(self.aliases),
        }


@dataclass(frozen=True)
class PreparedHttpRequest:
    adapter: str
    method: str
    url: str
    headers: dict[str, str]
    body: dict[str, Any] | None
    model_key: str
    tier: str | None
    estimated_cost_micros: int
    retention_hours: int
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dry_run_dict(self) -> dict[str, Any]:
        return {"method": self.method, "url": self.url, "headers": dict(self.headers), "body": self.body}


@dataclass(frozen=True)
class NormalizedSubmitResult:
    ok: bool
    state: CanonicalJobState
    task_id: str | None
    status_url: str | None
    cancel_url: str | None
    output_urls: list[str]
    billed: bool
    retryable: bool
    retry_after_s: int | None
    provider_code: str | int | None
    availability_signal: ModelAvailability | None
    error_message: str | None
    retention_hours: int
    expires_at: str | None = None


@dataclass(frozen=True)
class NormalizedPollResult:
    state: CanonicalJobState
    terminal: bool
    billed: bool
    output_urls: list[str]
    provider_code: str | int | None
    availability_signal: ModelAvailability | None
    error_message: str | None
    retention_hours: int
    expires_at: str | None = None


def parse_higgsfield_credential(raw_secret: str) -> tuple[str, str]:
    cleaned = raw_secret.strip()
    if cleaned.startswith("{"):
        try:
            obj = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise ProviderRegistryError("INVALID_HIGGSFIELD_CREDENTIAL", "Structured Higgsfield credential is not valid JSON.") from exc
        if isinstance(obj, dict):
            kid, ksec = str(obj.get("key_id") or "").strip(), str(obj.get("key_secret") or "").strip()
            if kid and ksec:
                return kid, ksec
    if ":" in cleaned:
        kid, ksec = cleaned.split(":", 1)
        if kid.strip() and ksec.strip():
            return kid.strip(), ksec.strip()
    raise ProviderRegistryError("INVALID_HIGGSFIELD_CREDENTIAL", "Higgsfield credentials must be a single 'KEY_ID:KEY_SECRET' string.")


def validate_idempotency_header(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    cleaned = value.strip()
    if not _ASCII_IDEM_RE.match(cleaned):
        raise ProviderRegistryError("INVALID_IDEMPOTENCY_KEY", "Idempotency-Key must be 1-255 printable ASCII characters.")
    return cleaned


def extract_clip_prompt(clip: dict[str, Any], canonical_task: dict[str, Any] | None = None) -> str:
    candidates: list[Any] = [
        clip.get("direct_prompt"), clip.get("rendered_prompt"), clip.get("prompt"),
        clip.get("compiled_prompt"), clip.get("prompt_text"), clip.get("final_prompt"), clip.get("positive_prompt"),
    ]
    for k in ("provider_payload", "payload", "input", "request"):
        nested = clip.get(k)
        if isinstance(nested, dict):
            candidates.append(nested.get("prompt"))
            if isinstance(nested.get("input"), dict):
                candidates.append(nested["input"].get("prompt"))
    if isinstance(canonical_task, dict):
        for rk in ("create_request", "submit"):
            req_obj = canonical_task.get(rk)
            if isinstance(req_obj, dict) and isinstance(req_obj.get("body"), dict):
                candidates.append(req_obj["body"].get("prompt"))
                if isinstance(req_obj["body"].get("input"), dict):
                    candidates.append(req_obj["body"]["input"].get("prompt"))
        lc = canonical_task.get("lifecycle")
        if isinstance(lc, dict) and isinstance(lc.get("submit"), dict) and isinstance(lc["submit"].get("body"), dict):
            candidates.append(lc["submit"]["body"].get("prompt"))
    return next((c.strip() for c in candidates if isinstance(c, str) and c.strip()), "")


def extract_clip_aspect_ratio(clip: dict[str, Any], plan: dict[str, Any], canonical_task: dict[str, Any] | None = None) -> str:
    ap = clip.get("api_parameters") if isinstance(clip.get("api_parameters"), dict) else {}
    es = plan.get("export_specs") if isinstance(plan.get("export_specs"), dict) else {}
    cands: list[Any] = [clip.get("aspect_ratio"), clip.get("aspectRatio"), ap.get("aspect_ratio"), plan.get("aspect_ratio"), es.get("aspect_ratio")]
    if isinstance(canonical_task, dict):
        body = (canonical_task.get("create_request") or {}).get("body") or {}
        if isinstance(body, dict):
            cands.append(body.get("aspect_ratio"))
            if isinstance(body.get("input"), dict):
                cands.append(body["input"].get("aspect_ratio"))
    return next((c.strip() for c in cands if isinstance(c, str) and c.strip()), "9:16")


def extract_clip_id(clip: dict[str, Any], idx: int, canonical_task: dict[str, Any] | None = None) -> str:
    cands = (clip.get("shot_id"), clip.get("clip_id"), clip.get("source_shot_id"), canonical_task.get("clip_id") if isinstance(canonical_task, dict) else None)
    return next((c.strip() for c in cands if isinstance(c, str) and c.strip()), f"clip_{idx}")


def extract_target_duration(clip: dict[str, Any]) -> float:
    ap = clip.get("api_parameters") if isinstance(clip.get("api_parameters"), dict) else {}
    for val in (ap.get("duration_s"), clip.get("nominal_duration_s"), clip.get("target_duration_s"), clip.get("duration_s")):
        if val is None or isinstance(val, bool):
            continue
        try:
            num = float(val)
            if math.isfinite(num) and num > 0:
                return round(num, 2)
        except (TypeError, ValueError):
            pass
    return 6.0


def _validate_clip_duration(clip: dict[str, Any], spec: ModelSpec) -> float:
    ap = clip.get("api_parameters") if isinstance(clip.get("api_parameters"), dict) else {}
    if "duration_s" in ap and ap["duration_s"] is not None:
        explicit_ap = ap["duration_s"]
        if isinstance(explicit_ap, bool):
            raise ProviderRegistryError("INVALID_DURATION", "api_parameters.duration_s must be a positive integer, not boolean.")
        try:
            num = float(explicit_ap)
        except (TypeError, ValueError) as exc:
            raise ProviderRegistryError("INVALID_DURATION", f"Invalid api_parameters.duration_s: {explicit_ap!r}.") from exc
        if not math.isfinite(num) or num <= 0:
            raise ProviderRegistryError("INVALID_DURATION", f"api_parameters.duration_s must be finite and > 0 (got {explicit_ap!r}).")
        if abs(num - round(num)) > 1e-6:
            raise ProviderRegistryError(
                "INVALID_DURATION",
                f"api_parameters.duration_s={explicit_ap!r} must be an integer number of seconds for {spec.model_key}.",
            )
        dur_int = int(round(num))
        if dur_int < spec.min_duration_s or dur_int > spec.max_duration_s:
            raise ProviderRegistryError(
                "INVALID_DURATION",
                f"api_parameters.duration_s={dur_int} is outside {spec.model_key} range [{spec.min_duration_s}, {spec.max_duration_s}]s.",
            )
        if spec.allowed_durations_s and dur_int not in spec.allowed_durations_s:
            raise ProviderRegistryError(
                "INVALID_DURATION",
                f"api_parameters.duration_s={dur_int} is not in allowed durations {list(spec.allowed_durations_s)} for {spec.model_key}.",
            )
        return float(dur_int)

    for key in ("nominal_duration_s", "target_duration_s", "duration_s"):
        if key not in clip or clip[key] is None:
            continue
        val = clip[key]
        if isinstance(val, bool):
            raise ProviderRegistryError("INVALID_DURATION", f"Clip {key} must be a positive number, not boolean.")
        try:
            num = float(val)
        except (TypeError, ValueError) as exc:
            raise ProviderRegistryError("INVALID_DURATION", f"Invalid clip {key}: {val!r}.") from exc
        if not math.isfinite(num) or num <= 0 or num > 60.0:
            raise ProviderRegistryError("INVALID_DURATION", f"Clip {key} must be finite within (0, 60] seconds (got {val!r}).")
        return round(num, 2)
    return 6.0


def snap_duration_to_model(target_s: float, spec: ModelSpec, generation_type: str | None = None) -> int:
    if generation_type == "REFERENCE_2_VIDEO" and spec.provider_id == "veo-3.1":
        return 8
    if spec.allowed_durations_s:
        for d in sorted(spec.allowed_durations_s):
            if target_s <= float(d):
                return int(d)
        return int(max(spec.allowed_durations_s))
    return max(spec.min_duration_s, min(spec.max_duration_s, int(round(target_s))))


def extract_video_urls(obj: Any) -> list[str]:
    found: list[str] = []
    def _walk(node: Any, in_vid: bool = False) -> None:
        if isinstance(node, str):
            s = node.strip()
            if s.startswith(("{", "[")):
                try:
                    _walk(json.loads(s), in_vid=in_vid)
                    return
                except json.JSONDecodeError:
                    pass
            low = s.lower()
            if s.startswith("https://") and (in_vid or any(x in low for x in (".mp4", ".mov", ".webm", "/video", "video_url", "download"))):
                if s not in found:
                    found.append(s)
        elif isinstance(node, list):
            for item in node:
                _walk(item, in_vid=in_vid)
        elif isinstance(node, dict):
            for k, v in node.items():
                kl = str(k).lower()
                vk = kl in ("resulturls", "result_urls", "resultjson", "result_json", "videourl", "video_url", "output_url", "video", "videos")
                if vk or kl == "url":
                    _walk(v, in_vid=vk or in_vid)
                elif isinstance(v, (dict, list)):
                    _walk(v, in_vid=False)
    _walk(obj)
    return found


def _parse_retry_after(headers: dict[str, str] | None) -> int | None:
    for k, v in (headers or {}).items():
        if k.lower() == "retry-after":
            try:
                return max(1, int(float(str(v).strip())))
            except (TypeError, ValueError):
                return None
    return None


def _coerce_int_code(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val
    return int(val.strip()) if isinstance(val, str) and val.strip().isdigit() else None


def _validate_allowed_https_url(url: str, allowed_hosts: tuple[str, ...], *, label: str = "provider URL") -> str:
    """Pure-stdlib HTTPS + host allowlist guard (rejects userinfo '@', non-443 ports, and foreign hosts)."""
    if not isinstance(url, str) or not url.strip():
        raise ProviderRegistryError("UNSAFE_PROVIDER_URL", f"Invalid {label}: expected non-empty HTTPS URL.")
    cleaned = url.strip()
    if any(ord(ch) <= 32 for ch in cleaned):
        raise ProviderRegistryError("UNSAFE_PROVIDER_URL", f"Blocked {label} containing whitespace/control characters.")
    if not cleaned.lower().startswith("https://"):
        raise ProviderRegistryError("UNSAFE_PROVIDER_URL", f"Blocked non-HTTPS {label}: {cleaned!r}.")
    rest = cleaned[8:]
    authority = rest.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if not authority or "@" in authority or "\\" in authority:
        raise ProviderRegistryError("UNSAFE_PROVIDER_URL", f"Blocked {label} with empty authority, userinfo '@', or backslash.")
    if ":" in authority:
        host, port = authority.rsplit(":", 1)
        if port != "443":
            raise ProviderRegistryError("UNSAFE_PROVIDER_URL", f"Blocked non-443 port {port!r} in {label}.")
    else:
        host = authority
    host_low = host.lower().rstrip(".")
    allowed_low = {h.lower().rstrip(".") for h in allowed_hosts}
    if not host_low or host_low not in allowed_low:
        raise ProviderRegistryError(
            "UNSAFE_PROVIDER_URL",
            f"Blocked {label} host {host_low!r}; allowed hosts: {', '.join(sorted(allowed_low)) or 'none'}.",
        )
    return cleaned


_BLOCKED_MEDIA_HOST_SUFFIXES: tuple[str, ...] = (
    ".localhost", ".local", ".internal", ".arpa", ".home.arpa", ".localdomain",
)
_CGNAT_NET = ipaddress.IPv4Network("100.64.0.0/10")
_NAT64_WELL_KNOWN_NET = ipaddress.IPv6Network("64:ff9b::/96")
_NAT64_LOCAL_NET = ipaddress.IPv6Network("64:ff9b:1::/48")
_HOST_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_VALID_TLD_RE = re.compile(r"^(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$")
_SAFE_KIE_MODEL_RE = re.compile(r"^[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+){0,5}$")
_SEEDANCE_RESOLUTIONS: dict[str, str] = {"480p": "480p", "720p": "720p", "1080p": "1080p", "4k": "4K"}
_VEO_RESOLUTIONS: dict[str, str] = {"720p": "720p", "1080p": "1080p", "4k": "4K"}
_ALLOWED_KLING_ELEMENT_KEYS: frozenset[str] = frozenset({
    "name", "element_name", "description", "image_urls", "element_input_urls", "audio_url", "video_url", "url",
})
_ALLOWED_KLING_MULTI_PROMPT_KEYS: frozenset[str] = frozenset({"prompt", "duration"})


def _extract_embedded_ips(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    cands: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [ip]
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            cands.append(ip.ipv4_mapped)
        if ip.sixtofour is not None:
            cands.append(ip.sixtofour)
        if ip.teredo is not None:
            cands.extend(ip.teredo)
        if ip in _NAT64_WELL_KNOWN_NET or ip in _NAT64_LOCAL_NET:
            cands.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    return cands


def _is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    for cand in _extract_embedded_ips(ip):
        if not cand.is_global:
            return False
        if isinstance(cand, ipaddress.IPv4Address) and cand in _CGNAT_NET:
            return False
        if (
            cand.is_private
            or cand.is_loopback
            or cand.is_link_local
            or cand.is_multicast
            or cand.is_reserved
            or cand.is_unspecified
        ):
            return False
    return True


def _require_bool(value: Any, *, field_name: str) -> bool:
    if isinstance(value, bool):
        return value
    raise ProviderRegistryError(
        "INVALID_BOOLEAN_PARAMETER",
        f"{field_name} must be a boolean (true/false), got {type(value).__name__}.",
    )


def _validate_resolution(value: Any, allowed: dict[str, str], *, model_label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProviderRegistryError("INVALID_RESOLUTION", f"{model_label} resolution must be a non-empty string.")
    norm = value.strip().lower()
    if norm not in allowed:
        raise ProviderRegistryError(
            "INVALID_RESOLUTION",
            f"Unsupported {model_label} resolution {value!r}; allowed: {', '.join(allowed.values())}.",
        )
    return allowed[norm]


def _validate_public_https_media_url(url: Any, *, label: str = "media URL") -> str:
    """Pure-stdlib HTTPS + syntax/IP-literal/TLD SSRF guard for outbound media reference URLs."""
    if not isinstance(url, str) or not url.strip():
        raise ProviderRegistryError("UNSAFE_MEDIA_URL", f"Invalid {label}: expected non-empty HTTPS URL string.")
    cleaned = url.strip()
    if any(ord(ch) <= 32 for ch in cleaned):
        raise ProviderRegistryError("UNSAFE_MEDIA_URL", f"Blocked {label} containing whitespace or control characters.")
    if not cleaned.lower().startswith("https://"):
        raise ProviderRegistryError("UNSAFE_MEDIA_URL", f"Blocked non-HTTPS {label}: {cleaned!r}.")
    rest = cleaned[8:]
    authority = rest.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if not authority or "@" in authority or "\\" in authority:
        raise ProviderRegistryError("UNSAFE_MEDIA_URL", f"Blocked {label} with empty authority, userinfo '@', or backslash.")
    if authority.startswith("["):
        if "]" not in authority:
            raise ProviderRegistryError("UNSAFE_MEDIA_URL", f"Blocked malformed IPv6 authority in {label}.")
        host, tail = authority[1:].split("]", 1)
        if tail:
            if not tail.startswith(":") or tail[1:] != "443":
                raise ProviderRegistryError("UNSAFE_MEDIA_URL", f"Blocked non-443 port in {label}.")
    elif ":" in authority:
        host, port = authority.rsplit(":", 1)
        if port != "443":
            raise ProviderRegistryError("UNSAFE_MEDIA_URL", f"Blocked non-443 port {port!r} in {label}.")
    else:
        host = authority
    host_low = host.lower().rstrip(".")
    if not host_low or host_low == "localhost" or any(host_low.endswith(s) for s in _BLOCKED_MEDIA_HOST_SUFFIXES):
        raise ProviderRegistryError("UNSAFE_MEDIA_URL", f"Blocked local/internal host {host_low!r} in {label}.")
    try:
        ip = ipaddress.ip_address(host_low)
    except ValueError:
        ip = None
    if ip is not None:
        if not _is_public_ip(ip):
            raise ProviderRegistryError("UNSAFE_MEDIA_URL", f"Blocked non-global IP literal {host_low!r} in {label}.")
    else:
        labels = host_low.split(".")
        if len(labels) < 2 or not all(_HOST_LABEL_RE.match(lbl) for lbl in labels):
            raise ProviderRegistryError("UNSAFE_MEDIA_URL", f"Blocked invalid hostname {host_low!r} in {label}.")
        if not _VALID_TLD_RE.match(labels[-1]):
            raise ProviderRegistryError("UNSAFE_MEDIA_URL", f"Blocked numeric/non-standard TLD hostname {host_low!r} in {label}.")
    return cleaned


def _validate_url_list(values: Any, *, field_name: str, max_items: int | None = None, code: str = "INVALID_MEDIA_URL_LIST") -> list[str]:
    if values is None:
        return []
    if not isinstance(values, list):
        raise ProviderRegistryError(code, f"{field_name} must be a list of HTTPS URL strings.")
    cleaned: list[str] = []
    for idx, item in enumerate(values):
        cleaned.append(_validate_public_https_media_url(item, label=f"{field_name}[{idx}]"))
    if max_items is not None and len(cleaned) > max_items:
        raise ProviderRegistryError(code, f"{field_name} supports at most {max_items} URL(s) (got {len(cleaned)}).")
    return cleaned


def _is_moderation_rejection(code: Any, message: str) -> bool:
    if str(code or "").strip().lower() in ("nsfw", "safety", "content_policy", "moderation", "policy_violation"):
        return True
    return bool(_MODERATION_RE.search(message or ""))


class ProviderAdapter:
    adapter_id: str = "abstract"
    auth_scheme: AuthScheme = "manual"
    retention_hours: int = 0
    native_idempotency: bool = False
    allowed_hosts: tuple[str, ...] = ()

    def build_auth_headers(self, secret: str) -> dict[str, str]: raise NotImplementedError
    def resolve_model(self, provider_id: str, model_override: str | None = None) -> ModelSpec: raise NotImplementedError
    def list_models(self) -> list[ModelSpec]: raise NotImplementedError
    def mark_retired(self, model_key: str, reason: str = "Provider returned code 410 (retired)") -> None: raise NotImplementedError
    def build_submit_request(self, *, clip: dict[str, Any], plan: dict[str, Any], prompt: str, model_override: str | None = None, reference_image_urls: list[str] | None = None, generation_type: str | None = None, callback_url: str | None = None, idempotency_key: str | None = None, endpoint_mode: str | None = None, include_unverified_fields: bool = False, strict_unverified_fields: bool = False) -> PreparedHttpRequest: raise NotImplementedError
    def build_poll_request(self, task_id: str, *, status_url: str | None = None, endpoint_mode: str | None = None) -> PreparedHttpRequest: raise NotImplementedError
    def build_cancel_request(self, task_id: str, *, cancel_url: str | None = None) -> PreparedHttpRequest | None: return None
    def parse_submit_response(self, http_status: int, resp_json: dict[str, Any], *, response_headers: dict[str, str] | None = None, model_key: str | None = None, endpoint_mode: str | None = None) -> NormalizedSubmitResult: raise NotImplementedError
    def parse_poll_response(self, http_status: int, resp_json: dict[str, Any], *, response_headers: dict[str, str] | None = None, model_key: str | None = None) -> NormalizedPollResult: raise NotImplementedError


class KieProviderAdapter(ProviderAdapter):
    """Kie.ai adapter: Unified Market (/api/v1/jobs/*, per-model bodies) default + opt-in legacy_veo (/api/v1/veo/*)."""

    adapter_id, auth_scheme, retention_hours, native_idempotency = "kie", "bearer_token", KIE_RETENTION_HOURS, False
    allowed_hosts = ("api.kie.ai",)

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._models: dict[str, ModelSpec] = {
            "veo-3.1": ModelSpec(
                "kie", "veo-3.1", "veo-3-1", tier="veo3_lite", endpoint_mode="unified_market", availability="active",
                supports_reference_images=True, max_reference_images=3, supports_first_last_frame=True,
                allowed_durations_s=(4, 6, 8), min_duration_s=4, max_duration_s=8,
                estimated_cost_micros_per_clip=150_000, retention_hours=KIE_RETENTION_HOURS,
                notes="Unified Market API (model='veo-3-1', Veo 3.1 Lite); unverified input overrides (model/duration/resolution/negative_prompt/generate_audio) gated until live-verified. Opt-in endpoint_mode='legacy_veo' for /api/v1/veo/generate.",
                aliases=("veo-3.1", "veo-3-1", "veo3_lite"),
            ),
            "kling-3.0": ModelSpec(
                "kie", "kling-3.0", "kling-3.0/video", endpoint_mode="unified_market", availability="active",
                supports_reference_images=True, max_reference_images=2, supports_first_last_frame=True,
                min_duration_s=3, max_duration_s=15, estimated_cost_micros_per_clip=250_000,
                retention_hours=KIE_RETENTION_HOURS,
                notes="Unified Market API (model='kling-3.0/video', string duration, mode='std'|'pro', sound boolean, image_urls for first/last frame, kling_elements for subject refs).",
                aliases=("kling-3.0", "kling-3.0/video"),
            ),
            "seedance-2.0": ModelSpec(
                "kie", "seedance-2.0", "bytedance/seedance-2", endpoint_mode="unified_market", availability="active",
                supports_reference_images=True, max_reference_images=9, min_duration_s=4, max_duration_s=15,
                estimated_cost_micros_per_clip=250_000, retention_hours=KIE_RETENTION_HOURS,
                notes="Unified Market API (model='bytedance/seedance-2', int duration, reference_image_urls/reference_video_urls/reference_audio_urls).",
                aliases=("seedance-2.0", "bytedance/seedance-2"),
            ),
            "kling-4.0": ModelSpec("kie", "kling-4.0", "kling-4.0", endpoint_mode="unified_market", availability="pending_verification", min_duration_s=4, max_duration_s=10, estimated_cost_micros_per_clip=350_000, retention_hours=KIE_RETENTION_HOURS, notes="Pending per-model schema verification."),
            "minimax-h3": ModelSpec("kie", "minimax-h3", "minimax-h3", endpoint_mode="unified_market", availability="pending_verification", min_duration_s=4, max_duration_s=10, estimated_cost_micros_per_clip=250_000, retention_hours=KIE_RETENTION_HOURS, notes="Pending per-model schema verification."),
            "runway": ModelSpec("kie", "runway", "runway", endpoint_mode="unified_market", availability="retired", retention_hours=KIE_RETENTION_HOURS, retired_reason="Retired on Kie.ai (code 410, unbilled)."),
            "kling-2.1-master": ModelSpec("kie", "kling-2.1-master", "kling-2.1-master", endpoint_mode="unified_market", availability="retired", retention_hours=KIE_RETENTION_HOURS, retired_reason="Retired on Kie.ai (code 410, unbilled)."),
        }
        self._retired_veo_tiers = {
            "veo3": "Unavailable on Kie.ai as of 2026-12-09; use veo3_lite.",
            "veo3_fast": "Unavailable on Kie.ai as of 2026-12-09; use veo3_lite.",
        }

    def list_models(self) -> list[ModelSpec]:
        with self._lock:
            return [replace(s) for s in self._models.values()]

    def build_auth_headers(self, secret: str) -> dict[str, str]:
        if not secret.strip():
            raise ProviderRegistryError("BYOK_KEY_MISSING", "Kie.ai API key is empty.")
        return {"Authorization": f"Bearer {secret.strip()}", "Content-Type": "application/json", "Accept": "application/json"}

    def mark_retired(self, model_key: str, reason: str = "Provider returned code 410 (retired)") -> None:
        cleaned = (model_key or "").strip().lstrip("/")
        if not cleaned:
            raise ProviderRegistryError("INVALID_MODEL_KEY", "Cannot retire blank model_key.")
        norm = cleaned.lower()
        with self._lock:
            for key, spec in self._models.items():
                if key.lower() == norm or spec.matches_identifier(cleaned):
                    spec.availability, spec.retired_reason = "retired", reason
                    return
            self._models[norm] = ModelSpec("kie", norm, cleaned, availability="retired", retention_hours=KIE_RETENTION_HOURS, retired_reason=reason)

    def resolve_model(self, provider_id: str, model_override: str | None = None) -> ModelSpec:
        override = (model_override or "").strip()
        lookup = (override or (provider_id or "veo-3.1").strip()).lstrip("/")
        norm_lookup = lookup.lower()
        if norm_lookup in self._retired_veo_tiers:
            raise ProviderRegistryError("MODEL_RETIRED", f"Kie.ai tier {lookup!r} is retired: {self._retired_veo_tiers[norm_lookup]}", status_code=410)
        with self._lock:
            for key, spec in self._models.items():
                if norm_lookup == key.lower() or spec.matches_identifier(lookup):
                    if spec.availability == "retired":
                        raise ProviderRegistryError("MODEL_RETIRED", f"Kie.ai model {lookup!r} is retired: {spec.retired_reason or 'unavailable'}", status_code=410)
                    return replace(spec)
        if not lookup or any(seg in (".", "..") for seg in lookup.split("/")) or not _SAFE_KIE_MODEL_RE.match(lookup):
            raise ProviderRegistryError(
                "INVALID_MODEL_OVERRIDE",
                f"Unsafe or malformed Kie.ai model identifier {lookup!r}.",
            )
        return ModelSpec("kie", lookup, lookup, endpoint_mode="unified_market", availability="pending_verification", supports_reference_images=True, max_reference_images=3, min_duration_s=4, max_duration_s=15, estimated_cost_micros_per_clip=250_000, retention_hours=KIE_RETENTION_HOURS, notes="Unregistered Kie model override; verify schema before production use.")

    @classmethod
    def _validate_kling_elements(cls, raw_elements: Any) -> list[dict[str, Any]]:
        if raw_elements is None:
            return []
        if not isinstance(raw_elements, list):
            raise ProviderRegistryError("INVALID_KLING_ELEMENTS", "kling_elements must be a list of element objects.")
        if len(raw_elements) > 7:
            raise ProviderRegistryError("INVALID_KLING_ELEMENTS", f"kling_elements supports at most 7 elements (got {len(raw_elements)}).")
        validated: list[dict[str, Any]] = []
        for idx, elem in enumerate(raw_elements):
            if not isinstance(elem, dict):
                raise ProviderRegistryError("INVALID_KLING_ELEMENTS", f"kling_elements[{idx}] must be an object.")
            unknown = sorted(k for k in elem.keys() if k not in _ALLOWED_KLING_ELEMENT_KEYS)
            if unknown:
                raise ProviderRegistryError(
                    "INVALID_KLING_ELEMENTS",
                    f"kling_elements[{idx}] contains unsupported key(s): {', '.join(unknown)}.",
                )
            name_key = "name" if "name" in elem else "element_name"
            name = elem.get(name_key)
            if not isinstance(name, str) or not name.strip():
                raise ProviderRegistryError("INVALID_KLING_ELEMENTS", f"kling_elements[{idx}] requires a non-empty string 'name'.")
            clean_elem: dict[str, Any] = {name_key: name.strip()}
            if "description" in elem and elem["description"] is not None:
                if not isinstance(elem["description"], str):
                    raise ProviderRegistryError("INVALID_KLING_ELEMENTS", f"kling_elements[{idx}].description must be a string.")
                clean_elem["description"] = elem["description"].strip()
            has_media = False
            for list_key in ("image_urls", "element_input_urls"):
                if list_key in elem and elem[list_key] is not None:
                    urls = _validate_url_list(elem[list_key], field_name=f"kling_elements[{idx}].{list_key}", max_items=4, code="INVALID_KLING_ELEMENTS")
                    if not urls:
                        raise ProviderRegistryError("INVALID_KLING_ELEMENTS", f"kling_elements[{idx}].{list_key} must not be empty.")
                    clean_elem[list_key] = urls
                    has_media = True
            for single_key in ("audio_url", "video_url", "url"):
                if single_key in elem and elem[single_key] is not None:
                    clean_elem[single_key] = _validate_public_https_media_url(elem[single_key], label=f"kling_elements[{idx}].{single_key}")
                    has_media = True
            if not has_media:
                raise ProviderRegistryError("INVALID_KLING_ELEMENTS", f"kling_elements[{idx}] must include at least one valid HTTPS media URL.")
            validated.append(clean_elem)
        return validated

    @staticmethod
    def _validate_kling_multi_prompt(raw_multi: Any, *, multi_shots: bool) -> list[dict[str, Any]]:
        if raw_multi is None:
            return []
        if not multi_shots:
            raise ProviderRegistryError("INVALID_MULTI_PROMPT", "multi_prompt requires multi_shots=true.")
        if not isinstance(raw_multi, list) or not raw_multi:
            raise ProviderRegistryError("INVALID_MULTI_PROMPT", "multi_prompt must be a non-empty list of shot objects.")
        if len(raw_multi) > 6:
            raise ProviderRegistryError("INVALID_MULTI_PROMPT", f"multi_prompt supports at most 6 shots (got {len(raw_multi)}).")
        cleaned: list[dict[str, Any]] = []
        total_dur = 0
        for idx, shot in enumerate(raw_multi):
            if not isinstance(shot, dict):
                raise ProviderRegistryError("INVALID_MULTI_PROMPT", f"multi_prompt[{idx}] must be an object.")
            unknown = sorted(k for k in shot.keys() if k not in _ALLOWED_KLING_MULTI_PROMPT_KEYS)
            if unknown:
                raise ProviderRegistryError(
                    "INVALID_MULTI_PROMPT",
                    f"multi_prompt[{idx}] contains unsupported key(s): {', '.join(unknown)}.",
                )
            sp = shot.get("prompt")
            if not isinstance(sp, str) or not sp.strip():
                raise ProviderRegistryError("INVALID_MULTI_PROMPT", f"multi_prompt[{idx}] requires a non-empty string 'prompt'.")
            sd = shot.get("duration")
            if isinstance(sd, bool) or sd is None:
                raise ProviderRegistryError("INVALID_MULTI_PROMPT", f"multi_prompt[{idx}].duration must be a number in [1, 12]s.")
            try:
                sd_f = float(sd)
            except (TypeError, ValueError) as exc:
                raise ProviderRegistryError("INVALID_MULTI_PROMPT", f"Invalid multi_prompt[{idx}].duration: {sd!r}.") from exc
            if not math.isfinite(sd_f) or sd_f < 1.0 or sd_f > 12.0 or abs(sd_f - round(sd_f)) > 1e-6:
                raise ProviderRegistryError("INVALID_MULTI_PROMPT", f"multi_prompt[{idx}].duration must be an integer between 1 and 12 seconds.")
            sd_int = int(round(sd_f))
            total_dur += sd_int
            cleaned.append({"prompt": sp.strip(), "duration": sd_int})
        if total_dur < 3 or total_dur > 15:
            raise ProviderRegistryError("INVALID_MULTI_PROMPT", f"Sum of multi_prompt shot durations ({total_dur}s) must be within [3, 15]s.")
        return cleaned

    @staticmethod
    def _resolve_kling_mode(params: dict[str, Any]) -> str:
        raw_mode = params.get("mode")
        if raw_mode is not None and str(raw_mode).strip():
            norm = str(raw_mode).strip().lower()
            if norm not in ("std", "pro"):
                raise ProviderRegistryError("INVALID_KLING_MODE", f"Unsupported Kling 3.0 mode {raw_mode!r}; expected 'std' or 'pro'.")
            return norm
        raw_res = str(params.get("resolution") or "").strip().lower()
        if raw_res in ("1080p", "4k", "pro", "high"):
            return "pro"
        if raw_res in ("720p", "480p", "std", "standard", ""):
            return "std"
        raise ProviderRegistryError("INVALID_KLING_MODE", f"Cannot map Kling 3.0 resolution {params.get('resolution')!r} to mode ('std' or 'pro').")

    def _build_veo_unified_input(
        self, *, spec: ModelSpec, prompt: str, ar: str, dur: int, gen_type: str | None,
        refs: list[str], params: dict[str, Any], include_unverified_fields: bool,
        explicit_tier_override: bool,
    ) -> tuple[dict[str, Any], list[str], list[str], int | None]:
        inp: dict[str, Any] = {"prompt": prompt, "aspect_ratio": ar, "enable_translation": False}
        if gen_type:
            inp["generation_type"] = gen_type
        if refs:
            inp["image_urls"] = refs
        if "watermark" in params and params["watermark"] is not None:
            if not isinstance(params["watermark"], str):
                raise ProviderRegistryError("INVALID_WATERMARK", "watermark must be a string.")
            if params["watermark"].strip():
                inp["watermark"] = params["watermark"].strip()

        pending_omitted: list[str] = []
        explicit_omitted: list[str] = []

        if spec.tier:
            if include_unverified_fields:
                inp["model"] = spec.tier
            else:
                pending_omitted.append("model")
                if explicit_tier_override:
                    explicit_omitted.append("model")

        if include_unverified_fields:
            inp["duration"] = int(dur)
            wire_dur: int | None = int(dur)
        else:
            pending_omitted.append("duration")
            wire_dur = None
            if "duration_s" in params and params["duration_s"] is not None:
                explicit_omitted.append("duration")

        explicit_candidates: list[tuple[str, Any]] = []
        if params.get("resolution") is not None:
            explicit_candidates.append(("resolution", _validate_resolution(params["resolution"], _VEO_RESOLUTIONS, model_label="veo-3-1")))
        if params.get("negative_prompt"):
            explicit_candidates.append(("negative_prompt", str(params["negative_prompt"])))
        if params.get("generate_audio") is not None:
            explicit_candidates.append(("generate_audio", _require_bool(params["generate_audio"], field_name="generate_audio")))

        for field_name, field_val in explicit_candidates:
            if include_unverified_fields:
                inp[field_name] = field_val
            else:
                pending_omitted.append(field_name)
                explicit_omitted.append(field_name)
        return inp, pending_omitted, explicit_omitted, wire_dur

    def _build_kling_unified_input(
        self, *, prompt: str, ar: str, dur: int, refs: list[str],
        params: dict[str, Any], include_unverified_fields: bool,
    ) -> tuple[dict[str, Any], list[str], list[str], int]:
        multi_shots = _require_bool(params["multi_shots"], field_name="multi_shots") if params.get("multi_shots") is not None else False
        max_frames = 1 if multi_shots else 2
        if len(refs) > max_frames:
            raise ProviderRegistryError(
                "TOO_MANY_FRAME_URLS",
                f"Kie.ai kling-3.0/video accepts at most {max_frames} image_urls frame(s) (multi_shots={multi_shots}).",
            )
        multi_prompt = self._validate_kling_multi_prompt(params.get("multi_prompt"), multi_shots=multi_shots)
        kling_elements = self._validate_kling_elements(params.get("kling_elements"))
        eff_dur = sum(s["duration"] for s in multi_prompt) if multi_prompt else int(dur)

        inp: dict[str, Any] = {
            "prompt": prompt,
            "aspect_ratio": ar,
            "duration": str(int(eff_dur)),
            "mode": self._resolve_kling_mode(params),
        }
        if params.get("sound") is not None:
            inp["sound"] = _require_bool(params["sound"], field_name="sound")
        elif params.get("generate_audio") is not None:
            inp["sound"] = _require_bool(params["generate_audio"], field_name="generate_audio")
        if refs:
            inp["image_urls"] = refs
        if params.get("multi_shots") is not None:
            inp["multi_shots"] = multi_shots
        if multi_prompt:
            inp["multi_prompt"] = multi_prompt
        if kling_elements:
            inp["kling_elements"] = kling_elements

        pending_omitted: list[str] = []
        explicit_omitted: list[str] = []
        if params.get("negative_prompt"):
            if include_unverified_fields:
                inp["negative_prompt"] = str(params["negative_prompt"])
            else:
                pending_omitted.append("negative_prompt")
                explicit_omitted.append("negative_prompt")
        if params.get("enable_translation") is not None:
            et = _require_bool(params["enable_translation"], field_name="enable_translation")
            if include_unverified_fields:
                inp["enable_translation"] = et
            else:
                pending_omitted.append("enable_translation")
                explicit_omitted.append("enable_translation")
        return inp, pending_omitted, explicit_omitted, int(eff_dur)

    def _build_seedance_unified_input(
        self, *, prompt: str, ar: str, dur: int, refs: list[str],
        params: dict[str, Any], include_unverified_fields: bool,
    ) -> tuple[dict[str, Any], list[str], list[str], int]:
        ref_videos = _validate_url_list(params.get("reference_video_urls"), field_name="reference_video_urls", max_items=3, code="TOO_MANY_REFERENCE_VIDEOS")
        ref_audios = _validate_url_list(params.get("reference_audio_urls"), field_name="reference_audio_urls", max_items=3, code="TOO_MANY_REFERENCE_AUDIOS")

        inp: dict[str, Any] = {"prompt": prompt, "aspect_ratio": ar, "duration": int(dur)}
        if params.get("resolution") is not None:
            inp["resolution"] = _validate_resolution(params["resolution"], _SEEDANCE_RESOLUTIONS, model_label="bytedance/seedance-2")
        if params.get("generate_audio") is not None:
            inp["generate_audio"] = _require_bool(params["generate_audio"], field_name="generate_audio")
        if refs:
            inp["reference_image_urls"] = refs
        if ref_videos:
            inp["reference_video_urls"] = ref_videos
        if ref_audios:
            inp["reference_audio_urls"] = ref_audios
        if params.get("return_last_frame") is not None:
            inp["return_last_frame"] = _require_bool(params["return_last_frame"], field_name="return_last_frame")

        pending_omitted: list[str] = []
        explicit_omitted: list[str] = []
        if params.get("web_search") is not None:
            ws = _require_bool(params["web_search"], field_name="web_search")
            if not ws or include_unverified_fields:
                inp["web_search"] = ws
            else:
                pending_omitted.append("web_search")
                explicit_omitted.append("web_search")
        if params.get("negative_prompt"):
            if include_unverified_fields:
                inp["negative_prompt"] = str(params["negative_prompt"])
            else:
                pending_omitted.append("negative_prompt")
                explicit_omitted.append("negative_prompt")
        if params.get("enable_translation") is not None:
            et = _require_bool(params["enable_translation"], field_name="enable_translation")
            if include_unverified_fields:
                inp["enable_translation"] = et
            else:
                pending_omitted.append("enable_translation")
                explicit_omitted.append("enable_translation")
        return inp, pending_omitted, explicit_omitted, int(dur)

    def _build_generic_unified_input(
        self, *, prompt: str, ar: str, dur: int, refs: list[str],
        params: dict[str, Any], include_unverified_fields: bool,
    ) -> tuple[dict[str, Any], list[str], list[str], int]:
        inp: dict[str, Any] = {"prompt": prompt, "aspect_ratio": ar, "duration": int(dur)}
        if params.get("resolution"):
            inp["resolution"] = str(params["resolution"])
        if params.get("generate_audio") is not None:
            inp["generate_audio"] = _require_bool(params["generate_audio"], field_name="generate_audio")
        if refs:
            inp["image_urls"] = refs
        pending_omitted: list[str] = []
        explicit_omitted: list[str] = []
        if params.get("negative_prompt"):
            if include_unverified_fields:
                inp["negative_prompt"] = str(params["negative_prompt"])
            else:
                pending_omitted.append("negative_prompt")
                explicit_omitted.append("negative_prompt")
        return inp, pending_omitted, explicit_omitted, int(dur)

    def build_submit_request(
        self, *, clip: dict[str, Any], plan: dict[str, Any], prompt: str,
        model_override: str | None = None, reference_image_urls: list[str] | None = None,
        generation_type: str | None = None, callback_url: str | None = None,
        idempotency_key: str | None = None, endpoint_mode: str | None = None,
        include_unverified_fields: bool = False, strict_unverified_fields: bool = False,
    ) -> PreparedHttpRequest:
        if not prompt or not prompt.strip():
            raise ProviderRegistryError("EMPTY_PROMPT", "Compiled clip contained an empty prompt string; aborting before Kie.ai dispatch.")
        spec = self.resolve_model(str(plan.get("provider_id") or "veo-3.1"), model_override=model_override)
        mode = (endpoint_mode or spec.endpoint_mode or "unified_market").strip().lower()
        if mode not in ("unified_market", "legacy_veo") or (mode == "legacy_veo" and spec.provider_id != "veo-3.1"):
            raise ProviderRegistryError("INVALID_ENDPOINT_MODE", f"Unsupported Kie endpoint_mode {mode!r} for {spec.provider_id!r}.")
        refs = _validate_url_list(reference_image_urls, field_name="reference_image_urls", code="INVALID_REFERENCE_URL")
        if spec.max_reference_images and len(refs) > spec.max_reference_images:
            raise ProviderRegistryError("TOO_MANY_REFERENCE_IMAGES", f"Kie.ai {spec.model_key} supports at most {spec.max_reference_images} reference image URLs.")
        if callback_url is not None and str(callback_url).strip():
            callback_url = _validate_public_https_media_url(callback_url, label="callback_url")
        else:
            callback_url = None
        gen_type: str | None = None
        if generation_type and generation_type.strip():
            gen_type = generation_type.strip().upper()
            if gen_type not in ALLOWED_VEO_GEN_TYPES:
                raise ProviderRegistryError("INVALID_GENERATION_TYPE", f"Unsupported generation_type {generation_type!r}.")
        elif spec.model_key == "veo-3-1":
            gen_type = "REFERENCE_2_VIDEO" if refs else "TEXT_2_VIDEO"
        if gen_type in ("REFERENCE_2_VIDEO", "FIRST_AND_LAST_FRAMES_2_VIDEO") and not refs:
            raise ProviderRegistryError("REFERENCE_IMAGES_REQUIRED", f"generation_type={gen_type} requires at least 1 reference image URL.")
        if gen_type == "FIRST_AND_LAST_FRAMES_2_VIDEO" and len(refs) > 2:
            raise ProviderRegistryError("TOO_MANY_FRAME_URLS", "FIRST_AND_LAST_FRAMES_2_VIDEO accepts 1 or 2 image URLs.")
        validated_target_s = _validate_clip_duration(clip, spec)
        dur = snap_duration_to_model(validated_target_s, spec, generation_type=gen_type)
        params = dict(clip.get("api_parameters") or {}) if isinstance(clip.get("api_parameters"), dict) else {}
        ar = extract_clip_aspect_ratio(clip, plan)
        clean_prompt = prompt.strip()
        headers = {"Authorization": "Bearer [REDACTED]", "Content-Type": "application/json", "Accept": "application/json"}
        pending_omitted: list[str] = []
        explicit_omitted: list[str] = []
        wire_dur: int | None = int(dur)
        requested_dur: int = int(dur)

        if mode == "legacy_veo":
            raw_wm = params.get("watermark")
            if raw_wm is not None and not isinstance(raw_wm, str):
                raise ProviderRegistryError("INVALID_WATERMARK", "watermark must be a string.")
            wm_clean = raw_wm.strip() if isinstance(raw_wm, str) else ""
            body: dict[str, Any] = {
                "prompt": clean_prompt,
                "model": spec.tier or "veo3_lite",
                "aspect_ratio": ar,
                "generationType": gen_type or "TEXT_2_VIDEO",
                "duration": int(dur),
                "enableTranslation": False,
                "watermark": wm_clean,
            }
            if refs:
                body["imageUrls"] = refs
            if callback_url:
                body["callBackUrl"] = callback_url
            if params.get("resolution") is not None:
                _validate_resolution(params["resolution"], _VEO_RESOLUTIONS, model_label="veo-3-1")
                pending_omitted.append("resolution")
                explicit_omitted.append("resolution")
            if params.get("negative_prompt"):
                pending_omitted.append("negative_prompt")
                explicit_omitted.append("negative_prompt")
            if params.get("generate_audio") is not None:
                _require_bool(params["generate_audio"], field_name="generate_audio")
                pending_omitted.append("generate_audio")
                explicit_omitted.append("generate_audio")
            if strict_unverified_fields and explicit_omitted:
                raise ProviderRegistryError(
                    "UNVERIFIED_PARAMETERS_OMITTED",
                    f"Refusing to silently drop explicit unsupported parameter(s) in legacy_veo mode: {', '.join(explicit_omitted)}.",
                    status_code=422,
                )
            url = KIE_LEGACY_VEO_GENERATE_URL
            enable_trans_meta: Any = False
        else:
            if spec.model_key == "veo-3-1":
                explicit_tier_override = (model_override or "").strip().lower() == "veo3_lite"
                inp, pending_omitted, explicit_omitted, wire_dur = self._build_veo_unified_input(
                    spec=spec, prompt=clean_prompt, ar=ar, dur=dur, gen_type=gen_type,
                    refs=refs, params=params, include_unverified_fields=include_unverified_fields,
                    explicit_tier_override=explicit_tier_override,
                )
            elif spec.model_key == "kling-3.0/video":
                inp, pending_omitted, explicit_omitted, wire_dur = self._build_kling_unified_input(
                    prompt=clean_prompt, ar=ar, dur=dur, refs=refs,
                    params=params, include_unverified_fields=include_unverified_fields,
                )
                requested_dur = int(wire_dur)
            elif spec.model_key == "bytedance/seedance-2":
                inp, pending_omitted, explicit_omitted, wire_dur = self._build_seedance_unified_input(
                    prompt=clean_prompt, ar=ar, dur=dur, refs=refs,
                    params=params, include_unverified_fields=include_unverified_fields,
                )
            else:
                inp, pending_omitted, explicit_omitted, wire_dur = self._build_generic_unified_input(
                    prompt=clean_prompt, ar=ar, dur=dur, refs=refs,
                    params=params, include_unverified_fields=include_unverified_fields,
                )
            if strict_unverified_fields and explicit_omitted:
                raise ProviderRegistryError(
                    "UNVERIFIED_PARAMETERS_OMITTED",
                    f"Refusing to silently drop explicit unverified parameter(s) for {spec.model_key}: {', '.join(explicit_omitted)}.",
                    status_code=422,
                )
            body = {"model": spec.model_key, "input": inp}
            if callback_url:
                body["callBackUrl"] = callback_url
            url = KIE_CREATE_TASK_URL
            enable_trans_meta = False if spec.model_key == "veo-3-1" else inp.get("enable_translation")

        meta = {
            "provider_id": spec.provider_id,
            "availability": spec.availability,
            "endpoint_mode": mode,
            "generation_type": gen_type,
            "duration": wire_dur,
            "requested_duration": requested_dur,
            "enable_translation": enable_trans_meta,
            "cost_basis": spec.cost_basis,
            "pending_verification_omitted": pending_omitted,
            "explicit_unverified_omitted": explicit_omitted,
        }
        return PreparedHttpRequest(self.adapter_id, "POST", url, headers, body, spec.model_key, spec.tier, spec.estimated_cost_micros_per_clip, self.retention_hours, meta)

    def build_poll_request(self, task_id: str, *, status_url: str | None = None, endpoint_mode: str | None = None) -> PreparedHttpRequest:
        base = KIE_LEGACY_VEO_STATUS_URL if endpoint_mode == "legacy_veo" else KIE_RECORD_INFO_URL
        url = _validate_allowed_https_url(status_url, self.allowed_hosts, label="Kie status_url") if status_url else f"{base}?taskId={pct_encode(task_id)}"
        return PreparedHttpRequest(self.adapter_id, "GET", url, {"Authorization": "Bearer [REDACTED]", "Accept": "application/json"}, None, "", None, 0, self.retention_hours)

    def parse_submit_response(
        self, http_status: int, resp_json: dict[str, Any], *,
        response_headers: dict[str, str] | None = None, model_key: str | None = None, endpoint_mode: str | None = None,
    ) -> NormalizedSubmitResult:
        body_code = _coerce_int_code(resp_json.get("code"))
        eff_code = body_code if (body_code is not None and body_code not in (0, 200)) else http_status
        msg = str(resp_json.get("msg") or resp_json.get("message") or resp_json.get("error") or "").strip()
        if eff_code == 410:
            if model_key: self.mark_retired(model_key, reason=msg or "Kie.ai returned code 410 (retired)")
            return NormalizedSubmitResult(False, "failed", None, None, None, [], False, False, None, 410, "retired", msg or "Model retired on Kie.ai (code 410, not charged).", self.retention_hours)
        if eff_code < 200 or eff_code >= 300:
            if _is_moderation_rejection(eff_code, msg):
                return NormalizedSubmitResult(False, "moderated", None, None, None, [], False, False, None, eff_code, None, msg or "Prompt rejected by Kie.ai moderation (unbilled).", self.retention_hours)
            return NormalizedSubmitResult(False, "failed", None, None, None, [], False, eff_code in (429, 500, 502, 503, 504), _parse_retry_after(response_headers), eff_code, None, msg or f"Kie.ai rejected submission (code {eff_code}).", self.retention_hours)
        data = resp_json.get("data") if isinstance(resp_json.get("data"), dict) else {}
        tid = next((c.strip() for c in (data.get("taskId"), data.get("task_id"), resp_json.get("taskId"), resp_json.get("task_id")) if isinstance(c, str) and c.strip()), None)
        urls = extract_video_urls(resp_json)
        if not tid and not urls:
            return NormalizedSubmitResult(False, "failed", None, None, None, [], False, False, None, eff_code, None, msg or "Kie.ai returned 200 without taskId or output URL.", self.retention_hours)
        base = KIE_LEGACY_VEO_STATUS_URL if endpoint_mode == "legacy_veo" else KIE_RECORD_INFO_URL
        raw_status = f"{base}?taskId={pct_encode(tid)}" if tid else None
        status_url = _validate_allowed_https_url(raw_status, self.allowed_hosts, label="Kie status_url") if raw_status else None
        return NormalizedSubmitResult(True, "succeeded" if urls else "queued", tid, status_url, None, urls, bool(urls), False, None, body_code if body_code is not None else http_status, None, None, self.retention_hours)

    def parse_poll_response(
        self, http_status: int, resp_json: dict[str, Any], *,
        response_headers: dict[str, str] | None = None, model_key: str | None = None,
    ) -> NormalizedPollResult:
        body_code = _coerce_int_code(resp_json.get("code"))
        eff_code = body_code if (body_code is not None and body_code not in (0, 200)) else http_status
        msg = str(resp_json.get("msg") or resp_json.get("message") or "").strip()
        if eff_code == 410:
            if model_key: self.mark_retired(model_key, reason=msg or "Kie.ai returned code 410 (retired)")
            return NormalizedPollResult("failed", True, False, [], 410, "retired", msg or "Model retired (code 410).", self.retention_hours)
        if eff_code < 200 or eff_code >= 300:
            if _is_moderation_rejection(eff_code, msg):
                return NormalizedPollResult("moderated", True, False, [], eff_code, None, msg or "Flagged by Kie.ai moderation (unbilled).", self.retention_hours)
            return NormalizedPollResult("failed", eff_code not in (429, 500, 502, 503, 504), False, [], eff_code, None, msg or f"Kie.ai poll error (code {eff_code}).", self.retention_hours)
        data = resp_json.get("data") if isinstance(resp_json.get("data"), dict) else resp_json
        raw_state = str(data.get("state") or data.get("status") or "").strip().lower()
        if not raw_state and "successFlag" in data:
            sf = data.get("successFlag")
            raw_state = "success" if sf == 1 else ("fail" if sf in (2, 3) else "generating")
        urls = extract_video_urls(data)
        fail_code, fail_msg = data.get("failCode"), str(data.get("failMsg") or data.get("errorMessage") or msg or "").strip()
        if raw_state in ("success", "succeeded", "completed"):
            if not urls:
                return NormalizedPollResult("failed", True, False, [], body_code if body_code is not None else http_status, None, "Kie.ai reported success without any valid HTTPS video URL.", self.retention_hours)
            return NormalizedPollResult("succeeded", True, True, urls, body_code if body_code is not None else http_status, None, None, self.retention_hours)
        if raw_state in ("nsfw", "moderated", "blocked") or (raw_state in ("fail", "failed", "error") and _is_moderation_rejection(fail_code, fail_msg)):
            return NormalizedPollResult("moderated", True, False, [], fail_code or raw_state, None, fail_msg or "Output rejected by Kie.ai safety/NSFW moderation (unbilled).", self.retention_hours)
        if raw_state in ("fail", "failed", "error"):
            return NormalizedPollResult("failed", True, False, [], fail_code or eff_code, None, fail_msg or "Kie.ai task failed.", self.retention_hours)
        return NormalizedPollResult("queued" if raw_state in ("waiting", "queuing", "queued") else "running", False, False, urls, body_code if body_code is not None else http_status, None, None, self.retention_hours)


class HiggsfieldProviderAdapter(ProviderAdapter):
    """Higgsfield async video API adapter (POST https://api.higgsfield.ai/<model-path>)."""

    adapter_id, auth_scheme, retention_hours, native_idempotency = "higgsfield", "key_id_secret", HIGGSFIELD_RETENTION_HOURS, True
    allowed_hosts = ("api.higgsfield.ai",)

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._models: dict[str, ModelSpec] = {
            "seedance-2.0": ModelSpec("higgsfield", "seedance-2.0", "bytedance/seedance-2.0/text-to-video", availability="active", supports_reference_images=True, max_reference_images=1, min_duration_s=4, max_duration_s=15, estimated_cost_micros_per_clip=300_000, retention_hours=HIGGSFIELD_RETENTION_HOURS, native_idempotency=True),
            "soul-v2": ModelSpec("higgsfield", "soul-v2", "higgsfield-ai/soul/v2/standard", availability="active", supports_reference_images=True, max_reference_images=1, min_duration_s=4, max_duration_s=10, estimated_cost_micros_per_clip=250_000, retention_hours=HIGGSFIELD_RETENTION_HOURS, native_idempotency=True),
            "kling-3.0": ModelSpec("higgsfield", "kling-3.0", "kling/kling-3.0/text-to-video", availability="pending_verification", supports_reference_images=True, max_reference_images=1, min_duration_s=3, max_duration_s=15, estimated_cost_micros_per_clip=300_000, retention_hours=HIGGSFIELD_RETENTION_HOURS, native_idempotency=True),
            "veo-3.1": ModelSpec("higgsfield", "veo-3.1", "veo-3.1", availability="pending_verification", supports_reference_images=True, max_reference_images=1, allowed_durations_s=(4, 6, 8), min_duration_s=4, max_duration_s=8, estimated_cost_micros_per_clip=300_000, retention_hours=HIGGSFIELD_RETENTION_HOURS, native_idempotency=True, notes="Registered for Engine Gate 9 compatibility; verify live path via model_override before live dispatch."),
        }

    def list_models(self) -> list[ModelSpec]:
        with self._lock:
            return [replace(s) for s in self._models.values()]

    def build_auth_headers(self, secret: str) -> dict[str, str]:
        kid, ksec = parse_higgsfield_credential(secret)
        return {"Authorization": f"Key {kid}:{ksec}", "Content-Type": "application/json", "Accept": "application/json"}

    def mark_retired(self, model_key: str, reason: str = "Model retired on Higgsfield") -> None:
        cleaned = (model_key or "").strip().lstrip("/")
        if not cleaned:
            raise ProviderRegistryError("INVALID_MODEL_KEY", "Cannot retire blank model_key.")
        norm = cleaned.lower()
        with self._lock:
            for spec in self._models.values():
                if spec.model_key.lower() == norm or spec.provider_id.lower() == norm:
                    spec.availability, spec.retired_reason = "retired", reason
                    return

    def resolve_model(self, provider_id: str, model_override: str | None = None) -> ModelSpec:
        lookup = ((model_override or "").strip() or (provider_id or "seedance-2.0").strip()).lstrip("/")
        with self._lock:
            for key, spec in self._models.items():
                if lookup.lower() in (key.lower(), spec.model_key.lower(), spec.provider_id.lower()):
                    if spec.availability == "retired":
                        raise ProviderRegistryError("MODEL_RETIRED", f"Higgsfield model {lookup!r} is retired: {spec.retired_reason or 'unavailable'}", status_code=410)
                    return replace(spec)
            registered = sorted(self._models)
        if _SAFE_MODEL_PATH_RE.match(lookup):
            return ModelSpec("higgsfield", lookup, lookup, availability="pending_verification", supports_reference_images=True, max_reference_images=1, min_duration_s=4, max_duration_s=15, estimated_cost_micros_per_clip=300_000, retention_hours=HIGGSFIELD_RETENTION_HOURS, native_idempotency=True)
        raise ProviderRegistryError("UNSUPPORTED_HIGGSFIELD_MODEL", f"Unknown Higgsfield model {lookup!r}. Use a registered ID ({', '.join(registered)}) or a model path like 'bytedance/seedance-2.0/text-to-video'.")

    def build_submit_request(
        self, *, clip: dict[str, Any], plan: dict[str, Any], prompt: str,
        model_override: str | None = None, reference_image_urls: list[str] | None = None,
        generation_type: str | None = None, callback_url: str | None = None,
        idempotency_key: str | None = None, endpoint_mode: str | None = None,
        include_unverified_fields: bool = False, strict_unverified_fields: bool = False,
    ) -> PreparedHttpRequest:
        if not prompt or not prompt.strip():
            raise ProviderRegistryError("EMPTY_PROMPT", "Compiled clip contained an empty prompt string; aborting before Higgsfield dispatch.")
        spec = self.resolve_model(str(plan.get("provider_id") or "seedance-2.0"), model_override=model_override)
        refs = _validate_url_list(reference_image_urls, field_name="reference_image_urls", code="INVALID_REFERENCE_URL")
        if spec.max_reference_images and len(refs) > spec.max_reference_images:
            raise ProviderRegistryError("TOO_MANY_REFERENCE_IMAGES", f"Higgsfield {spec.model_key} supports at most {spec.max_reference_images} reference image URL(s).")
        dur = snap_duration_to_model(_validate_clip_duration(clip, spec), spec)
        body: dict[str, Any] = {"prompt": prompt.strip(), "aspect_ratio": extract_clip_aspect_ratio(clip, plan), "duration": dur}
        if refs: body["image_url"] = refs[0]
        headers = {"Authorization": "Key [REDACTED]", "Content-Type": "application/json", "Accept": "application/json"}
        valid_idem = validate_idempotency_header(idempotency_key)
        if valid_idem: headers["Idempotency-Key"] = valid_idem
        return PreparedHttpRequest(self.adapter_id, "POST", f"{HIGGSFIELD_BASE_URL}/{spec.model_key.lstrip('/')}", headers, body, spec.model_key, spec.tier, spec.estimated_cost_micros_per_clip, self.retention_hours, {"availability": spec.availability, "duration": dur, "native_idempotency": True, "cost_basis": spec.cost_basis})

    def build_poll_request(self, task_id: str, *, status_url: str | None = None, endpoint_mode: str | None = None) -> PreparedHttpRequest:
        url = _validate_allowed_https_url(status_url, self.allowed_hosts, label="Higgsfield status_url") if status_url else f"{HIGGSFIELD_BASE_URL}/requests/{pct_encode(task_id)}/status"
        return PreparedHttpRequest(self.adapter_id, "GET", url, {"Authorization": "Key [REDACTED]", "Accept": "application/json"}, None, "", None, 0, self.retention_hours)

    def build_cancel_request(self, task_id: str, *, cancel_url: str | None = None) -> PreparedHttpRequest:
        url = _validate_allowed_https_url(cancel_url, self.allowed_hosts, label="Higgsfield cancel_url") if cancel_url else f"{HIGGSFIELD_BASE_URL}/requests/{pct_encode(task_id)}/cancel"
        return PreparedHttpRequest(self.adapter_id, "POST", url, {"Authorization": "Key [REDACTED]", "Accept": "application/json"}, None, "", None, 0, self.retention_hours)

    def parse_submit_response(
        self, http_status: int, resp_json: dict[str, Any], *,
        response_headers: dict[str, str] | None = None, model_key: str | None = None, endpoint_mode: str | None = None,
    ) -> NormalizedSubmitResult:
        retry_after = _parse_retry_after(response_headers)
        err_code = resp_json.get("code") or resp_json.get("error_code")
        msg = str(resp_json.get("detail") or resp_json.get("message") or resp_json.get("error") or "").strip()
        if http_status == 410:
            if model_key: self.mark_retired(model_key, reason=msg or "Higgsfield returned HTTP 410 (retired)")
            return NormalizedSubmitResult(False, "failed", None, None, None, [], False, False, None, 410, "retired", msg or "Model retired on Higgsfield (HTTP 410, not charged).", self.retention_hours)
        if http_status == 429:
            return NormalizedSubmitResult(False, "failed", None, None, None, [], False, True, retry_after, str(err_code or "account_queue_full"), None, msg or "Higgsfield queue full (429, unbilled). Retry with the same Idempotency-Key.", self.retention_hours)
        if http_status < 200 or http_status >= 300:
            if _is_moderation_rejection(err_code, msg):
                return NormalizedSubmitResult(False, "moderated", None, None, None, [], False, False, None, err_code or http_status, None, msg or "Prompt rejected by Higgsfield moderation (unbilled).", self.retention_hours)
            return NormalizedSubmitResult(False, "failed", None, None, None, [], False, http_status in (500, 502, 503, 504), retry_after, err_code or http_status, None, msg or f"Higgsfield rejected submission (HTTP {http_status}).", self.retention_hours)
        req_id = next((c.strip() for c in (resp_json.get("request_id"), resp_json.get("id")) if isinstance(c, str) and c.strip()), None)
        raw_status = resp_json.get("status_url") if isinstance(resp_json.get("status_url"), str) and resp_json.get("status_url").strip() else (f"{HIGGSFIELD_BASE_URL}/requests/{pct_encode(req_id)}/status" if req_id else None)
        raw_cancel = resp_json.get("cancel_url") if isinstance(resp_json.get("cancel_url"), str) and resp_json.get("cancel_url").strip() else (f"{HIGGSFIELD_BASE_URL}/requests/{pct_encode(req_id)}/cancel" if req_id else None)
        status_url = _validate_allowed_https_url(raw_status, self.allowed_hosts, label="Higgsfield status_url") if raw_status else None
        cancel_url = _validate_allowed_https_url(raw_cancel, self.allowed_hosts, label="Higgsfield cancel_url") if raw_cancel else None
        urls = extract_video_urls(resp_json)
        if not req_id and not urls:
            return NormalizedSubmitResult(False, "failed", None, None, None, [], False, False, None, http_status, None, "Higgsfield returned 2xx without request_id or output URL.", self.retention_hours)
        expires_at = resp_json.get("expires_at") if isinstance(resp_json.get("expires_at"), str) else None
        return NormalizedSubmitResult(True, "succeeded" if urls else "queued", req_id, status_url, cancel_url, urls, bool(urls), False, None, http_status, None, None, self.retention_hours, expires_at)

    def parse_poll_response(
        self, http_status: int, resp_json: dict[str, Any], *,
        response_headers: dict[str, str] | None = None, model_key: str | None = None,
    ) -> NormalizedPollResult:
        err_code = resp_json.get("code") or resp_json.get("error_code")
        msg = str(resp_json.get("detail") or resp_json.get("message") or resp_json.get("error") or "").strip()
        if http_status == 410:
            if model_key: self.mark_retired(model_key, reason=msg or "Higgsfield returned HTTP 410 (retired)")
            return NormalizedPollResult("failed", True, False, [], 410, "retired", msg or "Model retired on Higgsfield (HTTP 410).", self.retention_hours)
        if http_status < 200 or http_status >= 300:
            if _is_moderation_rejection(err_code, msg):
                return NormalizedPollResult("moderated", True, False, [], err_code or http_status, None, msg or "Flagged by Higgsfield moderation (unbilled).", self.retention_hours)
            return NormalizedPollResult("failed", http_status not in (429, 500, 502, 503, 504), False, [], http_status, None, msg or f"HTTP {http_status}", self.retention_hours)
        raw_state = str(resp_json.get("status") or resp_json.get("state") or "").strip().lower()
        urls = extract_video_urls(resp_json)
        expires_at = resp_json.get("expires_at") if isinstance(resp_json.get("expires_at"), str) else None
        err_msg = str(resp_json.get("error") or resp_json.get("message") or "").strip()
        if raw_state == "nsfw":
            return NormalizedPollResult("moderated", True, False, [], "nsfw", None, err_msg or "Output flagged by moderation (nsfw; unbilled).", self.retention_hours, expires_at)
        if raw_state in ("canceled", "cancelled"):
            return NormalizedPollResult("canceled", True, False, [], "canceled", None, err_msg or "Request canceled.", self.retention_hours, expires_at)
        if raw_state in ("completed", "succeeded"):
            if not urls:
                return NormalizedPollResult("failed", True, False, [], http_status, None, "Higgsfield reported completion without any valid HTTPS video URL.", self.retention_hours, expires_at)
            return NormalizedPollResult("succeeded", True, True, urls, http_status, None, None, self.retention_hours, expires_at)
        if raw_state in ("failed", "error"):
            if _is_moderation_rejection(err_code, err_msg):
                return NormalizedPollResult("moderated", True, False, [], err_code or raw_state, None, err_msg or "Output flagged by Higgsfield moderation (unbilled).", self.retention_hours, expires_at)
            return NormalizedPollResult("failed", True, False, [], raw_state, None, err_msg or "Higgsfield request failed.", self.retention_hours, expires_at)
        return NormalizedPollResult("queued" if raw_state == "queued" else "running", False, False, urls, http_status, None, None, self.retention_hours, expires_at)


class ProviderRegistry:
    def __init__(self) -> None:
        self._adapters: dict[str, ProviderAdapter] = {"kie": KieProviderAdapter(), "higgsfield": HiggsfieldProviderAdapter()}

    def get(self, adapter_id: str) -> ProviderAdapter:
        key = adapter_id.strip().lower()
        if key not in self._adapters:
            raise ProviderRegistryError("UNSUPPORTED_ADAPTER", f"Unsupported live adapter {adapter_id!r}. Registered: {', '.join(sorted(self._adapters))}.")
        return self._adapters[key]

    def live_adapter_ids(self) -> tuple[str, ...]:
        return tuple(self._adapters.keys())

    def mark_model_retired(self, adapter_id: str, model_key: str, reason: str = "code 410 retired") -> None:
        self.get(adapter_id).mark_retired(model_key, reason=reason)

    def describe_catalog(self) -> dict[str, Any]:
        return {
            "canonical_states": list(CANONICAL_JOB_STATES),
            "adapters": {
                aid: {
                    "adapter_id": a.adapter_id, "auth_scheme": a.auth_scheme, "retention_hours": a.retention_hours,
                    "native_idempotency": a.native_idempotency, "allowed_hosts": list(a.allowed_hosts),
                    "models": [m.to_public_dict() for m in a.list_models()],
                }
                for aid, a in self._adapters.items()
            },
        }


DEFAULT_REGISTRY = ProviderRegistry()
