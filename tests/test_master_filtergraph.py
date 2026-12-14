from __future__ import annotations

import unittest

from tools.master_filtergraph import (
    CaptionCue,
    ClipInput,
    LoudnormMeasured,
    MasteringSpec,
    build_mastering_plan,
    escape_ass_text,
    escape_ffmpeg_filter_path,
)


class MasterFiltergraphTests(unittest.TestCase):
    def _five_clips(self) -> tuple[ClipInput, ...]:
        return (
            ClipInput("clip0.mp4", probed_duration=8.0, target_duration=6.0, has_audio=False, include_ambience=False),
            ClipInput("clip1.mp4", probed_duration=8.0, target_duration=6.0, has_audio=False, include_ambience=False),
            ClipInput("clip2.mp4", probed_duration=8.0, target_duration=6.0, has_audio=True, include_ambience=True),
            ClipInput("clip3.mp4", probed_duration=8.0, target_duration=6.0, has_audio=False, include_ambience=False),
            ClipInput("clip4.mp4", probed_duration=8.0, target_duration=6.0, has_audio=False, include_ambience=False),
        )

    def test_determinism_and_exact_xfade_offsets(self) -> None:
        spec = MasteringSpec(
            clips=self._five_clips(),
            output_path="out.mp4",
            aspect_ratio="9:16",
            vo_path="vo.wav",
            music_path="music.wav",
            captions=(CaptionCue(0.5, 3.0, "Stop carrying a wet gym bag"),),
            ai_disclosure_text="AI-assisted visuals",
            ass_path="C:\\temp\\captions.ass",
        )
        plan_a = build_mastering_plan(spec)
        plan_b = build_mastering_plan(spec)
        self.assertEqual(plan_a, plan_b)
        self.assertEqual(plan_a.total_duration, 30.0)
        self.assertEqual((plan_a.width, plan_a.height), (1080, 1920))

        # Clips 0..3 must be trimmed to 6.12s (6.0 + 0.12 xfade) and clip 4 to 6.00s
        self.assertIn("trim=start=0.000000:end=6.120000", plan_a.filter_complex)
        self.assertIn("offset=6.000000", plan_a.filter_complex)
        self.assertIn("offset=12.000000", plan_a.filter_complex)
        self.assertIn("offset=18.000000", plan_a.filter_complex)
        self.assertIn("offset=24.000000", plan_a.filter_complex)
        self.assertIn("settb=1/30", plan_a.filter_complex)
        self.assertIn("sidechaincompress=", plan_a.filter_complex)
        self.assertIn("amix=inputs=3:duration=first:dropout_transition=0:normalize=0", plan_a.filter_complex)
        self.assertIn("subtitles='C\\:/temp/captions.ass'", plan_a.filter_complex)
        self.assertIsNotNone(plan_a.ass_content)
        self.assertIn("PlayResX: 1080", plan_a.ass_content or "")
        self.assertIn("PlayResY: 1920", plan_a.ass_content or "")

    def test_aspect_ratio_variants(self) -> None:
        for aspect, dims in (("9:16", (1080, 1920)), ("16:9", (1920, 1080)), ("1:1", (1080, 1080))):
            spec = MasteringSpec(
                clips=(ClipInput("c0.mp4", probed_duration=10.0, target_duration=10.0),),
                output_path="out.mp4",
                aspect_ratio=aspect,
            )
            plan = build_mastering_plan(spec)
            self.assertEqual((plan.width, plan.height), dims)
            self.assertIn(f"scale={dims[0]}:{dims[1]}", plan.filter_complex)

    def test_short_clip_uses_tpad_and_silent_clips_do_not_reference_missing_audio(self) -> None:
        spec = MasteringSpec(
            clips=(
                ClipInput("short.mp4", probed_duration=4.0, target_duration=6.0, has_audio=False, include_ambience=False),
                ClipInput("normal.mp4", probed_duration=8.0, target_duration=6.0, has_audio=False, include_ambience=False),
            ),
            output_path="out.mp4",
            vo_path="vo.wav",
        )
        plan = build_mastering_plan(spec)
        self.assertEqual(plan.total_duration, 12.0)
        self.assertIn("tpad=stop_mode=clone:stop_duration=2.120000", plan.filter_complex)
        self.assertNotIn("[0:a]", plan.filter_complex)
        self.assertNotIn("[1:a]", plan.filter_complex)
        self.assertNotIn("amix=", plan.filter_complex)

    def test_two_pass_loudnorm_linear_parameters(self) -> None:
        spec = MasteringSpec(
            clips=(ClipInput("c0.mp4", probed_duration=6.0, target_duration=6.0),),
            output_path="out.mp4",
            vo_path="vo.wav",
        )
        measured = LoudnormMeasured(
            measured_i=-18.4,
            measured_tp=-2.1,
            measured_lra=5.2,
            measured_thresh=-29.0,
            offset=0.45,
        )
        plan = build_mastering_plan(spec, measured_loudnorm=measured)
        self.assertIn("print_format=json", " ".join(plan.pass1_argv))
        self.assertIn("measured_I=-18.40", plan.filter_complex)
        self.assertIn("linear=true", plan.filter_complex)

    def test_escaping_and_validation_rejects_bad_inputs(self) -> None:
        self.assertEqual(escape_ass_text("Hi {\\pos(0,0)}\nLine 2"), "Hi \\{\\\\pos(0,0)\\}\\NLine 2")
        self.assertEqual(escape_ffmpeg_filter_path("C:\\a:b'c\\sub.ass"), "C\\:/a\\:b\\'c/sub.ass")

        with self.assertRaises(ValueError):
            build_mastering_plan(MasteringSpec(clips=(), output_path="out.mp4"))
        with self.assertRaises(ValueError):
            build_mastering_plan(
                MasteringSpec(
                    clips=(ClipInput("bad\npath.mp4", probed_duration=5.0, target_duration=5.0),),
                    output_path="out.mp4",
                )
            )
        with self.assertRaises(ValueError):
            build_mastering_plan(
                MasteringSpec(
                    clips=(ClipInput("c0.mp4", probed_duration=5.0, target_duration=5.0),),
                    output_path="out.mp4",
                    captions=(CaptionCue(0.0, 2.0, "Missing ass_path"),),
                )
            )


if __name__ == "__main__":
    unittest.main()
