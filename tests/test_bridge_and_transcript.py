"""Unit and integration tests for bridge, transcript, pauses, and timeline."""
from __future__ import annotations

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import soundfile as sf
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_nodes"))
from drama3_audio_bridge import bridge, pauses, timeline, transcript


def _word(text: str, start: float, end: float):
    return SimpleNamespace(text=text, start=start, end=end)


class BridgeTest(unittest.TestCase):
    def test_seed_and_finite_seconds(self):
        self.assertEqual(bridge._seed(42, ""), 42)
        self.assertEqual(bridge._seed(42, "18446744073709551615"), 2**64 - 1)
        for bad_seed, bad_text in ((-1, ""), (2**64, ""), (True, ""), (1, "abc"), (1, 123)):
            with self.assertRaises(ValueError):
                bridge._seed(bad_seed, bad_text)
        self.assertEqual(bridge._finite_seconds(0, "s"), 0.0)
        self.assertEqual(bridge._finite_seconds(1.25, "s"), 1.25)
        for bad in (-0.1, float("nan"), float("inf"), True, "1.0"):
            with self.assertRaises(ValueError):
                bridge._finite_seconds(bad, "s")

    def test_atempo_filter_and_fit_length_rubberband_fallback(self):
        self.assertEqual(bridge._atempo_filter(0.25), "atempo=0.5,atempo=0.5")
        self.assertEqual(bridge._atempo_filter(4.0), "atempo=2,atempo=2")
        wave = torch.sin(torch.linspace(0, 40, 2400)).unsqueeze(0)
        with patch.object(bridge, "_has_rubberband", return_value=True):
            real_run = bridge.subprocess.run
            calls = []

            def flaky_rubberband(cmd, **kwargs):
                calls.append(cmd)
                if len(calls) == 1 and "rubberband=" in " ".join(cmd):
                    return SimpleNamespace(returncode=1, stdout=b"", stderr=b"rubberband failed")
                return real_run(cmd, **kwargs)

            with patch.object(bridge.subprocess, "run", side_effect=flaky_rubberband):
                fitted = bridge._fit_length(wave, 1600, 16000)
            self.assertEqual(fitted.shape, (1, 1600))
            self.assertGreaterEqual(len(calls), 2)

        with self.assertRaises(ValueError):
            bridge._fit_length(wave, 0, 16000)

    def test_splice_room_tone_and_applied_edits_manifest(self):
        rate = 16000
        source = torch.zeros(2, rate)
        source[:, :4000] = 0.2
        source[:, 12000:] = -0.2
        inserted = torch.full((2, 3000), 0.5)
        finished = bridge._finish_splice(source, 4000, 12000, inserted, rate, preserve_duration=True, pause_bounded=True)
        self.assertEqual(finished.shape, (2, 8000))
        manifest = json.loads(bridge._applied_edits_json(rate, rate, rate, [(4000, 12000, 8000)], "текст"))
        self.assertEqual(manifest["intervals"], [[4000, 12000]])
        self.assertEqual(manifest["source_intervals"], [[4000, 12000]])
        self.assertEqual(manifest["target_transcript"], "текст")
        self.assertEqual([e["kind"] for e in manifest["timeline"]], ["copy", "edit", "copy"])

    def test_validate_edit_plan_and_sampling_args(self):
        placements, preroll = bridge._validate_edit_plan(
            ((1.0, 2.0, "a b c", "b", (0.8, 2.2, "a b c", "a b c", True)),),
            duration=5.0,
            preroll=0.05,
            replacement_phrase="",
        )
        self.assertEqual(len(placements), 1)
        self.assertEqual(preroll, 0.05)
        with self.assertRaises(ValueError):
            bridge._validate_edit_plan(((2.0, 1.0, "x"),), 5.0, 0.0, "")
        with self.assertRaises(ValueError):
            bridge._validate_edit_plan(((0.5, 1.0, "x", "y", (0.5, 1.2, "x", "y"), "pause"),), 5.0, 0.0, "")
        with self.assertRaises(ValueError):
            bridge._validate_sampling_args(0, 10, 1, True, 0.0, 0.5, False)
        with self.assertRaises(ValueError):
            bridge._validate_sampling_args(0, 10, 1, True, 0.7, 1.5, False)
        with self.assertRaises(ValueError):
            bridge._validate_sampling_args(0, 10, 1, True, 0.7, 0.5, 1)

    def test_trim_phrase_with_evidence_trims_left_neighbor_tail(self):
        rate = 16000
        source = torch.randn(1, rate * 4) * 0.02
        generated = torch.randn(1, round(0.60 * rate)) * 0.1
        # origin in _phrase_probe is 1.25s; previous word ends at 1.33s (0.08s into generated),
        # target word starts at 1.37s (0.12s into generated). With 100ms margin, old code did a
        # no-op and left trim_start at 0.02s; fixed guard pushes trim_start to 0.08s.
        probe_words = [
            _word("левое", 1.26, 1.33),
            _word("новое", 1.37, 1.57),
            _word("правое", 1.62, 1.80),
        ]
        fake_asr = {"raw": SimpleNamespace(words=probe_words), "e2e": SimpleNamespace(words=probe_words)}
        with patch.object(transcript, "_transcribe_wave", return_value=fake_asr):
            trimmed, evidence = bridge._trim_phrase_with_evidence(
                source, rate * 2, round(2.6 * rate), generated, rate, "новое"
            )
        self.assertAlmostEqual(evidence["trim_start_seconds"], 0.08, places=3)
        self.assertAlmostEqual(evidence["trim_end_seconds"], 0.37, places=3)
        self.assertEqual(trimmed.shape[-1], round((0.37 - 0.08) * rate))

    def test_execute_batch_preserves_untouched_samples_and_handles_context_fallback(self):
        rate = 16000
        source = torch.linspace(-0.4, 0.4, rate * 3).unsqueeze(0).repeat(2, 1)
        source_copy = source.clone()

        class FakeEngine:
            def load_model(self):
                return SimpleNamespace(tokenizer=object(), config=object())

            def _take(self, prompt, text, text2, sampling, allow_empty=True):
                return SimpleNamespace(metadata={}, codes=torch.ones((1, 10), dtype=torch.long))

            def decode(self, codes):
                return {"waveform": torch.full((1, 1, codes.shape[-1] * 1000), 0.15)}

        fake_render = SimpleNamespace(
            context_windows=lambda w, s, e: (w[:, :100], w[:, :100], None),
            _encode=lambda e, w: torch.zeros((1, 2), dtype=torch.long),
        )
        fake_prompt = SimpleNamespace(
            infill_prompt=lambda *args, **kwargs: "prompt",
            tts_prompt=lambda *args, **kwargs: "tts_prompt",
        )

        class FakeSampling:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

            def validate(self):
                return None

        fake_engine_mod = SimpleNamespace(Sampling=FakeSampling)
        fake_codec = SimpleNamespace(FRAME_LENGTH=1000, SAMPLE_RATE=16000)

        def fake_t8(engine, suffix):
            return {
                ".native.codec": fake_codec,
                ".render_infill": fake_render,
                ".prompts": fake_prompt,
                ".engine": fake_engine_mod,
            }[suffix]

        edit_plan = (
            (1.0, 1.4, "привет мир", "пока", (0.8, 1.5, "привет пока", "привет пока")),
        )
        # Make context take verification fail so automatic context cleanly falls back to narrow splice.
        with (
            patch.object(bridge, "_t8_module", side_effect=fake_t8),
            patch.object(transcript, "_transcribe_wave", return_value={"raw": SimpleNamespace(words=[]), "e2e": SimpleNamespace(words=[])}),
        ):
            out = bridge._execute_batch(
                FakeEngine(),
                source,
                rate,
                "привет пока",
                edit_plan,
                0,
                42,
                0.7,
                0.7,
                30,
                300,
                "",
                "auto",
                True,
                0.0,
                0.0,
                "пока",
                False,
            )
        audio_out, out_text, manifest_json = out.result
        self.assertEqual(out_text, "привет пока")
        wave_out = audio_out["waveform"][0]
        self.assertEqual(wave_out.shape, source_copy.shape)
        torch.testing.assert_close(wave_out[:, :rate], source_copy[:, :rate])
        torch.testing.assert_close(wave_out[:, round(1.4 * rate):], source_copy[:, round(1.4 * rate):])
        manifest = json.loads(manifest_json)
        self.assertEqual(manifest["intervals"], [[rate, round(1.4 * rate)]])


class TranscriptPausesTimelineTest(unittest.TestCase):
    def test_phrase_pattern_selection_and_alignment(self):
        pat = transcript._phrase_pattern("еще")
        text = "Еще один раз и ещё один."
        words = [_word("Еще", 0.2, 0.5), _word("один", 0.6, 0.8), _word("раз", 0.9, 1.1),
                 _word("и", 1.2, 1.3), _word("ещё", 1.4, 1.7), _word("один", 1.8, 2.1)]
        matches = transcript._match_words(pat, words)
        self.assertEqual(matches, [(0, 0), (4, 4)])
        self.assertEqual(transcript._parse_selection("1-2", 2, "last"), ((0, 1), False))
        self.assertEqual(transcript._parse_selection("все", 2, "last"), ((0, 1), False))
        with self.assertRaises(ValueError):
            transcript._parse_selection("3", 2, "last")

        wt = {"duration": 2.5, "raw": words, "e2e": words}
        align = transcript._alignment_data(pat, wt, 2)
        self.assertEqual(len(align["spans"]), 2)
        self.assertLess(align["spans"][0][1], align["spans"][1][0])

    def test_batch_replace_pause_mode_and_manual_errors(self):
        text = "Привет, старый друг и старый повар."
        words = [
            _word("Привет", 0.50, 0.80),
            _word("старый", 0.85, 1.15),
            _word("друг", 1.20, 1.50),
            _word("и", 2.20, 2.30),
            _word("старый", 2.35, 2.65),
            _word("повар", 2.70, 3.00),
        ]
        wt = {
            "duration": 3.5,
            "raw": words,
            "e2e": words,
            "pause_spans": ((0.0, 0.45), (1.55, 2.15), (3.05, 3.5)),
        }
        rows_in = [{"find": "старый", "replace": "новый", "selection": "1"}]
        out = transcript._execute_replacements_batch(
            text, rows_in, wt, transcript.MODE_REPLACE, "last", transcript.EDIT_SCOPE_PAUSE
        )
        revised, start, end, _preview, phrase, plan = out.result
        self.assertEqual(revised, "Привет, новый друг и старый повар.")
        self.assertAlmostEqual(start, 0.39, places=2)
        self.assertAlmostEqual(end, 1.61, places=2)
        self.assertEqual(phrase, "Привет новый друг")
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0][5], "pause")

        # Manual range excluding selected word must emit English error message and block edit.
        key = out.ui["drama3_matches"][0]["rows"][0]["matches"][0]["phrase_key"]
        bad_range_rows = [{
            "find": "старый",
            "replace": "новый",
            "selection": "1",
            "range_overrides": {key: [0.40, 0.70]},
        }]
        blocked = transcript._execute_replacements_batch(
            text, bad_range_rows, wt, transcript.MODE_REPLACE, "last", transcript.EDIT_SCOPE_PAUSE
        )
        row_err = blocked.ui["drama3_matches"][0]["rows"][0]["error"]
        self.assertIn("must include", row_err)

        # Narrow range excluding selected word without manual phrase emits English error (not Russian).
        wc_find = transcript._execute_replacements_batch(
            text, rows_in, wt, transcript.MODE_FIND, "last", transcript.EDIT_SCOPE_WORD_CONTEXT
        )
        wc_key = wc_find.ui["drama3_matches"][0]["rows"][0]["matches"][0]["phrase_key"]
        narrow_rows = [{
            "find": "старый",
            "replace": "новый",
            "selection": "1",
            "range_overrides": {wc_key: [0.50, 0.80]},
        }]
        blocked_wc = transcript._execute_replacements_batch(
            text, narrow_rows, wt, transcript.MODE_REPLACE, "last", transcript.EDIT_SCOPE_WORD_CONTEXT
        )
        wc_err = blocked_wc.ui["drama3_matches"][0]["rows"][0]["error"]
        self.assertIn("Include the selected words", wc_err)
        self.assertNotIn("Включите", wc_err)

    def test_trim_generated_context_and_gigaam_validation(self):
        rate = 16000
        source = torch.zeros(1, rate * 3, dtype=torch.float32)
        gen_1d_f64 = torch.zeros(rate // 2, dtype=torch.float64)
        with patch.object(transcript, "_transcribe_wave", return_value={"raw": SimpleNamespace(words=[])}):
            trimmed = transcript.trim_generated_context(source, rate, round(1.5 * rate), gen_1d_f64, rate, "слово")
        self.assertEqual(trimmed.shape[-1], rate // 2)

        with self.assertRaises(ValueError):
            transcript.Drama3GigaAMTranscribe.execute({"waveform": torch.zeros(1, 1, 100), "sample_rate": 500})
        with self.assertRaises(ValueError):
            transcript.Drama3GigaAMTranscribe.execute({"waveform": torch.tensor([[[float("nan")]]]), "sample_rate": 16000})

    def test_find_pauses_and_timeline_cache_pruning(self):
        rate = 16000
        self.assertEqual(pauses.find_pauses(torch.zeros(0), rate), ())
        self.assertEqual(pauses.find_pauses(torch.zeros(1, 100), 0), ())

        t = torch.linspace(0, 1, rate)
        speech = 0.25 * torch.sin(2 * np.pi * 220 * t)
        wave = torch.zeros(2, rate * 3)
        wave[0, :rate] = speech
        wave[1, :rate] = -speech  # out-of-phase stereo speech must still register as speech
        wave[:, 2 * rate:] = speech.unsqueeze(0)
        wave[0, round(1.5 * rate)] = float("nan")  # single NaN must not break pause detection
        found = pauses.find_pauses(wave, rate)
        self.assertTrue(any(0.95 <= a <= 1.15 and 1.85 <= b <= 2.05 for a, b in found))

        dur, peaks = timeline.source_peaks(wave, rate)
        self.assertAlmostEqual(dur, 3.0)
        self.assertGreater(len(peaks), 100)
        self.assertTrue(all(-1.0 <= lo <= hi <= 1.0 for lo, hi in peaks))

        with tempfile.TemporaryDirectory() as tmp:
            for idx in range(timeline.MAX_AUDITION_FILES + 4):
                w = torch.full((1, 800), 0.01 * (idx + 1))
                meta = timeline._write_audition(w, rate, tmp)
                self.assertIsNotNone(meta)
            audition_dir = Path(tmp) / "drama3_audition"
            cached_files = list(audition_dir.glob("*.wav"))
            self.assertEqual(len(cached_files), timeline.MAX_AUDITION_FILES)


if __name__ == "__main__":
    unittest.main()
