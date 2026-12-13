#!/usr/bin/env python3
"""Optional Higgsfield async lifecycle adapter (submit / status / cancel).

Defaults to --dry-run (zero network calls). Live requests require --live and
HIGGSFIELD_API_KEY (single KEY_ID:KEY_SECRET string) from environment variables.

Delegates payload construction and response normalization to tools.provider_registry
so dry-run previews match Studio live wire payloads byte-for-byte (AUD-03 / AUD-07).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.common import dumps_rfc8259, load_json_file
from tools.provider_registry import (
    DEFAULT_REGISTRY,
    HIGGSFIELD_BASE_URL,
    HIGGSFIELD_RETENTION_HOURS,
    extract_clip_prompt,
    pct_encode,
)

BASE_URL = HIGGSFIELD_BASE_URL
MEDIA_RETENTION_HOURS = HIGGSFIELD_RETENTION_HOURS
MEDIA_RETENTION_WARNING = (
    f"WARNING: Higgsfield hosted media expires after {HIGGSFIELD_RETENTION_HOURS} hours (7 days). "
    "Download and archive outputs promptly."
)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        raise urllib.error.HTTPError(req.full_url, code, f"Blocked redirect ({code}) to {newurl}", headers, fp)


def build_lifecycle_requests(
    clip: dict[str, Any],
    provider_id: str,
    job_id_placeholder: str = "<REQUEST_ID>",
    extra_workflow_params: dict[str, Any] | None = None,
    *,
    plan: dict[str, Any] | None = None,
    model_override: str | None = None,
    reference_image_urls: list[str] | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    adapter = DEFAULT_REGISTRY.get("higgsfield")
    effective_plan = dict(plan or {"provider_id": provider_id})
    effective_plan.setdefault("provider_id", provider_id)
    prepared_sub = adapter.build_submit_request(
        clip=clip,
        plan=effective_plan,
        prompt=extract_clip_prompt(clip) or "<PROMPT>",
        model_override=model_override,
        reference_image_urls=reference_image_urls,
        idempotency_key=idempotency_key,
    )
    sub_dict = prepared_sub.to_dry_run_dict()
    if extra_workflow_params and isinstance(sub_dict.get("body"), dict):
        sub_dict["body"]["workflow_passthrough"] = dict(extra_workflow_params)
    cancel_req = adapter.build_cancel_request(job_id_placeholder)
    return {
        "submit": sub_dict,
        "status": adapter.build_poll_request(job_id_placeholder).to_dry_run_dict(),
        "cancel": cancel_req.to_dry_run_dict() if cancel_req else None,
        "delete_data": {
            "method": "DELETE",
            "url": f"{HIGGSFIELD_BASE_URL}/requests/{pct_encode(job_id_placeholder)}/data",
            "deprecated_dry_run_shim": True,
        },
        "estimated_cost_micros": prepared_sub.estimated_cost_micros,
        "retention_hours": prepared_sub.retention_hours,
    }


def _http_call(
    method: str,
    url: str,
    api_key: str,
    body: dict[str, Any] | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    adapter = DEFAULT_REGISTRY.get("higgsfield")
    headers = adapter.build_auth_headers(api_key)
    if extra_headers:
        for k, v in extra_headers.items():
            if k.lower() != "authorization":
                headers[k] = v
    data = json.dumps(body, allow_nan=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url=url, data=data, method=method, headers=headers)
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        with opener.open(req, timeout=30.0) as resp:
            raw = resp.read().decode("utf-8").strip()
            return resp.status, (json.loads(raw) if raw else {"status": resp.status}), dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace").strip()
        try:
            parsed = json.loads(raw) if raw else {"error": str(exc)}
        except Exception:
            parsed = {"raw_body": raw[:1000]}
        return exc.code, parsed, dict(exc.headers.items()) if exc.headers else {}


def run_action(
    action: str,
    plan: dict[str, Any] | None = None,
    provider_id: str = "seedance-2.0",
    job_id: str = "<REQUEST_ID>",
    live: bool = False,
    extra_workflow_params: dict[str, Any] | None = None,
    model_override: str | None = None,
    reference_image_urls: list[str] | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    adapter = DEFAULT_REGISTRY.get("higgsfield")
    api_key = ""
    if live:
        api_key = os.environ.get("HIGGSFIELD_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("HIGGSFIELD_API_KEY environment variable (KEY_ID:KEY_SECRET) is required for --live mode.")

    if action == "submit":
        if plan is None:
            raise ValueError("--plan is required for submit action.")
        pid = str(plan["provider_id"])
        results: list[dict[str, Any]] = []
        tasks: list[dict[str, Any]] = []
        for idx, clip in enumerate(plan.get("clips", [])):
            if clip.get("source_type") != "ai_generated":
                skipped = {"clip_id": clip["clip_id"], "skipped": True, "reason": "real_footage_segment"}
                results.append(skipped)
                tasks.append(skipped)
                continue
            reqs = build_lifecycle_requests(
                clip, pid, plan=plan, extra_workflow_params=extra_workflow_params,
                model_override=model_override, reference_image_urls=reference_image_urls,
                idempotency_key=f"{idempotency_key}:c{idx}" if idempotency_key else None,
            )
            if not live:
                entry = {
                    "clip_id": clip["clip_id"],
                    "mode": "dry_run",
                    "create_request": reqs["submit"],
                    "poll_request_template": reqs["status"],
                    "lifecycle": reqs,
                    "estimated_cost_micros": reqs["estimated_cost_micros"],
                    "retention_hours": reqs["retention_hours"],
                }
            else:
                sub = reqs["submit"]
                status_code, resp, resp_headers = _http_call("POST", sub["url"], api_key=api_key, body=sub["body"], extra_headers=sub.get("headers"))
                norm = adapter.parse_submit_response(status_code, resp, response_headers=resp_headers)
                entry = {
                    "clip_id": clip["clip_id"],
                    "mode": "live",
                    "request_id": norm.task_id,
                    "state": norm.state,
                    "billed": norm.billed,
                    "retryable": norm.retryable,
                    "retry_after_s": norm.retry_after_s,
                    "response": resp,
                }
            results.append(entry)
            tasks.append(entry)
        return {
            "adapter": "higgsfield_adapter",
            "action": action,
            "mode": "live" if live else "dry_run",
            "retention_hours": HIGGSFIELD_RETENTION_HOURS,
            "media_warning": MEDIA_RETENTION_WARNING,
            "tasks": tasks,
            "jobs": results,
        }

    if action == "status":
        req_spec = adapter.build_poll_request(job_id).to_dry_run_dict()
    elif action == "cancel":
        cancel_prep = adapter.build_cancel_request(job_id)
        req_spec = cancel_prep.to_dry_run_dict() if cancel_prep else {}
    elif action == "delete_data":
        if live:
            raise NotImplementedError(
                "Higgsfield live 'delete_data' is unsupported under the current /requests API; "
                "outputs expire automatically after 168 hours (7 days)."
            )
        req_spec = {
            "method": "DELETE",
            "url": f"{HIGGSFIELD_BASE_URL}/requests/{pct_encode(job_id)}/data",
            "deprecated_dry_run_shim": True,
        }
    else:
        raise ValueError(f"Unsupported action {action!r}. Choose from: submit, status, cancel, delete_data.")

    if not live:
        return {"adapter": "higgsfield_adapter", "action": action, "mode": "dry_run", "request": req_spec}
    status_code, resp, resp_headers = _http_call(req_spec["method"], req_spec["url"], api_key=api_key)
    out: dict[str, Any] = {"adapter": "higgsfield_adapter", "action": action, "mode": "live", "http_status": status_code, "response": resp}
    if action == "status":
        norm = adapter.parse_poll_response(status_code, resp, response_headers=resp_headers)
        out["canonical_state"] = norm.state
        out["billed"] = norm.billed
        out["output_urls"] = norm.output_urls
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Optional Higgsfield Async Lifecycle Adapter (defaults to --dry-run)")
    parser.add_argument("--action", default="submit", choices=["submit", "status", "cancel", "delete_data"])
    parser.add_argument("--plan", required=False, type=Path)
    parser.add_argument("--provider", default="seedance-2.0")
    parser.add_argument("--model-override", required=False, default=None)
    parser.add_argument("--job-id", default="<REQUEST_ID>")
    parser.add_argument("--dry-run", action="store_true", default=True)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)

    plan = load_json_file(args.plan) if args.plan else None
    out = run_action(
        action=args.action, plan=plan, provider_id=args.provider, job_id=args.job_id,
        live=bool(args.live), model_override=args.model_override,
    )
    sys.stdout.write(dumps_rfc8259(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
