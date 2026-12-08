#!/usr/bin/env python3
"""Optional Kie.ai unified video task adapter.

Defaults to --dry-run (zero network calls). Passing --live sends HTTPS requests
using KIE_API_KEY exclusively from environment variables.

Includes:
  - Unified POST /api/v1/jobs/createTask (veo-3-1, kling-3.0, seedance-2.0, optional gemini-omni)
  - callBackUrl support
  - Polling GET /api/v1/jobs/recordInfo with exponential backoff
  - Client-side 20 requests / 10 seconds sliding-window rate-limit guard
  - 14-day media download retention warning
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.common import dumps_rfc8259, load_json_file

BASE_URL = "https://api.kie.ai"
CREATE_TASK_ENDPOINT = f"{BASE_URL}/api/v1/jobs/createTask"
RECORD_INFO_ENDPOINT = f"{BASE_URL}/api/v1/jobs/recordInfo"
MEDIA_RETENTION_WARNING = (
    "WARNING: Kie.ai hosted media expires after 14 days. Download and archive outputs immediately."
)

PROVIDER_TO_KIE_MODEL = {
    "veo-3.1": "veo-3-1",
    "kling-3.0": "kling-3.0",
    "seedance-2.0": "seedance-2.0",
    "gemini-omni": "gemini-omni",
}


class RateLimitGuard:
    """Sliding-window client-side rate limiter (default: 20 requests per 10 seconds)."""

    def __init__(
        self,
        max_requests: int = 20,
        window_seconds: float = 10.0,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._clock = clock
        self._sleeper = sleeper
        self._timestamps: collections.deque[float] = collections.deque()

    def acquire(self) -> float:
        """Record a request slot, sleeping if window quota is saturated. Returns sleep seconds."""
        now = self._clock()
        while self._timestamps and (now - self._timestamps[0]) >= self.window_seconds:
            self._timestamps.popleft()

        slept = 0.0
        if len(self._timestamps) >= self.max_requests:
            wait = self.window_seconds - (now - self._timestamps[0])
            if wait > 0:
                self._sleeper(wait)
                slept = wait
                now = self._clock()
                while self._timestamps and (now - self._timestamps[0]) >= self.window_seconds:
                    self._timestamps.popleft()

        self._timestamps.append(now)
        return slept


def build_create_task_request(
    clip: dict[str, Any],
    provider_id: str,
    callback_url: str | None = None,
) -> dict[str, Any]:
    kie_model = PROVIDER_TO_KIE_MODEL.get(provider_id, provider_id)
    params = dict(clip.get("api_parameters", {}))
    payload: dict[str, Any] = {
        "model": kie_model,
        "input": {
            "prompt": clip["rendered_prompt"],
            "aspect_ratio": params.get("aspect_ratio"),
            "resolution": params.get("resolution"),
            "duration": params.get("duration_s"),
        },
    }
    if "negative_prompt" in params:
        payload["input"]["negative_prompt"] = params["negative_prompt"]
    if "generate_audio" in params:
        payload["input"]["generate_audio"] = params["generate_audio"]
    if callback_url:
        payload["callBackUrl"] = callback_url
    return {
        "method": "POST",
        "url": CREATE_TASK_ENDPOINT,
        "body": payload,
    }


def build_poll_request(task_id: str) -> dict[str, Any]:
    qs = urllib.parse.urlencode({"taskId": task_id})
    return {
        "method": "GET",
        "url": f"{RECORD_INFO_ENDPOINT}?{qs}",
    }


def _http_json(
    method: str,
    url: str,
    api_key: str,
    body: dict[str, Any] | None = None,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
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
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8"))


def submit_plan(
    plan: dict[str, Any],
    live: bool = False,
    callback_url: str | None = None,
    max_poll_attempts: int = 5,
    base_backoff_s: float = 2.0,
    rate_limiter: RateLimitGuard | None = None,
) -> dict[str, Any]:
    """Build (dry-run) or execute (live) Kie.ai tasks for all AI-generated clips in a compiled plan."""
    guard = rate_limiter or RateLimitGuard(max_requests=20, window_seconds=10.0)
    provider_id = str(plan["provider_id"])
    tasks: list[dict[str, Any]] = []

    api_key = ""
    if live:
        api_key = os.environ.get("KIE_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("KIE_API_KEY environment variable is required for --live mode.")

    for clip in plan.get("clips", []):
        if clip.get("source_type") != "ai_generated":
            tasks.append({"clip_id": clip["clip_id"], "skipped": True, "reason": "real_footage_segment"})
            continue

        req_spec = build_create_task_request(clip, provider_id, callback_url=callback_url)
        if not live:
            tasks.append({
                "clip_id": clip["clip_id"],
                "mode": "dry_run",
                "create_request": req_spec,
                "poll_request_template": build_poll_request("<TASK_ID>"),
                "rate_limit_policy": "20 requests / 10 seconds",
                "media_warning": MEDIA_RETENTION_WARNING,
            })
            continue

        guard.acquire()
        created = _http_json("POST", req_spec["url"], api_key=api_key, body=req_spec["body"])
        task_id = str(created.get("data", {}).get("taskId", ""))
        poll_result: dict[str, Any] | None = None
        if task_id:
            for attempt in range(max_poll_attempts):
                delay = base_backoff_s * (2 ** attempt)
                time.sleep(delay)
                guard.acquire()
                poll_spec = build_poll_request(task_id)
                poll_result = _http_json("GET", poll_spec["url"], api_key=api_key)
                state = str(poll_result.get("data", {}).get("state", "")).lower()
                if state in ("success", "completed", "failed", "error"):
                    break

        tasks.append({
            "clip_id": clip["clip_id"],
            "mode": "live",
            "task_id": task_id,
            "create_response": created,
            "poll_response": poll_result,
            "media_warning": MEDIA_RETENTION_WARNING,
        })

    return {
        "adapter": "kie_adapter",
        "mode": "live" if live else "dry_run",
        "provider_id": provider_id,
        "media_warning": MEDIA_RETENTION_WARNING,
        "task_count": len(tasks),
        "tasks": tasks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Optional Kie.ai Video Task Adapter (defaults to --dry-run)")
    parser.add_argument("--plan", required=True, type=Path, help="Path to compiled render plan JSON")
    parser.add_argument("--callback-url", required=False, default=None)
    parser.add_argument("--dry-run", action="store_true", default=True, help="Print prepared requests without network calls (default)")
    parser.add_argument("--live", action="store_true", help="Execute live HTTPS calls using KIE_API_KEY env var")
    args = parser.parse_args(argv)

    plan = load_json_file(args.plan)
    result = submit_plan(plan, live=bool(args.live), callback_url=args.callback_url)
    sys.stdout.write(dumps_rfc8259(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
