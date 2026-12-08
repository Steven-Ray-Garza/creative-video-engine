#!/usr/bin/env python3
"""Optional Higgsfield async lifecycle adapter (submit / status / cancel / delete).

Defaults to --dry-run (zero network calls). Live requests require --live and
HIGGSFIELD_API_KEY from environment variables.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.common import dumps_rfc8259, load_json_file

BASE_URL = "https://platform.higgsfield.ai/v1"

# Per-workflow schema passthrough map (never hardcodes undocumented parameters)
WORKFLOW_SCHEMAS: dict[str, dict[str, Any]] = {
    "kling-3.0": {
        "endpoint": f"{BASE_URL}/jobs/kling-3.0",
        "passthrough_keys": ["aspect_ratio", "resolution", "duration_s", "negative_prompt", "generate_audio", "first_last_frame"],
    },
    "seedance-2.0": {
        "endpoint": f"{BASE_URL}/jobs/seedance-2.0",
        "passthrough_keys": ["aspect_ratio", "resolution", "duration_s", "reference_images_count", "generate_audio"],
    },
    "veo-3.1": {
        "endpoint": f"{BASE_URL}/jobs/veo-3.1",
        "passthrough_keys": ["aspect_ratio", "resolution", "duration_s", "generate_audio", "reference_images_count"],
    },
}


def build_lifecycle_requests(
    clip: dict[str, Any],
    provider_id: str,
    job_id_placeholder: str = "<JOB_ID>",
    extra_workflow_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    wf = WORKFLOW_SCHEMAS.get(
        provider_id,
        {"endpoint": f"{BASE_URL}/jobs/{provider_id}", "passthrough_keys": ["aspect_ratio", "resolution", "duration_s"]},
    )
    params = clip.get("api_parameters", {})
    body: dict[str, Any] = {"prompt": clip["rendered_prompt"]}
    for key in wf["passthrough_keys"]:
        if key in params:
            body[key] = params[key]
    if extra_workflow_params:
        body["workflow_passthrough"] = dict(extra_workflow_params)

    endpoint = wf["endpoint"]
    return {
        "submit": {"method": "POST", "url": endpoint, "body": body},
        "status": {"method": "GET", "url": f"{endpoint}/{job_id_placeholder}"},
        "cancel": {"method": "POST", "url": f"{endpoint}/{job_id_placeholder}/cancel"},
        "delete_data": {"method": "DELETE", "url": f"{endpoint}/{job_id_placeholder}/data"},
    }


def _http_call(method: str, url: str, api_key: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    data = json.dumps(body, allow_nan=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url=url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=30.0) as resp:
        raw = resp.read().decode("utf-8").strip()
        return json.loads(raw) if raw else {"status": resp.status}


def run_action(
    action: str,
    plan: dict[str, Any] | None = None,
    provider_id: str = "kling-3.0",
    job_id: str = "<JOB_ID>",
    live: bool = False,
    extra_workflow_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    api_key = ""
    if live:
        api_key = os.environ.get("HIGGSFIELD_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("HIGGSFIELD_API_KEY environment variable is required for --live mode.")

    if action == "submit":
        if plan is None:
            raise ValueError("--plan is required for submit action.")
        pid = str(plan["provider_id"])
        results: list[dict[str, Any]] = []
        for clip in plan.get("clips", []):
            if clip.get("source_type") != "ai_generated":
                results.append({"clip_id": clip["clip_id"], "skipped": True, "reason": "real_footage_segment"})
                continue
            reqs = build_lifecycle_requests(clip, pid, extra_workflow_params=extra_workflow_params)
            if not live:
                results.append({"clip_id": clip["clip_id"], "mode": "dry_run", "lifecycle": reqs})
            else:
                sub = reqs["submit"]
                resp = _http_call("POST", sub["url"], api_key=api_key, body=sub["body"])
                results.append({"clip_id": clip["clip_id"], "mode": "live", "response": resp})
        return {"adapter": "higgsfield_adapter", "action": action, "mode": "live" if live else "dry_run", "jobs": results}

    dummy_clip = {"rendered_prompt": "", "api_parameters": {}}
    reqs = build_lifecycle_requests(dummy_clip, provider_id, job_id_placeholder=job_id)
    if action not in reqs:
        raise ValueError(f"Unsupported action {action!r}. Choose from: submit, status, cancel, delete_data.")
    req_spec = reqs[action]
    if not live:
        return {"adapter": "higgsfield_adapter", "action": action, "mode": "dry_run", "request": req_spec}
    resp = _http_call(req_spec["method"], req_spec["url"], api_key=api_key)
    return {"adapter": "higgsfield_adapter", "action": action, "mode": "live", "response": resp}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Optional Higgsfield Async Lifecycle Adapter (defaults to --dry-run)")
    parser.add_argument("--action", default="submit", choices=["submit", "status", "cancel", "delete_data"])
    parser.add_argument("--plan", required=False, type=Path)
    parser.add_argument("--provider", default="kling-3.0")
    parser.add_argument("--job-id", default="<JOB_ID>")
    parser.add_argument("--dry-run", action="store_true", default=True)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)

    plan = load_json_file(args.plan) if args.plan else None
    out = run_action(action=args.action, plan=plan, provider_id=args.provider, job_id=args.job_id, live=bool(args.live))
    sys.stdout.write(dumps_rfc8259(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
