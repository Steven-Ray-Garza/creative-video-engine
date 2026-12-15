from __future__ import annotations

import copy
import json
import unittest

from tools.provider_registry import (
    HiggsfieldProviderAdapter,
    KieProviderAdapter,
    ProviderRegistryError,
    extract_target_duration,
)


class KieProviderAdapterAlignmentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = KieProviderAdapter()

    def test_kling_30_golden_body_mode_mappings_and_strict_omission(self) -> None:
        plan = {"provider_id": "kling-3.0", "aspect_ratio": "9:16"}
        clip = {
            "shot_id": "act_01",
            "duration_s": 5.0,
            "api_parameters": {
                "resolution": "1080p",
                "generate_audio": True,
                "negative_prompt": "blurry hands",
                "kling_elements": [
                    {
                        "name": "bottle",
                        "image_urls": ["https://cdn.example.com/bottle.png"],
                        "audio_url": "https://cdn.example.com/cap_click.wav",
                    }
                ],
            },
        }
        req = self.adapter.build_submit_request(
            clip=clip,
            plan=plan,
            prompt="Hands open matte charcoal dopp kit on slate counter.",
            reference_image_urls=["https://cdn.example.com/start.png", "https://cdn.example.com/end.png"],
        )
        self.assertEqual(req.url, "https://api.kie.ai/api/v1/jobs/createTask")
        self.assertEqual(req.model_key, "kling-3.0/video")
        self.assertEqual(req.body["model"], "kling-3.0/video")
        self.assertEqual(req.meta["provider_id"], "kling-3.0")
        self.assertEqual(req.meta["duration"], 5)

        inp = req.body["input"]
        self.assertEqual(inp["duration"], "5")
        self.assertIsInstance(inp["duration"], str)
        self.assertEqual(inp["mode"], "pro")
        self.assertIs(inp["sound"], True)
        self.assertEqual(inp["image_urls"], ["https://cdn.example.com/start.png", "https://cdn.example.com/end.png"])
        self.assertEqual(inp["kling_elements"], clip["api_parameters"]["kling_elements"])
        self.assertNotIn("resolution", inp)
        self.assertNotIn("generate_audio", inp)
        self.assertNotIn("negative_prompt", inp)
        self.assertNotIn("enable_translation", inp)
        self.assertEqual(req.meta["explicit_unverified_omitted"], ["negative_prompt"])

        # Strict mode refuses silent omission of explicit unverified fields
        with self.assertRaises(ProviderRegistryError) as ctx_strict:
            self.adapter.build_submit_request(
                clip=clip, plan=plan, prompt="Hands open dopp kit.", strict_unverified_fields=True
            )
        self.assertEqual(ctx_strict.exception.code, "UNVERIFIED_PARAMETERS_OMITTED")

        # Resolution -> mode mappings: 720p -> std, omitted -> std, invalid -> error
        req_720 = self.adapter.build_submit_request(
            clip={"duration_s": 5, "api_parameters": {"resolution": "720p"}}, plan=plan, prompt="Test."
        )
        self.assertEqual(req_720.body["input"]["mode"], "std")

        req_default = self.adapter.build_submit_request(clip={"duration_s": 5}, plan=plan, prompt="Test.")
        self.assertEqual(req_default.body["input"]["mode"], "std")

        with self.assertRaises(ProviderRegistryError) as ctx_mode:
            self.adapter.build_submit_request(
                clip={"duration_s": 5, "api_parameters": {"resolution": "999p"}}, plan=plan, prompt="Test."
            )
        self.assertEqual(ctx_mode.exception.code, "INVALID_KLING_MODE")

        # Non-multi-shot rejects > 2 reference frames
        with self.assertRaises(ProviderRegistryError) as ctx_frames:
            self.adapter.build_submit_request(
                clip={"duration_s": 5},
                plan=plan,
                prompt="Three frames.",
                reference_image_urls=[
                    "https://cdn.example.com/1.png",
                    "https://cdn.example.com/2.png",
                    "https://cdn.example.com/3.png",
                ],
            )
        self.assertEqual(ctx_frames.exception.code, "TOO_MANY_REFERENCE_IMAGES")

    def test_kling_multi_prompt_duration_parity_and_unknown_key_rejection(self) -> None:
        plan = {"provider_id": "kling-3.0", "aspect_ratio": "9:16"}

        req = self.adapter.build_submit_request(
            clip={
                "duration_s": 5,
                "api_parameters": {
                    "multi_shots": True,
                    "multi_prompt": [
                        {"prompt": "Shot one opening", "duration": 3},
                        {"prompt": "Shot two reveal", "duration": 4},
                    ],
                },
            },
            plan=plan,
            prompt="Master multi-shot prompt.",
            reference_image_urls=["https://cdn.example.com/first.png"],
        )
        self.assertEqual(req.body["input"]["duration"], "7")
        self.assertEqual(req.meta["duration"], 7)
        self.assertEqual(req.meta["requested_duration"], 7)
        self.assertIs(req.body["input"]["multi_shots"], True)
        self.assertEqual(len(req.body["input"]["multi_prompt"]), 2)

        # Reject unknown smuggled keys in multi_prompt
        with self.assertRaises(ProviderRegistryError) as ctx_mp_unk:
            self.adapter.build_submit_request(
                clip={
                    "duration_s": 5,
                    "api_parameters": {
                        "multi_shots": True,
                        "multi_prompt": [
                            {"prompt": "Shot one", "duration": 4, "video_urls": ["https://evil.example.com/a.mp4"]}
                        ],
                    },
                },
                plan=plan,
                prompt="Smuggle.",
            )
        self.assertEqual(ctx_mp_unk.exception.code, "INVALID_MULTI_PROMPT")

        # Reject unknown smuggled keys & bad nested media URLs in kling_elements
        for bad_elements in (
            "not-a-list",
            [{"name": "", "image_urls": ["https://cdn.example.com/a.png"]}],
            [{"name": "bottle", "image_urls": ["https://cdn.example.com/a.png"], "element_input_video_urls": ["http://127.0.0.1/x.mp4"]}],
            [{"name": "bottle", "audio_url": "http://cdn.example.com/a.wav"}],
            [{"name": "bottle", "video_url": "https://127.1/internal.mp4"}],
            [{"name": "bottle", "url": "https://0177.0.0.1/x.png"}],
            [{"name": "bottle", "element_input_urls": ["https://0x7f.0.0.1/x.png"]}],
            [{"name": "bottle"}],
        ):
            with self.assertRaises(ProviderRegistryError) as ctx_el:
                self.adapter.build_submit_request(
                    clip={"duration_s": 5, "api_parameters": {"kling_elements": bad_elements}},
                    plan=plan,
                    prompt="Bad elements.",
                )
            self.assertIn(ctx_el.exception.code, ("INVALID_KLING_ELEMENTS", "UNSAFE_MEDIA_URL"))

        # multi_shots=True with 2 frames fails
        with self.assertRaises(ProviderRegistryError) as ctx_ms:
            self.adapter.build_submit_request(
                clip={"duration_s": 5, "api_parameters": {"multi_shots": True}},
                plan=plan,
                prompt="Multi-shot test.",
                reference_image_urls=["https://cdn.example.com/1.png", "https://cdn.example.com/2.png"],
            )
        self.assertEqual(ctx_ms.exception.code, "TOO_MANY_FRAME_URLS")

        # multi_prompt without multi_shots=True fails
        with self.assertRaises(ProviderRegistryError) as ctx_mp_flag:
            self.adapter.build_submit_request(
                clip={"duration_s": 5, "api_parameters": {"multi_prompt": [{"prompt": "A", "duration": 5}]}},
                plan=plan,
                prompt="Missing flag.",
            )
        self.assertEqual(ctx_mp_flag.exception.code, "INVALID_MULTI_PROMPT")

        # multi_prompt duration sum > 15s fails
        with self.assertRaises(ProviderRegistryError) as ctx_mp_sum:
            self.adapter.build_submit_request(
                clip={
                    "duration_s": 5,
                    "api_parameters": {
                        "multi_shots": True,
                        "multi_prompt": [{"prompt": "A", "duration": 10}, {"prompt": "B", "duration": 8}],
                    },
                },
                plan=plan,
                prompt="Too long.",
            )
        self.assertEqual(ctx_mp_sum.exception.code, "INVALID_MULTI_PROMPT")

    def test_seedance_20_golden_body_strict_bools_resolution_and_ssrf_literals(self) -> None:
        plan = {"provider_id": "seedance-2.0", "aspect_ratio": "9:16"}
        clip = {
            "shot_id": "act_02",
            "duration_s": 6.0,
            "api_parameters": {
                "resolution": "4k",
                "generate_audio": False,
                "reference_video_urls": ["https://cdn.example.com/motion.mp4"],
                "reference_audio_urls": ["https://cdn.example.com/ambience.wav"],
                "return_last_frame": True,
                "web_search": False,
                "negative_prompt": "extra fingers",
                "enable_translation": False,
            },
        }
        req = self.adapter.build_submit_request(
            clip=clip,
            plan=plan,
            prompt="Product rotates slowly under soft top-down light.",
            reference_image_urls=[f"https://cdn.example.com/ref_{i}.png" for i in range(4)],
        )
        self.assertEqual(req.model_key, "bytedance/seedance-2")
        self.assertEqual(req.body["model"], "bytedance/seedance-2")
        inp = req.body["input"]
        self.assertEqual(inp["duration"], 6)
        self.assertEqual(inp["resolution"], "4K")
        self.assertIs(inp["generate_audio"], False)
        self.assertEqual(len(inp["reference_image_urls"]), 4)
        self.assertEqual(inp["reference_video_urls"], ["https://cdn.example.com/motion.mp4"])
        self.assertEqual(inp["reference_audio_urls"], ["https://cdn.example.com/ambience.wav"])
        self.assertIs(inp["return_last_frame"], True)
        self.assertIs(inp["web_search"], False)
        self.assertNotIn("image_urls", inp)
        self.assertEqual(set(req.meta["explicit_unverified_omitted"]), {"negative_prompt", "enable_translation"})

        # String-to-bool coercion MUST fail closed ("false" must NOT coerce to True)
        for flag_key in ("generate_audio", "return_last_frame", "web_search", "enable_translation"):
            with self.assertRaises(ProviderRegistryError) as ctx_bool:
                self.adapter.build_submit_request(
                    clip={"duration_s": 5, "api_parameters": {flag_key: "false"}},
                    plan=plan,
                    prompt="Strict bool.",
                )
            self.assertEqual(ctx_bool.exception.code, "INVALID_BOOLEAN_PARAMETER")

        # Invalid Seedance resolution rejected
        for bad_res in ("8K", 1080, ""):
            with self.assertRaises(ProviderRegistryError) as ctx_res:
                self.adapter.build_submit_request(
                    clip={"duration_s": 5, "api_parameters": {"resolution": bad_res}},
                    plan=plan,
                    prompt="Bad res.",
                )
            self.assertEqual(ctx_res.exception.code, "INVALID_RESOLUTION")

        # Non-canonical IPv4, NAT64, 6to4, Teredo, CGNAT, and callback_url SSRF literals MUST fail
        ssrf_urls = (
            "https://127.1/a.png",
            "https://0177.0.0.1/a.png",
            "https://0x7f.0.0.1/a.png",
            "https://169.254.43518/latest",
            "https://[64:ff9b::169.254.169.254]/latest",
            "https://[2002:a9fe:a9fe::1]/latest",
            "https://[2001:0000:4136:e378:8000:63bf:3fff:fdd2]/a.png",
            "https://100.64.0.1/internal.png",
            "https://[::ffff:127.0.0.1]/a.png",
            "file:///etc/passwd",
            "http://cdn.example.com/a.png",
        )
        for bad_url in ssrf_urls:
            with self.assertRaises(ProviderRegistryError) as ctx_ref:
                self.adapter.build_submit_request(
                    clip={"duration_s": 5},
                    plan=plan,
                    prompt="SSRF ref.",
                    reference_image_urls=[bad_url],
                )
            self.assertEqual(ctx_ref.exception.code, "UNSAFE_MEDIA_URL", f"Failed to block {bad_url}")

        with self.assertRaises(ProviderRegistryError) as ctx_cb:
            self.adapter.build_submit_request(
                clip={"duration_s": 5},
                plan=plan,
                prompt="SSRF callback.",
                callback_url="https://100.64.0.1/hook",
            )
        self.assertEqual(ctx_cb.exception.code, "UNSAFE_MEDIA_URL")

    def test_veo_31_unified_and_legacy_veo_tracking_and_watermark(self) -> None:
        plan = {"provider_id": "veo-3.1", "aspect_ratio": "9:16"}
        plan_snapshot = copy.deepcopy(plan)
        clip = {
            "shot_id": "act_01",
            "duration_s": 6,
            "api_parameters": {
                "duration_s": 6,
                "resolution": "1080p",
                "negative_prompt": "neon glitch",
                "generate_audio": False,
                "watermark": "StudioBrand",
            },
        }
        req = self.adapter.build_submit_request(
            clip=clip,
            plan=plan,
            prompt="Clean tabletop reveal in natural morning light.",
            model_override="veo3_lite",
            reference_image_urls=["https://cdn.example.com/hero.png"],
            generation_type="FIRST_AND_LAST_FRAMES_2_VIDEO",
        )
        self.assertEqual(plan, plan_snapshot)
        self.assertEqual(req.body["model"], "veo-3-1")
        self.assertIsNone(req.meta["duration"])
        self.assertEqual(req.meta["requested_duration"], 6)
        self.assertEqual(
            set(req.meta["explicit_unverified_omitted"]),
            {"model", "duration", "resolution", "negative_prompt", "generate_audio"},
        )

        # Opt-in include_unverified_fields restores wire duration & model
        req_inc = self.adapter.build_submit_request(
            clip=clip, plan=plan, prompt="Reveal.", model_override="veo3_lite", include_unverified_fields=True
        )
        self.assertEqual(req_inc.meta["duration"], 6)
        self.assertEqual(req_inc.body["input"]["model"], "veo3_lite")
        self.assertEqual(req_inc.meta["explicit_unverified_omitted"], [])

        # legacy_veo passes watermark and tracks/enforces omitted api_parameters
        req_legacy = self.adapter.build_submit_request(
            clip=clip, plan=plan, prompt="Clean tabletop reveal.", endpoint_mode="legacy_veo"
        )
        self.assertEqual(req_legacy.url, "https://api.kie.ai/api/v1/veo/generate")
        self.assertEqual(req_legacy.body["watermark"], "StudioBrand")
        self.assertEqual(req_legacy.meta["duration"], 6)
        self.assertEqual(set(req_legacy.meta["explicit_unverified_omitted"]), {"resolution", "negative_prompt", "generate_audio"})

        with self.assertRaises(ProviderRegistryError) as ctx_leg_strict:
            self.adapter.build_submit_request(
                clip=clip, plan=plan, prompt="Strict legacy.", endpoint_mode="legacy_veo", strict_unverified_fields=True
            )
        self.assertEqual(ctx_leg_strict.exception.code, "UNVERIFIED_PARAMETERS_OMITTED")

        # legacy_veo rejects Kling & Seedance
        for non_veo in ("kling-3.0", "seedance-2.0"):
            with self.assertRaises(ProviderRegistryError) as ctx_leg:
                self.adapter.build_submit_request(
                    clip={"duration_s": 5},
                    plan={"provider_id": non_veo, "aspect_ratio": "9:16"},
                    prompt="Cross-model legacy test.",
                    endpoint_mode="legacy_veo",
                )
            self.assertEqual(ctx_leg.exception.code, "INVALID_ENDPOINT_MODE")

    def test_duration_precedence_and_float_validation(self) -> None:
        clip_both = {"duration_s": 4, "api_parameters": {"duration_s": 8}}
        self.assertEqual(extract_target_duration(clip_both), 8.0)
        req = self.adapter.build_submit_request(
            clip=clip_both, plan={"provider_id": "kling-3.0"}, prompt="Precedence."
        )
        self.assertEqual(req.body["input"]["duration"], "8")

        # Fractional api_parameters.duration_s (e.g. 4.4) MUST be rejected instead of ceiling-snapping to 6
        with self.assertRaises(ProviderRegistryError) as ctx_frac:
            self.adapter.build_submit_request(
                clip={"api_parameters": {"duration_s": 4.4}},
                plan={"provider_id": "veo-3.1"},
                prompt="No ceiling snap.",
            )
        self.assertEqual(ctx_frac.exception.code, "INVALID_DURATION")

        for bad_clip in (
            {"duration_s": True},
            {"duration_s": False},
            {"duration_s": 0},
            {"duration_s": -3},
            {"duration_s": "five"},
            {"duration_s": float("nan")},
            {"duration_s": float("inf")},
            {"api_parameters": {"duration_s": 99}},
        ):
            with self.assertRaises(ProviderRegistryError) as ctx_dur:
                self.adapter.build_submit_request(clip=bad_clip, plan={"provider_id": "kling-3.0"}, prompt="Bad dur.")
            self.assertEqual(ctx_dur.exception.code, "INVALID_DURATION")

    def test_override_sanitization_retirement_and_higgsfield_guards(self) -> None:
        # Malformed/traversal unregistered overrides rejected
        for bad_override in ("../etc/passwd", "kling/../../evil", "bad model\nname"):
            with self.assertRaises(ProviderRegistryError) as ctx_ov:
                self.adapter.resolve_model("veo-3.1", model_override=bad_override)
            self.assertEqual(ctx_ov.exception.code, "INVALID_MODEL_OVERRIDE")

        # Blank mark_retired rejected on both adapters
        with self.assertRaises(ProviderRegistryError) as ctx_blank_k:
            self.adapter.mark_retired("   ")
        self.assertEqual(ctx_blank_k.exception.code, "INVALID_MODEL_KEY")

        hf = HiggsfieldProviderAdapter()
        with self.assertRaises(ProviderRegistryError) as ctx_blank_h:
            hf.mark_retired("")
        self.assertEqual(ctx_blank_h.exception.code, "INVALID_MODEL_KEY")

        # Higgsfield negative/edge tests (bad URL, non-list refs, invalid duration)
        with self.assertRaises(ProviderRegistryError) as ctx_hf_url:
            hf.build_submit_request(
                clip={"duration_s": 5},
                plan={"provider_id": "seedance-2.0"},
                prompt="Bad HF URL.",
                reference_image_urls=["https://127.1/a.png"],
            )
        self.assertEqual(ctx_hf_url.exception.code, "UNSAFE_MEDIA_URL")

        with self.assertRaises(ProviderRegistryError) as ctx_hf_list:
            hf.build_submit_request(
                clip={"duration_s": 5},
                plan={"provider_id": "seedance-2.0"},
                prompt="Bad HF list.",
                reference_image_urls="https://cdn.example.com/a.png",  # type: ignore[arg-type]
            )
        self.assertEqual(ctx_hf_list.exception.code, "INVALID_REFERENCE_URL")

        with self.assertRaises(ProviderRegistryError) as ctx_hf_dur:
            hf.build_submit_request(
                clip={"duration_s": True},
                plan={"provider_id": "seedance-2.0"},
                prompt="Bad HF dur.",
            )
        self.assertEqual(ctx_hf_dur.exception.code, "INVALID_DURATION")

        # Bidirectional retirement across all 3 Kie families + instance isolation
        families = (
            ("kling-3.0", "kling-3.0/video", ("kling-3.0", "kling-3.0/video", "  KLING-3.0/VIDEO  ")),
            ("seedance-2.0", "bytedance/seedance-2", ("seedance-2.0", "bytedance/seedance-2")),
            ("veo-3.1", "veo-3-1", ("veo-3.1", "veo-3-1", "veo3_lite")),
        )
        for canonical, wire_slug, all_ids in families:
            a1 = KieProviderAdapter()
            a1.mark_retired(wire_slug, reason="410 wire")
            for ident in all_ids:
                with self.assertRaises(ProviderRegistryError) as ctx1:
                    a1.resolve_model(canonical, model_override=ident)
                self.assertEqual(ctx1.exception.code, "MODEL_RETIRED")
                self.assertEqual(ctx1.exception.status_code, 410)
            with self.assertRaises(ProviderRegistryError) as ctx_sub1:
                a1.build_submit_request(clip={"duration_s": 5}, plan={"provider_id": canonical}, prompt="Blocked.")
            self.assertEqual(ctx_sub1.exception.code, "MODEL_RETIRED")

            a2 = KieProviderAdapter()
            a2.mark_retired(canonical, reason="410 alias")
            with self.assertRaises(ProviderRegistryError) as ctx2:
                a2.resolve_model(canonical, model_override=wire_slug)
            self.assertEqual(ctx2.exception.code, "MODEL_RETIRED")

            fresh = KieProviderAdapter()
            self.assertEqual(fresh.resolve_model(canonical).availability, "active")

    def test_determinism_and_idempotency_contract(self) -> None:
        plan = {"provider_id": "seedance-2.0", "aspect_ratio": "9:16"}
        clip = {"duration_s": 5, "api_parameters": {"resolution": "1080p", "generate_audio": False}}
        r1 = self.adapter.build_submit_request(clip=clip, plan=plan, prompt="Deterministic.", idempotency_key="idem-123")
        r2 = self.adapter.build_submit_request(clip=clip, plan=plan, prompt="Deterministic.", idempotency_key="idem-123")
        self.assertFalse(self.adapter.native_idempotency)
        self.assertEqual(json.dumps(r1.body, sort_keys=True), json.dumps(r2.body, sort_keys=True))
        self.assertEqual(r1.headers, r2.headers)

        hf = HiggsfieldProviderAdapter()
        self.assertTrue(hf.native_idempotency)
        hf_req = hf.build_submit_request(
            clip={"duration_s": 5}, plan={"provider_id": "seedance-2.0"}, prompt="HF idem.", idempotency_key="hf-idem-001"
        )
        self.assertEqual(hf_req.headers["Idempotency-Key"], "hf-idem-001")


    def test_nullable_booleans_dot_segments_and_retired_provider_id(self) -> None:
        # Kling: sound=None falls through to generate_audio=True; explicit None booleans ignored
        req_k = self.adapter.build_submit_request(
            clip={"duration_s": 5, "api_parameters": {"sound": None, "generate_audio": True, "multi_shots": None, "enable_translation": None}},
            plan={"provider_id": "kling-3.0"},
            prompt="Nullable bools.",
        )
        self.assertIs(req_k.body["input"]["sound"], True)
        self.assertNotIn("multi_shots", req_k.body["input"])

        # Seedance & Veo (unified + legacy) ignore explicit None booleans
        req_s = self.adapter.build_submit_request(
            clip={"duration_s": 5, "api_parameters": {"generate_audio": None, "return_last_frame": None, "web_search": None, "enable_translation": None}},
            plan={"provider_id": "seedance-2.0"},
            prompt="Seedance nulls.",
        )
        self.assertEqual(req_s.meta["explicit_unverified_omitted"], [])

        for ep in ("unified_market", "legacy_veo"):
            req_v = self.adapter.build_submit_request(
                clip={"duration_s": 6, "api_parameters": {"generate_audio": None}},
                plan={"provider_id": "veo-3.1"},
                prompt="Veo null.",
                endpoint_mode=ep,
            )
            self.assertEqual(req_v.meta["explicit_unverified_omitted"], [])

        # "." segments rejected
        for dot_ov in (".", "foo/./bar"):
            with self.assertRaises(ProviderRegistryError) as ctx_dot:
                self.adapter.resolve_model("veo-3.1", model_override=dot_ov)
            self.assertEqual(ctx_dot.exception.code, "INVALID_MODEL_OVERRIDE")

        # Retired Veo tiers rejected via plan provider_id even without model_override
        for retired_pid in ("veo3", "veo3_fast"):
            with self.assertRaises(ProviderRegistryError) as ctx_ret:
                self.adapter.resolve_model(retired_pid)
            self.assertEqual(ctx_ret.exception.code, "MODEL_RETIRED")
            self.assertEqual(ctx_ret.exception.status_code, 410)

if __name__ == "__main__":
    unittest.main()
