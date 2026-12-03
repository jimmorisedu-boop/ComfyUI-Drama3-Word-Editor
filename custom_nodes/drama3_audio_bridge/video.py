"""File-backed video audio extraction and replacement nodes.

The native ComfyUI ``LoadVideo`` node returns a ``VideoFromFile`` object.  A
file-backed input lets this extension hand the source path straight to
FFmpeg: no video frames are decoded, and the original video stream can be
copied byte-for-byte into the output.  Programmatically-created or trimmed
``VIDEO`` values are deliberately rejected because they do not have a stable
source path/timeline to remux.

Audio is exchanged with ComfyUI as ``[1, channels, samples]`` float32, while
the temporary interchange file uses signed 16-bit PCM.  FFmpeg keeps the
source sample rate and channel order when extracting; the AUDIO type carries
channel count/order but has no field for an arbitrary channel-mask layout.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import tempfile

import numpy as np
import torch

import folder_paths
from comfy_api.latest import InputImpl, io, ui


_AUDIO_MIN_RATE = 1_000
_AUDIO_MAX_RATE = 192_000
_OFFSET_EPSILON = 1e-9


def _ffmpeg_executable() -> str:
    """Resolve an ffmpeg executable without requiring a bundled binary."""

    executable = shutil.which("ffmpeg")
    if executable:
        return executable
    try:
        from imageio_ffmpeg import get_ffmpeg_exe

        return get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover - depends on installation
        raise RuntimeError(
            "Drama3 video nodes require ffmpeg. Install ffmpeg or imageio-ffmpeg."
        ) from exc


def _run_ffmpeg(command: list[str], *, operation: str) -> subprocess.CompletedProcess[bytes]:
    """Run ffmpeg and turn its stderr into a useful node error."""

    try:
        result = subprocess.run(
            command,
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        raise RuntimeError(f"Could not start ffmpeg while {operation}: {exc}") from exc
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(
            f"ffmpeg failed while {operation} (exit {result.returncode})"
            + (f": {detail}" if detail else ".")
        )
    return result


def _stream_start_seconds(stream) -> float:
    """Read a stream timestamp without decoding any packets or frames."""

    start_time = getattr(stream, "start_time", None)
    time_base = getattr(stream, "time_base", None)
    if start_time is None or time_base is None:
        return 0.0
    try:
        value = float(start_time * time_base)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0
    return value if math.isfinite(value) else 0.0


def _native_video_path(video) -> str:
    """Return the untrimmed native LoadVideo path or explain why it is invalid."""

    if not isinstance(video, InputImpl.VideoFromFile):
        raise ValueError(
            "Drama3 video nodes support only an untrimmed file-backed VIDEO "
            "from the native LoadVideo node."
        )
    # ``VideoFromFile.as_cropped`` remains file-backed but no longer describes
    # the native source timeline.  The current ComfyUI implementation keeps
    # this state private, so reject it explicitly rather than silently copying
    # an uncropped stream.
    if getattr(video, "_VideoFromFile__crop", None) is not None:
        raise ValueError(
            "Drama3 video nodes require an unmodified LoadVideo source; "
            "cropped VIDEO inputs are not supported."
        )
    source = video.get_stream_source()
    if not isinstance(source, (str, os.PathLike)):
        raise ValueError(
            "Drama3 video nodes need a file-backed LoadVideo input; an in-memory "
            "or programmatically-created VIDEO has no remuxable source path."
        )
    path = os.path.abspath(os.fspath(source))
    if not os.path.isfile(path):
        raise ValueError(f"The source video file does not exist: {path}")
    try:
        start_time, duration = video.get_active_trim_window()
    except Exception as exc:
        raise ValueError("Could not inspect the LoadVideo trim window") from exc
    if abs(float(start_time)) > _OFFSET_EPSILON or abs(float(duration)) > _OFFSET_EPSILON:
        raise ValueError(
            "Drama3 video nodes require an untrimmed LoadVideo source; "
            f"got start_time={float(start_time):g}, duration={float(duration):g}."
        )
    return path


def _inspect_video(path: str):
    """Inspect streams and dimensions with PyAV, without decoding video frames."""

    try:
        import av

        with av.open(path, mode="r") as container:
            video_streams = list(container.streams.video)
            if not video_streams:
                raise ValueError(f"The source has no video stream: {path}")
            audio_streams = list(container.streams.audio)
            video_stream = video_streams[0]
            audio_stream = audio_streams[0] if audio_streams else None
            width = int(video_stream.width or 0)
            height = int(video_stream.height or 0)
            if width <= 0 or height <= 0:
                raise ValueError(f"Could not determine source video dimensions: {path}")
            audio_sample_rate = (
                int(audio_stream.sample_rate or 0) if audio_stream is not None else None
            )
            audio_channels = (
                int(audio_stream.channels or 0) if audio_stream is not None else None
            )
            audio_layout_obj = getattr(audio_stream, "layout", None)
            audio_layout = getattr(audio_layout_obj, "name", None)
            audio_start = _stream_start_seconds(audio_stream) if audio_stream is not None else None
            source_start = container.start_time
            if source_start is None:
                video_start = _stream_start_seconds(video_stream)
                source_start_seconds = min(video_start, audio_start) if audio_start is not None else video_start
            else:
                source_start_seconds = source_start / av.time_base
            return {
                "width": width,
                "height": height,
                "source_start": source_start_seconds,
                "audio_start": audio_start,
                "has_audio": audio_stream is not None,
                "audio_sample_rate": audio_sample_rate,
                "audio_samples": (
                    max(1, round(audio_stream.duration * audio_stream.time_base * audio_sample_rate))
                    if audio_stream is not None
                    and audio_stream.duration is not None
                    and audio_stream.duration > 0
                    and audio_stream.time_base is not None
                    and audio_sample_rate
                    else None
                ),
                "audio_channels": audio_channels,
                "audio_layout": audio_layout,
            }
    except ValueError:
        raise
    except Exception as exc:
        raise RuntimeError(f"Could not inspect the source video {path}: {exc}") from exc


def _read_pcm(path: str, *, sample_rate: int, channels: int) -> dict:
    """Read a temporary raw PCM16 stream into a ComfyUI AUDIO dictionary."""

    if channels < 1 or sample_rate < _AUDIO_MIN_RATE:
        raise RuntimeError(
            "The source audio has unsupported parameters "
            f"(channels={channels}, sample_rate={sample_rate})."
        )
    if sample_rate > _AUDIO_MAX_RATE:
        raise RuntimeError(
            f"The source audio sample rate ({sample_rate} Hz) is unsupported; "
            f"expected {_AUDIO_MIN_RATE}..{_AUDIO_MAX_RATE} Hz."
        )
    try:
        file_size = os.path.getsize(path)
        raw = np.fromfile(path, dtype="<i2")
    except OSError as exc:
        raise RuntimeError(f"Could not read ffmpeg's extracted PCM audio: {exc}") from exc
    sample_count, remainder = divmod(file_size, channels * 2)
    if remainder or raw.size != sample_count * channels:
        raise RuntimeError("ffmpeg returned a truncated PCM audio stream")
    if sample_count < 1:
        raise RuntimeError("The source audio stream is empty")

    pcm = torch.from_numpy(np.ascontiguousarray(raw, dtype=np.int16))
    waveform = (
        pcm.reshape(sample_count, channels)
        .transpose(0, 1)
        .to(dtype=torch.float32)
        .div_(32768.0)
        .unsqueeze(0)
        .contiguous()
    )
    if not torch.isfinite(waveform).all():
        raise RuntimeError("ffmpeg returned non-finite PCM samples")
    return {"waveform": waveform, "sample_rate": int(sample_rate)}


def _extract_audio(path: str, *, ffmpeg: str, sample_rate: int, channels: int,
                   sample_count: int | None = None) -> dict:
    """Decode only the primary audio stream to PCM16, preserving rate/channels."""

    with tempfile.TemporaryDirectory(prefix="drama3-video-audio-") as temp_dir:
        audio_path = os.path.join(temp_dir, "source.s16le")
        command = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-i",
            path,
            "-map",
            "0:a:0",
            "-vn",
            "-af",
            ("asetpts=PTS-STARTPTS,aresample=async=1:first_pts=0"
             + (f",atrim=end_sample={sample_count}" if sample_count is not None and sample_count > 0 else "")),
            "-c:a",
            "pcm_s16le",
            "-f",
            "s16le",
            audio_path,
        ]
        _run_ffmpeg(command, operation="extracting the primary audio stream")
        return _read_pcm(audio_path, sample_rate=sample_rate, channels=channels)


def _validate_audio(audio: dict) -> tuple[torch.Tensor, int]:
    if not isinstance(audio, dict) or "waveform" not in audio or "sample_rate" not in audio:
        raise ValueError("Expected a ComfyUI AUDIO object with waveform and sample_rate")
    waveform = audio["waveform"]
    sample_rate = audio["sample_rate"]
    if not isinstance(waveform, torch.Tensor) or waveform.ndim != 3:
        raise ValueError("AUDIO waveform must have shape [batch, channels, samples]")
    if waveform.shape[0] != 1 or waveform.shape[1] < 1 or waveform.shape[2] < 1:
        raise ValueError("Drama3 video remux accepts one nonempty AUDIO item")
    if type(sample_rate) is not int or not _AUDIO_MIN_RATE <= sample_rate <= _AUDIO_MAX_RATE:
        raise ValueError(
            f"AUDIO sample_rate must be an integer from {_AUDIO_MIN_RATE} to {_AUDIO_MAX_RATE} Hz"
        )
    if not torch.isfinite(waveform).all():
        raise ValueError("AUDIO waveform contains NaN or infinity")
    return waveform.detach().to(device="cpu", dtype=torch.float32).contiguous(), sample_rate


def _write_pcm(path: str, waveform: torch.Tensor) -> None:
    """Write a single ComfyUI AUDIO item as raw signed 16-bit PCM."""

    samples = waveform[0].clamp(-1.0, 1.0)
    # Map -1.0 to the full signed range while keeping +1.0 representable.
    scaled = torch.where(samples < 0, samples * 32768.0, samples * 32767.0)
    pcm = scaled.round().clamp(-32768, 32767).to(torch.int16)
    interleaved = pcm.transpose(0, 1).contiguous().numpy().tobytes()
    try:
        with open(path, "wb") as raw_file:
            raw_file.write(interleaved)
    except OSError as exc:
        raise RuntimeError(f"Could not create the temporary PCM audio: {exc}") from exc


def _output_paths(filename_prefix: str, width: int, height: int, source_path: str):
    if not isinstance(filename_prefix, str) or not filename_prefix.strip():
        raise ValueError("filename_prefix must be a nonempty string")
    full_output_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
        filename_prefix,
        folder_paths.get_output_directory(),
        width,
        height,
    )
    source_real = os.path.normcase(os.path.realpath(source_path))
    while True:
        mp4_file = f"{filename}_{counter:05}_.mp4"
        mp4_path = os.path.abspath(os.path.join(full_output_folder, mp4_file))
        mkv_file = f"{filename}_{counter:05}_.mkv"
        mkv_path = os.path.abspath(os.path.join(full_output_folder, mkv_file))
        if (
            os.path.normcase(os.path.realpath(mp4_path)) != source_real
            and os.path.normcase(os.path.realpath(mkv_path)) != source_real
            and not os.path.exists(mp4_path)
            and not os.path.exists(mkv_path)
        ):
            return full_output_folder, subfolder, mp4_file, mp4_path, mkv_file, mkv_path
        counter += 1


def _mux_video_audio(
    source_path: str,
    audio_path: str,
    output_path: str,
    *,
    ffmpeg: str,
    audio_offset: float,
    audio_sample_rate: int,
    audio_channels: int,
    audio_layout: str | None,
    container: str,
) -> None:
    """Stream-copy source video and encode only the replacement audio."""

    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-i",
        source_path,
    ]
    if abs(audio_offset) > _OFFSET_EPSILON:
        command.extend(["-itsoffset", f"{audio_offset:.9f}"])
    command.extend(
        [
            "-f",
            "s16le",
            "-ar",
            str(audio_sample_rate),
            "-ac",
            str(audio_channels),
        ]
    )
    if audio_layout:
        command.extend(["-channel_layout", audio_layout])
    command.extend(
        [
            "-i",
            audio_path,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "256k",
            "-map_metadata",
            "0",
            # Never use -shortest: the picture must retain its complete duration.
        ]
    )
    if container == "mp4":
        command.extend(["-movflags", "+faststart"])
    command.extend(["-y", output_path])
    _run_ffmpeg(command, operation=f"remuxing video with replacement audio as {container}")


class Drama3ExtractVideoAudio(io.ComfyNode):
    """Extract the primary audio stream from a native file-backed VIDEO."""

    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="Drama3ExtractVideoAudio",
            display_name="Drama 3 · Extract video audio",
            category="T8/Drama3/Bridge",
            description=(
                "Extracts the primary audio stream without decoding video frames. "
                "Use a native, untrimmed LoadVideo input."
            ),
            inputs=[io.Video.Input("video")],
            outputs=[io.Audio.Output()],
        )

    @classmethod
    def execute(cls, video):
        path = _native_video_path(video)
        info = _inspect_video(path)
        if not info["has_audio"]:
            raise ValueError(
                f"The source video has no primary audio stream: {path}. "
                "Add an audio stream before using Drama3ExtractVideoAudio."
            )
        return io.NodeOutput(
            _extract_audio(
                path,
                ffmpeg=_ffmpeg_executable(),
                sample_rate=info["audio_sample_rate"],
                channels=info["audio_channels"],
                sample_count=info["audio_samples"],
            )
        )


class Drama3SaveVideoWithAudio(io.ComfyNode):
    """Replace the primary audio while copying the original video stream."""

    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="Drama3SaveVideoWithAudio",
            display_name="Drama 3 · Save video with audio",
            category="T8/Drama3/Bridge",
            description=(
                "Stream-copies the original video and replaces its primary audio "
                "with high-quality AAC. MP4 is preferred, with MKV fallback."
            ),
            inputs=[
                io.Video.Input("video"),
                io.Audio.Input("audio"),
                io.String.Input("filename_prefix", default="Drama3_T8/output_video"),
            ],
            is_output_node=True,
        )

    @classmethod
    def execute(cls, video, audio, filename_prefix):
        source_path = _native_video_path(video)
        info = _inspect_video(source_path)
        waveform, sample_rate = _validate_audio(audio)
        ffmpeg = _ffmpeg_executable()
        (
            full_output_folder,
            subfolder,
            mp4_file,
            mp4_path,
            mkv_file,
            mkv_path,
        ) = _output_paths(filename_prefix, info["width"], info["height"], source_path)
        source_channels = info["audio_channels"]
        source_layout = info["audio_layout"]
        # The AUDIO type does not carry a channel mask.  Reuse the source
        # layout when the replacement has the same channel count; otherwise
        # let FFmpeg infer a conventional layout from the replacement count.
        audio_layout = source_layout if source_channels == waveform.shape[1] else None
        audio_offset = (
            float(info["audio_start"] - info["source_start"])
            if info["audio_start"] is not None
            else 0.0
        )

        os.makedirs(full_output_folder, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=full_output_folder, prefix=".drama3-remux-") as temp_dir:
            audio_path = os.path.join(temp_dir, "replacement.s16le")
            _write_pcm(audio_path, waveform)
            temp_mp4 = os.path.join(temp_dir, "output.mp4")
            temp_mkv = os.path.join(temp_dir, "output.mkv")
            try:
                _mux_video_audio(
                    source_path,
                    audio_path,
                    temp_mp4,
                    ffmpeg=ffmpeg,
                    audio_offset=audio_offset,
                    audio_sample_rate=sample_rate,
                    audio_channels=int(waveform.shape[1]),
                    audio_layout=audio_layout,
                    container="mp4",
                )
            except RuntimeError as mp4_error:
                # A stream-copy can fail when the source codec is not legal in
                # MP4.  Retry in Matroska, which accepts essentially all video
                # codecs, and report both errors if that fallback also fails.
                try:
                    _mux_video_audio(
                        source_path,
                        audio_path,
                        temp_mkv,
                        ffmpeg=ffmpeg,
                        audio_offset=audio_offset,
                        audio_sample_rate=sample_rate,
                        audio_channels=int(waveform.shape[1]),
                        audio_layout=audio_layout,
                        container="mkv",
                    )
                except RuntimeError as mkv_error:
                    raise RuntimeError(
                        "Could not remux the source video as MP4 or MKV.\n"
                        f"MP4: {mp4_error}\nMKV: {mkv_error}"
                    ) from mkv_error
                temp_result = temp_mkv
                use_mkv = True
            else:
                temp_result = temp_mp4
                use_mkv = False

            while True:
                dest_file = mkv_file if use_mkv else mp4_file
                dest_path = mkv_path if use_mkv else mp4_path
                try:
                    with open(dest_path, "xb"):
                        pass
                    break
                except FileExistsError:
                    _, subfolder, mp4_file, mp4_path, mkv_file, mkv_path = _output_paths(
                        filename_prefix, info["width"], info["height"], source_path
                    )
            try:
                os.replace(temp_result, dest_path)
            except OSError:
                try:
                    os.unlink(dest_path)
                except OSError:
                    pass
                raise
            result_file = dest_file

        return io.NodeOutput(
            ui=ui.PreviewVideo(
                [ui.SavedResult(result_file, subfolder, io.FolderType.output)]
            )
        )


__all__ = ["Drama3ExtractVideoAudio", "Drama3SaveVideoWithAudio"]
