"""Video prompt hygiene & 1-beat Veo-3 prose sanitizer (v0.2, pure Python stdlib).

Prevents video-generation artifacts exposed in live production renders:
  1. Converts literal `#RRGGBB` hex codes (e.g. `#0F172A`, `#F97316`, `#F8FAFC`)
     into natural color words so models never render hex strings onto screens
     or flood nearby props with flat neon paint.
  2. Converts bracketed schema headers (`[Cinematography]`, `[Subject]`, `[Action]`,
     `[Context]`, `[Style & Ambiance]`, `[Audio]`, `[Visual Discipline]`) into
     clean cinematographic prose for Veo 3 / Veo 3.1 / Kling 3.0.
  3. Removes positive-prompt "completely free of ..." negative-concept lists that
     can inadvertently prime video models to spawn unwanted visuals.
  4. Deduplicates redundant phrases (e.g. `30-40 year old ... aged 30-40`).
  5. Removes misplaced `keyboard clatter` SFX from locker-room/bathroom scenes
     WHILE preserving valid comma separation between remaining audio cues.
  6. Provides 1-beat template refactoring helpers (`refactor_template_to_one_beat`,
     `sanitize_sample_variables`) to eliminate mid-clip whip-zoom cuts,
     vampire-mirror reflections, garbled phone screens, and conflicting multi-hand
     action stacks across upstream templates.
"""

from __future__ import annotations

import re
from typing import Any

_NAMED_COLORS: tuple[tuple[tuple[int, int, int], str], ...] = (
    ((15, 23, 42), "deep slate navy"),
    ((30, 41, 59), "dark charcoal slate"),
    ((17, 24, 39), "obsidian charcoal"),
    ((0, 0, 0), "matte black"),
    ((248, 250, 252), "soft off-white"),
    ((255, 255, 255), "crisp white"),
    ((226, 232, 240), "cool light gray"),
    ((148, 163, 184), "muted silver gray"),
    ((100, 116, 139), "steel gray"),
    ((249, 115, 22), "warm burnt orange"),
    ((234, 88, 12), "deep amber orange"),
    ((245, 158, 11), "warm golden amber"),
    ((239, 68, 68), "crimson red"),
    ((185, 28, 28), "deep brick red"),
    ((34, 197, 94), "fresh emerald green"),
    ((21, 128, 61), "forest green"),
    ((16, 185, 129), "muted sage teal"),
    ((20, 184, 166), "coastal teal"),
    ((56, 189, 248), "soft sky blue"),
    ((37, 99, 235), "cobalt blue"),
    ((30, 58, 138), "deep navy blue"),
    ((139, 92, 246), "muted violet"),
    ((236, 72, 153), "rose pink"),
    ((120, 53, 15), "warm espresso brown"),
    ((214, 195, 165), "warm sand beige"),
)

_HEX_RE = re.compile(r"#([0-9A-Fa-f]{6})\b")
_BRAND_PALETTE_SENTENCE_RE = re.compile(
    r"Brand palette anchors:\s*primary\s+#([0-9A-Fa-f]{6})\s*,\s*accent\s+#([0-9A-Fa-f]{6})\s*,\s*neutral\s+#([0-9A-Fa-f]{6})\.?",
    re.IGNORECASE,
)
_VISUAL_DISCIPLINE_RE = re.compile(
    r"\[Visual Discipline\]\s*Maintain clean, disciplined visual composition completely free of[^.\n]*\.?",
    re.IGNORECASE,
)
_BRACKET_TAG_RE = re.compile(
    r"\[(?:Cinematography|Subject|Action|Context|Style\s*&\s*Ambiance|Audio|Visual Discipline|Camera|Lighting)\]\s*",
    re.IGNORECASE,
)
_DUP_AGE_RE = re.compile(
    r"\b(\d{1,2}\s*-\s*\d{1,2})\s+year\s+old\b([^.]{0,60}?)\baged\s+\1\b",
    re.IGNORECASE,
)
_HARDCODED_AGED_RE = re.compile(r"\s+\baged\s+\d{1,2}\s*-\s*\d{1,2}\b", re.IGNORECASE)
_LOCKER_CONTEXT_RE = re.compile(r"\b(locker\s*room|gym\s*sink|shower|bathroom|post-workout)\b", re.IGNORECASE)

# Comma-safe removal of unwanted SFX tokens from comma-delimited phrases
_SFX_ITEM_RE_TMPL = r"(?:,\s*)?\b{term}\b(?:\s*,)?"


def _remove_comma_item(text: str, term_regex: str) -> str:
    """Remove a single item from a comma-separated list while preserving commas between neighbors."""
    # Case 1: middle item ", term," -> ", "
    out = re.sub(rf",\s*\b{term_regex}\b\s*,", ", ", text, flags=re.IGNORECASE)
    # Case 2: leading item "term, " -> ""
    out = re.sub(rf"\b{term_regex}\b\s*,\s*", "", out, flags=re.IGNORECASE)
    # Case 3: trailing item ", term" -> ""
    out = re.sub(rf",\s*\b{term_regex}\b", "", out, flags=re.IGNORECASE)
    # Case 4: standalone item
    out = re.sub(rf"\b{term_regex}\b", "", out, flags=re.IGNORECASE)
    # Tidy dangling separators after colons or repeated commas
    out = re.sub(r":\s*,\s*", ": ", out)
    out = re.sub(r",\s*,+", ", ", out)
    out = re.sub(r",\s*\.", ".", out)
    return out


def hex_to_natural_color(hex_code: str) -> str:
    """Convert a 6-digit hex string (with or without #) to a natural English color name."""
    cleaned = hex_code.strip().lstrip("#")
    if len(cleaned) != 6:
        return "muted neutral"
    r = int(cleaned[0:2], 16)
    g = int(cleaned[2:4], 16)
    b = int(cleaned[4:6], 16)
    best_name = "muted neutral"
    best_dist = 10**9
    for (cr, cg, cb), name in _NAMED_COLORS:
        dist = 2 * (r - cr) ** 2 + 4 * (g - cg) ** 2 + 3 * (b - cb) ** 2
        if dist < best_dist:
            best_dist = dist
            best_name = name
    return best_name


def sanitize_hex_colors(text: str) -> str:
    """Replace raw `#RRGGBB` brand palette strings with natural visual color descriptions."""
    def _palette_repl(m: re.Match[str]) -> str:
        c1 = hex_to_natural_color(m.group(1))
        c2 = hex_to_natural_color(m.group(2))
        c3 = hex_to_natural_color(m.group(3))
        return f"Subtle color grading anchored by {c1}, muted {c2} accents, and {c3} highlights."

    out = _BRAND_PALETTE_SENTENCE_RE.sub(_palette_repl, text)
    out = _HEX_RE.sub(lambda m: hex_to_natural_color(m.group(1)), out)
    return out


_WETNESS_TOKENS_RE = re.compile(
    r"\b(wet|damp|soaked|drenched|splashing|running\s+water|running\s+faucet|steam|dripping)\b",
    re.IGNORECASE,
)


def rebalance_wetness_stacking(prompt: str) -> str:
    """Prevent 'pool-drenched actor' artifacts when 3+ wetness tokens stack in one shot."""
    if len(_WETNESS_TOKENS_RE.findall(prompt)) < 3:
        return prompt
    out = prompt
    out = re.sub(r"\bdamp\s+athletic\s+tee\b", "dark charcoal athletic tee", out, flags=re.IGNORECASE)
    out = re.sub(r"\bdamp\s+dark\s+navy\s+athletic\s+shirt\b", "dark navy athletic shirt", out, flags=re.IGNORECASE)
    out = re.sub(r"\bwet\s+matte\s+ceramic\s+tile\s+wall\b", "matte ceramic tile wall", out, flags=re.IGNORECASE)
    out = re.sub(r"\balong\s+the\s+wet\s+counter\b", "along the sink counter", out, flags=re.IGNORECASE)
    out = re.sub(r"\bover\s+a\s+wet\s+tiled\s+sink\b", "over a tiled sink", out, flags=re.IGNORECASE)
    out = re.sub(
        r"\battempting\s+to\s+wash\s+off\s+post-workout\s+grime\b",
        "reaching for a towel with light post-workout sheen on his brow",
        out,
        flags=re.IGNORECASE,
    )
    return out


def clean_video_prompt(prompt: str, *, strip_negative_list: bool = True) -> str:
    """Convert raw template-compiled prompts into clean, natural Veo 3 / Kling 3 prose."""
    if not prompt or not prompt.strip():
        return ""

    out = prompt.strip()

    if strip_negative_list:
        out = _VISUAL_DISCIPLINE_RE.sub("", out)

    out = sanitize_hex_colors(out)
    out = _BRACKET_TAG_RE.sub("", out)
    out = _DUP_AGE_RE.sub(r"\1-year-old\2", out)

    if _LOCKER_CONTEXT_RE.search(out):
        out = _remove_comma_item(out, r"keyboard\s+clatter")

    out = re.sub(r"\.{2,}", ".", out)
    out = re.sub(r"\s+([.,;:])", r"\1", out)
    out = rebalance_wetness_stacking(out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


# --- 1-Beat Template & Sample Variable Refactoring Rules (v0.2) ---
_SHOT_TYPE_REWRITES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"extreme close-up pulling back to chaotic medium wide", re.IGNORECASE), "grounded medium close-up"),
    (re.compile(r"extreme close-up cutting to dutch-angle quick pull-back", re.IGNORECASE), "crisp vertical medium close-up"),
    (re.compile(r"\bcutting to\b[^,.]*", re.IGNORECASE), ""),
    (re.compile(r"\bchaotic\b", re.IGNORECASE), "natural"),
    (re.compile(r"\bdutch-angle\b", re.IGNORECASE), "eye-level"),
    (re.compile(r"\bwhip[- ]pan\b[^,.]*", re.IGNORECASE), "smooth handheld tracking"),
    (re.compile(r"\bcrash zoom\b[^,.]*", re.IGNORECASE), "subtle slow push-in"),
)

_CAMERA_MOVE_REWRITES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r",?\s*quick zoom out at \d+\s*seconds?", re.IGNORECASE), ""),
    (re.compile(r",?\s*snap zoom[^,.]*", re.IGNORECASE), ""),
    (re.compile(r",?\s*whip[- ]pan[^,.]*", re.IGNORECASE), ""),
    (re.compile(r"handheld with slight urgency", re.IGNORECASE), "steady 35mm handheld with subtle natural micro-movement"),
    (re.compile(r"with\s+\{\{OPENING_EFFECT\}\}\s+transition", re.IGNORECASE), "settling smoothly on {{OPENING_EFFECT}}"),
)

_ACTION_REWRITES: tuple[tuple[re.Pattern[str], str], ...] = (
    # Eliminate simultaneous 3-arm triggers ("sighing deeply, rubbing temples, staring at screen while ... and checking watch repeatedly")
    (
        re.compile(
            r"sighing deeply,\s*rubbing temples,\s*staring at screen while\s+",
            re.IGNORECASE,
        ),
        "pausing briefly while ",
    ),
    (
        re.compile(r"\s+and checking watch repeatedly", re.IGNORECASE),
        ", then exhaling slowly",
    ),
    (
        re.compile(r"\brubbing temples,?\s*", re.IGNORECASE),
        "",
    ),
    (
        re.compile(r"\bstaring at (?:a |the )?(?:phone |laptop )?screen\b", re.IGNORECASE),
        "focusing intently on the counter ahead",
    ),
    (
        re.compile(r"\bchecking (?:his |her |their )?watch repeatedly\b", re.IGNORECASE),
        "exhaling heavily and shaking droplets from hands",
    ),
)

_CONTEXT_REWRITES: tuple[tuple[re.Pattern[str], str], ...] = (
    # Eliminate vampire-mirror reflections & garbled phone screen / alarm triggers
    (re.compile(r"\bfogged mirror\b", re.IGNORECASE), "wet matte ceramic tile wall"),
    (re.compile(r"\bsteamy mirror\b", re.IGNORECASE), "steamy tiled wall"),
    (re.compile(r"\bbathroom mirror\b", re.IGNORECASE), "wet tiled wall"),
    (re.compile(r"\bglowing phone calendar alert\b", re.IGNORECASE), "subtle steam rising from a running chrome faucet"),
    (re.compile(r"\bglowing phone screen\b", re.IGNORECASE), "matte stainless steel sink counter"),
    (re.compile(r"\bleaking plastic travel bottle\b", re.IGNORECASE), "cluttered plastic travel bottle on the wet counter"),
)

_SAMPLE_VAR_REWRITES: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"attempting to wash off post-workout grime in five minutes before a client call",
            re.IGNORECASE,
        ),
        "leaning over a wet tiled sink and slowly splashing cool water onto face from a running chrome faucet",
    ),
    (re.compile(r"\bfogged mirror\b", re.IGNORECASE), "wet matte ceramic tile wall"),
    (re.compile(r"\bglowing phone calendar alert\b", re.IGNORECASE), "warm morning steam rising from the running faucet"),
    (re.compile(r"\bleaking plastic travel bottle\b", re.IGNORECASE), "cluttered travel toiletries along the wet counter"),
)


def _apply_rewrites(text: str, rules: tuple[tuple[re.Pattern[str], str], ...]) -> str:
    out = text
    for pat, repl in rules:
        out = pat.sub(repl, out)
    out = re.sub(r"\s+([.,;:])", r"\1", out)
    out = re.sub(r",\s*,+", ", ", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    return out.strip(" ,")


def refactor_template_to_one_beat(template_obj: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Refactor a template JSON object in-place to follow the proven 1-beat Veo-3 formula.

    Preserves all schema fields, shot IDs, claims, overlays, and {{PLACEHOLDER}} variables.
    Returns (updated_template, list_of_change_descriptions).
    """
    notes: list[str] = []
    shots = template_obj.get("shots")
    if not isinstance(shots, list):
        return template_obj, notes

    for idx, shot in enumerate(shots):
        if not isinstance(shot, dict):
            continue
        sid = str(shot.get("shot_id") or f"shot_{idx + 1}")

        # 1. Cinematography: single locked/steady camera setup, zero mid-clip cuts or whip zooms
        cine = shot.get("cinematography")
        if isinstance(cine, dict):
            st = cine.get("shot_type")
            if isinstance(st, str):
                new_st = _apply_rewrites(st, _SHOT_TYPE_REWRITES)
                if new_st and new_st != st:
                    cine["shot_type"] = new_st
                    notes.append(f"{sid}.cinematography.shot_type")

            cm = cine.get("camera_movement")
            if isinstance(cm, str):
                new_cm = _apply_rewrites(cm, _CAMERA_MOVE_REWRITES)
                if new_cm and new_cm != cm:
                    cine["camera_movement"] = new_cm
                    notes.append(f"{sid}.cinematography.camera_movement")

        # 2. Subject: strip redundant hardcoded "aged 30-40" when {{TARGET_AUDIENCE}} is present
        subj = shot.get("subject")
        if isinstance(subj, str) and "{{" in subj and _HARDCODED_AGED_RE.search(subj):
            new_subj = _HARDCODED_AGED_RE.sub("", subj)
            new_subj = re.sub(r"[ \t]{2,}", " ", new_subj).strip()
            if new_subj != subj:
                shot["subject"] = new_subj
                notes.append(f"{sid}.subject (deduped age)")

        # 3. Action: eliminate simultaneous conflicting hand actions (3-arm triggers)
        act = shot.get("action")
        if isinstance(act, str):
            new_act = _apply_rewrites(act, _ACTION_REWRITES)
            if new_act and new_act != act:
                shot["action"] = new_act
                notes.append(f"{sid}.action (1-beat hand coherence)")

        # 4. Context: remove mirror & glowing-screen triggers
        ctx = shot.get("context")
        if isinstance(ctx, str):
            new_ctx = _apply_rewrites(ctx, _CONTEXT_REWRITES)
            if new_ctx and new_ctx != ctx:
                shot["context"] = new_ctx
                notes.append(f"{sid}.context (mirror/screen-free)")

        # 5. Audio cues: strip office keyboard clatter & harsh ticking/alarm triggers cleanly
        cues = shot.get("audio_cues")
        if isinstance(cues, str):
            new_cues = cues
            new_cues = _remove_comma_item(new_cues, r"keyboard\s+clatter")
            new_cues = _remove_comma_item(new_cues, r"muted\s+clock\s+tick")
            new_cues = _remove_comma_item(new_cues, r"clock\s+tick")
            new_cues = re.sub(r"\s+", " ", new_cues).strip(" ,")
            if not new_cues:
                new_cues = "steady natural room ambience, crisp physical foley, soft heavy exhale"
            elif new_cues.lower() == "heavy sigh":
                new_cues = "steady running water, soft room ambience, one heavy exhale"
            if new_cues != cues:
                shot["audio_cues"] = new_cues
                notes.append(f"{sid}.audio_cues (scene-matched SFX)")

    return template_obj, notes


def sanitize_sample_variables(vars_obj: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Apply 1-beat mirror/screen/hand coherence cleanup to examples/sample_vars_*.json."""
    notes: list[str] = []
    for k, v in list(vars_obj.items()):
        if isinstance(v, str):
            new_v = _apply_rewrites(v, _SAMPLE_VAR_REWRITES)
            if new_v != v:
                vars_obj[k] = new_v
                notes.append(f"var:{k}")
    return vars_obj, notes


def sanitize_template_audio_cues(template_obj: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Backward-compatible wrapper returning count of cleaned audio_cues fields."""
    updated, notes = refactor_template_to_one_beat(template_obj)
    return updated, sum(1 for n in notes if ".audio_cues" in n)


if __name__ == "__main__":
    sample = (
        "[Cinematography] extreme close-up. [Subject] A relatable 30-40 year old active professional "
        "aged 30-40. [Action] splashing water.. [Context] cluttered locker room sink. "
        "Brand palette anchors: primary #0F172A, accent #F97316, neutral #F8FAFC. "
        "[Audio] Crisp diegetic sound effects: muted clock tick, keyboard clatter, heavy sigh. "
        "[Visual Discipline] Maintain clean, disciplined visual composition completely free of neon glitch, cheesy stock thumbs-up."
    )
    cleaned = clean_video_prompt(sample)
    assert "#" not in cleaned, f"Hex leaked: {cleaned}"
    assert "[Cinematography]" not in cleaned and "[Visual Discipline]" not in cleaned
    assert "aged 30-40" not in cleaned
    assert "keyboard clatter" not in cleaned
    assert "muted clock tick, heavy sigh" in cleaned, f"Comma dropped in: {cleaned}"
    assert "neon glitch" not in cleaned
    assert ".." not in cleaned
    assert "deep slate navy" in cleaned and "warm burnt orange" in cleaned

    # Test 1-beat template refactor preserves {{VARS}} and removes 3-arm / mirror / whip-zoom triggers
    tpl = {
        "template_id": "03_problem_agitation",
        "shots": [{
            "shot_id": "shot_01_pain_closeup",
            "cinematography": {
                "shot_type": "extreme close-up pulling back to chaotic medium wide",
                "camera_movement": "handheld with slight urgency, quick zoom out at 2 seconds",
                "lighting": "cool overhead fluorescent",
                "lens": "35mm",
            },
            "subject": "A relatable {{TARGET_AUDIENCE}} aged 30-40 wearing damp athletic tee",
            "action": "sighing deeply, rubbing temples, staring at screen while {{PAIN_ACTION}} and checking watch repeatedly",
            "context": "A realistic cluttered {{LOCATION}} featuring fogged mirror, leaking plastic travel bottle, and glowing phone calendar alert",
            "audio_cues": "muted clock tick, keyboard clatter, heavy sigh",
        }],
    }
    tpl_out, changes = refactor_template_to_one_beat(tpl)
    s0 = tpl_out["shots"][0]
    assert "{{TARGET_AUDIENCE}}" in s0["subject"] and "aged 30-40" not in s0["subject"]
    assert "{{PAIN_ACTION}}" in s0["action"] and "rubbing temples" not in s0["action"] and "watch" not in s0["action"]
    assert "{{LOCATION}}" in s0["context"] and "mirror" not in s0["context"] and "phone" not in s0["context"]
    assert "quick zoom out" not in s0["cinematography"]["camera_movement"]
    assert "keyboard clatter" not in s0["audio_cues"] and "clock tick" not in s0["audio_cues"]
    assert len(changes) >= 5
    print(f"[PASS] prompt_hygiene v0.2 self-test passed ({len(changes)} template 1-beat rules verified).")
