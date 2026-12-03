"""Normalize the picture to 24 fps before tracking and render only applied edits."""
from __future__ import annotations

from fractions import Fraction
import json
import logging
import math
import os
import subprocess
import tempfile

import av
import numpy as np
import torch
from comfy_api.latest import io, ui

from .video import (_ffmpeg_executable, _inspect_video, _native_video_path,
                    _output_paths, _run_ffmpeg, _validate_audio)

log = logging.getLogger(__name__)


def _check_interrupted():
    try:
        from comfy.model_management import throw_exception_if_processing_interrupted
    except ImportError:
        return
    throw_exception_if_processing_interrupted()


def _parse_applied_edits(manifest, rate, count):
    if not isinstance(manifest, str) or not manifest.strip():
        raise ValueError("applied_edits must be a nonempty JSON manifest.")
    try:
        plan = json.loads(manifest)
    except (TypeError, ValueError) as exc:
        raise ValueError("applied_edits must be valid JSON.") from exc
    if not isinstance(plan, dict):
        raise ValueError("applied_edits must be a JSON object.")
    required = ("sample_rate", "output_sample_count", "source_sample_count", "intervals", "source_intervals")
    missing = [key for key in required if key not in plan]
    if missing:
        raise ValueError(f"applied_edits is missing required field(s): {', '.join(missing)}.")
    if plan["sample_rate"] != rate or plan["output_sample_count"] != count:
        raise ValueError("Applied edits and edited audio must come from the same Drama 3 run.")
    if (plan["source_sample_count"] != count or
            plan["source_intervals"] != plan["intervals"]):
        raise ValueError("Enable preserve_duration in Drama 3 for video lip sync.")
    raw_intervals = plan["intervals"]
    if not isinstance(raw_intervals, list):
        raise ValueError("applied_edits.intervals must be a list.")
    spans = []
    for item in raw_intervals:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError("Invalid applied edit sample range.")
        start, end = item
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= count:
            raise ValueError("Invalid applied edit sample range.")
        start, end = Fraction(start, rate), Fraction(end, rate)
        if spans and start < spans[-1][1]:
            raise ValueError("Applied edits overlap or are out of order.")
        if spans and start == spans[-1][1]:
            spans[-1] = (spans[-1][0], end)
        else:
            spans.append((start, end))
    transcript = plan.get("target_transcript") or ""
    if not isinstance(transcript, str):
        transcript = str(transcript)
    return spans, transcript


def _intervals(manifest, rate, count):
    return _parse_applied_edits(manifest, rate, count)[0]


def _frame_audio(wave, rate, bounds, fps):
    # H3 consumes evenly spaced pictures. Map each picture's actual display
    # interval to its inference slot. For CFR this is just a sequence of slices.
    pieces = []
    for i, (left, right) in enumerate(zip(bounds, bounds[1:])):
        a, b = round(left * rate), round(right * rate)
        size = round((i + 1) * rate / fps) - round(i * rate / fps)
        if size <= 0 or b <= a:
            raise ValueError("Video timestamps are too close for the audio sample rate.")
        part = wave.new_zeros((*wave.shape[:-1], b - a))
        lo, hi = max(0, a), min(wave.shape[-1], b)
        if hi > lo:
            part[..., lo-a:hi-a] = wave[..., lo:hi]
        if size != b - a:
            part = torch.nn.functional.interpolate(part, size=size, mode="linear", align_corners=False)
        pieces.append(part)
    return {"waveform": torch.cat(pieces, dim=-1), "sample_rate": rate}


def _edit_strength(times, last_duration, edit_start, edit_end, transition):
    """Source-frame strengths on the presentation clock, prior to H3 tokenization."""
    duration = edit_end - edit_start
    hold = min(Fraction(1, 24), duration / 10)
    ramp = min(transition, duration / 2 - hold)
    weights = []
    for t, stop in zip(times, times[1:] + [times[-1] + last_duration]):
        if edit_start <= t < edit_end:
            center = (t + min(stop, edit_end)) / 2
            weights.append(_ease((min(center-edit_start, edit_end-center)-hold) / ramp))
        else:
            weights.append(0.)
    return torch.tensor(weights, dtype=torch.float32)


def _window(reader, stream, start, end, edit_start, edit_end, transition,
            audio_origin, wave, rate, fps, speaker, synthesize, *, boxes=None, retry_left=None):
    # Seek in stream time, including B-frame pre-roll, then select in display order.
    reader.seek(math.floor(start / stream.time_base), stream=stream, backward=True)
    pictures, times = [], []
    rotation = 0
    for frame in reader.decode(stream):
        t = frame.pts * frame.time_base
        if t < start:
            continue
        if t >= end:
            if times:
                last_duration = t - times[-1]
            break
        rgb = frame.to_ndarray(format="rgb24")
        rotation = int(round(frame.rotation / 90)) % 4
        pictures.append(torch.from_numpy(np.rot90(rgb, rotation).copy()))
        times.append(t)
        last_duration = frame.duration * frame.time_base if frame.duration else 1 / fps
    if not times:
        return {}
    bounds = [t - audio_origin for t in times + [times[-1] + last_duration]]
    settings = dict(speaker)
    closure_phones = settings.pop("closure_phones", ())
    if boxes is not None:
        from .lip_quality import record_face_boxes
        settings["track_callback"] = lambda xf: record_face_boxes(boxes, times, xf)
    if retry_left is not None:
        # Drop two preroll frames only if neither contributes to the output.
        # At the beginning of a clip add context instead, retaining the first syllable.
        if len(times) > 2 and times[1] < retry_left:
            settings["phase_shift"] = 2
            bounds = bounds[2:]
        else:
            settings["phase_shift"] = -2
            bounds = [bounds[0]-2/fps, bounds[0]-1/fps, *bounds]
    audio = _frame_audio(wave, rate, bounds, fps)
    source = torch.stack(pictures).float().div_(255)
    strength = _edit_strength(times, last_duration, edit_start, edit_end, transition)
    if closure_phones:
        # Index on the source presentation clock, before shifting H3's token grid.
        peaks = []
        for phone in closure_phones:
            if phone.start+audio_origin < edit_end and phone.end+audio_origin > edit_start:
                midpoint = (phone.start+phone.end)/2 + audio_origin
                peaks.append(max(math.ceil(edit_start*fps),
                                 min(math.ceil(edit_end*fps)-1, math.floor(midpoint*fps))))
        if peaks:
            # One supported contact pose, with half strength on either neighbor.
            weights = [max(0., 1.-min(abs(round(t*fps)-p) for p in peaks)/2)
                       if edit_start <= t < edit_end else 0. for t in times]
            if any(weights):
                settings["closure_strength"] = weights
                strength = torch.maximum(strength, torch.tensor(weights, dtype=strength.dtype))
    generated = synthesize(source, audio, float(fps), edit_strength=strength, **settings)
    if generated.shape != source.shape or not torch.isfinite(generated).all():
        raise RuntimeError("H3 returned invalid source-aligned frames.")
    # Keep only the sparse signed RGB change for each tracked mouth.
    changes = {}
    for i, t in enumerate(times):
        if strength[i] == 0:
            continue
        rgb = generated[i].detach().cpu().clamp(0, 1).mul(255).round().to(torch.int16)
        delta = np.rot90((rgb - pictures[i]).numpy(), -rotation)
        y, x = np.nonzero(delta.any(axis=2))
        if x.size:
            rows, cols = slice(y.min(), y.max()+1), slice(x.min(), x.max()+1)
            changes[t] = rows, cols, delta[rows, cols].copy()
    return changes


def _blocks(start, end):
    # Split long selections into overlapping H3 passes. The two predictions
    # crossfade inside each overlap. Each pass also sees 250 ms of context.
    # 4.5 s plus both handles fit a single native 124-frame H3 pass at 24 fps.
    # Keep a whole short utterance in one prediction, including during head turns.
    length, overlap = Fraction(9, 2), Fraction(1, 4)
    left = start
    while left < end:
        right = min(left + length, end)
        yield left, right
        if right == end:
            break
        left = right - overlap


def _ease(x):
    return 0.5 - 0.5 * math.cos(math.pi * max(0.0, min(1.0, float(x))))


def _apply_delta(frame, contributions):
    if not contributions:
        return
    original = frame.to_ndarray(format="rgb24")
    rgb = original.astype(np.float32)
    for (rows, cols, delta), weight in contributions:
        rgb[rows, cols] += delta * weight
    modified = np.rint(rgb).clip(0, 255).astype(np.uint8)
    # Add only the inferred color difference in *native* plane space. A
    # straight RGB round trip changes even untouched luma/chroma samples.
    fmt = frame.format.name
    bits = frame.format.components[0].bits
    dtype = np.uint8 if bits == 8 else np.dtype("<u2")
    before, after = [av.VideoFrame.from_ndarray(arr, format="rgb24").reformat(
        format=fmt, dst_colorspace=frame.colorspace if frame.colorspace in (1, 4, 5, 6, 7, 9) else None,
        dst_color_range=frame.color_range or 1) for arr in (original, modified)]
    frame.make_writable()
    for plane, old, new in zip(frame.planes, before.planes, after.planes):
        def pixels(p):
            return np.frombuffer(p, dtype).reshape(p.height, p.line_size // np.dtype(dtype).itemsize)[:, :p.width]
        native = pixels(plane)
        native[:] = (native.astype(np.int32) + pixels(new) - pixels(old)).clip(0, (1 << bits)-1)


def _lossless_encoder(fmt):
    vfmt = av.VideoFormat(fmt)
    if not (vfmt.is_planar or len(vfmt.components) == 1):
        raise ValueError(f"Unsupported non-planar pixel format {fmt}.")
    for name in ("libx264", "libx265"):
        if name in av.codecs_available and any(f.name == fmt for f in av.Codec(name, "w").video_formats):
            if fmt.startswith(("yuv", "gray")) and not fmt.endswith("be"):
                return name
    raise ValueError(f"No lossless MP4 encoder for source pixel format {fmt}.")


def _normalize_picture(source, normalized, ffmpeg):
    with av.open(source) as container:
        stream = container.streams.video[0]
        first = next(container.decode(stream), None)
        if first is None or first.pts is None:
            raise ValueError("Source video has no timestamped picture.")
        video_tb = first.time_base or stream.time_base
        video_start = first.pts * video_tb
        audio = container.streams.audio[0] if container.streams.audio else None
        audio_start = (
            (audio.start_time or 0) * audio.time_base
            if audio is not None and audio.time_base is not None
            else Fraction(0)
        )
        fmt = first.format.name
        codec = _lossless_encoder(fmt)
    options = ["-crf", "0"] if codec == "libx264" else ["-x265-params", "lossless=1"]
    _run_ffmpeg([ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                 "-noautorotate", "-i", source, "-map", "0:v:0", "-an",
                 "-vf", "setpts=PTS-STARTPTS,fps=24:round=near:eof_action=pass",
                 "-c:v", codec, "-pix_fmt", "+" + fmt, "-preset", "veryfast",
                 "-bf", "0", *options, normalized], operation="preparing the 24 fps picture")
    return audio_start - video_start


def _output_stream(container, stream):
    fmt = stream.codec_context.format.name
    codec = _lossless_encoder(fmt)
    dst = container.add_stream(codec, rate=24)
    dst.width, dst.height, dst.pix_fmt = stream.width, stream.height, fmt
    dst.time_base = dst.codec_context.time_base = stream.time_base
    if stream.sample_aspect_ratio:
        dst.codec_context.sample_aspect_ratio = stream.sample_aspect_ratio
    for attr in ("color_range", "colorspace", "color_trc", "color_primaries"):
        setattr(dst.codec_context, attr, getattr(stream.codec_context, attr))
    dst.options = ({"crf": "0", "preset": "veryfast", "bf": "0"} if codec == "libx264"
                   else {"x265-params": "lossless=1:bframes=0", "preset": "veryfast"})
    return dst


def _render_picture(source, picture, wave, rate, intervals, speaker, synthesize, audio_origin,
                    latent_transition_seconds=0.25, *, boxes=None, retry=False):
    context = Fraction(1, 4)
    if (
        isinstance(latent_transition_seconds, bool)
        or not isinstance(latent_transition_seconds, (int, float))
        or not math.isfinite(latent_transition_seconds)
    ):
        raise ValueError("latent_transition_seconds must be a finite number between 0.04 and 1.")
    transition = Fraction(str(latent_transition_seconds))
    if not Fraction(1, 25) <= transition <= 1:
        raise ValueError("latent_transition_seconds must be between 0.04 and 1.")
    with av.open(source) as inp, av.open(source) as reader, av.open(picture, "w") as out:
        stream = inp.streams.video[0]
        ref = reader.streams.video[0]
        fps = Fraction(24)
        spans = [(a + audio_origin, b + audio_origin) for a, b in intervals]
        windows = iter((left, right, a, b) for a, b in spans for left, right in _blocks(a, b))
        pending = next(windows, None)
        active = []
        dst = _output_stream(out, stream)
        durations = {}
        def mux(packets):
            for packet in packets:
                if packet.pts in durations:
                    packet.duration = durations.pop(packet.pts)
                out.mux(packet)
        origin = None
        for frame in inp.decode(stream):
            if frame.pts is None:
                raise ValueError("Source frame has no presentation timestamp.")
            t = frame.pts * frame.time_base
            if origin is None:
                origin = t
                if frame.rotation:
                    dst.set_display_rotation(frame.rotation)
            step = frame.duration * frame.time_base if frame.duration else 1 / fps
            active = [entry for entry in active if t < entry[1]]
            while pending and pending[0] <= t:
                left, right, a, b = pending
                if t < right:
                    _check_interrupted()
                    deltas = _window(reader, ref, max(origin, left-context), right+context, a, b, transition,
                                     audio_origin, wave, rate, fps, speaker, synthesize,
                                     boxes=boxes, retry_left=left if retry else None)
                    active.append((left, right, a, b, deltas))
                pending = next(windows, None)
            if active:
                weight = _ease((t-active[-1][0])/context) if len(active) == 2 else 1
                contributions = [(entry[4][t], weight if entry is active[-1] else 1-weight)
                                 for entry in active if t in entry[4]]
                _apply_delta(frame, contributions)
            frame.pts = round((t-origin)/stream.time_base)
            frame.time_base = stream.time_base
            frame.pict_type = 0
            durations[frame.pts] = round(step/stream.time_base)
            mux(dst.encode(frame))
        if origin is None:
            raise ValueError("Source has no video frames.")
        mux(dst.encode(None))


def _merge_phrases(first, alternate, destination, selected):
    """Use one candidate for every frame in each chosen utterance."""
    ranges = iter(selected)
    current = next(ranges, None)
    with av.open(first) as a, av.open(alternate) as b, av.open(destination, "w") as out:
        stream_a = a.streams.video[0]
        stream_b = b.streams.video[0]
        dst = _output_stream(out, stream_a)
        durations = {}

        def mux(packets):
            for packet in packets:
                if packet.pts in durations:
                    packet.duration = durations.pop(packet.pts)
                out.mux(packet)

        for index, (original, other) in enumerate(zip(a.decode(video=0), b.decode(video=0), strict=True)):
            if original.pts is None or other.pts is None:
                raise ValueError("Lip-sync variants are missing presentation timestamps.")
            tb_a = original.time_base or stream_a.time_base
            tb_b = other.time_base or stream_b.time_base
            t = original.pts * tb_a
            if t != other.pts * tb_b:
                raise ValueError("Lip-sync variants do not share a frame timeline.")
            frame_number = round(t * 24)
            while current and frame_number >= current[1]:
                current = next(ranges, None)
            frame = other if current and frame_number >= current[0] else original
            if index == 0 and frame.rotation:
                dst.set_display_rotation(frame.rotation)
            frame.pts = round(t / stream_a.time_base)
            frame.time_base = stream_a.time_base
            frame.pict_type = 0
            if original.duration is not None:
                durations[frame.pts] = round(original.duration * tb_a / stream_a.time_base)
            mux(dst.encode(frame))
        mux(dst.encode(None))


def _reviewed_picture(tmp, source, wave, rate, spans, speaker, synthesize, audio_origin,
                      transition, auto_retry, transcript=""):
    first = os.path.join(tmp, "picture.mp4")
    model = None
    if auto_retry:
        from . import lip_quality as quality
        try:
            model = quality.load_landmarks()
        except quality.cv2.error as exc:
            log.warning("Lip glitch review unavailable: %s", exc)
    boxes = {} if model is not None else None
    _render_picture(source, first, wave, rate, spans, speaker, synthesize, audio_origin,
                    transition, boxes=boxes)
    if model is None:
        return first

    ranges = [
        (s := max(0, math.ceil((a + audio_origin) * 24)), max(s, math.ceil((b + audio_origin) * 24)))
        for a, b in spans
    ]
    try:
        reference = quality.observe_picture(source, ranges, boxes, model)
        initial = quality.observe_picture(first, ranges, boxes, model)
    except quality.cv2.error as exc:
        log.warning("Lip landmarks could not be measured. Retaining the first render: %s", exc)
        return first
    scores = [quality.score_phrase(reference, initial, bounds) for bounds in ranges]
    from . import bilabial
    phones = [[] for _ in spans]
    contacts = [[] for _ in spans]
    parser = None
    try:
        phones = bilabial.align_edits(wave, rate, spans, transcript)
        if any(phones):
            parser = bilabial.load_parser()
            gaps = bilabial.measure(first, phones, ranges, audio_origin, boxes, model, parser)
            contacts = [bilabial.contacts(group, bounds, audio_origin, gaps)
                        for group, bounds in zip(phones, ranges)]
    except (OSError, ImportError, RuntimeError, ValueError, KeyError, EOFError,
            TimeoutError, subprocess.SubprocessError, quality.cv2.error) as exc:
        _check_interrupted()
        log.warning("Bilabial review unavailable; continuing texture review: %s", exc)
        phones = [[] for _ in spans]
        contacts = [[] for _ in spans]
    flagged = [i for i, score in enumerate(scores)
               if score.suspect or any(c.state == "missed" for c in contacts[i])]
    for group in contacts:
        for c in group:
            log.info("Lip contact %s /%s/ %.3f–%.3f s: %s, frame gaps %s",
                     c.phone.word, c.phone.sound, c.phone.start, c.phone.end, c.state,
                     {f:round(g,3) for f,g in c.gaps.items()})
    if not flagged:
        log.info("Lip glitch review: original retained for %d phrase(s), %d/%d frames scored.",
                 len(spans), sum(len(score.contrast) for score in scores),
                 sum(score.frame_count for score in scores))
        return first
    for i in flagged:
        log.info("Lip glitch review: rerender phrase %.3f–%.3f s, suspect frames %s.",
                 float(spans[i][0]), float(spans[i][1]), scores[i].suspect)
    alternate = os.path.join(tmp, "shifted.mp4")
    try:
        _check_interrupted()
        missed = [c.phone for i in flagged for c in contacts[i] if c.state == "missed"]
        retry_speaker = speaker | {"closure_phones": missed} if missed else speaker
        _render_picture(source, alternate, wave, rate, [spans[i] for i in flagged],
                        retry_speaker, synthesize, audio_origin, transition, retry=True)
        second = quality.observe_picture(alternate, [ranges[i] for i in flagged], boxes, model)
        if parser is not None and any(phones[i] for i in flagged):
            retry_gaps = bilabial.measure(alternate, [phones[i] for i in flagged],
                                          [ranges[i] for i in flagged], audio_origin, boxes, model, parser)
        else:
            retry_gaps = {}
    except (RuntimeError, ValueError, MemoryError, quality.cv2.error) as exc:
        _check_interrupted()
        log.warning("Lip glitch retry failed. Retaining the first render: %s", exc)
        return first
    selected = []
    for i in flagged:
        score = quality.score_phrase(reference, second, ranges[i], scores[i].threshold)
        retry_contacts = bilabial.contacts(phones[i], ranges[i], audio_origin, retry_gaps)
        use_retry = quality.prefer_retry(scores[i], score, wave, rate, audio_origin, contacts[i], retry_contacts)
        for a,b in zip(contacts[i], retry_contacts):
            log.info("Lip contact retry %s /%s/: %s -> %s, frame gaps %s; selected %s",
                     a.phone.word, a.phone.sound, a.state, b.state,
                     {f:round(g,3) for f,g in b.gaps.items()}, "retry" if use_retry else "first")
        if use_retry:
            selected.append(ranges[i])
        log.info("Lip glitch review: phrase %.3f–%.3f s, compared %d/%d frames, peak %.1f → %.1f; selected %s.",
                 float(spans[i][0]), float(spans[i][1]),
                 len(scores[i].contrast.keys() & score.contrast.keys()), score.frame_count,
                 max(scores[i].contrast.values(), default=0.),
                 max(score.contrast.values(), default=0.), "shifted" if use_retry else "original")
    if not selected:
        return first
    if len(selected) == len(spans):
        return alternate
    merged = os.path.join(tmp, "selected.mp4")
    _merge_phrases(first, alternate, merged, selected)
    return merged


class Drama3LipSyncVideo(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="Drama3LipSyncVideo", display_name="Drama 3 · Lip sync applied edits (24 fps)",
            category="T8/Drama3/Bridge", is_output_node=True,
            inputs=[io.Video.Input("video"), io.Audio.Input("audio"),
                    io.String.Input("applied_edits", force_input=True),
                    io.Float.Input("speaker_x", default=0.5, min=0, max=1, step=0.01),
                    io.Float.Input("speaker_y", default=0.5, min=0, max=1, step=0.01),
                    io.String.Input("filename_prefix", default="Drama3_T8/output_lipsync"),
                    io.Float.Input("latent_transition_seconds", display_name="Latent transition (s)",
                                   optional=True, default=0.25, min=0.04, max=1.0, step=0.01,
                                   tooltip="Length of the latent blend inside each end of a speech replacement."),
                    io.Boolean.Input("auto_retry_lip_glitches", display_name="Auto retry lip glitches",
                                     optional=True, default=True,
                                     tooltip="Check edited lips for texture glitches and missed Russian М/Б/П closures; retry a flagged phrase once with a shifted H3 window.")])

    @classmethod
    def execute(cls, video, audio, applied_edits, speaker_x, speaker_y, filename_prefix,
                latent_transition_seconds=0.25, auto_retry_lip_glitches=True):
        for axis, value in (("speaker_x", speaker_x), ("speaker_y", speaker_y)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0.0 <= value <= 1.0:
                raise ValueError(f"{axis} must be a finite number from 0 to 1.")
        if (
            isinstance(latent_transition_seconds, bool)
            or not isinstance(latent_transition_seconds, (int, float))
            or not math.isfinite(latent_transition_seconds)
            or not 0.04 <= latent_transition_seconds <= 1.0
        ):
            raise ValueError("latent_transition_seconds must be a finite number from 0.04 to 1.")
        if type(auto_retry_lip_glitches) is not bool:
            raise ValueError("auto_retry_lip_glitches must be boolean.")
        source = _native_video_path(video)
        wave, rate = _validate_audio(audio)
        spans, transcript = _parse_applied_edits(applied_edits, rate, wave.shape[-1])
        info = _inspect_video(source)
        folder, subfolder, name, final, *_ = _output_paths(filename_prefix, info["width"], info["height"], source)
        os.makedirs(folder, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder, prefix=".drama3-") as tmp:
            ffmpeg = _ffmpeg_executable()
            normalized = os.path.join(tmp, "source24.mp4")
            audio_origin = _normalize_picture(source, normalized, ffmpeg)
            picture = normalized
            if spans:
                from .h3_region import regional_renderer
                with regional_renderer() as synthesize:
                    picture = _reviewed_picture(tmp, normalized, wave, rate, spans,
                                                {"speaker_x": float(speaker_x), "speaker_y": float(speaker_y)},
                                                synthesize, audio_origin, latent_transition_seconds,
                                                auto_retry_lip_glitches, transcript)
            pcm = os.path.join(tmp, "edit.f32le")
            wave[0].T.contiguous().numpy().astype("<f4", copy=False).tofile(pcm)
            output = os.path.join(tmp, "final.mp4")
            args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin"]
            video_offset = float(max(0, -audio_origin))
            audio_offset = float(max(0, audio_origin))
            if video_offset > 1e-9:
                args.extend(["-itsoffset", f"{video_offset:.9f}"])
            args.extend(["-i", picture])
            if audio_offset > 1e-9:
                args.extend(["-itsoffset", f"{audio_offset:.9f}"])
            args.extend(["-f", "f32le", "-ar", str(rate), "-ac", str(wave.shape[1])])
            if info.get("audio_channels") == wave.shape[1] and info.get("audio_layout"):
                args.extend(["-channel_layout", info["audio_layout"]])
            args.extend([
                "-i", pcm, "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "256k",
                "-movie_timescale", str(rate), "-movflags", "+faststart", output,
            ])
            _run_ffmpeg(args, operation="muxing the lip-synced video and edited audio")
            # Separate Comfy workers can finish the same prefix concurrently.
            while True:
                try:
                    with open(final, "xb"):
                        pass
                    break
                except FileExistsError:
                    _, subfolder, name, final, *_ = _output_paths(
                        filename_prefix, info["width"], info["height"], source)
            try:
                os.replace(output, final)
            except OSError:
                try:
                    os.unlink(final)
                except OSError:
                    pass
                raise
        return io.NodeOutput(ui=ui.PreviewVideo([ui.SavedResult(name, subfolder, io.FolderType.output)]))

