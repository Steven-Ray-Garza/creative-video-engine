#!/usr/bin/env python3
"""Unified Verification & Adversarial Test Gate for creative-video-engine.

Exits non-zero on any failure. Prints observed counts for every gate.
"""

from __future__ import annotations

import ast
import copy
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from adapters import higgsfield_adapter, kie_adapter, manual_handoff
from scripts import build_adapters
from tools import compiler as cve_compiler
from tools import mcp_server
from tools.common import (
    ComplianceViolationError,
    ProviderConstraintError,
    UnresolvedVariableError,
    dumps_rfc8259,
    list_template_variables,
    load_json_file,
    loads_rfc8259,
)

try:
    from jsonschema import Draft202012Validator
except ImportError:
    Draft202012Validator = None  # type: ignore[assignment]

try:
    import yaml as pyyaml  # type: ignore[import-not-found]
except ImportError:
    pyyaml = None

SKIP_DIRS = {".git", "__pycache__", ".venv", "venv", ".pytest_cache", "out"}
FORBIDDEN_EXTS = {".pem", ".key", ".pfx", ".p12", ".env", ".sqlite", ".db"}
SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

SECRET_PATTERNS = [
    (re.compile(r"AIza[0-9A-Za-z\-_]{35}"), "Google API key"),
    (re.compile(r"sk-[0-9A-Za-z]{20,}"), "Secret API token"),
    (re.compile(r"ghp_[0-9A-Za-z]{36}"), "GitHub token"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "AWS key"),
    (re.compile(r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----"), "Private key"),
]
LOCAL_PATH_PATTERNS = [
    (re.compile(r"(?i)[A-Z]:\\Users\\[A-Za-z0-9._-]+\\"), "Hardcoded Windows user path"),
    (re.compile(r"/Users/[A-Za-z0-9._-]+/"), "Hardcoded macOS user path"),
    (re.compile(r"/home/[A-Za-z0-9._-]+/"), "Hardcoded Linux user path"),
]


def iter_repo_files() -> list[Path]:
    found: list[Path] = []
    for p in sorted(REPO_ROOT.rglob("*")):
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        if p.is_file():
            found.append(p)
    return found


def gate_python_ast() -> None:
    py_files = [p for p in iter_repo_files() if p.suffix == ".py"]
    for p in py_files:
        ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
    print(f"[PASS] Gate 1 (Python AST): {len(py_files)} .py file(s) parsed cleanly.")


def gate_rfc8259_json() -> None:
    json_files = [p for p in iter_repo_files() if p.suffix == ".json"]
    for p in json_files:
        load_json_file(p)
    # Negative RFC-8259 check
    for bad in ('{"x": NaN}', '{"x": Infinity}'):
        try:
            loads_rfc8259(bad)
            raise AssertionError(f"RFC-8259 parser failed to reject {bad}")
        except ProviderConstraintError:
            pass
    print(f"[PASS] Gate 2 (Strict RFC-8259 JSON): {len(json_files)} .json file(s) valid + NaN/Infinity rejected.")


def gate_draft202012_schemas() -> None:
    schema_files = sorted((REPO_ROOT / "schemas").glob("*.schema.json"))
    assert len(schema_files) == 3, f"Expected 3 Draft 2020-12 schemas, found {len(schema_files)}"
    assert Draft202012Validator is not None, "jsonschema is required for Draft 2020-12 verification."

    schemas: dict[str, Any] = {}
    for sf in schema_files:
        s = load_json_file(sf)
        assert s.get("$schema") == "https://json-schema.org/draft/2020-12/schema"
        Draft202012Validator.check_schema(s)
        schemas[sf.name] = s

    brand = load_json_file(REPO_ROOT / "examples" / "sample_brand.json")
    Draft202012Validator(schemas["master_brand.schema.json"]).validate(brand)

    brief_validator = Draft202012Validator(schemas["canonical_brief.schema.json"])
    plan_validator = Draft202012Validator(schemas["compiled_render_plan.schema.json"])

    tpl_files = sorted((REPO_ROOT / "templates").glob("*.json"))
    assert len(tpl_files) == 7, f"Expected 7 templates, found {len(tpl_files)}"
    for tf in tpl_files:
        tpl = load_json_file(tf)
        fill = {v: ("16:9" if v == "ASPECT_RATIO" else f"sample_{v.lower()}") for v in list_template_variables(tpl)}
        resolved = cve_compiler.resolve_brief(brand, tpl, fill)
        brief_validator.validate(resolved)
        plan = cve_compiler.compile_video_plan(brand, tpl, "veo-3.1", fill)
        plan_validator.validate(plan)

    print(
        f"[PASS] Gate 3 (Draft 2020-12 Schemas): {len(schema_files)} schemas meta-validated; "
        f"1 brand + {len(tpl_files)} resolved briefs + {len(tpl_files)} compiled plans validated."
    )


def _validate_yaml_stdlib(text: str) -> None:
    """Strict stdlib YAML structure & indentation validator for GitHub Actions workflows."""
    lines = text.splitlines()
    assert lines, "YAML file is empty"
    top_keys: set[str] = set()
    for lineno, raw in enumerate(lines, start=1):
        if "\t" in raw:
            raise AssertionError(f"Tab indentation forbidden in YAML at line {lineno}")
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        assert indent % 2 == 0, f"Odd indentation ({indent} spaces) at line {lineno}: {raw!r}"
        if indent == 0:
            assert ":" in stripped, f"Top-level YAML entry missing ':' at line {lineno}"
            top_keys.add(stripped.split(":", 1)[0].strip())
    for req in ("name", "on", "jobs"):
        assert req in top_keys, f"CI workflow missing required top-level key {req!r}"
    assert "3.10" in text and "3.11" in text and "3.12" in text, "CI matrix must include Python 3.10, 3.11, 3.12"


def gate_ci_yaml() -> None:
    ci_path = REPO_ROOT / ".github" / "workflows" / "ci.yml"
    raw = ci_path.read_text(encoding="utf-8")
    if pyyaml is not None:
        parsed = pyyaml.safe_load(raw)
        assert isinstance(parsed, dict) and "jobs" in parsed
        mode = "pyyaml"
    else:
        _validate_yaml_stdlib(raw)
        mode = "stdlib-strict"
    print(f"[PASS] Gate 4 (CI YAML Validation): .github/workflows/ci.yml validated cleanly ({mode}).")


def gate_skills_frontmatter() -> None:
    skill_mds = sorted((REPO_ROOT / "skills").glob("*/SKILL.md"))
    assert len(skill_mds) == 5, f"Expected 5 skills, found {len(skill_mds)}"
    for smd in skill_mds:
        meta = build_adapters.parse_yaml_frontmatter(smd.read_text(encoding="utf-8"))
        name = meta.get("name", "")
        desc = meta.get("description", "")
        assert name == smd.parent.name, f"Folder/frontmatter name mismatch: {smd.parent.name} != {name}"
        assert 1 <= len(name) <= 64 and SKILL_NAME_RE.match(name), f"Invalid agentskills.io name: {name!r}"
        assert 10 <= len(desc) <= 1024, f"Invalid description length in {smd}"
    print(f"[PASS] Gate 5 (agentskills.io Frontmatter): {len(skill_mds)} skill module(s) verified.")


def gate_derived_sync() -> None:
    rc = build_adapters.main(["--check"])
    assert rc == 0, "Derived artifacts (AGENTS.md / dist/) are out of sync."
    print("[PASS] Gate 6 (Zero-Drift Derived Sync): root AGENTS.md + 4 dist/ artifacts verified.")


def gate_hygiene_secrets() -> None:
    all_files = iter_repo_files()
    for p in all_files:
        rel = p.relative_to(REPO_ROOT).as_posix()
        assert p.suffix.lower() not in FORBIDDEN_EXTS, f"Forbidden file extension: {rel}"
        raw = p.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM detected: {rel}"
        assert b"\r\n" not in raw, f"CRLF detected: {rel}"
        text = raw.decode("utf-8")
        if rel == "scripts/validate.py":
            continue
        for pat, label in SECRET_PATTERNS:
            assert not pat.search(text), f"{label} leaked in {rel}"
        for pat, label in LOCAL_PATH_PATTERNS:
            assert not pat.search(text), f"{label} leaked in {rel}"
    print(f"[PASS] Gate 7 (Hygiene & Secret Guard): {len(all_files)} file(s) clean (UTF-8 no BOM, LF, zero secrets/local paths).")


def gate_golden_renders() -> None:
    brand = load_json_file(REPO_ROOT / "examples" / "sample_brand.json")
    tpl06 = load_json_file(REPO_ROOT / "templates" / "06_problem_solution_narrative.json")
    vars06 = load_json_file(REPO_ROOT / "examples" / "sample_vars_06_narrative.json")
    plan_schema = load_json_file(REPO_ROOT / "schemas" / "compiled_render_plan.schema.json")
    validator = Draft202012Validator(plan_schema)

    tested = []
    for pid in ("veo-3.1", "kling-3.0", "seedance-2.0", "gemini-omni"):
        plan = cve_compiler.compile_video_plan(brand, tpl06, pid, vars06, compliance_profile="tiktok_shop")
        validator.validate(plan)
        ai_clips = [c for c in plan["clips"] if c["source_type"] == "ai_generated"]
        assert ai_clips, f"No AI clips rendered for {pid}"
        for c in ai_clips:
            txt = c["rendered_prompt"]
            for tag in ("[Cinematography]", "[Subject]", "[Action]", "[Context]", "[Style & Ambiance]", "[Audio]"):
                assert tag in txt, f"Missing five-part tag {tag} for {pid}"
            if pid == "veo-3.1":
                assert c["duration_s"] == 8.0, f"veo-3.1 1080p clip must be 8s, got {c['duration_s']}"
                assert "negative_prompt" not in c["api_parameters"], "veo-3.1 must not emit negative_prompt"
                assert "completely free of" in txt, "veo-3.1 must use positive exclusion phrasing"
            elif pid == "kling-3.0":
                assert "negative_prompt" in c["api_parameters"], "kling-3.0 should emit negative_prompt"
        tested.append(f"{pid}({plan['clip_count']} clips)")
    print(f"[PASS] Gate 8 (Golden Renders): 4 providers verified — {', '.join(tested)}.")


def gate_adversarial_tests() -> None:
    brand = load_json_file(REPO_ROOT / "examples" / "sample_brand.json")
    tpl01 = load_json_file(REPO_ROOT / "templates" / "01_problem_agitation_hook.json")
    vars01 = load_json_file(REPO_ROOT / "examples" / "sample_vars_01_hook.json")
    tpl02 = load_json_file(REPO_ROOT / "templates" / "02_customer_testimonial.json")
    tpl06 = load_json_file(REPO_ROOT / "templates" / "06_problem_solution_narrative.json")
    vars06 = load_json_file(REPO_ROOT / "examples" / "sample_vars_06_narrative.json")
    checks = 0

    # 1. 1:1 rejected on veo-3.1
    v_sq = dict(vars01, ASPECT_RATIO="1:1")
    try:
        cve_compiler.compile_video_plan(brand, tpl01, "veo-3.1", v_sq)
        raise AssertionError("1:1 was not rejected on veo-3.1")
    except ProviderConstraintError:
        checks += 1

    # 2. Unresolved {{VAR}} fails loudly with exit code 2 (library + CLI)
    try:
        cve_compiler.compile_video_plan(brand, tpl01, "veo-3.1", {"ASPECT_RATIO": "9:16"})
        raise AssertionError("Unresolved {{VAR}} did not raise")
    except UnresolvedVariableError as exc:
        assert exc.exit_code == 2
        checks += 1
    proc_u = subprocess.run(
        [sys.executable, "tools/compiler.py", "compile", "--brand", "examples/sample_brand.json",
         "--template", "templates/01_problem_agitation_hook.json", "--provider", "veo-3.1"],
        cwd=str(REPO_ROOT), capture_output=True, text=True,
    )
    assert proc_u.returncode == 2, f"Expected CLI exit code 2 for unresolved vars, got {proc_u.returncode}"
    checks += 1

    # 3. 7s shot on veo-3.1: rejected in strict mode, snapped strictly to [4, 6, 8] in default mode,
    #    and 1080p / 4K forces 8s (never emits 3s, 5.5s, or 7s)
    b7 = cve_compiler.resolve_brief(brand, tpl01, vars01)
    b7["export_specs"]["resolution"] = "720p"
    b7["shots"][0]["duration_s"] = 7
    try:
        cve_compiler.compile_video_plan(brand, b7, "veo-3.1", strict_durations=True)
        raise AssertionError("strict_durations did not reject 7s on veo-3.1")
    except ProviderConstraintError:
        checks += 1

    p7 = cve_compiler.compile_video_plan(brand, b7, "veo-3.1", strict_durations=False)
    assert p7["clips"][0]["duration_s"] in (4.0, 6.0, 8.0) and p7["clips"][0]["duration_s"] == 8.0
    checks += 1

    for odd_d in (3, 5.5, 7):
        for res in ("1080p", "4K"):
            bx = copy.deepcopy(b7)
            bx["export_specs"]["resolution"] = res
            bx["shots"][0]["duration_s"] = odd_d
            px = cve_compiler.compile_video_plan(brand, bx, "veo-3.1")
            assert all(c["duration_s"] == 8.0 for c in px["clips"]), f"{res} failed to force 8s for {odd_d}s"
    checks += 1

    # 4. TikTok Shop compliance profile exits 4 on:
    #    (a) template 02, (b) synthetic voice, (c) missing real_footage, (d) unsubstantiated AI before/after claim
    fill02 = {v: ("16:9" if v == "ASPECT_RATIO" else f"val_{v.lower()}") for v in list_template_variables(tpl02)}
    try:
        cve_compiler.compile_video_plan(brand, tpl02, "veo-3.1", fill02, compliance_profile="tiktok_shop")
        raise AssertionError("tiktok_shop failed to reject template 02")
    except ComplianceViolationError as exc:
        assert exc.exit_code == 4
        checks += 1

    base_ok = cve_compiler.resolve_brief(brand, tpl06, vars06)

    # (b) synthetic voice
    b_synth = copy.deepcopy(base_ok)
    b_synth["shots"][0]["audio_intent"] = "synthetic_vo"
    try:
        cve_compiler.compile_video_plan(brand, b_synth, "veo-3.1", compliance_profile="tiktok_shop")
        raise AssertionError("tiktok_shop failed to reject synthetic_vo")
    except ComplianceViolationError as exc:
        assert exc.exit_code == 4
        checks += 1

    # (c) missing real_footage
    b_noreal = copy.deepcopy(base_ok)
    for s in b_noreal["shots"]:
        s["source_type"] = "ai_generated"
    try:
        cve_compiler.compile_video_plan(brand, b_noreal, "veo-3.1", compliance_profile="tiktok_shop")
        raise AssertionError("tiktok_shop failed to reject missing real_footage")
    except ComplianceViolationError as exc:
        assert exc.exit_code == 4
        checks += 1

    # (d) unsubstantiated AI before/after claim + CLI exit code 4 check
    b_ba = copy.deepcopy(base_ok)
    b_ba["shots"][0]["claims"] = [{"text": "Clears skin overnight", "is_before_after": True, "evidence_ref": None}]
    try:
        cve_compiler.compile_video_plan(brand, b_ba, "veo-3.1", compliance_profile="tiktok_shop")
        raise AssertionError("tiktok_shop failed to reject AI before/after claim")
    except ComplianceViolationError as exc:
        assert exc.exit_code == 4
        checks += 1

    tmp_ba = REPO_ROOT / "out" / "_tmp_ba_brief.json"
    tmp_ba.parent.mkdir(parents=True, exist_ok=True)
    tmp_ba.write_text(dumps_rfc8259(b_ba), encoding="utf-8")
    try:
        proc_c = subprocess.run(
            [sys.executable, "tools/compiler.py", "audit", "--brief", str(tmp_ba), "--profile", "tiktok_shop"],
            cwd=str(REPO_ROOT), capture_output=True, text=True,
        )
        assert proc_c.returncode == 4, f"Expected CLI exit code 4 on compliance violation, got {proc_c.returncode}"
        checks += 1
    finally:
        if tmp_ba.exists():
            tmp_ba.unlink()

    # 5. Regression: full VO script is NEVER duplicated across clips; each clip gets only its own shot vo_line
    plan06 = cve_compiler.compile_video_plan(brand, tpl06, "veo-3.1", vars06, compliance_profile="tiktok_shop")
    vos = [c["vo_line"] for c in plan06["clips"] if c["vo_line"]]
    assert len(vos) == len(set(vos)) == 5, f"VO lines duplicated or missing across clips: {vos}"
    for c in plan06["clips"]:
        if c["source_shot_id"] == "act_01_problem":
            assert vars06["CALL_TO_ACTION"] not in c["vo_line"]
            assert vars06["PAIN_POINT_STATEMENT"] == c["vo_line"]
    checks += 1

    # 6. Overlay timestamps rebased relative to each clip's 0.0s start when a long shot splits
    tpl07 = load_json_file(REPO_ROOT / "templates" / "07_educational_explainer.json")
    fill07 = {v: ("16:9" if v == "ASPECT_RATIO" else f"ex_{v.lower()}") for v in list_template_variables(tpl07)}
    plan07 = cve_compiler.compile_video_plan(brand, tpl07, "veo-3.1", fill07)
    pt1_clips = [c for c in plan07["clips"] if c["source_shot_id"] == "sec_03_point_1"]
    assert len(pt1_clips) == 2, f"Expected 12s shot to split into 2 clips on veo-3.1, got {len(pt1_clips)}"
    # Clip 1 covers [0, 8s] -> overlay [0.5, 11.5] rebases to [0.5, 8.0]
    # Clip 2 covers [8, 16s] -> overlay [0.5, 11.5] rebases to [0.0, 3.5]
    assert pt1_clips[0]["overlays"][0]["start_s"] == 0.5 and pt1_clips[0]["overlays"][0]["end_s"] == 8.0
    assert pt1_clips[1]["overlays"][0]["start_s"] == 0.0 and pt1_clips[1]["overlays"][0]["end_s"] == 3.5
    # Second sub-clip must NOT duplicate the shot's vo_line
    assert pt1_clips[0]["vo_line"] != "" and pt1_clips[1]["vo_line"] == ""
    checks += 1

    # 7. mcp_server.py accepts 20 KB+ inline JSON string without OSError
    big_plan = copy.deepcopy(plan06)
    big_plan["warnings"] = ["padding_" + ("x" * 2048) for _ in range(12)]
    big_json_str = dumps_rfc8259(big_plan)
    assert len(big_json_str.encode("utf-8")) > 24_000, "Test payload must exceed 20 KB"
    val_resp = loads_rfc8259(mcp_server.validate_video_json_impl(big_json_str))
    assert val_resp["valid"] is True, f"20KB+ inline JSON failed MCP validation: {val_resp}"
    aud_resp = loads_rfc8259(mcp_server.audit_compliance_impl(dumps_rfc8259(base_ok), "tiktok_shop"))
    assert aud_resp["passed"] is True
    checks += 1

    # 8. All optional adapters make ZERO network calls in --dry-run (verified by blocking urllib.request.urlopen)
    def _forbid_network(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Network call attempted during --dry-run!")

    with mock.patch.object(urllib.request, "urlopen", side_effect=_forbid_network):
        k_out = kie_adapter.submit_plan(plan06, live=False, callback_url="https://example.invalid/hook")
        assert k_out["mode"] == "dry_run" and "14 days" in k_out["media_warning"]
        h_out = higgsfield_adapter.run_action("submit", plan=plan06, live=False)
        assert h_out["mode"] == "dry_run"
        for act in ("status", "cancel", "delete_data"):
            a_out = higgsfield_adapter.run_action(act, provider_id="kling-3.0", job_id="job_123", live=False)
            assert a_out["mode"] == "dry_run"
        m1 = manual_handoff.export_handoff_bundle(plan06, target_ui="gemini-omni")
        m2 = manual_handoff.export_handoff_bundle(plan06, target_ui="nych.ai")
        assert m1["clip_count"] == m2["clip_count"] == plan06["clip_count"]

        # Verify Kie 20 req / 10s rate-limit guard sleeps on 21st request
        now_t = [0.0]
        sleeps: list[float] = []
        def _fake_sleep(sec: float) -> None:
            sleeps.append(sec)
            now_t[0] += sec
        rl = kie_adapter.RateLimitGuard(max_requests=20, window_seconds=10.0, clock=lambda: now_t[0], sleeper=_fake_sleep)
        for _ in range(21):
            rl.acquire()
        assert len(sleeps) == 1 and sleeps[0] == 10.0
    checks += 1

    print(f"[PASS] Gate 9 (Adversarial & Regression Suite): {checks}/{checks} adversarial assertions passed.")


def main() -> int:
    gate_python_ast()
    gate_rfc8259_json()
    gate_draft202012_schemas()
    gate_ci_yaml()
    gate_skills_frontmatter()
    gate_derived_sync()
    gate_hygiene_secrets()
    gate_golden_renders()
    gate_adversarial_tests()
    print("[PASS] ALL creative-video-engine verification gates passed (exit code 0).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
