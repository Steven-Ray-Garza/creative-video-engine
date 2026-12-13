#!/usr/bin/env python3
"""Optional Kie.ai unified video task adapter.

Defaults to --dry-run (zero network calls). Passing --live sends HTTPS requests
using KIE_API_KEY exclusively from environment variables.

Delegates payload construction and response normalization to tools.provider_registry
so dry-run previews match Studio live wire payloads byte-for-byte (AUD-07).
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.common import dumps_rfc8259, load_json_file
from tools.provider_registry import (
    DEFAULT_REGISTRY,
    KIE_BASE_URL,
    KIE_CREATE_TASK_URL,
    KIE_RECORD_INFO_URL,
    KIE_RETENTION_HOURS,
    extract_clip_prompt,
)

BASE_URL = KIE_BASE_URL
CREATE_TASK_ENDPOINT = KIE_CREATE_TASK_URL
RECORD_INFO_ENDPOINT = KIE_RECORD_INFO_URL
MEDIA_RETENTION_HOURS = KIE_RETENTION_HOURS
MEDIA_RETENTION_WARNING = (
    f"WARNING: Kie.ai hosted media expires after {KIE_RETENTION_HOURS} hours (14 days). "
    "Download and archive outputs immediately."
)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        raise urllib.error.HTTPError(req.full_url, code, f"Blocked redirect ({code}) to {newurl}", headers, fp)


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
    *,
    plan: dict[str, Any] | None = None,
    model_override: str | None = None,
    reference_image_urls: list[str] | None = None,
    generation_type: str | None = None,
    endpoint_mode: str | None = None,
) -> dict[str, Any]:
    adapter = DEFAULT_REGISTRY.get("kie")
    effective_plan = dict(plan or {"provider_id": provider_id})
    effective_plan.setdefault("provider_id", provider_id)
    prepared = adapter.build_submit_request(
        clip=clip,
        plan=effective_plan,
        prompt=extract_clip_prompt(clip),
        model_override=model_override,
        reference_image_urls=reference_image_urls,
        generation_type=generation_type,
        callback_url=callback_url,
        endpoint_mode=endpoint_mode,
    )
    return prepared.to_dry_run_dict()


def build_poll_request(task_id: str, *, endpoint_mode: str | None = None) -> dict[str, Any]:
    return DEFAULT_REGISTRY.get("kie").build_poll_request(task_id, endpoint_mode=endpoint_mode).to_dry_run_dict()


def _http_json(
    method: str,
    url: str,
    api_key: str,
    body: dict[str, Any] | None = None,
    timeout_s: float = 30.0,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    adapter = DEFAULT_REGISTRY.get("kie")
    data = json.dumps(body, allow_nan=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url=url, data=data, method=method, headers=adapter.build_auth_headers(api_key))
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw.strip() else {}), dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = {"raw_body": raw[:1000]}
        return exc.code, parsed, dict(exc.headers.items()) if exc.headers else {}


def submit_plan(
    plan: dict[str, Any],
    live: bool = False,
    callback_url: str | None = None,
    max_poll_attempts: int = 5,
    base_backoff_s: float = 2.0,
    rate_limiter: RateLimitGuard | None = None,
    model_override: str | None = None,
    reference_image_urls: list[str] | None = None,
    generation_type: str | None = None,
    endpoint_mode: str | None = None,
) -> dict[str, Any]:
    """Build (dry-run) or execute (live) Kie.ai tasks for all AI-generated clips in a compiled plan."""
    adapter = DEFAULT_REGISTRY.get("kie")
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

        prepared = adapter.build_submit_request(
            clip=clip,
            plan=plan,
            prompt=extract_clip_prompt(clip),
            model_override=model_override,
            reference_image_urls=reference_image_urls,
            generation_type=generation_type,
            callback_url=callback_url,
            endpoint_mode=endpoint_mode,
        )
        eff_mode = prepared.meta.get("endpoint_mode")
        if not live:
            tasks.append({
                "clip_id": clip["clip_id"],
                "mode": "dry_run",
                "create_request": prepared.to_dry_run_dict(),
                "poll_request_template": build_poll_request("<TASK_ID>", endpoint_mode=eff_mode),
                "estimated_cost_micros": prepared.estimated_cost_micros,
                "retention_hours": prepared.retention_hours,
                "rate_limit_policy": "20 requests / 10 seconds",
                "media_warning": MEDIA_RETENTION_WARNING,
            })
            continue

        guard.acquire()
        http_status, created, resp_headers = _http_json("POST", prepared.url, api_key=api_key, body=prepared.body)
        norm_sub = adapter.parse_submit_response(
            http_status, created, response_headers=resp_headers, model_key=prepared.model_key, endpoint_mode=eff_mode
        )
        task_id = norm_sub.task_id or ""
        poll_result: dict[str, Any] | None = None
        final_state = norm_sub.state
        if norm_sub.ok and task_id:
            for attempt in range(max_poll_attempts):
                time.sleep(base_backoff_s * (2 ** attempt))
                guard.acquire()
                poll_spec = adapter.build_poll_request(task_id, status_url=norm_sub.status_url, endpoint_mode=eff_mode)
                p_status, poll_result, p_headers = _http_json("GET", poll_spec.url, api_key=api_key)
                norm_poll = adapter.parse_poll_response(
                    p_status, poll_result, response_headers=p_headers, model_key=prepared.model_key
                )
                final_state = norm_poll.state
                if norm_poll.terminal:
                    break

        tasks.append({
            "clip_id": clip["clip_id"],
            "mode": "live",
            "task_id": task_id,
            "state": final_state,
            "availability_signal": norm_sub.availability_signal,
            "create_response": created,
            "poll_response": poll_result,
            "retention_hours": prepared.retention_hours,
            "media_warning": MEDIA_RETENTION_WARNING,
        })

    return {
        "adapter": "kie_adapter",
        "mode": "live" if live else "dry_run",
        "provider_id": provider_id,
        "retention_hours": KIE_RETENTION_HOURS,
        "media_warning": MEDIA_RETENTION_WARNING,
        "task_count": len(tasks),
        "tasks": tasks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Optional Kie.ai Video Task Adapter (defaults to --dry-run)")
    parser.add_argument("--plan", required=True, type=Path, help="Path to compiled render plan JSON")
    parser.add_argument("--callback-url", required=False, default=None)
    parser.add_argument("--model-override", required=False, default=None)
    parser.add_argument("--endpoint-mode", choices=("unified_market", "legacy_veo"), default=None)
    parser.add_argument("--dry-run", action="store_true", default=True, help="Print prepared requests without network calls (default)")
    parser.add_argument("--live", action="store_true", help="Execute live HTTPS calls using KIE_API_KEY env var")
    args = parser.parse_args(argv)

    plan = load_json_file(args.plan)
    result = submit_plan(
        plan,
        live=bool(args.live),
        callback_url=args.callback_url,
        model_override=args.model_override,
        endpoint_mode=args.endpoint_mode,
    )
    sys.stdout.write(dumps_rfc8259(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
