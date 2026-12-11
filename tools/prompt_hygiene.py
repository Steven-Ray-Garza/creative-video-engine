"""Video prompt hygiene & Veo-3 prose sanitizer (pure Python stdlib).

Prevents common video-generation artifacts exposed in live production renders:
  1. Converts literal `#RRGGBB` hex codes (e.g. `#0F172A`, `#F97316`, `#F8FAFC`)
     into natural color words so models never render hex strings onto screens
     or flood nearby props with flat neon paint.
  2. Converts bracketed schema headers (`[Cinematography]`, `[Subject]`, `[Action]`,
     `[Context]`, `[Style & Ambiance]`, `[Audio]`, `[Visual Discipline]`) into
     clean cinematographic prose for Veo 3 / Veo 3.1 / Kling 3.0.
  3. Removes positive-prompt "completely free of ..." negative-concept lists that
     can inadvertently prime diffusion/video models to spawn unwanted visuals.
  4. Deduplicates redundant phrases (e.g. `30-40 year old ... aged 30-40`) and
     cleans misplaced `keyboard clatter` SFX from locker-room/bathroom scenes.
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
_LOCKER_CONTEXT_RE = re.compile(r"\b(locker\s*room|gym\s*sink|shower|bathroom|post-workout)\b", re.IGNORECASE)
_KEYBOARD_SFX_RE = re.compile(r",?\s*\bkeyboard\s+clatter\b,?", re.IGNORECASE)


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
        out = _KEYBOARD_SFX_RE.sub("", out)
        out = re.sub(r":\s*,", ": ", out)
        out = re.sub(r",\s*,+", ", ", out)

    out = re.sub(r"\.{2,}", ".", out)
    out = re.sub(r"\s+([.,;:])", r"\1", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def sanitize_template_audio_cues(template_obj: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Scrub misplaced office SFX (e.g. keyboard clatter) from locker-room/bath template JSONs."""
    changes = 0
    shots = template_obj.get("shots")
    if not isinstance(shots, list):
        return template_obj, 0
    for shot in shots:
        if not isinstance(shot, dict):
            continue
        ctx_blob = " ".join(
            str(shot.get(k, "")) for k in ("context", "action", "subject", "style_ambiance")
        )
        cues = shot.get("audio_cues")
        if isinstance(cues, str) and _KEYBOARD_SFX_RE.search(cues):
            if _LOCKER_CONTEXT_RE.search(ctx_blob) or "{{" in ctx_blob:
                cleaned = _KEYBOARD_SFX_RE.sub("", cues)
                cleaned = re.sub(r",\s*,+", ", ", cleaned).strip(" ,")
                if not cleaned:
                    cleaned = "natural room ambience, subtle movement foley, heavy sigh"
                if cleaned != cues:
                    shot["audio_cues"] = cleaned
                    changes += 1
    return template_obj, changes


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
    assert "neon glitch" not in cleaned
    assert ".." not in cleaned
    assert "deep slate navy" in cleaned and "warm burnt orange" in cleaned
    print("[PASS] prompt_hygiene self-test passed.")
