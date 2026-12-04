"""Integration tests for video, audition HTTP streaming, portable runner, and workflow contract."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import av
import numpy as np
import soundfile as sf
import torch
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_nodes"))
import folder_paths
from comfy_api.latest import InputImpl
from drama3_audio_bridge import Drama3AudioBridgeExtension, audition, portable, portable_worker, video


def _make_test_mp4(path: str, duration: float = 0.8, rate: int = 44100) -> None:
    ffmpeg = video._ffmpeg_executable()
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-f", "lavfi", "-i", f"color=c=blue:s=64x64:r=24:d={duration}",
        "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={rate}:duration={duration}",
        "-ac", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
        path,
    ]
    video._run_ffmpeg(cmd, operation="creating synthetic test mp4")


class VideoPipelineTest(unittest.TestCase):
    def test_extract_and_save_video_with_audio_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_mp4 = os.path.join(tmp, "input.mp4")
            out_root = os.path.join(tmp, "out")
            _make_test_mp4(src_mp4)
            info = video._inspect_video(src_mp4)
            self.assertEqual((info["width"], info["height"]), (64, 64))
            self.assertTrue(info["has_audio"])
            self.assertEqual(info["audio_sample_rate"], 44100)
            self.assertEqual(info["audio_channels"], 2)
            self.assertIsNotNone(info["audio_samples"])
            self.assertGreater(info["audio_samples"], 0)

            vid = InputImpl.VideoFromFile(src_mp4)
            extracted = video.Drama3ExtractVideoAudio.execute(vid).result[0]
            self.assertEqual(extracted["sample_rate"], 44100)
            self.assertEqual(extracted["waveform"].ndim, 3)
            self.assertEqual(extracted["waveform"].shape[:2], (1, 2))
            self.assertGreater(extracted["waveform"].shape[2], 20_000)

            with patch.object(folder_paths, "get_output_directory", return_value=out_root):
                res1 = video.Drama3SaveVideoWithAudio.execute(vid, extracted, "Drama3_Test/clip")
                res2 = video.Drama3SaveVideoWithAudio.execute(vid, extracted, "Drama3_Test/clip")

            saved1 = Path(out_root) / "Drama3_Test" / "clip_00001_.mp4"
            saved2 = Path(out_root) / "Drama3_Test" / "clip_00002_.mp4"
            self.assertTrue(saved1.is_file())
            self.assertTrue(saved2.is_file())
            self.assertEqual(res1.ui.values[0].filename, "clip_00001_.mp4")
            self.assertEqual(res2.ui.values[0].filename, "clip_00002_.mp4")

            with av.open(str(saved1)) as container:
                self.assertEqual(len(container.streams.video), 1)
                self.assertEqual(len(container.streams.audio), 1)
                self.assertEqual((container.streams.video[0].width, container.streams.video[0].height), (64, 64))

    def test_pcm_validation_and_truncation(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = os.path.join(tmp, "odd.s16le")
            Path(bad).write_bytes(b"\x00\x01\x02")
            with self.assertRaises(RuntimeError):
                video._read_pcm(bad, sample_rate=44100, channels=2)
        with self.assertRaises(ValueError):
            video._validate_audio({"waveform": torch.zeros(1, 1, 10), "sample_rate": True})
        with self.assertRaises(ValueError):
            video._validate_audio({"waveform": torch.tensor([[[float("inf")]]]), "sample_rate": 44100})


class AuditionRouteTest(unittest.IsolatedAsyncioTestCase):
    async def test_audition_wav_flac_head_and_error_guards(self):
        app = web.Application()
        app.router.add_get("/drama3/audition/{filename}", audition.audition)
        with tempfile.TemporaryDirectory() as tmp:
            audition_dir = Path(tmp) / "drama3_audition"
            audition_dir.mkdir(parents=True, exist_ok=True)
            rate = 16000
            samples = np.sin(np.linspace(0, 20, rate, dtype=np.float32)).reshape(-1, 1)
            wav_name = hashlib.sha256(b"wav").hexdigest() + ".wav"
            flac_name = hashlib.sha256(b"flac").hexdigest() + ".flac"
            corrupt_name = hashlib.sha256(b"corrupt").hexdigest() + ".wav"
            sf.write(audition_dir / wav_name, samples, rate, format="WAV", subtype="PCM_16")
            sf.write(audition_dir / flac_name, samples, rate, format="FLAC", subtype="PCM_16")
            (audition_dir / corrupt_name).write_bytes(b"not a valid riff header")

            with patch.object(folder_paths, "get_temp_directory", return_value=tmp):
                async with TestClient(TestServer(app)) as client:
                    resp = await client.get(f"/drama3/audition/{wav_name}?start=0.1&end=0.3")
                    self.assertEqual(resp.status, 200)
                    body = await resp.read()
                    expected_frames = round(0.3 * rate) - round(0.1 * rate)
                    self.assertEqual(body[:4], b"RIFF")
                    self.assertEqual(body[8:12], b"WAVE")
                    self.assertEqual(len(body), 44 + expected_frames * 2)

                    flac_resp = await client.get(f"/drama3/audition/{flac_name}?start=0.0&end=0.25")
                    self.assertEqual(flac_resp.status, 200)
                    flac_body = await flac_resp.read()
                    self.assertEqual(len(flac_body), 44 + round(0.25 * rate) * 2)

                    head_resp = await client.head(f"/drama3/audition/{wav_name}?start=0.1&end=0.3")
                    self.assertEqual(head_resp.status, 200)
                    self.assertEqual(int(head_resp.headers["Content-Length"]), 44 + expected_frames * 2)
                    self.assertEqual(await head_resp.read(), b"")

                    self.assertEqual((await client.get("/drama3/audition/badname.wav?start=0&end=0.1")).status, 404)
                    missing_name = hashlib.sha256(b"missing").hexdigest() + ".wav"
                    self.assertEqual((await client.get(f"/drama3/audition/{missing_name}?start=0&end=0.1")).status, 404)
                    self.assertEqual((await client.get(f"/drama3/audition/{wav_name}?start=nan&end=0.2")).status, 400)
                    self.assertEqual((await client.get(f"/drama3/audition/{wav_name}?start=0.5&end=0.2")).status, 400)
                    self.assertEqual((await client.get(f"/drama3/audition/{wav_name}?start=0&end=5.0")).status, 400)
                    self.assertEqual((await client.get(f"/drama3/audition/{corrupt_name}?start=0&end=0.1")).status, 500)


class PortableAndWorkflowTest(unittest.TestCase):
    def test_portable_worker_tuples_and_loader_schema(self):
        converted = portable_worker._tuples({"a": [[1, 2], {"b": [3, 4]}]})
        self.assertEqual(converted, {"a": ((1, 2), {"b": (3, 4)})})

        with patch.object(folder_paths, "get_filename_list", return_value=[]):
            schema = portable.PortableDramaLoader.define_schema()
        model_input = next(i for i in schema.inputs if i.id == "model")
        self.assertEqual(model_input.options, ["<custom path>"])

        with patch.object(folder_paths, "models_dir", new=tempfile.gettempdir()):
            engine = portable.PortableDramaLoader.execute(
                "m.safetensors",
                "c.safetensors",
                model_path="  sub/m.safetensors  ",
                codec_path="  sub/c.safetensors  ",
                text_head_path="   ",
            ).result[0]
        self.assertTrue(engine["model_path"].endswith("m.safetensors"))
        self.assertEqual(engine["text_head_path"], "")

    def test_portable_infill_validation_and_timeout_kill(self):
        audio = {"waveform": torch.zeros(1, 1, 1600), "sample_rate": 16000}
        with self.assertRaises(ValueError):
            portable.PortableDramaInfill.execute("not-a-dict", audio)
        with self.assertRaises(ValueError):
            portable.PortableDramaInfill.execute({}, {"waveform": torch.zeros(1), "sample_rate": 16000})

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "drama3-portable.json"
            with patch.object(portable, "portable_config", return_value=cfg):
                with self.assertRaises(RuntimeError):
                    portable.PortableDramaInfill.execute({}, audio)

                cfg.write_text(json.dumps({"portable_root": tmp}), encoding="utf-8")
                with self.assertRaises(FileNotFoundError):
                    portable.PortableDramaInfill.execute({}, audio)

                py = Path(tmp) / "python_embeded" / "python.exe"
                py.parent.mkdir(parents=True)
                py.write_text("", encoding="utf-8")
                comfy = Path(tmp) / "ComfyUI"
                comfy.mkdir()

                class HungProc:
                    returncode = None
                    terminated = False
                    killed = False

                    def poll(self):
                        return None

                    def wait(self, timeout=None):
                        if not self.killed:
                            raise subprocess.TimeoutExpired("python", timeout or 1)
                        self.returncode = -9
                        return -9

                    def terminate(self):
                        self.terminated = True

                    def kill(self):
                        self.killed = True

                proc = HungProc()
                with (
                    patch.object(portable.model_management, "unload_all_models"),
                    patch.object(portable.model_management, "throw_exception_if_processing_interrupted", side_effect=KeyboardInterrupt),
                    patch.object(portable.subprocess, "Popen", return_value=proc),
                ):
                    with self.assertRaises(KeyboardInterrupt):
                        portable.PortableDramaInfill.execute({}, audio)
                self.assertTrue(proc.terminated)
                self.assertTrue(proc.killed)

    def test_workflow_json_and_extension_schemas(self):
        wf_path = Path(__file__).resolve().parents[1] / "workflow_infill_video.json"
        wf = json.loads(wf_path.read_text(encoding="utf-8"))
        nodes = {n["id"]: n for n in wf["nodes"]}
        links = {l[0]: l for l in wf["links"]}
        for lid, src_id, src_slot, dst_id, dst_slot, ltype in links.values():
            self.assertIn(src_id, nodes)
            self.assertIn(dst_id, nodes)
            src_out = nodes[src_id]["outputs"][src_slot]
            dst_in = nodes[dst_id]["inputs"][dst_slot]
            self.assertIn(lid, src_out["links"])
            self.assertEqual(dst_in["link"], lid)
            self.assertEqual(src_out["type"], ltype)
            self.assertIn(dst_in["type"], (ltype, "*"))

        note = nodes[6]
        self.assertEqual(note["widgets_values"][0], note["widgets_values_named"]["text"])
        lipsync_node = nodes[12]
        self.assertEqual(lipsync_node["inputs"][6].get("shape"), 7)
        self.assertEqual(lipsync_node["inputs"][7].get("shape"), 7)

        ext = Drama3AudioBridgeExtension()
        with tempfile.TemporaryDirectory() as tmp:
            missing_cfg = Path(tmp) / "missing.json"
            with patch.object(portable, "portable_config", return_value=missing_cfg):
                native_nodes = asyncio.run(ext.get_node_list())
            self.assertEqual(len(native_nodes), 6)
            for node_cls in native_nodes:
                schema = node_cls.define_schema()
                self.assertTrue(schema.node_id)

            present_cfg = Path(tmp) / "present.json"
            present_cfg.write_text("{}", encoding="utf-8")
            with patch.object(portable, "portable_config", return_value=present_cfg):
                portable_nodes = asyncio.run(ext.get_node_list())
            self.assertEqual(len(portable_nodes), 7)
            for node_cls in portable_nodes:
                schema = node_cls.define_schema()
                self.assertTrue(schema.node_id)

        from drama3_audio_bridge import comfy_entrypoint
        entrypoint_ext = asyncio.run(comfy_entrypoint())
        self.assertIsInstance(entrypoint_ext, Drama3AudioBridgeExtension)

    def test_audio_only_and_api_workflows_match_contract(self):
        repo_root = Path(__file__).resolve().parents[1]
        audio_wf_path = repo_root / "workflows" / "workflow_video_audio_only.json"
        audio_wf = json.loads(audio_wf_path.read_text(encoding="utf-8"))
        nodes = {n["id"]: n for n in audio_wf["nodes"]}
        links = {l[0]: l for l in audio_wf["links"]}
        for lid, src_id, src_slot, dst_id, dst_slot, ltype in links.values():
            self.assertIn(src_id, nodes)
            self.assertIn(dst_id, nodes)
            src_out = nodes[src_id]["outputs"][src_slot]
            dst_in = nodes[dst_id]["inputs"][dst_slot]
            self.assertIn(lid, src_out["links"])
            self.assertEqual(dst_in["link"], lid)
            self.assertEqual(src_out["type"], ltype)
            self.assertIn(dst_in["type"], (ltype, "*"))
        self.assertEqual(nodes[12]["type"], "Drama3SaveVideoWithAudio")
        self.assertEqual(nodes[6]["widgets_values"][0], nodes[6]["widgets_values_named"]["text"])

        api_wf_path = repo_root / "workflows" / "workflow_infill_video_api.json"
        api_prompt = json.loads(api_wf_path.read_text(encoding="utf-8"))
        required_types = {
            "1": "T8DramaLoader",
            "2": "LoadVideo",
            "3": "Drama3StereoInfillBridge",
            "4": "SaveAudio",
            "5": "PreviewAny",
            "7": "Drama3GigaAMTranscribe",
            "8": "Drama3ReplaceTranscriptWord",
            "9": "PreviewAny",
            "10": "Drama3ExtractVideoAudio",
            "12": "Drama3LipSyncVideo",
            "15": "PrimitiveFloat",
        }
        for node_key, expected_type in required_types.items():
            self.assertIn(node_key, api_prompt)
            self.assertEqual(api_prompt[node_key]["class_type"], expected_type)
            for inp_val in api_prompt[node_key]["inputs"].values():
                if isinstance(inp_val, list) and len(inp_val) == 2 and isinstance(inp_val[0], str):
                    self.assertIn(inp_val[0], api_prompt)


if __name__ == "__main__":
    unittest.main()
