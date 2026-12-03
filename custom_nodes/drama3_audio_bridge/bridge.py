"""Real-audio Drama-3 T8 FIM bridge.

Drama-3's v0.3.2 ``T8DramaInfill`` node expects a typed Session containing a
generated take.  That is a good default for model history, but is not enough
for editing an external WAV while preserving all unselected source samples.
This node follows the upstream ``render_infill`` conditioning idiom directly:
encode short PCM context windows, build ``infill_prompt``, run ``engine._take``
and decode the generated middle.  The source is never re-encoded for output;
only the inserted mono middle is resampled/upmixed into the original format.
"""

from __future__ import annotations

import importlib
import json
import logging
import math
import subprocess
from functools import lru_cache

import numpy as np

import torch
import torch.nn.functional as F
from comfy_api.latest import io


EngineType = io.Custom("DRAMA3_T8_ENGINE")
EditPlanType = io.Custom("DRAMA3_WORD_EDIT_PLAN")
logger = logging.getLogger(__name__)


# Context takes are intentionally bounded.  A phrase edit spends an extra CPU
# ASR pass per take, so keeping this small protects interactive Comfy runs while
# still giving the stochastic decoder more than one chance to find a natural
# delivery.
_PHRASE_TAKE_ATTEMPTS = 3
_PHRASE_SEED_STEP = 0x9E3779B97F4A7C15
_PHRASE_EARLY_EXIT_SCORE = 0.18
_PHRASE_MAX_NATIVE_RATIO = 1.28
_PHRASE_MIN_NATIVE_RATIO = 0.68


class _ExpectedGenerationFailure(RuntimeError):
    """A model take was unusable, but the bridge itself is still healthy."""


class _PhraseTakeRejected(ValueError):
    """A generated context take failed its bounded acoustic/ASR checks."""


def _t8_module(engine, suffix: str):
    """Import a sibling of the pinned plugin in both Comfy package layouts.

    ComfyUI 0.46 loads a directory plugin with a synthetic module name, so
    ``drama3_t8`` may be nested under that name rather than present as a
    top-level package.  The official loader always leaves the engine class's
    module available; use it as the authoritative package prefix and retain a
    top-level fallback for standalone/portable installs.
    """
    owner = getattr(type(engine), "__module__", "")
    marker = ".drama3_t8"
    if marker in owner:
        # Use the innermost package marker in case a user-selected plugin
        # directory itself happens to contain ``drama3_t8`` in its name.
        root = owner.rsplit(marker, 1)[0] + marker
    elif owner.startswith("drama3_t8"):
        root = "drama3_t8"
    else:
        root = "drama3_t8"
    return importlib.import_module(root + suffix)


def _seed(seed: int, seed_text: str) -> int:
    """Match the upstream exact-seed contract without importing its node module."""
    if not isinstance(seed_text, str):
        raise ValueError("seed_text must be a decimal string")
    text = seed_text.strip()
    if text:
        if not text.isascii() or not text.isdecimal() or len(text) > 20:
            raise ValueError("seed_text must contain 0 to 18446744073709551615")
        seed = int(text)
    if type(seed) is not int or not 0 <= seed < 2**64:
        raise ValueError("seed must be an integer from 0 to 18446744073709551615")
    return seed


def _finite_seconds(value, name):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be a finite nonnegative number")
    return float(value)


def _check_interrupted():
    try:
        from comfy.model_management import throw_exception_if_processing_interrupted
    except ImportError:
        return
    throw_exception_if_processing_interrupted()


@lru_cache(maxsize=1)
def _has_rubberband(ffmpeg):
    try:
        filters = subprocess.run(
            [ffmpeg, "-hide_banner", "-filters"],
            check=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return any(line.split()[1:2] == [b"rubberband"] for line in filters.splitlines())


def _atempo_filter(tempo):
    # Keeping each stage in the 0.5–2.0 range lets atempo handle large ratios
    # without rejecting slow input or skipping samples for fast input.
    parts = []
    while tempo < 0.5:
        parts.append("atempo=0.5")
        tempo *= 2
    while tempo > 2:
        parts.append("atempo=2")
        tempo /= 2
    parts.append(f"atempo={tempo:.12g}")
    return ",".join(parts)


def _fit_length(wave: torch.Tensor, samples: int, rate: int) -> torch.Tensor:
    """Fit a longer generated middle to its available time without padding silence."""
    if samples < 1:
        raise ValueError("samples must be a positive integer")
    actual = wave.shape[-1]
    if actual == 0:
        raise RuntimeError("Drama 3 returned no audio for this replacement")
    if abs(actual - samples) > round(0.005 * rate):
        from .video import _ffmpeg_executable

        ffmpeg = _ffmpeg_executable()
        data = wave[0].detach().to(device="cpu", dtype=torch.float32).contiguous().numpy().tobytes()
        rubberband = _has_rubberband(ffmpeg)

        def stretch_audio(tempo):
            # Use pitch-preserving time stretching in both directions. Some
            # FFmpeg builds only provide the built-in atempo filter.
            use_rb = rubberband and 0.01 <= tempo <= 100
            filters = (
                [f"rubberband=tempo={tempo:.12g}", _atempo_filter(tempo)]
                if use_rb
                else [_atempo_filter(tempo)]
            )
            last_error = "time stretch failed"
            for stretch in filters:
                command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "f32le",
                           "-ar", str(rate), "-ac", "1", "-i", "pipe:0", "-af", stretch,
                           "-f", "f32le", "pipe:1"]
                result = subprocess.run(command, input=data, capture_output=True,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if result.returncode == 0:
                    return np.frombuffer(result.stdout, dtype="<f4")
                last_error = result.stderr.decode("utf-8", errors="replace").strip() or f"exit {result.returncode}"
            raise RuntimeError(last_error)

        tempo = actual / samples
        stretched = stretch_audio(tempo)
        if stretched.size and abs(stretched.size - samples) > 0.02 * samples:
            # Filters can lose a window at short clip boundaries. Adjust
            # tempo once before the final sample-exact interpolation.
            candidate = stretch_audio(tempo * stretched.size / samples)
            if candidate.size and abs(candidate.size - samples) < abs(stretched.size - samples):
                stretched = candidate
        if stretched.size:
            wave = torch.from_numpy(stretched.copy()).unsqueeze(0)
    if wave.shape[-1] != samples:
        # Some FFmpeg filters return a slightly different number of samples.
        # Fit that remainder without inserting silence or cutting off the tail.
        wave = F.interpolate(wave.unsqueeze(0), size=samples, mode="linear", align_corners=True)[0]
    return wave.contiguous()


def _blend_splice(source, start, end, inserted, rate):
    """Blend the two seams inside the replaced interval, keeping other samples exact."""
    width = min(round(0.012 * rate), (end - start) // 2, inserted.shape[-1] // 2)
    if width < 2:
        return inserted
    mix = torch.linspace(0, math.pi, width, dtype=inserted.dtype, device=inserted.device)
    mix = (1 - mix.cos()) * 0.5
    head, tail = inserted[:, :width], inserted[:, -width:]
    if start > 0:
        head = torch.lerp(source[:, start:start + width], head, mix)
    if end < source.shape[-1]:
        tail = torch.lerp(tail, source[:, end - width:end], mix)
    return torch.cat((head, inserted[:, width:-width], tail), dim=-1)


def _room_tone(source, start, end, rate, samples):
    """Build a quiet stereo bed from the nearby source audio."""
    grain_size = min(round(0.06 * rate), source.shape[-1])
    context = round(0.8 * rate)
    nearby = (source[:, max(0, start - context):start], source[:, end:end + context])
    frames = [
        view.unfold(-1, grain_size, max(1, grain_size // 3))
        for view in nearby
        if view.shape[-1] >= grain_size
    ]
    if frames:
        candidates = torch.cat(frames, dim=1)
    else:
        offset = min(max(0, end - grain_size), source.shape[-1] - grain_size)
        candidates = source[:, offset:offset + grain_size].unsqueeze(1)
    powers = candidates.square().mean(dim=(0, 2))
    target_db = -68.0
    levels = 10 * powers.clamp_min(1e-16).log10()
    index = (levels - target_db).abs().argmin().item()
    gain = min(1.0, 10 ** ((target_db - levels[index].item()) / 20))
    grain = candidates[:, index] * gain
    # Mirroring keeps the join between repetitions sample-continuous.
    loop = torch.cat((grain, grain.flip(-1)), dim=-1)
    repeats = (samples + loop.shape[-1] - 1) // loop.shape[-1]
    return loop.repeat(1, repeats)[:, :samples]


def _finish_splice(source, start, end, inserted, rate, preserve_duration, pause_bounded=False):
    """Keep a short replacement at its native pace and fill only the tail."""
    length = inserted.shape[-1]
    if preserve_duration and length < end - start:
        # For a measured pause, use a short piece of its original stereo
        # ambience at its recorded level. The generic word path can end in
        # speech and needs the conservative room-tone search instead.
        grain_size = max(1, round(0.04 * rate))
        grain = source[:, end:end + grain_size] if pause_bounded else source[:, :0]
        if grain.shape[-1] < grain_size and pause_bounded:
            grain = source[:, max(0, start - grain_size):start]
        if grain.shape[-1] == grain_size and grain.square().mean() < inserted.square().mean() * 0.025:
            loop = torch.cat((grain.flip(-1), grain), dim=-1)
            bed = loop.repeat(1, math.ceil((end - start) / loop.shape[-1]))[:, :end - start]
        else:
            bed = _room_tone(source, start, end, rate, end - start)
        inserted = _blend_splice(bed, 0, length, inserted, rate)
        inserted = torch.cat((inserted, bed[:, length:]), dim=-1)
    return _blend_splice(source, start, end, inserted, rate)


def _applied_edits_json(rate, source_samples, output_samples, splices, target_transcript=""):
    """Record the actual compositor decisions on the source and final sample clocks."""
    timeline = []
    source_intervals, intervals = [], []
    source_cursor = output_cursor = 0
    for start, end, inserted_length in splices:
        output_start = output_cursor + start - source_cursor
        if start > source_cursor:
            timeline.append({"kind": "copy", "source": [source_cursor, start],
                             "final": [output_cursor, output_start]})
        output_cursor = output_start + inserted_length
        source_cursor = end
        source_intervals.append([start, end])
        intervals.append([output_start, output_cursor])
        timeline.append({"kind": "edit", "source": source_intervals[-1], "final": intervals[-1]})
    if output_cursor + source_samples - source_cursor != output_samples:
        raise RuntimeError("Applied edit lengths differ from the composed waveform.")
    if source_cursor < source_samples:
        timeline.append({"kind": "copy", "source": [source_cursor, source_samples],
                         "final": [output_cursor, output_samples]})
    return json.dumps({"version": 1, "sample_rate": rate, "source_sample_count": source_samples,
                       "output_sample_count": output_samples, "intervals": intervals,
                       "source_intervals": source_intervals, "timeline": timeline,
                       "target_transcript": target_transcript}, ensure_ascii=False)


def _resample(wave: torch.Tensor, source_rate: int, target_rate: int) -> torch.Tensor:
    if source_rate == target_rate:
        return wave
    import comfy.audio

    return comfy.audio.resample(wave, source_rate, target_rate)


def _validate_edit_plan(edit_plan, duration, preroll, replacement_phrase):
    """Normalize a typed word-edit plan against the source timeline.

    Plans are deliberately strict at the boundary: the Comfy custom type is a
    tuple of ``(start, end, local transcript)`` tuples.  Batch replacement
    plans may append the replacement phrase as a fourth item so each splice is
    trimmed against its own phrase.  A planner may append a fifth *nested*
    tuple ``(expanded_start, expanded_end, expanded_transcript,
    expected_full_phrase[, manual_override])``.  That metadata reserves a
    disjoint, wider FIM window; the final splice remains constrained to that
    reservation and can fall back to the narrow edit if its phrase cannot be
    verified, except for a manual override which is strict.  Timestamps
    may extend beyond the source, so endpoints are clipped before ordering and
    sample placement are checked.
    """
    replacement_phrase = str(replacement_phrase or "")
    if type(edit_plan) is not tuple or not edit_plan:
        raise ValueError("edit_plan must be a nonempty tuple of edit tuples")
    normalized = []
    previous_end = None
    for index, item in enumerate(edit_plan):
        if type(item) is not tuple or len(item) not in (3, 4, 5, 6):
            raise ValueError(
                f"edit_plan[{index}] must be a (start_seconds, end_seconds, target_transcript[, replacement_phrase[, context_window]]) tuple"
            )
        raw_start, raw_end, text = item[:3]
        phrase = replacement_phrase if len(item) == 3 else item[3]
        if len(item) >= 4 and not isinstance(phrase, str):
            raise ValueError(f"edit_plan[{index}].replacement_phrase must be a string")
        context = None
        pause_group = len(item) == 6
        if pause_group and item[5] != "pause":
            raise ValueError(f"edit_plan[{index}] has an unknown edit scope")
        if len(item) >= 5:
            context = item[4]
            if type(context) is not tuple or len(context) not in (4, 5):
                raise ValueError(
                    f"edit_plan[{index}].context_window must be an (expanded_start, expanded_end, expanded_target_transcript, expected_full_expanded_spoken_phrase[, manual_override]) tuple"
                )
            expanded_start, expanded_end, expanded_text, expected_phrase = context[:4]
            manual_override = False
            if len(context) == 5:
                if type(context[4]) is not bool:
                    raise ValueError(f"edit_plan[{index}].context_window.manual_override must be boolean")
                manual_override = context[4]
            if type(expanded_start) not in (int, float) or not math.isfinite(expanded_start):
                raise ValueError(f"edit_plan[{index}].expanded_start_seconds must be finite")
            if type(expanded_end) not in (int, float) or not math.isfinite(expanded_end):
                raise ValueError(f"edit_plan[{index}].expanded_end_seconds must be finite")
            if expanded_end <= expanded_start:
                raise ValueError(f"edit_plan[{index}].context_window must have a positive time range")
            if not isinstance(expanded_text, str) or not expanded_text.strip():
                raise ValueError(f"edit_plan[{index}].expanded_target_transcript must be nonempty")
            if not isinstance(expected_phrase, str) or not expected_phrase.strip():
                raise ValueError(
                    f"edit_plan[{index}].expected_full_expanded_spoken_phrase must be nonempty"
                )
        if type(raw_start) not in (int, float) or not math.isfinite(raw_start):
            raise ValueError(f"edit_plan[{index}].start_seconds must be finite")
        if type(raw_end) not in (int, float) or not math.isfinite(raw_end):
            raise ValueError(f"edit_plan[{index}].end_seconds must be finite")
        if raw_end <= raw_start:
            raise ValueError(f"edit_plan[{index}] must have a positive time range")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"edit_plan[{index}].target_transcript must be nonempty")

        start = min(max(float(raw_start), 0.0), duration)
        end = min(max(float(raw_end), 0.0), duration)
        if end <= start:
            raise ValueError(f"edit_plan[{index}] is outside the input audio after clipping")
        if previous_end is not None and start < previous_end:
            raise ValueError("edit_plan ranges must be ordered and non-overlapping")
        if context is not None:
            expanded_start = min(max(float(context[0]), 0.0), duration)
            expanded_end = min(max(float(context[1]), 0.0), duration)
            if expanded_end <= expanded_start:
                raise ValueError(f"edit_plan[{index}].context_window is outside the input audio after clipping")
            if expanded_start > start or expanded_end < end:
                raise ValueError(
                    f"edit_plan[{index}].context_window must contain its selected edit range"
                )
            if pause_group and (expanded_start != start or expanded_end != end):
                raise ValueError(f"edit_plan[{index}] must use the exact pause boundaries")
            context = (
                expanded_start,
                expanded_end,
                context[2].strip(),
                context[3].strip(),
                manual_override,
            ) if len(context) == 5 else (
                expanded_start,
                expanded_end,
                context[2].strip(),
                context[3].strip(),
            )
        normalized.append((start, end, text, phrase, context))
        previous_end = end

    # Context reservations are independent from the narrow plan.  Rejecting a
    # collision here prevents one context take from silently replacing another
    # selected occurrence during final concatenation.
    context_windows = [(item[4][0], item[4][1], index)
                       for index, item in enumerate(normalized) if item[4] is not None]
    for left_index, (left_start, left_end, left_item) in enumerate(context_windows):
        for right_start, right_end, right_item in context_windows[left_index + 1:]:
            if right_start < left_start:
                raise ValueError("edit_plan context windows must follow selected edit order")
            if left_start < right_end and right_start < left_end:
                raise ValueError("edit_plan context windows must be ordered and non-overlapping")
    for index, item in enumerate(normalized):
        context = item[4]
        if context is None:
            continue
        expanded_start, expanded_end = context[:2]
        for other_index, (other_start, other_end, _text, _phrase, _context) in enumerate(normalized):
            if other_index == index:
                continue
            if expanded_start < other_end and other_start < expanded_end:
                raise ValueError(
                    "edit_plan context window overlaps another selected edit range"
                )

    # Match the single-edit bridge's lead-in rule.  A replacement phrase lets
    # the first edit clamp a lead-in at t=0; without it, asking for more than
    # the available prefix remains an input error.
    first_start = normalized[0][0]
    first_phrase = normalized[0][3]
    effective_preroll = min(preroll, first_start) if first_phrase else preroll
    if not first_phrase and effective_preroll > first_start:
        raise ValueError("splice_preroll_seconds cannot extend before the start of the source")

    # A shared preroll is useful for every selected word, but may not consume
    # an earlier selected window.  Clamp each later splice to that window's end
    # instead of rejecting an otherwise valid adjacent plan.
    placements = []
    previous_selected_end = 0.0
    for item, (start, end, text, phrase, context) in zip(edit_plan, normalized):
        splice_start = start if len(item) == 6 else max(previous_selected_end, start - effective_preroll)
        placements.append((splice_start, end, text, start, phrase, context))
        previous_selected_end = end
    return tuple(placements), effective_preroll


def _duration_hint(duration_frames, target_duration, length, rate, frame_length, sample_rate, max_frames):
    if duration_frames or not target_duration:
        return duration_frames
    # Cover the time slot at the codec's frame resolution and leave room for EOS.
    frames = math.ceil(length * sample_rate / (rate * frame_length))
    return min(max(1, frames), max(1, max_frames - 1))


def _generate_middle(
    engine,
    drama,
    model_wave,
    start,
    end,
    target_text,
    duration_frames,
    sampling,
    target_speaker,
    render_module,
    prompt_module,
    frame_length,
    sample_rate,
):
    """Generate one native-rate mono middle from the original source view."""
    start_native = max(0, min(model_wave.shape[-1], round(start * sample_rate)))
    end_native = max(0, min(model_wave.shape[-1], round(end * sample_rate)))
    if end_native <= start_native:
        raise ValueError("The edit interval is shorter than one native sample")
    left, right, _ = render_module.context_windows(model_wave, start_native, end_native)
    prefix = render_module._encode(engine, left)
    suffix = render_module._encode(engine, right)
    prompt = prompt_module.infill_prompt(
        drama.tokenizer,
        drama.config,
        target_text,
        prefix,
        suffix,
        duration_frames or None,
        target_speaker=target_speaker,
    )
    middle = engine._take(
        prompt,
        target_text,
        target_text,
        sampling,
        allow_empty=True,
    )
    if middle.metadata.get("length_limit_reached"):
        raise _ExpectedGenerationFailure(
            "Drama-3 FIM reached max_frames before completing the target transcript"
        )
    middle_codes = middle.codes
    if middle_codes.shape[-1]:
        decoded = engine.decode(torch.cat((prefix, middle_codes), dim=-1))
        inserted = decoded["waveform"][0]
        inserted = inserted[..., prefix.shape[-1] * frame_length :]
    else:
        inserted = model_wave[:, :0]
    if inserted.shape[-1] == 0:
        raise _ExpectedGenerationFailure("Drama-3 returned no audio for this replacement")
    return inserted


def _prepare_inserted(
    source,
    inserted,
    lead_start,
    source_start,
    source_end,
    rate,
    sample_rate,
    trim_generated,
    replacement_phrase,
    preserve_duration,
    requested_frames=0,
    trim_verified=False,
):
    """Resample, clean and fit one generated middle for final composition."""
    if inserted.shape[-1] == 0:
        raise RuntimeError("Drama 3 returned no audio for this replacement")
    inserted_source = _resample(inserted, sample_rate, rate)
    trim_samples = round(trim_generated * rate)
    if trim_samples:
        if trim_samples >= inserted_source.shape[-1]:
            raise ValueError("The requested lead-in trim removes the entire generated segment")
        inserted_source = inserted_source[..., trim_samples:]
    elif replacement_phrase.strip() and not trim_verified:
        from .transcript import trim_generated_context

        inserted_source = trim_generated_context(
            source,
            lead_start,
            source_end,
            inserted_source,
            rate,
            replacement_phrase.strip(),
        )
    target_samples = source_end - source_start
    if requested_frames:
        logger.info(
            "Drama 3 target duration at %.3fs: %d frames for %.3fs, generated %.3fs, kept %.3fs before fitting",
            source_start / rate,
            requested_frames,
            target_samples / rate,
            inserted.shape[-1] / sample_rate,
            inserted_source.shape[-1] / rate,
        )
    if preserve_duration and inserted_source.shape[-1] > target_samples:
        inserted_source = _fit_length(inserted_source, target_samples, rate)
    return inserted_source


def _phrase_probe(source, start, end, generated, rate):
    """Return the mono ASR probe and generated-region coordinates.

    GigaAM needs a little unedited speech on both sides to decide where a
    generated phrase starts and ends.  Keeping this context in the probe (but
    never in the returned splice) avoids accepting a silent or partial match.
    """
    if generated.ndim == 1:
        generated = generated.unsqueeze(0)
    context = round(1.25 * rate)
    before = source[:, max(0, start - context):start].mean(dim=0, keepdim=True).to(generated)
    after = source[:, end:end + context].mean(dim=0, keepdim=True).to(generated)
    probe = torch.cat((before, generated, after), dim=-1)
    return probe, before.shape[-1] / rate, before.shape[-1] / rate + generated.shape[-1] / rate


def _trim_phrase_with_evidence(source, start, end, generated, rate, expected_phrase):
    """ASR-trim one context take and return compact evidence for scoring.

    This mirrors ``transcript.trim_generated_context`` but keeps the raw word
    match and explicitly rejects silence, ambiguous matches, and words that
    spill into the unedited probe context.  Those are expected candidate
    failures, not bridge/infrastructure failures.
    """
    if generated.shape[-1] == 0:
        raise _PhraseTakeRejected("generated context take is empty")
    if not torch.isfinite(generated).all():
        raise _PhraseTakeRejected("generated context take contains NaN or infinity")
    if float(generated.detach().to(device="cpu", dtype=torch.float32).square().mean().sqrt()) < 1e-5:
        raise _PhraseTakeRejected("generated context take is silent")
    if not isinstance(expected_phrase, str) or not expected_phrase.strip():
        raise _PhraseTakeRejected("expected expanded spoken phrase is empty")
    # ASR and scoring are CPU-only.  Decode may return a CUDA tensor on some
    # plugin builds; detach once here so context concatenation cannot mix
    # devices and the final splice remains an ordinary CPU AUDIO object.
    generated = generated.detach().to(device="cpu", dtype=torch.float32).contiguous()
    from .transcript import WORD_MARGIN_SECONDS, _match_words, _phrase_pattern, _transcribe_wave

    probe, origin, limit = _phrase_probe(source, start, end, generated, rate)
    result = _transcribe_wave(probe, rate)
    raw = result.get("raw") if isinstance(result, dict) else None
    if raw is None and isinstance(result, dict):
        raw = result.get("e2e")
    words = tuple(getattr(raw, "words", ()) or ()) if raw is not None else ()
    if not words:
        raise _PhraseTakeRejected("GigaAM returned silence/no words for the context take")
    matches = _match_words(_phrase_pattern(expected_phrase.strip()), words)
    viable = []
    for first, last in matches:
        try:
            target_start = float(words[first].start)
            target_end = float(words[last].end)
        except (AttributeError, IndexError, TypeError, ValueError):
            continue
        # Keep the complete raw phrase inside generated audio.  A match that
        # starts in the prefix or ends in the suffix is unsafe to splice.
        if origin <= target_start < target_end <= limit:
            viable.append((first, last, target_start, target_end))
    if len(viable) != 1:
        if not matches:
            reason = "GigaAM did not recognize the expected expanded phrase"
        else:
            reason = "GigaAM produced no unambiguous in-window expanded phrase match"
        raise _PhraseTakeRejected(reason)

    first, last, target_start, target_end = viable[0]
    total_samples = generated.shape[-1]
    # Start with bounded margins around the recognized raw cores even when the
    # phrase is the first/last word in the generated take.  Without this base
    # trim a perfectly recognized phrase can carry seconds of quiet head/tail
    # into the fit operation and force an unnecessarily large stretch.
    trim_start = round(max(0.0, target_start - origin - WORD_MARGIN_SECONDS) * rate)
    trim_end = round(min(total_samples / rate, target_end - origin + WORD_MARGIN_SECONDS) * rate)
    if first > 0:
        previous = words[first - 1]
        try:
            raw_prev_end = getattr(previous, "end", None)
            previous_end = float(previous.start if raw_prev_end is None else raw_prev_end)
        except (AttributeError, TypeError, ValueError):
            previous_end = None
        if previous_end is not None and origin <= previous_end <= target_start:
            cutoff = max(previous_end, target_start - WORD_MARGIN_SECONDS)
            trim_start = max(trim_start, round((cutoff - origin) * rate))
    if last + 1 < len(words):
        following = words[last + 1]
        try:
            following_start = float(following.start)
        except (AttributeError, TypeError, ValueError):
            following_start = None
        if following_start is not None and target_start < target_end <= following_start < limit:
            cutoff = min(following_start, target_end + WORD_MARGIN_SECONDS)
            trim_end = min(trim_end, round((cutoff - origin) * rate))
    trim_start = max(0, min(trim_start, total_samples))
    trim_end = max(trim_start, min(trim_end, total_samples))
    trimmed = generated[..., trim_start:trim_end]
    if trimmed.shape[-1] == 0:
        raise _PhraseTakeRejected("GigaAM phrase boundaries leave no audio to splice")
    evidence = {
        "match": " ".join(str(getattr(word, "text", "")) for word in words[first:last + 1]).strip(),
        "spoken_duration": max(0.0, target_end - target_start),
        "words": last - first + 1,
        "trim_start_seconds": trim_start / rate,
        "trim_end_seconds": trim_end / rate,
    }
    return trimmed.contiguous(), evidence


def _audio_metrics(wave, rate):
    """Cheap duration/energy/prosody descriptors used before any fitting."""
    if wave.ndim == 1:
        mono = wave
    else:
        mono = wave.mean(dim=0)
    if mono.numel() == 0:
        return {
            "duration": 0.0,
            "rms_db": -120.0,
            "envelope_cv": 0.0,
            "voiced_fraction": 0.0,
            "head_quiet": 0.0,
            "tail_quiet": 0.0,
        }
    mono = mono.detach().to(device="cpu", dtype=torch.float32)
    frame = max(1, round(0.025 * rate))
    count = max(1, (mono.numel() + frame - 1) // frame)
    padded = F.pad(mono, (0, count * frame - mono.numel()))
    rms = padded.reshape(count, frame).square().mean(dim=1).sqrt()
    mean_rms = float(rms.mean().item())
    envelope_cv = float(rms.std(unbiased=False).item() / max(mean_rms, 1e-5))
    threshold = max(mean_rms * 0.25, 1e-4)
    voiced = rms > threshold
    voiced_fraction = float(voiced.float().mean().item())
    if voiced.any():
        first = int(torch.where(voiced)[0][0].item())
        last = int(torch.where(voiced)[0][-1].item())
        head_quiet = first * frame / rate
        tail_quiet = max(0, (count - last - 1) * frame) / rate
    else:
        head_quiet = tail_quiet = mono.numel() / rate
    return {
        "duration": mono.numel() / rate,
        "rms_db": 20.0 * math.log10(max(mean_rms, 1e-6)),
        "envelope_cv": envelope_cv,
        "voiced_fraction": voiced_fraction,
        "head_quiet": head_quiet,
        "tail_quiet": tail_quiet,
    }


def _score_phrase_take(candidate, reference, rate, target_duration, evidence):
    """Score a raw (not yet stretched) take against the source delivery."""
    candidate_metrics = _audio_metrics(candidate, rate)
    reference_metrics = _audio_metrics(reference, rate)
    native_duration = candidate_metrics["duration"]
    spoken_duration = float(evidence.get("spoken_duration") or native_duration)
    duration_scale = max(float(target_duration), 0.05)
    duration_error = abs(native_duration - target_duration) / duration_scale
    spoken_error = abs(spoken_duration - target_duration) / duration_scale
    energy_error = min(4.0, abs(candidate_metrics["rms_db"] - reference_metrics["rms_db"]) / 12.0)
    prosody_error = min(
        4.0,
        abs(candidate_metrics["envelope_cv"] - reference_metrics["envelope_cv"])
        / max(reference_metrics["envelope_cv"], 0.15),
    )
    edge_error = min(
        4.0,
        (
            abs(candidate_metrics["head_quiet"] - reference_metrics["head_quiet"])
            + abs(candidate_metrics["tail_quiet"] - reference_metrics["tail_quiet"])
        )
        / max(target_duration, 0.05),
    )
    voiced_error = min(
        1.0,
        abs(candidate_metrics["voiced_fraction"] - reference_metrics["voiced_fraction"]),
    )
    score = (
        0.30 * duration_error
        + 0.18 * spoken_error
        + 0.22 * energy_error
        + 0.13 * prosody_error
        + 0.12 * edge_error
        + 0.05 * voiced_error
    )
    evidence = dict(evidence)
    evidence.update(
        {
            "native_duration": native_duration,
            "score": score,
            "rms_db": candidate_metrics["rms_db"],
            "reference_rms_db": reference_metrics["rms_db"],
            "envelope_cv": candidate_metrics["envelope_cv"],
            "reference_envelope_cv": reference_metrics["envelope_cv"],
            "head_quiet": candidate_metrics["head_quiet"],
            "tail_quiet": candidate_metrics["tail_quiet"],
            "reference_head_quiet": reference_metrics["head_quiet"],
            "reference_tail_quiet": reference_metrics["tail_quiet"],
            "voiced_fraction": candidate_metrics["voiced_fraction"],
            "reference_voiced_fraction": reference_metrics["voiced_fraction"],
        }
    )
    return score, evidence


def _seed_for_attempt(base_seed, attempt):
    return (int(base_seed) + _PHRASE_SEED_STEP * int(attempt)) % (2**64)


def _source_voice_prompt(engine, drama, prompt_module, source, rate, start, end, text):
    from .transcript import _transcribe_wave

    center = (start + end) // 2
    left = max(0, center - 3 * rate)
    clip = source[:, left:min(source.shape[-1], center + 3 * rate)].mean(dim=0, keepdim=True)
    transcript = _transcribe_wave(clip, rate)["e2e"].text.strip()
    if not transcript:
        raise _PhraseTakeRejected("no speech in the local voice reference")
    voice = engine.encode_reference(clip, rate, transcript)
    return prompt_module.tts_prompt(drama.tokenizer, drama.config, text, references=(voice,))


def _render_phrase_candidates(
    engine,
    drama,
    model_wave,
    source,
    rate,
    sample_rate,
    frame_length,
    expanded_start,
    expanded_end,
    expanded_text,
    expected_phrase,
    duration_hint,
    role,
    render_module,
    prompt_module,
    engine_module,
    base_seed,
    temperature,
    top_p,
    top_k,
    max_frames,
    trim_generated,
    allow_reference_retry=False,
):
    """Render and score a bounded set of context takes before fitting.

    The returned waveform is source-rate, phrase-trimmed, and deliberately not
    time-stretched.  Caller-side composition is the only place that fits it to
    the reserved source window.
    """
    source_start = max(0, min(source.shape[-1], round(expanded_start * rate)))
    source_end = max(0, min(source.shape[-1], round(expanded_end * rate)))
    if source_end <= source_start:
        raise _PhraseTakeRejected("expanded context window is shorter than one source sample")
    reference = source[:, source_start:source_end]
    candidates = []
    attempts = _PHRASE_TAKE_ATTEMPTS + (3 if allow_reference_retry and role is None else 0)
    voice_prompt = None
    for attempt in range(attempts):
        _check_interrupted()
        reference_retry = attempt >= _PHRASE_TAKE_ATTEMPTS
        if reference_retry and candidates:
            break
        attempt_seed = _seed_for_attempt(base_seed, attempt)
        sampling = engine_module.Sampling(
            seed=attempt_seed,
            temperature=float(temperature),
            top_k=top_k,
            top_p=float(top_p),
            max_frames=max_frames,
        )
        sampling.validate()
        try:
            if reference_retry:
                if voice_prompt is None:
                    voice_prompt = _source_voice_prompt(
                        engine, drama, prompt_module, source, rate, source_start, source_end, expected_phrase
                    )
                take = engine._take(voice_prompt, expected_phrase, expected_phrase, sampling, allow_empty=True)
                if take.metadata.get("length_limit_reached") or not take.codes.shape[-1]:
                    raise _ExpectedGenerationFailure("incomplete voice-reference take")
                inserted = engine.decode(take.codes)["waveform"][0]
            else:
                inserted = _generate_middle(
                    engine, drama, model_wave, expanded_start, expanded_end,
                    expected_phrase if attempt == _PHRASE_TAKE_ATTEMPTS - 1 and not candidates else expanded_text,
                    duration_hint, sampling, role, render_module, prompt_module, frame_length, sample_rate,
                )
            generated_native_duration = inserted.shape[-1] / sample_rate
            inserted_source = _resample(inserted, sample_rate, rate)
            trim_samples = round(trim_generated * rate)
            if trim_samples:
                if trim_samples >= inserted_source.shape[-1]:
                    raise _PhraseTakeRejected("explicit lead-in trim removes the context take")
                inserted_source = inserted_source[..., trim_samples:]
            if reference_retry:
                # Isolate the spoken take. Adjacent source syllables at a hand-drawn
                # boundary must never supply a missing word during verification.
                silence = source.new_zeros(1, rate)
                trimmed, evidence = _trim_phrase_with_evidence(
                    silence, rate // 2, rate // 2, inserted_source, rate, expected_phrase,
                )
            else:
                trimmed, evidence = _trim_phrase_with_evidence(
                    source, source_start, source_end, inserted_source, rate, expected_phrase,
                )
            score, evidence = _score_phrase_take(
                trimmed,
                reference,
                rate,
                expanded_end - expanded_start,
                evidence,
            )
            evidence["generated_native_duration"] = generated_native_duration
            native_ratio = evidence["native_duration"] / max(expanded_end - expanded_start, 0.05)
            if not _PHRASE_MIN_NATIVE_RATIO <= native_ratio <= _PHRASE_MAX_NATIVE_RATIO:
                raise _PhraseTakeRejected(
                    f"native duration ratio {native_ratio:.2f} would require excessive fit"
                )
            evidence.update({"attempt": attempt + 1, "seed": attempt_seed})
            candidates.append((score, trimmed, evidence))
            logger.info(
                "Drama 3 context take %d/%d: window=%.3f–%.3f s native=%.3f s spoken=%.3f s score=%.3f",
                attempt + 1,
                attempts,
                expanded_start,
                expanded_end,
                evidence["generated_native_duration"],
                evidence["spoken_duration"],
                score,
            )
            time_error = abs(evidence["native_duration"] - (expanded_end - expanded_start))
            if score <= _PHRASE_EARLY_EXIT_SCORE and time_error <= 0.12:
                logger.info(
                    "Drama 3 context take accepted early: window=%.3f–%.3f s attempt=%d score=%.3f",
                    expanded_start,
                    expanded_end,
                    attempt + 1,
                    score,
                )
                break
        except _PhraseTakeRejected as exc:
            logger.info(
                "Drama 3 context take %d/%d rejected: window=%.3f–%.3f s reason=%s",
                attempt + 1,
                attempts,
                expanded_start,
                expanded_end,
                exc,
            )
        except _ExpectedGenerationFailure as exc:
            logger.info(
                "Drama 3 context take %d/%d incomplete: window=%.3f–%.3f s reason=%s",
                attempt + 1,
                attempts,
                expanded_start,
                expanded_end,
                exc,
            )
    if not candidates:
        raise _PhraseTakeRejected("all expanded context takes failed phrase verification")
    score, selected, evidence = min(candidates, key=lambda item: item[0])
    logger.info(
        "Drama 3 context selected: window=%.3f–%.3f s attempt=%d native=%.3f s score=%.3f match=%s",
        expanded_start,
        expanded_end,
        evidence["attempt"],
        evidence.get("generated_native_duration", evidence["native_duration"]),
        score,
        evidence.get("match", ""),
    )
    # Match broad level differences without flattening the speaker's dynamics.
    gain_db = max(-3.0, min(3.0, evidence["reference_rms_db"] - evidence["rms_db"]))
    gain = min(10 ** (gain_db / 20), 1.0 / max(float(selected.abs().amax()), 1e-6))
    return selected * gain, evidence


def _validate_sampling_args(
    duration_frames,
    max_frames,
    top_k,
    preserve_duration,
    temperature,
    top_p,
    target_duration,
):
    if type(duration_frames) is not int or duration_frames < 0:
        raise ValueError("duration_frames must be a nonnegative integer")
    if type(max_frames) is not int or max_frames < 1:
        raise ValueError("max_frames must be a positive integer")
    if type(top_k) is not int or top_k < 0:
        raise ValueError("top_k must be a nonnegative integer")
    if type(preserve_duration) is not bool:
        raise ValueError("preserve_duration must be boolean")
    if type(target_duration) is not bool:
        raise ValueError("target_duration must be boolean")
    if isinstance(temperature, bool) or not isinstance(temperature, (int, float)) or not math.isfinite(temperature) or temperature <= 0:
        raise ValueError("temperature must be a finite positive number")
    if isinstance(top_p, bool) or not isinstance(top_p, (int, float)) or not math.isfinite(top_p) or not 0.0 < top_p <= 1.0:
        raise ValueError("top_p must be a finite number in (0, 1]")


def _execute_batch(
    engine,
    source,
    rate,
    target_transcript,
    edit_plan,
    duration_frames,
    seed,
    temperature,
    top_p,
    top_k,
    max_frames,
    seed_text,
    target_speaker,
    preserve_duration,
    trim_generated,
    splice_preroll,
    replacement_phrase,
    target_duration=False,
):
    """Execute independent FIM edits and compose them in one final concat."""
    _validate_sampling_args(
        duration_frames,
        max_frames,
        top_k,
        preserve_duration,
        temperature,
        top_p,
        target_duration,
    )
    role = None
    if target_speaker != "auto":
        if str(target_speaker) not in {str(i) for i in range(16)}:
            raise ValueError("target_speaker must be auto or 0..15")
        role = int(target_speaker)
    if len(edit_plan) > 1 and not preserve_duration:
        raise ValueError("preserve_duration must be true for multiple edit windows")

    duration = source.shape[-1] / rate
    preroll = _finite_seconds(splice_preroll, "splice_preroll_seconds")
    trim = _finite_seconds(trim_generated, "trim_generated_start_seconds")
    placements, _ = _validate_edit_plan(
        edit_plan,
        duration,
        preroll,
        replacement_phrase,
    )

    codec_module = _t8_module(engine, ".native.codec")
    render_module = _t8_module(engine, ".render_infill")
    prompt_module = _t8_module(engine, ".prompts")
    engine_module = _t8_module(engine, ".engine")
    frame_length, sample_rate = codec_module.FRAME_LENGTH, codec_module.SAMPLE_RATE

    # Downmix/resample and load the model exactly once.  Every context below is
    # sliced from this continuous original view, so later timestamps do not
    # drift after an earlier replacement.
    # Match the original PCM16 conditioning when native ComfyUI decodes a
    # video track as floats. Keep the original samples for final splicing.
    analysis_source = source.mul(32768.0).round_().clamp_(-32768.0, 32767.0).div_(32768.0)
    model_wave = _resample(analysis_source.mean(dim=0, keepdim=True), rate, sample_rate)
    drama = engine.load_model()
    base_seed = _seed(seed, seed_text)

    def make_sampling(attempt=0):
        sampling = engine_module.Sampling(
            seed=_seed_for_attempt(base_seed, attempt),
            temperature=float(temperature),
            top_k=top_k,
            top_p=float(top_p),
            max_frames=max_frames,
        )
        sampling.validate()
        return sampling

    # Reuse the original single-sampling object for all narrow-only edits so
    # legacy plans retain their prior RNG/state behavior.  Context plans build
    # fresh seeded samplers inside their bounded candidate loop.
    legacy_sampling = make_sampling()

    rendered = []
    splices = []
    cursor = 0
    source_samples = source.shape[-1]
    for index, (splice_start, end, local_text, selected_start, edit_phrase, context) in enumerate(placements):
        _check_interrupted()
        # A context plan reserves and replaces the wider word window.  The
        # narrow coordinates remain intact so a failed phrase take can safely
        # return to the original selected occurrence (including preroll).
        used_context = context is not None
        if used_context:
            expanded_start, expanded_end, expanded_text, expected_phrase = context[:4]
            manual_override = len(context) >= 5 and context[4] is True
            expanded_start_source = max(0, min(source_samples, round(expanded_start * rate)))
            expanded_end_source = max(0, min(source_samples, round(expanded_end * rate)))
            if expanded_end_source <= expanded_start_source:
                raise ValueError(f"edit_plan[{index}] context window is shorter than one source sample")
            if expanded_start_source < cursor:
                raise ValueError("edit_plan context window overlaps an earlier rendered window")
            use_hint = target_duration and preserve_duration
            hint = _duration_hint(
                duration_frames,
                use_hint,
                expanded_end_source - expanded_start_source,
                rate,
                frame_length,
                sample_rate,
                max_frames,
            )
            try:
                inserted_source, _evidence = _render_phrase_candidates(
                    engine,
                    drama,
                    model_wave,
                    analysis_source,
                    rate,
                    sample_rate,
                    frame_length,
                    expanded_start,
                    expanded_end,
                    expanded_text,
                    expected_phrase,
                    hint,
                    role,
                    render_module,
                    prompt_module,
                    engine_module,
                    base_seed,
                    temperature,
                    top_p,
                    top_k,
                    max_frames,
                    trim,
                    allow_reference_retry=len(edit_plan[index]) == 6 or manual_override,
                )
                start_source, end_source = expanded_start_source, expanded_end_source
                # The candidate is already source-rate and ASR-trimmed.  Fit
                # only once, after the raw take was selected.
                inserted_source = _prepare_inserted(
                    analysis_source,
                    inserted_source,
                    expanded_start_source,
                    start_source,
                    end_source,
                    rate,
                    rate,
                    0.0,
                    "",
                    preserve_duration,
                    requested_frames=hint if use_hint else 0,
                    trim_verified=True,
                )
            except _PhraseTakeRejected as exc:
                if len(edit_plan[index]) == 6 or manual_override:
                    raise RuntimeError(
                        f"No verified take for {expanded_start:.2f}–{expanded_end:.2f} s "
                        f"({expected_phrase}). Try another seed or use Word context."
                    ) from exc
                logger.warning(
                    "Drama 3 context fallback: edit=%d window=%.3f–%.3f s reason=%s; retrying narrow %.3f–%.3f s",
                    index + 1,
                    expanded_start,
                    expanded_end,
                    exc,
                    splice_start,
                    end,
                )
                used_context = False

        if not used_context:
            start_source = max(0, min(source_samples, round(splice_start * rate)))
            end_source = max(0, min(source_samples, round(end * rate)))
            if end_source <= start_source:
                raise ValueError(f"edit_plan[{index}] is shorter than one source sample")
            if start_source < cursor:
                raise ValueError("edit_plan preroll overlaps an earlier selected window")
            use_hint = target_duration and preserve_duration
            hint = _duration_hint(
                duration_frames, use_hint, end_source - start_source, rate, frame_length, sample_rate, max_frames
            )
            inserted = _generate_middle(
                engine,
                drama,
                model_wave,
                selected_start,
                end,
                local_text,
                hint,
                legacy_sampling,
                role,
                render_module,
                prompt_module,
                frame_length,
                sample_rate,
            )
            inserted_source = _prepare_inserted(
                analysis_source,
                inserted,
                round(selected_start * rate),
                start_source,
                end_source,
                rate,
                sample_rate,
                trim,
                edit_phrase,
                preserve_duration,
                requested_frames=hint if use_hint else 0,
            )
        if inserted_source.shape[0] == 1 and source.shape[0] > 1:
            inserted_source = inserted_source.expand(source.shape[0], -1)
        elif inserted_source.shape[0] != source.shape[0]:
            raise ValueError("Generated channel count cannot be composed into source audio")
        inserted_source = _finish_splice(
            source, start_source, end_source, inserted_source, rate, preserve_duration,
            pause_bounded=len(edit_plan[index]) == 6,
        )
        rendered.extend((source[:, cursor:start_source], inserted_source))
        splices.append((start_source, end_source, inserted_source.shape[-1]))
        cursor = end_source
    rendered.append(source[:, cursor:])
    output = torch.cat(rendered, dim=-1).unsqueeze(0)
    if not torch.isfinite(output).all():
        raise ValueError("Generated output contains NaN or infinity")
    applied_edits = _applied_edits_json(rate, source_samples, output.shape[-1], splices, target_transcript)
    return io.NodeOutput({"waveform": output, "sample_rate": rate}, target_transcript, applied_edits)


class Drama3StereoInfillBridge(io.ComfyNode):
    """Run native Drama-3 FIM against a real ComfyUI AUDIO source."""

    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="Drama3StereoInfillBridge",
            display_name="Drama 3 · Real WAV FIM bridge",
            category="T8/Drama3/Bridge",
            inputs=[
                EngineType.Input("engine"),
                io.Audio.Input("audio"),
                io.String.Input(
                    "target_transcript",
                    default="",
                    multiline=True,
                ),
                io.Float.Input("start_seconds", default=0.0, min=0, step=0.01),
                io.Float.Input("end_seconds", default=0.0, min=0, step=0.01),
                io.Int.Input("duration_frames", default=0, min=0, max=8192),
                io.Int.Input("seed", default=42, min=0, max=2**53 - 1),
                io.Float.Input("temperature", default=0.7, min=0.01, max=2, step=0.05),
                io.Float.Input("top_p", default=0.7, min=0.01, max=1, step=0.05),
                io.Int.Input("top_k", default=30, min=0),
                io.Int.Input("max_frames", default=300, min=1, max=8192),
                io.String.Input("seed_text", default="", optional=True),
                io.Combo.Input(
                    "target_speaker",
                    options=["auto", *[str(i) for i in range(16)]],
                    default="auto",
                    optional=True,
                ),
                io.Boolean.Input(
                    "preserve_duration",
                    default=True,
                    optional=True,
                    tooltip="Fit the generated dialogue to the source timeline at the original pitch.",
                ),
                io.Float.Input("trim_generated_start_seconds", default=0.0, min=0, step=0.01,
                               optional=True, tooltip="Remove extra lead-in from the generated dialogue."),
                io.Float.Input("splice_preroll_seconds", default=0.0, min=0, step=0.01,
                               optional=True, tooltip="Move the splice slightly before the model edit interval."),
                io.String.Input("replacement_phrase", optional=True, force_input=True),
                EditPlanType.Input("edit_plan", optional=True),
                io.Boolean.Input(
                    "target_duration",
                    display_name="Target duration",
                    default=False,
                    optional=True,
                    tooltip="Ask Drama 3 to match each time slot. The model treats this as a hint.",
                ),
            ],
            outputs=[
                io.Audio.Output(),
                io.String.Output(),
                io.String.Output(display_name="applied_edits"),
            ],
            is_output_node=True,
        )

    @classmethod
    def execute(
        cls,
        engine,
        audio,
        target_transcript,
        start_seconds=10.58,
        end_seconds=11.10,
        duration_frames=0,
        seed=42,
        temperature=0.7,
        top_p=0.7,
        top_k=30,
        max_frames=300,
        seed_text="",
        target_speaker="auto",
        preserve_duration=True,
        trim_generated_start_seconds=0.0,
        splice_preroll_seconds=0.0,
        replacement_phrase="",
        edit_plan=None,
        target_duration=False,
    ):
        replacement_phrase = str(replacement_phrase or "").strip()
        if not isinstance(audio, dict) or "waveform" not in audio or "sample_rate" not in audio:
            raise ValueError("Expected a ComfyUI AUDIO object")
        waveform = audio["waveform"]
        rate = audio["sample_rate"]
        if not isinstance(waveform, torch.Tensor) or waveform.ndim != 3 or waveform.shape[0] != 1:
            raise ValueError("The bridge accepts one AUDIO item with shape [1, channels, samples]")
        if type(rate) is not int or not 8000 <= rate <= 192000:
            raise ValueError("Invalid input sample rate")
        if waveform.shape[1] < 1 or waveform.shape[2] < 1:
            raise ValueError("Input audio is empty")
        source = waveform[0].detach().to(device="cpu", dtype=torch.float32).contiguous()
        if not torch.isfinite(source).all():
            raise ValueError("Input audio contains NaN or infinity")
        if not isinstance(target_transcript, str) or not target_transcript.strip():
            raise ValueError("target_transcript must be nonempty")
        if edit_plan is not None:
            return _execute_batch(
                engine,
                source,
                rate,
                target_transcript,
                edit_plan,
                duration_frames,
                seed,
                temperature,
                top_p,
                top_k,
                max_frames,
                seed_text,
                target_speaker,
                preserve_duration,
                trim_generated_start_seconds,
                splice_preroll_seconds,
                replacement_phrase,
                target_duration,
            )
        start = _finite_seconds(start_seconds, "start_seconds")
        end = _finite_seconds(end_seconds, "end_seconds")
        trim_generated = _finite_seconds(trim_generated_start_seconds, "trim_generated_start_seconds")
        preroll = _finite_seconds(splice_preroll_seconds, "splice_preroll_seconds")
        if replacement_phrase:
            preroll = min(preroll, start)
        elif preroll > start:
            raise ValueError("splice_preroll_seconds cannot extend before the start of the source")
        if end <= start:
            raise ValueError("end_seconds must be greater than start_seconds")
        if end > source.shape[-1] / rate:
            raise ValueError("The edit interval is outside the input audio")
        _validate_sampling_args(
            duration_frames,
            max_frames,
            top_k,
            preserve_duration,
            temperature,
            top_p,
            target_duration,
        )
        role = None
        if target_speaker != "auto":
            if str(target_speaker) not in {str(i) for i in range(16)}:
                raise ValueError("target_speaker must be auto or 0..15")
            role = int(target_speaker)

        # T8's native codec operates at 44.1 kHz and is mono.  Downmix and
        # resample only this conditioning view; the output is composited into
        # the untouched source-rate/channel layout below.
        codec_module = _t8_module(engine, ".native.codec")
        render_module = _t8_module(engine, ".render_infill")
        prompt_module = _t8_module(engine, ".prompts")
        engine_module = _t8_module(engine, ".engine")
        FRAME_LENGTH, SAMPLE_RATE = codec_module.FRAME_LENGTH, codec_module.SAMPLE_RATE
        Sampling = engine_module.Sampling

        model_wave = source.mean(dim=0, keepdim=True)
        model_wave = _resample(model_wave, rate, SAMPLE_RATE)
        drama = engine.load_model()
        sampling = Sampling(
            seed=_seed(seed, seed_text),
            temperature=float(temperature),
            top_k=top_k,
            top_p=float(top_p),
            max_frames=max_frames,
        )
        sampling.validate()
        start_source = max(0, min(source.shape[-1], round((start - preroll) * rate)))
        end_source = max(0, min(source.shape[-1], round(end * rate)))
        if end_source <= start_source:
            raise ValueError("The splice is shorter than one source sample")
        use_hint = target_duration and preserve_duration
        hint = _duration_hint(
            duration_frames, use_hint, end_source - start_source, rate, FRAME_LENGTH, SAMPLE_RATE, max_frames
        )
        inserted = _generate_middle(
            engine,
            drama,
            model_wave,
            start,
            end,
            target_transcript,
            hint,
            sampling,
            role,
            render_module,
            prompt_module,
            FRAME_LENGTH,
            SAMPLE_RATE,
        )

        # Preserve every unselected source sample exactly.  The generated
        # mono middle alone is converted back to the source rate and mirrored
        # into each original channel (dialogue generation is mono by design).
        inserted_source = _prepare_inserted(
            source,
            inserted,
            round(start * rate),
            start_source,
            end_source,
            rate,
            SAMPLE_RATE,
            trim_generated,
            replacement_phrase,
            preserve_duration,
            requested_frames=hint if use_hint else 0,
        )
        if inserted_source.shape[0] == 1 and source.shape[0] > 1:
            inserted_source = inserted_source.expand(source.shape[0], -1)
        elif inserted_source.shape[0] != source.shape[0]:
            raise ValueError("Generated channel count cannot be composed into source audio")
        inserted_source = _finish_splice(
            source, start_source, end_source, inserted_source, rate, preserve_duration
        )
        prefix = source[:, :start_source]
        suffix = source[:, end_source:]
        output = torch.cat((prefix, inserted_source, suffix), dim=-1).unsqueeze(0)
        if not torch.isfinite(output).all():
            raise ValueError("Generated output contains NaN or infinity")
        applied_edits = _applied_edits_json(rate, source.shape[-1], output.shape[-1],
                                           [(start_source, end_source, inserted_source.shape[-1])], target_transcript)
        return io.NodeOutput(
            {"waveform": output, "sample_rate": rate},
            target_transcript,
            applied_edits,
        )

