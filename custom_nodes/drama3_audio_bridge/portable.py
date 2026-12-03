"""Use a separately installed Drama runtime with older ComfyUI hosts."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import folder_paths
import numpy as np
import torch
from comfy import model_management
from comfy_api.latest import io

from .bridge import Drama3StereoInfillBridge, EngineType
from .video import _validate_audio


def portable_config():
    return Path(folder_paths.get_user_directory()) / "drama3-portable.json"


class PortableDramaLoader(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="T8DramaLoader", display_name="Drama 3 · Portable Model",
            category="T8/Drama3", inputs=[
                io.Combo.Input("model", options=folder_paths.get_filename_list("diffusion_models") or ["<custom path>"]),
                io.Combo.Input("codec", options=folder_paths.get_filename_list("vae") or ["<custom path>"]),
                io.Float.Input("expert_cache_gb", default=12, min=0, max=128, step=0.5),
                io.Combo.Input("gdn_backend", options=["torch", "fla"], default="torch"),
                *[io.String.Input(name, default="", optional=True) for name in
                  ("model_path", "codec_path", "text_head_path", "line_head_path")],
                io.Combo.Input("scene_head_mode", options=["compact", "full"], default="compact", optional=True),
                io.Combo.Input("moe_backend", options=["auto", "torch", "cuda"], default="auto", optional=True),
                io.Boolean.Input("cuda_graph", default=True, optional=True),
                io.Combo.Input("expert_placement", options=["ram", "vram"], default="ram", optional=True),
            ], outputs=[EngineType.Output()],
        )

    @classmethod
    def execute(cls, model, codec, **options):
        for key in ("text_head_path", "line_head_path", "model_path", "codec_path"):
            raw = options.get(key)
            if isinstance(raw, str) and raw.strip():
                options[key] = str((Path(folder_paths.models_dir) / raw.strip()).resolve())
            elif raw is not None:
                options[key] = ""
        options["model_path"] = options.get("model_path") or folder_paths.get_full_path_or_raise("diffusion_models", model)
        options["codec_path"] = options.get("codec_path") or folder_paths.get_full_path_or_raise("vae", codec)
        return io.NodeOutput(dict(model=model, codec=codec, **options))


class PortableDramaInfill(Drama3StereoInfillBridge):
    @classmethod
    def execute(cls, engine, audio, **edit):
        if not isinstance(engine, dict):
            raise ValueError("PortableDramaInfill requires a PortableDramaLoader engine dictionary.")
        waveform_in, sample_rate = _validate_audio(audio)
        config_path = portable_config()
        try:
            config = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"Could not read portable configuration at {config_path}: {exc}") from exc
        if not isinstance(config, dict) or not isinstance(config.get("portable_root"), str) or not config["portable_root"].strip():
            raise ValueError(f"Invalid portable_root in {config_path}")
        root = Path(config["portable_root"].strip())
        python = root / "python_embeded" / "python.exe"
        comfy_dir = root / "ComfyUI"
        if not python.is_file():
            raise FileNotFoundError(f"Portable Python executable not found: {python}")
        if not comfy_dir.is_dir():
            raise FileNotFoundError(f"Portable ComfyUI directory not found: {comfy_dir}")
        script = Path(__file__).with_name("portable_worker.py").resolve()
        with TemporaryDirectory(prefix="drama3-infill-") as directory:
            job = Path(directory)
            np.save(job / "input.npy", waveform_in.numpy(), allow_pickle=False)
            request = dict(loader=engine, edit=edit, sample_rate=sample_rate)
            (job / "request.json").write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
            model_management.unload_all_models()
            with (job / "worker.log").open("w+b") as log:
                process = subprocess.Popen(
                    [str(python), "-s", str(script), str(job)],
                    cwd=comfy_dir,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                try:
                    while process.poll() is None:
                        model_management.throw_exception_if_processing_interrupted()
                        try:
                            process.wait(timeout=1)
                        except subprocess.TimeoutExpired:
                            continue
                finally:
                    if process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait(timeout=5)
                if process.returncode:
                    log.seek(max(0, log.tell() - 6000))
                    raise RuntimeError("Drama 3 audio worker failed.\n" + log.read().decode("utf-8", errors="replace"))
            result = json.loads((job / "result.json").read_text(encoding="utf-8"))
            waveform = torch.from_numpy(np.load(job / "output.npy", allow_pickle=False))
            return io.NodeOutput({"waveform": waveform, "sample_rate": result["sample_rate"]},
                                 result["transcript"], result["applied_edits"])
