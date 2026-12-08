#!/usr/bin/env python3
"""Deterministic builder for root AGENTS.md and derived catalogs in dist/.

Use `--check` in CI and validation to assert zero drift.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.common import list_template_variables, load_json_file

PROFILES_DIR = REPO_ROOT / "profiles"
PROVIDERS_DIR = REPO_ROOT / "providers"
SKILLS_DIR = REPO_ROOT / "skills"
TEMPLATES_DIR = REPO_ROOT / "templates"
DIST_DIR = REPO_ROOT / "dist"


def parse_yaml_frontmatter(md_text: str) -> dict[str, str]:
    lines = md_text.splitlines()
    if len(lines) < 3 or lines[0].strip() != "---":
        raise ValueError("Missing opening YAML frontmatter delimiter '---'.")
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        raise ValueError("Missing closing YAML frontmatter delimiter '---'.")
    meta: dict[str, str] = {}
    for line in lines[1:end_idx]:
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if ":" not in s:
            raise ValueError(f"Malformed YAML frontmatter line: {line!r}")
        k, v = s.split(":", 1)
        val = v.strip()
        if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
            val = val[1:-1]
        meta[k.strip()] = val
    return meta


def build_template_catalog() -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    for tf in sorted(TEMPLATES_DIR.glob("*.json")):
        tpl = load_json_file(tf)
        total_s = round(sum(float(s["duration_s"]) for s in tpl["shots"]), 3)
        entries.append({
            "template_id": tpl["template_id"],
            "prompt_type": tpl["prompt_type"],
            "path": f"templates/{tf.name}",
            "shot_count": len(tpl["shots"]),
            "nominal_duration_s": total_s,
            "required_variables": list_template_variables(tpl),
        })
    return {"schema_version": "2.0", "template_count": len(entries), "templates": entries}


def build_provider_matrix() -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for pf in sorted(PROVIDERS_DIR.glob("*.json")):
        p = load_json_file(pf)
        items.append({
            "provider_id": p["provider_id"],
            "status": p["status"],
            "allowed_durations_s": p["allowed_durations_s"],
            "aspect_ratios": p["aspect_ratios"],
            "resolutions": p["resolutions"],
            "supports_negative_prompt": p["supports_negative_prompt"],
            "source_url": p["source_url"],
            "last_verified": p["last_verified"],
        })
    return {"schema_version": "2.0", "provider_count": len(items), "providers": items}


def build_skill_registry() -> dict[str, Any]:
    items: list[dict[str, str]] = []
    for smd in sorted(SKILLS_DIR.glob("*/SKILL.md")):
        meta = parse_yaml_frontmatter(smd.read_text(encoding="utf-8"))
        items.append({
            "name": meta["name"],
            "description": meta["description"],
            "path": f"skills/{smd.parent.name}/SKILL.md",
        })
    return {"schema_version": "2.0", "skill_count": len(items), "skills": items}


def build_mcp_config() -> dict[str, Any]:
    return {
        "mcpServers": {
            "creative-video-engine": {
                "command": "python",
                "args": ["tools/mcp_server.py"],
                "env": {"PYTHONUTF8": "1"},
            }
        }
    }


def build_agents_md(
    catalog: dict[str, Any],
    providers: dict[str, Any],
    skills: dict[str, Any],
) -> str:
    lines = [
        "# AGENTS.md — Creative Video Engine (Auto-Generated)",
        "",
        "> Generated deterministically by `scripts/build_adapters.py`. Do not edit by hand.",
        "",
        "## Entry Points",
        "",
        "- Intent & Provider Router: `core/router.md`",
        "- Technical & Compliance Guardrails: `core/guardrails.md`",
        "- Master Brand Template: `core/master_brand.template.json`",
        "- Compiler CLI: `python tools/compiler.py --help`",
        "- FastMCP Server: `python tools/mcp_server.py`",
        "- Unified Validation Suite: `python scripts/validate.py`",
        "",
        "## Registered Agent Skills (`agentskills.io`)",
        "",
    ]
    for s in skills["skills"]:
        lines.append(f"- **`{s['name']}`** (`{s['path']}`): {s['description']}")

    lines.extend([
        "",
        "## Provider Capability Registry",
        "",
        "| Provider | Status | Durations | Aspect Ratios | Resolutions | Negative Prompt |",
        "| --- | --- | --- | --- | --- | --- |",
    ])
    for p in providers["providers"]:
        lines.append(
            f"| `{p['provider_id']}` | `{p['status']}` | `{p['allowed_durations_s']}` | "
            f"`{', '.join(p['aspect_ratios'])}` | `{', '.join(p['resolutions'])}` | `{p['supports_negative_prompt']}` |"
        )

    lines.extend([
        "",
        "## Canonical Templates",
        "",
        "| Template | `prompt_type` | Shots | Nominal Duration |",
        "| --- | --- | --- | --- |",
    ])
    for t in catalog["templates"]:
        lines.append(
            f"| `{t['path']}` | `{t['prompt_type']}` | {t['shot_count']} | {t['nominal_duration_s']}s |"
        )
    lines.append("")
    return "\n".join(lines)


def render_all() -> dict[Path, str]:
    catalog = build_template_catalog()
    providers = build_provider_matrix()
    skills = build_skill_registry()
    mcp_cfg = build_mcp_config()
    agents_md = build_agents_md(catalog, providers, skills)
    return {
        REPO_ROOT / "AGENTS.md": agents_md,
        DIST_DIR / "template_catalog.json": json.dumps(catalog, indent=2, ensure_ascii=False) + "\n",
        DIST_DIR / "provider_matrix.json": json.dumps(providers, indent=2, ensure_ascii=False) + "\n",
        DIST_DIR / "skill_registry.json": json.dumps(skills, indent=2, ensure_ascii=False) + "\n",
        DIST_DIR / "mcp_client_config.example.json": json.dumps(mcp_cfg, indent=2, ensure_ascii=False) + "\n",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build or verify AGENTS.md and dist/ derived artifacts")
    parser.add_argument("--check", action="store_true", help="Exit non-zero if any derived artifact drifted")
    args = parser.parse_args(argv)

    outputs = render_all()
    if args.check:
        drifted: list[str] = []
        for path, expected in outputs.items():
            rel = path.relative_to(REPO_ROOT).as_posix()
            if not path.is_file():
                drifted.append(f"MISSING: {rel}")
            elif path.read_text(encoding="utf-8") != expected:
                drifted.append(f"DRIFT: {rel}")
        if drifted:
            sys.stderr.write("[FAIL] Derived artifact drift:\n" + "\n".join(f"  - {d}" for d in drifted) + "\n")
            return 1
        print(f"[PASS] build_adapters.py --check: {len(outputs)} derived artifact(s) synchronized (AGENTS.md + dist/).")
        return 0

    for path, content in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    print(f"[PASS] build_adapters.py: generated {len(outputs)} synchronized artifact(s) (AGENTS.md + dist/).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
