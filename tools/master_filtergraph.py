"""Pure, deterministic FFmpeg filtergraph and ASS subtitle builder for commercial mastering.

Zero external dependencies. Produces explicit `argv` lists (`shell=False`) and
ASS subtitle documents for 9:16, 16:9, and 1:1 commercial exports.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional, Sequence

AspectRatio = Literal["9:16", "16:9", "1:1"]

ASPECT_DIMENSIONS: dict[str, tuple[int, int]] = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "1:1": (1080, 1080),
}

# Provisional conservative safe-zone margins (in pixels) until verified against
# platform safe_zones.json documentation.
DEFAULT_SAFE_ZONES: dict[str, dict[str, int]] = {
    "9:16": {"margin_l": 60, "margin_r": 150, "caption_margin_v": 360, "disclosure_margin_v": 120},
    "16:9": {"margin_l": 96, "margin_r": 96, "caption_margin_v": 90, "disclosure_margin_v": 48},
    "1:1": {"margin_l": 60, "margin_r": 60, "caption_margin_v": 110, "disclosure_margin_v": 48},
}


@dataclass(frozen=True)
class ClipInput:
    path: str
    probed_duration: float
    target_duration: float
    trim_start: float = 0.0
    has_audio: bool = False
    include_ambience: bool = False


@dataclass(frozen=True)
class CaptionCue:
    start_sec: float
    end_sec: float
    text: str


@dataclass(frozen=True)
class LoudnormMeasured:
    measured_i: float
    measured_tp: float
    measured_lra: float
    measured_thresh: float
    offset: float


@dataclass(frozen=True)
class MasteringSpec:
    clips: tuple[ClipInput, ...]
    output_path: str
    aspect_ratio: AspectRatio = "9:16"
    fps: int = 30
    xfade_duration: float = 0.12
    vo_path: Optional[str] = None
    music_path: Optional[str] = None
    music_volume: float = 0.6
    ambience_volume: float = 0.2
    captions: tuple[CaptionCue, ...] = ()
    ai_disclosure_text: Optional[str] = None
    ass_path: Optional[str] = None
    target_lufs: float = -14.0
    target_tp: float = -1.5
    target_lra: float = 11.0
    font_name: str = "DejaVu Sans"


@dataclass(frozen=True)
class MasteringPlan:
    total_duration: float
    width: int
    height: int
    filter_complex: str
    ass_content: Optional[str]
    pass1_argv: tuple[str, ...]
    pass2_argv: tuple[str, ...]


def _validate_path(path: str, label: str) -> str:
    if not path or not path.strip():
        raise ValueError(f"{label} path must not be empty.")
    if any(ch in path for ch in ("\x00", "\r", "\n")):
        raise ValueError(f"{label} path contains illegal control characters.")
    return path


def escape_ffmpeg_filter_path(path: str) -> str:
    """Escape a filesystem path for FFmpeg's libass subtitles= filter argument."""
    _validate_path(path, "subtitle")
    normalized = path.replace("\\", "/")
    out: list[str] = []
    for ch in normalized:
        if ch in ("\\", ":", "'", "[", "]", ",", ";"):
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def escape_ass_text(text: str) -> str:
    """Escape untrusted caption/disclosure text so it cannot inject ASS override tags."""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = cleaned.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
    return cleaned.replace("\n", "\\N")


def format_ass_timestamp(seconds: float) -> str:
    """Format seconds as ASS H:MM:SS.cc (centiseconds)."""
    clamped = max(0.0, seconds)
    total_cs = int(round(clamped * 100))
    hours, rem = divmod(total_cs, 360000)
    minutes, rem = divmod(rem, 6000)
    secs, cs = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def build_ass_subtitles(
    aspect_ratio: AspectRatio,
    total_duration: float,
    captions: Sequence[CaptionCue],
    ai_disclosure_text: Optional[str],
    font_name: str = "DejaVu Sans",
) -> str:
    if aspect_ratio not in ASPECT_DIMENSIONS:
        raise ValueError(f"Unsupported aspect ratio: {aspect_ratio!r}")
    width, height = ASPECT_DIMENSIONS[aspect_ratio]
    sz = DEFAULT_SAFE_ZONES[aspect_ratio]
    caption_fs = 54 if aspect_ratio == "9:16" else 44
    disclosure_fs = 30 if aspect_ratio == "9:16" else 26
    safe_font = escape_ass_text(font_name)

    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Caption,{safe_font},{caption_fs},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
        f"-1,0,0,0,100,100,0,0,1,3,1,2,{sz['margin_l']},{sz['margin_r']},{sz['caption_margin_v']},1",
        f"Style: Disclosure,{safe_font},{disclosure_fs},&H20FFFFFF,&H000000FF,&H00000000,&H64000000,"
        f"0,0,0,0,100,100,0,0,3,2,0,7,{sz['margin_l']},{sz['margin_r']},{sz['disclosure_margin_v']},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    if ai_disclosure_text and ai_disclosure_text.strip():
        lines.append(
            f"Dialogue: 1,0:00:00.00,{format_ass_timestamp(total_duration)},Disclosure,,0,0,0,,"
            f"{escape_ass_text(ai_disclosure_text.strip())}"
        )

    for cue in captions:
        if cue.end_sec <= cue.start_sec or not cue.text.strip():
            continue
        start_s = max(0.0, min(cue.start_sec, total_duration))
        end_s = max(start_s, min(cue.end_sec, total_duration))
        if end_s <= start_s:
            continue
        lines.append(
            f"Dialogue: 0,{format_ass_timestamp(start_s)},{format_ass_timestamp(end_s)},Caption,,0,0,0,,"
            f"{escape_ass_text(cue.text.strip())}"
        )

    return "\n".join(lines) + "\n"


def build_loudnorm_filter(
    target_lufs: float = -14.0,
    target_tp: float = -1.5,
    target_lra: float = 11.0,
    measured: Optional[LoudnormMeasured] = None,
    print_format: Literal["json", "summary", "none"] = "summary",
) -> str:
    base = f"loudnorm=I={target_lufs:g}:TP={target_tp:g}:LRA={target_lra:g}"
    if measured is not None:
        base += (
            f":measured_I={measured.measured_i:.2f}"
            f":measured_TP={measured.measured_tp:.2f}"
            f":measured_LRA={measured.measured_lra:.2f}"
            f":measured_thresh={measured.measured_thresh:.2f}"
            f":offset={measured.offset:.2f}"
            ":linear=true"
        )
    if print_format != "none":
        base += f":print_format={print_format}"
    return base


def _validate_spec(spec: MasteringSpec) -> tuple[int, int, float]:
    if not spec.clips:
        raise ValueError("MasteringSpec requires at least one clip.")
    if spec.aspect_ratio not in ASPECT_DIMENSIONS:
        raise ValueError(f"Unsupported aspect ratio: {spec.aspect_ratio!r}")
    if spec.fps <= 0:
        raise ValueError("fps must be positive.")
    if spec.xfade_duration < 0:
        raise ValueError("xfade_duration must be non-negative.")
    _validate_path(spec.output_path, "output")
    if spec.vo_path is not None:
        _validate_path(spec.vo_path, "vo")
    if spec.music_path is not None:
        _validate_path(spec.music_path, "music")

    has_overlays = bool(spec.captions) or bool(spec.ai_disclosure_text and spec.ai_disclosure_text.strip())
    if has_overlays and not spec.ass_path:
        raise ValueError("ass_path is required when captions or ai_disclosure_text are provided.")
    if spec.ass_path is not None:
        _validate_path(spec.ass_path, "ass")

    total = 0.0
    for idx, clip in enumerate(spec.clips):
        _validate_path(clip.path, f"clip[{idx}]")
        if clip.probed_duration <= 0:
            raise ValueError(f"clip[{idx}] probed_duration must be > 0.")
        if clip.target_duration <= 0:
            raise ValueError(f"clip[{idx}] target_duration must be > 0.")
        if clip.trim_start < 0:
            raise ValueError(f"clip[{idx}] trim_start must be >= 0.")
        if clip.trim_start >= clip.probed_duration:
            raise ValueError(f"clip[{idx}] trim_start must be < probed_duration.")
        if len(spec.clips) > 1 and spec.xfade_duration >= clip.target_duration / 2.0:
            raise ValueError(
                f"xfade_duration ({spec.xfade_duration}s) must be less than half of clip[{idx}] target_duration."
            )
        total += clip.target_duration

    width, height = ASPECT_DIMENSIONS[spec.aspect_ratio]
    return width, height, round(total, 6)


def _build_filter_complex(
    spec: MasteringSpec,
    width: int,
    height: int,
    total_duration: float,
    loudnorm_filter: str,
    include_video: bool,
) -> tuple[str, list[str]]:
    input_args: list[str] = []
    for clip in spec.clips:
        input_args.extend(["-i", clip.path])

    next_idx = len(spec.clips)
    vo_idx: Optional[int] = None
    if spec.vo_path is not None:
        vo_idx = next_idx
        input_args.extend(["-i", spec.vo_path])
        next_idx += 1

    music_idx: Optional[int] = None
    if spec.music_path is not None:
        music_idx = next_idx
        input_args.extend(["-i", spec.music_path])
        next_idx += 1

    n_clips = len(spec.clips)
    xf = spec.xfade_duration if n_clips > 1 else 0.0
    slot_durs: list[float] = [
        round(c.target_duration + (xf if i < n_clips - 1 else 0.0), 6)
        for i, c in enumerate(spec.clips)
    ]

    filters: list[str] = []

    if include_video:
        for i, (clip, slot_dur) in enumerate(zip(spec.clips, slot_durs)):
            avail = max(0.0, clip.probed_duration - clip.trim_start)
            trim_end = round(clip.trim_start + min(avail, slot_dur), 6)
            pad_dur = round(max(0.0, slot_dur - avail), 6)
            chain = [
                f"trim=start={clip.trim_start:.6f}:end={trim_end:.6f}",
                "setpts=PTS-STARTPTS",
                f"scale={width}:{height}:force_original_aspect_ratio=increase",
                f"crop={width}:{height}",
                "setsar=1",
                f"fps={spec.fps}",
                f"settb=1/{spec.fps}",
                "format=yuv420p",
            ]
            if pad_dur > 0.0005:
                chain.append(f"tpad=stop_mode=clone:stop_duration={pad_dur:.6f}")
                chain.append(f"trim=duration={slot_dur:.6f}")
            filters.append(f"[{i}:v]" + ",".join(chain) + f"[v{i}]")

        if n_clips == 1:
            v_merged = "v0"
        elif xf == 0.0:
            v_inputs = "".join(f"[v{i}]" for i in range(n_clips))
            filters.append(f"{v_inputs}concat=n={n_clips}:v=1:a=0[xv]")
            v_merged = "xv"
        else:
            prev = "v0"
            cumulative = 0.0
            for i in range(1, n_clips):
                cumulative += spec.clips[i - 1].target_duration
                out_lbl = "xv" if i == n_clips - 1 else f"x{i}"
                filters.append(
                    f"[{prev}][v{i}]xfade=transition=fade:duration={xf:.6f}:offset={cumulative:.6f}[{out_lbl}]"
                )
                prev = out_lbl
            v_merged = "xv"

        has_overlays = bool(spec.captions) or bool(spec.ai_disclosure_text and spec.ai_disclosure_text.strip())
        if has_overlays and spec.ass_path:
            escaped_ass = escape_ffmpeg_filter_path(spec.ass_path)
            filters.append(f"[{v_merged}]subtitles='{escaped_ass}'[vout]")
        else:
            filters.append(f"[{v_merged}]null[vout]")

    # Audio branch: ambience (only if any clip has include_ambience and has_audio)
    use_ambience = any(c.include_ambience and c.has_audio for c in spec.clips)
    amb_label: Optional[str] = None
    if use_ambience:
        for i, (clip, slot_dur) in enumerate(zip(spec.clips, slot_durs)):
            if clip.include_ambience and clip.has_audio:
                avail = max(0.0, clip.probed_duration - clip.trim_start)
                trim_end = round(clip.trim_start + min(avail, slot_dur), 6)
                filters.append(
                    f"[{i}:a]atrim=start={clip.trim_start:.6f}:end={trim_end:.6f},"
                    f"asetpts=PTS-STARTPTS,aresample=48000,"
                    f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
                    f"apad=whole_dur={slot_dur:.6f},atrim=0:{slot_dur:.6f}[a{i}]"
                )
            else:
                filters.append(
                    f"anullsrc=r=48000:cl=stereo,atrim=0:{slot_dur:.6f},asetpts=PTS-STARTPTS[a{i}]"
                )

        if n_clips == 1:
            a_merged = "a0"
        elif xf == 0.0:
            a_inputs = "".join(f"[a{i}]" for i in range(n_clips))
            filters.append(f"{a_inputs}concat=n={n_clips}:v=0:a=1[ac]")
            a_merged = "ac"
        else:
            prev_a = "a0"
            for i in range(1, n_clips):
                out_a = "ac" if i == n_clips - 1 else f"ac{i}"
                filters.append(f"[{prev_a}][a{i}]acrossfade=d={xf:.6f}:c1=tri:c2=tri[{out_a}]")
                prev_a = out_a
            a_merged = "ac"

        filters.append(
            f"[{a_merged}]volume={spec.ambience_volume:g},atrim=0:{total_duration:.6f},asetpts=PTS-STARTPTS[amb]"
        )
        amb_label = "amb"

    mix_inputs: list[str] = []
    if vo_idx is not None:
        vo_chain = (
            f"[{vo_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"apad=whole_dur={total_duration:.6f},atrim=0:{total_duration:.6f},asetpts=PTS-STARTPTS"
        )
        if music_idx is not None:
            filters.append(f"{vo_chain},asplit=2[vo][vosc]")
        else:
            filters.append(f"{vo_chain}[vo]")
        mix_inputs.append("[vo]")

    if music_idx is not None:
        fade_d = min(2.0, round(total_duration / 2.0, 6))
        fade_st = round(max(0.0, total_duration - fade_d), 6)
        filters.append(
            f"[{music_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"volume={spec.music_volume:g},apad=whole_dur={total_duration:.6f},"
            f"atrim=0:{total_duration:.6f},asetpts=PTS-STARTPTS,"
            f"afade=t=out:st={fade_st:.6f}:d={fade_d:.6f}[mus]"
        )
        if vo_idx is not None:
            filters.append(
                "[mus][vosc]sidechaincompress=threshold=0.05:ratio=8:attack=20:release=300[duck]"
            )
            mix_inputs.append("[duck]")
        else:
            mix_inputs.append("[mus]")

    if amb_label is not None:
        mix_inputs.append(f"[{amb_label}]")

    if not mix_inputs:
        filters.append(
            f"anullsrc=r=48000:cl=stereo,atrim=0:{total_duration:.6f},asetpts=PTS-STARTPTS[mix]"
        )
    elif len(mix_inputs) == 1:
        single = mix_inputs[0]
        filters.append(f"{single}alimiter=limit=0.89[mix]")
    else:
        filters.append(
            "".join(mix_inputs)
            + f"amix=inputs={len(mix_inputs)}:duration=first:dropout_transition=0:normalize=0,"
            + "alimiter=limit=0.89[mix]"
        )

    filters.append(f"[mix]{loudnorm_filter}[aout]")
    return ";".join(filters), input_args


def build_mastering_plan(
    spec: MasteringSpec,
    measured_loudnorm: Optional[LoudnormMeasured] = None,
    ffmpeg_bin: str = "ffmpeg",
) -> MasteringPlan:
    """Build deterministic Pass-1 (loudnorm measurement) and Pass-2 (final encode) FFmpeg argv."""
    width, height, total_duration = _validate_spec(spec)
    has_overlays = bool(spec.captions) or bool(spec.ai_disclosure_text and spec.ai_disclosure_text.strip())
    ass_content = (
        build_ass_subtitles(
            aspect_ratio=spec.aspect_ratio,
            total_duration=total_duration,
            captions=spec.captions,
            ai_disclosure_text=spec.ai_disclosure_text,
            font_name=spec.font_name,
        )
        if has_overlays
        else None
    )

    p1_ln = build_loudnorm_filter(
        target_lufs=spec.target_lufs,
        target_tp=spec.target_tp,
        target_lra=spec.target_lra,
        measured=None,
        print_format="json",
    )
    p1_graph, input_args = _build_filter_complex(
        spec=spec,
        width=width,
        height=height,
        total_duration=total_duration,
        loudnorm_filter=p1_ln,
        include_video=False,
    )
    pass1_argv = tuple(
        [ffmpeg_bin, "-hide_banner", "-nostdin", "-y"]
        + input_args
        + ["-filter_complex", p1_graph, "-map", "[aout]", "-vn", "-f", "null", "-"]
    )

    p2_ln = build_loudnorm_filter(
        target_lufs=spec.target_lufs,
        target_tp=spec.target_tp,
        target_lra=spec.target_lra,
        measured=measured_loudnorm,
        print_format="summary",
    )
    p2_graph, _ = _build_filter_complex(
        spec=spec,
        width=width,
        height=height,
        total_duration=total_duration,
        loudnorm_filter=p2_ln,
        include_video=True,
    )
    pass2_argv = tuple(
        [ffmpeg_bin, "-hide_banner", "-nostdin", "-y"]
        + input_args
        + [
            "-filter_complex",
            p2_graph,
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(spec.fps),
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-movflags",
            "+faststart",
            spec.output_path,
        ]
    )

    return MasteringPlan(
        total_duration=total_duration,
        width=width,
        height=height,
        filter_complex=p2_graph,
        ass_content=ass_content,
        pass1_argv=pass1_argv,
        pass2_argv=pass2_argv,
    )
