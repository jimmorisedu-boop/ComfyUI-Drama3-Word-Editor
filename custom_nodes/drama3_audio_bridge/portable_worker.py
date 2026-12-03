"""One-shot Drama-3 infill worker for the pinned portable ComfyUI runtime.

The host writes ``request.json`` and ``input.npy`` into a temporary job
directory. This child is launched with the embedded Python from the Drama-3
portable bundle and writes ``output.npy`` plus ``result.json`` back there.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any


def _tuples(value: Any) -> Any:
    """JSON arrays need to become tuples for Comfy's custom edit-plan type."""
    if isinstance(value, list):
        return tuple(_tuples(item) for item in value)
    if isinstance(value, dict):
        return {key: _tuples(item) for key, item in value.items()}
    return value


def _runtime():
    """Import only the supplied portable core/T8 pin and this checkout bridge."""
    core = Path.cwd().resolve()
    checkout = Path(__file__).resolve().parents[2]
    t8 = core / "custom_nodes" / "ComfyUI-Drama3-T8"
    if not (core / "folder_paths.py").is_file() or not (t8 / "drama3_t8" / "nodes.py").is_file():
        raise FileNotFoundError(f"Portable ComfyUI/T8 runtime is missing under {core}")

    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    # Comfy's parser must see no worker positional argument. ``-s`` is the
    # embedded Python switch used by the parent; the job directory is ours.
    saved_argv = sys.argv[:]
    sys.argv[:] = saved_argv[:1]
    try:
        sys.path[:0] = [str(core), str(t8), str(checkout / "custom_nodes")]
        import torch
        from comfy import model_management
        from drama3_t8.nodes import T8DramaLoader
        from drama3_audio_bridge.bridge import Drama3StereoInfillBridge
        device = model_management.get_torch_device()
        if getattr(device, "type", None) == "cuda" and torch.cuda.is_available():
            torch.cuda.init()
        return T8DramaLoader, Drama3StereoInfillBridge, torch
    finally:
        sys.argv[:] = saved_argv


def _run(job: Path) -> None:
    import numpy as np

    request = json.loads((job / "request.json").read_text(encoding="utf-8"))
    if not isinstance(request, dict) or not isinstance(request.get("loader"), dict) or not isinstance(request.get("edit"), dict):
        raise TypeError("request.json must contain loader and edit objects")
    loader = dict(request["loader"])
    edit = dict(request["edit"])
    if "audio" in edit or "engine" in edit:
        raise ValueError("request.edit must exclude audio and engine")
    if "edit_plan" in edit:
        edit["edit_plan"] = _tuples(edit["edit_plan"])
    rate = request.get("sample_rate")
    if type(rate) is not int or not 8000 <= rate <= 192000:
        raise ValueError("request.sample_rate must be an integer from 8000 to 192000")

    source = np.load(job / "input.npy", allow_pickle=False)
    if source.dtype != np.float32 or source.ndim != 3 or source.shape[0] != 1 or min(source.shape[1:]) < 1:
        raise ValueError("input.npy must be finite float32 with shape [1, channels, samples]")
    if not np.isfinite(source).all():
        raise ValueError("input.npy contains NaN or infinity")

    T8DramaLoader, Drama3StereoInfillBridge, torch = _runtime()
    with torch.inference_mode():
        engine = T8DramaLoader.execute(**loader)[0]
        result = Drama3StereoInfillBridge.execute(
            engine=engine,
            audio={"waveform": torch.from_numpy(np.ascontiguousarray(source)), "sample_rate": rate},
            **edit,
        )
    audio = result[0]
    waveform = audio["waveform"].detach().to(device="cpu", dtype=torch.float32).contiguous().numpy()
    if waveform.ndim != 3 or waveform.shape[0] != 1 or min(waveform.shape[1:]) < 1 or not np.isfinite(waveform).all():
        raise ValueError("Drama 3 returned an invalid waveform")
    output_rate = audio["sample_rate"]
    if type(output_rate) is not int or not 8000 <= output_rate <= 192000:
        raise ValueError("Drama 3 returned an invalid sample rate")
    np.save(job / "output.npy", waveform.astype(np.float32, copy=False), allow_pickle=False)
    payload = {
        "sample_rate": output_rate,
        "transcript": str(result[1] or ""),
        "applied_edits": str(result[2] or ""),
    }
    (job / "result.json.tmp").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    (job / "result.json.tmp").replace(job / "result.json")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one isolated Drama-3 infill job")
    parser.add_argument("job_dir", type=Path)
    job = parser.parse_args(argv).job_dir.expanduser().resolve()
    if not job.is_dir():
        raise NotADirectoryError(job)
    _run(job)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
