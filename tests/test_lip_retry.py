"""Run in the ComfyUI Python environment, with the ComfyUI core on sys.path."""
from fractions import Fraction
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import av
import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_nodes"))
from drama3_audio_bridge import bilabial, lip_quality as quality, lipsync


class LipReviewTest(unittest.TestCase):
    def test_nonempty_mask_that_misses_lips_is_repaired_before_generation_and_stitch(self):
        from drama3_audio_bridge import h3_region
        points = np.zeros((68, 2), np.float32)
        points[2:15, 0] = np.linspace(18, 76, 13)
        points[2:15, 1] = 47 + 25*np.sin(np.linspace(0, np.pi, 13))
        points[31:36] = [[39, 41], [43, 42], [47, 44], [51, 42], [55, 41]]
        angles = np.arange(12) * 2*np.pi/12
        points[48:60] = np.stack((47 - 11*np.cos(angles), 54 - 4*np.sin(angles)), axis=1)
        base = torch.ones((2, 96, 96))
        base[0, :, 7:] = 0  # SAM followed the hair instead of the face.
        crops = torch.zeros((2, 96, 96, 3))
        xf = {"detected": [True, True], "face_rect": [(12, 8, 72, 76)]*2}
        with (patch.object(quality, "load_landmarks", return_value=object()),
              patch.object(quality, "face_landmarks", return_value=points)):
            repairs = h3_region._mouth_repairs(crops, xf, base)
        self.assertEqual(list(repairs), [0])
        protected = torch.zeros_like(base)
        protected[:, 52:56, 44:48] = 1
        for stage in ((base-protected).clamp(0, 1), (base*.95-protected).clamp(0, 1)):
            before = stage.clone()
            fixed = h3_region._repair_regions(stage, repairs, protected)
            self.assertGreater(fixed[0, 54, 52].item(), .99)
            self.assertEqual(fixed[0, 54, 45].item(), 0)
            self.assertEqual(fixed[0, 54, 3].item(), 0)
            torch.testing.assert_close(fixed[1], before[1], atol=0, rtol=0)

    def test_profile_corner_can_fold_outside_sampled_lip_strip(self):
        height = np.array([0., .03, .09, .11, .06, .02, 0.])
        straight = np.array([0., .12, .35, .55, .70, .84, 1.])
        np.testing.assert_array_equal(quality._visible_lip_curve(straight, height),
                                      np.interp(quality._U, straight, height))
        turned = np.array([0., .34, .59, .80, .96, 1.05, 1.])
        for x, y in ((turned, height), (1.-turned[::-1], height[::-1])):
            with self.subTest(axis=x):
                ordered = slice(None, -1) if x[-2] > 1. else slice(1, None)
                np.testing.assert_allclose(quality._visible_lip_curve(x, y),
                                           np.interp(quality._U, x[ordered], y[ordered]))
        folded = np.array([0., .33, .60, .55, .75, .92, 1.])
        self.assertIsNone(quality._visible_lip_curve(folded, height))

    def test_texture_impulse_and_shared_source_change(self):
        neutral = np.zeros((26, 88), dtype=np.float32)
        line = neutral.copy()
        line[10:13, 25:45] = 70.
        pulse = quality._impulse(neutral, line, neutral)
        self.assertGreater(pulse, quality.MIN_CONTRAST)
        self.assertEqual(quality._impulse(neutral, line, line), 0.)
        source = {1: (np.array([pulse, 0.]), .25)}
        self.assertEqual(quality.score_phrase(source, source, (0, 3)).suspect, [])

    def test_selection_rejects_new_glitches_missing_tracks_and_frozen_lips(self):
        count = 36
        movement = {i: .25 + .15*np.sin(i/2) for i in range(count)}
        values = {i: 0. for i in range(count)}
        def score(changes, openings=movement):
            return quality.PhraseScore(values | changes, openings, quality.MIN_CONTRAST, count)
        first = score({7: 24., 18: 15.})
        wave = torch.tensor([movement[i] for i in range(count)]).repeat_interleave(100)
        def choose(other):
            return quality.prefer_retry(first, other, wave, 2400, Fraction(0))
        self.assertTrue(choose(score({7: 4., 18: 3.})))
        self.assertFalse(choose(first))
        self.assertFalse(choose(score({26: 16.})))
        self.assertFalse(choose(score({18: 12.5})))
        self.assertFalse(choose(score({}, dict.fromkeys(movement, .25))))
        self.assertFalse(choose(score({}, {i: .5-x for i, x in movement.items()})))
        missing = score({})
        del missing.contrast[7]
        self.assertFalse(choose(missing))

    def test_mixed_phrases_keep_complete_variants_and_timestamps(self):
        rate = Fraction(24)
        with tempfile.TemporaryDirectory() as tmp:
            paths = [str(Path(tmp)/f"{name}.mp4") for name in ("a", "b", "selected")]
            for path, level in zip(paths[:2], [32, 128]):
                with av.open(path, "w") as container:
                    stream = container.add_stream("libx264", rate=rate)
                    stream.width, stream.height, stream.pix_fmt = 32, 32, "yuv420p"
                    stream.options = {"crf": "0", "bf": "0"}
                    for i in range(14):
                        rgb = np.full((32, 32, 3), level+i, np.uint8)
                        frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                        frame.pts, frame.time_base = i, 1/rate
                        container.mux(stream.encode(frame))
                    container.mux(stream.encode())
            lipsync._merge_phrases(*paths, [(1, 4), (8, 12)])
            def frames(path):
                with av.open(path) as container:
                    return [(f.pts*f.time_base, f.to_ndarray().tobytes())
                            for f in container.decode(video=0)]
            first, shifted, selected = map(frames, paths)
            expected = [shifted[i] if 1 <= i < 4 or 8 <= i < 12 else first[i] for i in range(14)]
            self.assertEqual(selected, expected)

    def test_retry_is_requested_only_for_flagged_phrase(self):
        spans = [(Fraction(1), Fraction(2)), (Fraction(3), Fraction(4))]
        measurements = {i: (np.zeros(2), .2) for i in range(24, 96)}
        first = measurements | {80: (np.array([30., 0.]), .2)}
        def review(initial):
            with (patch.object(quality, "load_landmarks", return_value=object()),
                  patch.object(bilabial, "align_edits", return_value=[[], []]),
                  patch.object(quality, "observe_picture", side_effect=[measurements, initial, measurements]),
                  patch.object(lipsync, "_render_picture") as render,
                  patch.object(lipsync, "_merge_phrases") as merge):
                result = lipsync._reviewed_picture("tmp", "source", torch.zeros(9600), 2400,
                                                    spans, {}, None, Fraction(0), .25, True)
                return Path(result).name, render.call_args_list, merge.call_args
        name, calls, merge = review(measurements)
        self.assertEqual((name, len(calls), merge), ("picture.mp4", 1, None))
        name, calls, merge = review(first)
        self.assertEqual((name, len(calls)), ("selected.mp4", 2))
        self.assertEqual(calls[1].args[4], [spans[1]])
        self.assertTrue(calls[1].kwargs["retry"])
        self.assertEqual(merge.args[-1], [(72, 96)])

    def test_contact_windows_include_anticipation_but_stay_within_edit_on_video_clock(self):
        phone = bilabial.Phone("мне", "m", Fraction(30, 100), Fraction(35, 100))
        origin = Fraction(1, 2)
        self.assertEqual(list(bilabial.phone_frames(phone, (20, 40), origin)), [20])
        b = (18, 40)
        frames = list(bilabial.phone_frames(phone, b, origin))
        self.assertEqual(frames, [18, 19, 20])
        def state(gaps):
            return bilabial.contacts([phone], b, origin, gaps)[0].state
        self.assertEqual(state({18:.1, 19:.13}), "uncertain")
        self.assertEqual(state({18:.1, 19:.025}), "closed")
        self.assertEqual(state(dict.fromkeys(frames, .07)), "missed")
        self.assertEqual(state(dict.fromkeys(frames, .04)), "uncertain")

    def test_contact_prior_is_local_to_requested_frames_and_respects_protection(self):
        from drama3_audio_bridge import h3_region
        face = torch.ones(3, 80, 96, 3)
        face[:, 37:47, 34:63] = 0
        pts = np.zeros((68, 2), np.float32)
        pts[48:60] = [[29,42],[34,35],[42,31],[48,30],[54,31],[62,35],[67,42],
                      [61,49],[55,53],[48,54],[41,53],[35,49]]
        pts[60:] = [[32,42],[39,36],[48,34],[57,36],[64,42],[57,47],[48,49],[39,47]]
        protected = torch.zeros(3, 80, 96)
        protected[2] = 1
        xf = {"detected": [True]*3, "face_rect": [(8,4,80,72)]*3}
        with (patch.object(quality, "load_landmarks", return_value=object()),
              patch.object(quality, "face_landmarks", return_value=pts)):
            guided = h3_region._contact_prior(face, xf, [0,1,1], protected)
        torch.testing.assert_close(face[[0,2]], guided[[0,2]], atol=0, rtol=0)
        torch.testing.assert_close(face[:, :15], guided[:, :15], atol=0, rtol=0)
        self.assertLess((guided[1, :, 48, 0] < .5).sum(), (face[1, :, 48, 0] < .5).sum())

    def test_dark_open_mouth_is_distinguished_from_a_thin_lip_line(self):
        light = np.full((45,33), 85, dtype=np.uint8)
        upper = np.zeros_like(light, dtype=bool)
        lower = upper.copy()
        upper[6:22] = True
        lower[22:38] = True  # Simulate adjacent labels even in the open image.
        valid = np.ones(light.shape[1], dtype=bool)
        light[21:23] = 24
        self.assertLessEqual(bilabial._dark_cavity(light, upper, lower, valid, 100), .025)
        light[18:26] = 24
        self.assertGreaterEqual(bilabial._dark_cavity(light, upper, lower, valid, 100), .06)
        light[18:26] = 75
        self.assertEqual(bilabial._dark_cavity(light, upper, lower, valid, 100), 0)

    def test_old_manifest_aligns_new_audio_with_context_and_correct_offset(self):
        phone = bilabial.Phone("лампа","p",Fraction(23,20),Fraction(5,4))
        observed = type("ASR", (), {"text": "лампа"})()
        wave = torch.zeros(1, 1, 5000)
        wave[0, 0, 3030:3100] = .5
        with (patch.object(bilabial, "_mfa", return_value=object()),
              patch("drama3_audio_bridge.transcript._transcribe_wave", return_value={"raw":observed}) as asr,
              patch.object(bilabial, "_align", return_value=[phone]) as align):
            group, = bilabial.align_edits(wave, 1000, [(Fraction(3),Fraction(7,2))], "")
        self.assertEqual(asr.call_args.args[0].shape, (1,2500))
        self.assertEqual(align.call_args.args[0].max(), .5)
        self.assertEqual(group, [bilabial.Phone("лампа","p",Fraction(63,20),Fraction(13,4))])

    def test_missing_contact_retries_without_texture_spike_and_requires_a_visible_recovery(self):
        bounds = (24, 48)
        reference = {i: (np.zeros(2), .2) for i in range(*bounds)}
        phones = [bilabial.Phone("бобы", "b", Fraction(11,10), Fraction(12,10)),
                  bilabial.Phone("бобы", "b", Fraction(14,10), Fraction(15,10))]
        frames = [list(bilabial.phone_frames(p, bounds, 0)) for p in phones]
        first = dict.fromkeys(frames[0], .15) | dict.fromkeys(frames[1], 0.)
        def run(retry, scan=None):
            with (patch.object(quality,"load_landmarks",return_value=object()),
                  patch.object(quality,"observe_picture",side_effect=[reference,reference,scan or reference]),
                  patch.object(bilabial,"align_edits",return_value=[phones]),
                  patch.object(bilabial,"load_parser",return_value=object()),
                  patch.object(bilabial,"measure",side_effect=[first,retry]),
                  patch.object(lipsync,"_render_picture") as render):
                chosen = lipsync._reviewed_picture("tmp","source",torch.zeros(1,1,4800),2400,
                                                  [(1,2)],{},None,0,.25,True)
                self.assertEqual(render.call_count, 2)
                self.assertTrue(render.call_args.kwargs["retry"])
                return Path(chosen).stem
        better = first | {frames[0][1]:.01}
        self.assertEqual(run(better), "shifted")
        self.assertEqual(run(first), "picture")
        self.assertEqual(run(better | dict.fromkeys(frames[1],.16)), "picture")
        self.assertEqual(run(better, reference | {32:(np.array([33.,0]), .2)}), "picture")
        incomplete = better.copy()
        del incomplete[frames[0][0]]
        self.assertEqual(run(incomplete), "picture")

    def test_retry_audio_follows_source_time_including_clip_start(self):
        fps = Fraction(24)
        wave = torch.arange(1200, dtype=torch.float32).view(1, 1, -1)
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp)/"source.mp4")
            with av.open(path, "w") as out:
                stream = out.add_stream("libx264", rate=fps)
                stream.width, stream.height, stream.pix_fmt = 32, 32, "yuv420p"
                for i in range(12):
                    frame = av.VideoFrame.from_ndarray(np.zeros((32, 32, 3), np.uint8), format="rgb24")
                    frame.pts, frame.time_base = i, 1/fps
                    out.mux(stream.encode(frame))
                out.mux(stream.encode())
            for first_frame, phase in [(0, -2), (4, 2)]:
                with self.subTest(first_frame=first_frame), av.open(path) as reader:
                    def generated(images, audio, fps, **settings):
                        self.assertEqual(settings["phase_shift"], phase)
                        samples = audio["waveform"]
                        if phase < 0:
                            self.assertEqual(samples[..., :200].count_nonzero().item(), 0)
                            torch.testing.assert_close(samples[..., 200:], wave)
                        else:
                            torch.testing.assert_close(samples, wave[..., 200:])
                        return images
                    left = first_frame/fps
                    lipsync._window(reader, reader.streams.video[0], Fraction(0), 12/fps,
                                    left, 10/fps, Fraction(1, 4), Fraction(0),
                                    wave, 2400, fps, {}, generated, retry_left=left)


class LipSyncHardeningTest(unittest.TestCase):
    def test_parse_applied_edits_validates_schema_and_merges_adjacent(self):
        import json
        manifest = json.dumps({
            "version": 1,
            "sample_rate": 24000,
            "source_sample_count": 48000,
            "output_sample_count": 48000,
            "intervals": [[12000, 24000], [24000, 36000]],
            "source_intervals": [[12000, 24000], [24000, 36000]],
            "target_transcript": "привет мир",
        })
        spans, transcript = lipsync._parse_applied_edits(manifest, 24000, 48000)
        self.assertEqual(spans, [(Fraction(1, 2), Fraction(3, 2))])
        self.assertEqual(transcript, "привет мир")
        self.assertEqual(lipsync._intervals(manifest, 24000, 48000), spans)

        for bad in (
            "",
            "{bad json",
            "[]",
            json.dumps({"sample_rate": 24000}),
            json.dumps({
                "sample_rate": 24000,
                "source_sample_count": 48000,
                "output_sample_count": 48000,
                "intervals": [[False, True]],
                "source_intervals": [[False, True]],
            }),
            json.dumps({
                "sample_rate": 24000,
                "source_sample_count": 48000,
                "output_sample_count": 48000,
                "intervals": [[0, 100]],
                "source_intervals": [[0, 50]],
            }),
        ):
            with self.assertRaises(ValueError):
                lipsync._parse_applied_edits(bad, 24000, 48000)

    def test_normalize_picture_handles_silent_video_and_reviewed_clamps_origin(self):
        from drama3_audio_bridge.video import _ffmpeg_executable
        fps = Fraction(24)
        with tempfile.TemporaryDirectory() as tmp:
            src = str(Path(tmp) / "silent.mp4")
            norm = str(Path(tmp) / "norm24.mp4")
            with av.open(src, "w") as out:
                stream = out.add_stream("libx264", rate=fps)
                stream.width, stream.height, stream.pix_fmt = 32, 32, "yuv420p"
                for i in range(6):
                    frame = av.VideoFrame.from_ndarray(np.full((32, 32, 3), 40 + i, np.uint8), format="rgb24")
                    frame.pts, frame.time_base = i, 1 / fps
                    out.mux(stream.encode(frame))
                out.mux(stream.encode())
            origin = lipsync._normalize_picture(src, norm, _ffmpeg_executable())
            self.assertEqual(origin, Fraction(0))
            self.assertTrue(Path(norm).is_file())

        with (
            patch.object(quality, "load_landmarks", return_value=object()),
            patch.object(quality, "observe_picture", return_value={}) as obs,
            patch.object(bilabial, "align_edits", return_value=[[]]),
            patch.object(lipsync, "_render_picture"),
        ):
            lipsync._reviewed_picture(
                "tmp", "source", torch.zeros(1, 1, 2400), 2400,
                [(Fraction(0), Fraction(1, 10))], {}, None, Fraction(-1), 0.25, True,
            )
            self.assertEqual(obs.call_args_list[0].args[1], [(0, 0)])

    def test_merge_phrases_preserves_timestamps_and_durations(self):
        rate = Fraction(24)
        with tempfile.TemporaryDirectory() as tmp:
            a_path, b_path, out_path = [str(Path(tmp) / f"{name}.mp4") for name in ("a", "b", "out")]
            for path, lvl in ((a_path, 20), (b_path, 200)):
                with av.open(path, "w") as container:
                    stream = container.add_stream("libx264", rate=rate)
                    stream.width, stream.height, stream.pix_fmt = 32, 32, "yuv420p"
                    stream.options = {"crf": "0", "bf": "0"}
                    for i in range(8):
                        frame = av.VideoFrame.from_ndarray(np.full((32, 32, 3), lvl + i, np.uint8), format="rgb24")
                        frame.pts, frame.time_base = i, 1 / rate
                        container.mux(stream.encode(frame))
                    container.mux(stream.encode())
            lipsync._merge_phrases(a_path, b_path, out_path, [(2, 5)])
            with av.open(out_path) as out_c:
                packets = [pkt for pkt in out_c.demux(video=0) if pkt.pts is not None]
                self.assertEqual(len(packets), 8)
                self.assertTrue(all(pkt.duration is not None and pkt.duration > 0 for pkt in packets))

    def test_bilabial_measure_keeps_frames_after_missing_frame_and_guards_width(self):
        fps = Fraction(24)
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "gap.mp4")
            with av.open(path, "w") as container:
                stream = container.add_stream("libx264", rate=fps)
                stream.width, stream.height, stream.pix_fmt = 64, 64, "yuv420p"
                stream.options = {"crf": "0", "bf": "0"}
                for i in (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 13, 14):
                    frame = av.VideoFrame.from_ndarray(np.full((64, 64, 3), 100, np.uint8), format="rgb24")
                    frame.pts, frame.time_base = i, 1 / fps
                    container.mux(stream.encode(frame))
                container.mux(stream.encode())
            phone = bilabial.Phone("папа", "p", Fraction(11, 24), Fraction(13, 24))
            boxes = {i: (10, 10, 40, 40) for i in range(15)}
            pts = np.zeros((68, 2), np.float32)
            with (
                patch.object(bilabial, "face_landmarks", return_value=pts),
                patch.object(bilabial, "_opening", return_value=0.01),
            ):
                gaps = bilabial.measure(path, [[phone]], [(9, 14)], Fraction(0), boxes, object(), object())
            self.assertIn(10, gaps)
            self.assertIn(12, gaps)
            self.assertNotIn(11, gaps)

        tiny_pts = np.zeros((68, 2), np.float32)
        tiny_pts[36:42] = [10, 10]
        tiny_pts[42:48] = [30, 10]
        tiny_pts[30] = [20, 20]
        tiny_pts[48] = [20, 30]
        tiny_pts[54] = [20.1, 30]
        dummy_parser = lambda x: (torch.zeros((1, 19, 512, 512)),)
        self.assertIsNone(bilabial._opening(np.zeros((64, 64, 3), np.uint8), tiny_pts, dummy_parser))

    def test_h3_region_and_lip_quality_edge_guards(self):
        from drama3_audio_bridge import h3_region
        points = np.zeros((68, 2), np.float32)
        points[2:15, 0] = np.linspace(40, 110, 13)
        points[2:15, 1] = 60 + 20 * np.sin(np.linspace(0, np.pi, 13))
        points[31:36] = [[60, 50], [65, 51], [70, 52], [75, 51], [80, 50]]
        angles = np.arange(12) * 2 * np.pi / 12
        points[48:60] = np.stack((82 - 18 * np.cos(angles), 64 - 5 * np.sin(angles)), axis=1)
        base = torch.zeros((1, 96, 96))
        crops = torch.zeros((1, 96, 96, 3))
        xf = {"detected": [True], "face_rect": [(10, 10, 80, 80)]}
        with (
            patch.object(quality, "load_landmarks", return_value=object()),
            patch.object(quality, "face_landmarks", return_value=points),
        ):
            repairs = h3_region._mouth_repairs(crops, xf, base)
        self.assertIn(0, repairs)

        with patch.object(quality, "load_landmarks", side_effect=quality.cv2.error("bad onnx")):
            protected = torch.zeros((1, 96, 96))
            out = h3_region._contact_prior(crops, xf, [1], protected)
            torch.testing.assert_close(out, crops)

        bad_model = type("M", (), {"setInput": lambda self, x: None, "forward": lambda self: np.zeros((10,))})()
        self.assertIsNone(quality.face_landmarks(np.zeros((96, 96, 3), np.uint8), (10, 10, 50, 50), bad_model))

        phone = bilabial.Phone("мама", "m", Fraction(0), Fraction(1, 10))
        empty_c = bilabial.Contact(phone, {}, "missed")
        non_empty_c = bilabial.Contact(phone, {0: 0.01}, "closed")
        score = quality.PhraseScore({0: 0.0}, {0: 0.2}, quality.MIN_CONTRAST, 1)
        self.assertFalse(quality.prefer_retry(score, score, torch.zeros(1, 1, 100), 100, Fraction(0), [empty_c], [non_empty_c]))

    def test_lipsync_node_rejects_invalid_widget_values(self):
        video = object()
        audio = {"waveform": torch.zeros(1, 1, 100), "sample_rate": 24000}
        with self.assertRaises(ValueError):
            lipsync.Drama3LipSyncVideo.execute(video, audio, "{}", 1.5, 0.5, "p")
        with self.assertRaises(ValueError):
            lipsync.Drama3LipSyncVideo.execute(video, audio, "{}", True, 0.5, "p")
        with self.assertRaises(ValueError):
            lipsync.Drama3LipSyncVideo.execute(video, audio, "{}", 0.5, 0.5, "p", latent_transition_seconds=0.01)
        with self.assertRaises(ValueError):
            lipsync.Drama3LipSyncVideo.execute(video, audio, "{}", 0.5, 0.5, "p", auto_retry_lip_glitches=1)


if __name__ == "__main__":
    unittest.main()
