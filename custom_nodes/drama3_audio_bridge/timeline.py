"""Compact source waveform and timed-word timeline helpers.

The Word Editor only needs a small overview of the original audio.  Keep the
waveform reduction here deliberately independent from Comfy's UI code so the
same normalisation rules apply to fresh ASR results and legacy cached
``word_times`` dictionaries.
"""

import hashlib
import logging
import os
from math import ceil, isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import soundfile as sf


PEAKS_PER_SECOND = 100
MAX_PEAK_BINS = 24_000
MAX_AUDITION_FILES = 16
MAX_AUDITION_BYTES = 512 * 1024 * 1024


def _finite(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if isfinite(value) else None


def _field(value, name, default=None):
    """Read an ASR field from either a GigaAM object or a legacy dict."""
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def _clamped_duration(duration):
    value = _finite(duration)
    return value if value is not None and value > 0 else 0.0


def _words_from_heads(heads, duration):
    """Return sorted, serialisable timed words from one ASR word head."""
    if heads is None:
        return []
    try:
        values = tuple(heads)
    except TypeError:
        return []
    cleaned = []
    for order, word in enumerate(values):
        text = _field(word, "text", "")
        if text is None:
            text = ""
        text = str(text)
        start = _finite(_field(word, "start"))
        end = _finite(_field(word, "end"))
        if start is None or end is None:
            continue
        # Salvage old payloads with reversed endpoints, then clamp to the
        # source duration.  A zero-width/empty word cannot be highlighted.
        if end < start:
            start, end = end, start
        start = max(0.0, min(float(duration), start))
        end = max(0.0, min(float(duration), end))
        if end <= start or not text.strip():
            continue
        cleaned.append((start, end, order, {"text": text, "start": start, "end": end}))
    cleaned.sort(key=lambda item: (item[0], item[1], item[2]))
    return [item[3] for item in cleaned]


def timed_words(word_times, duration=None):
    """Choose formatted GigaAM words first, with a raw-word fallback.

    ``word_times`` may be the result mapping from GigaAM or the serialised
    dictionary emitted by the ASR node.  The formatted/e2e head preserves
    punctuation when available.
    """
    if duration is None and isinstance(word_times, dict):
        duration = word_times.get("duration")
    duration = _clamped_duration(duration)
    heads = ()
    if isinstance(word_times, dict):
        heads = (word_times.get("e2e"), word_times.get("raw"))
    else:
        # A model result is normally a mapping, but accepting an object keeps
        # this helper useful for small tests and old wrappers.
        heads = (_field(word_times, "e2e"), _field(word_times, "raw"))
    for head in heads:
        if isinstance(head, (list, tuple)):
            values = head
        else:
            values = _field(head, "words") if head is not None else None
        words = _words_from_heads(values, duration)
        if words:
            return words
    return []


def _shape(wave):
    try:
        shape = tuple(int(value) for value in wave.shape)
    except (AttributeError, TypeError, ValueError):
        return None
    return shape


def _wave_channels_samples(wave):
    """Return a 2-D channel/sample view without flattening the clip."""
    shape = _shape(wave)
    if not shape:
        return None
    if len(shape) == 1:
        return wave.reshape(1, shape[0]) if hasattr(wave, "reshape") else None
    if len(shape) == 2:
        return wave
    if len(shape) == 3:
        # Comfy AUDIO is [batch, channels, samples].  The bridge only accepts
        # one clip, but taking the first batch keeps this helper safe for
        # callers that pass the unwrapped source tensor.
        if shape[0] < 1:
            return None
        return wave[0]
    return None


def _numpy_block(source, start, end):
    """Materialise only one bounded sample block on CPU."""
    block = source[:, start:end]
    if hasattr(block, "detach"):
        block = block.detach()
    device = getattr(block, "device", None)
    if device is not None and getattr(device, "type", "cpu") != "cpu":
        block = block.to(device="cpu")
    try:
        values = block.numpy()
    except (AttributeError, TypeError, RuntimeError, ValueError):
        values = np.asarray(block)
    if values.ndim == 1:
        values = values.reshape(1, -1)
    return np.ascontiguousarray(values)


def source_peaks(wave, sample_rate, max_bins=MAX_PEAK_BINS):
    """Reduce source samples to uniform signed min/max bins.

    The loop works directly on channel/sample slices, so it never allocates a
    second full-clip float buffer.  Extrema are taken across every channel,
    preserving a stereo signal whose channels are equal and opposite.
    """
    rate = _finite(sample_rate)
    if rate is None or rate <= 0:
        return 0.0, []
    source = _wave_channels_samples(wave)
    if source is None:
        return 0.0, []
    shape = _shape(source)
    if not shape or len(shape) != 2:
        return 0.0, []
    channels, samples = shape
    if channels <= 0 or samples <= 0:
        return 0.0, []
    duration = float(samples) / rate
    try:
        limit = int(max_bins)
    except (TypeError, ValueError):
        limit = MAX_PEAK_BINS
    limit = max(1, min(MAX_PEAK_BINS, limit))
    bins = min(limit, max(1, int(ceil(duration * PEAKS_PER_SECOND)), 1))
    # There is no point emitting empty bins for a clip shorter than one sample
    # per bin.  This also makes short/partial frames safe.
    bins = min(bins, samples)
    boundaries = [(index * samples) // bins for index in range(bins + 1)]
    peaks = []
    # Keep reductions bounded.  This avoids a Python/CPU/GPU synchronisation
    # for every bin while retaining a small memory footprint on long clips.
    group_start = 0
    while group_start < bins:
        group_count = min(128, bins - group_start)
        first_sample = boundaries[group_start]
        last_sample = boundaries[group_start + group_count]
        block = _numpy_block(source, first_sample, last_sample)
        starts = np.asarray(
            [boundaries[group_start + offset] - first_sample for offset in range(group_count)],
            dtype=np.int64,
        )
        # NaNs/over-range decoder values are sanitised per bounded block, never
        # by allocating a second full-clip array.
        block = np.nan_to_num(block, copy=True, nan=0.0, posinf=1.0, neginf=-1.0)
        lows = np.minimum.reduceat(block, starts, axis=1).min(axis=0)
        highs = np.maximum.reduceat(block, starts, axis=1).max(axis=0)
        lows = np.clip(lows, -1.0, 1.0)
        highs = np.clip(highs, -1.0, 1.0)
        peaks.extend([[float(low), float(high)] for low, high in zip(lows, highs)])
        group_start += group_count
    return duration, peaks


def _normalise_peaks(peaks):
    if not isinstance(peaks, (list, tuple)):
        return []
    cleaned = []
    for pair in peaks[:MAX_PEAK_BINS]:
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            continue
        low = _finite(pair[0])
        high = _finite(pair[1])
        if low is None or high is None:
            continue
        low = max(-1.0, min(1.0, low))
        high = max(-1.0, min(1.0, high))
        if low > high:
            low, high = high, low
        cleaned.append([low, high])
    return cleaned


def normalise_timeline(word_times):
    """Build the UI timeline from fresh or legacy ``word_times`` data.

    Missing source peaks are represented by an empty list; no waveform is
    fabricated from timestamps.  Words remain available from old caches that
    predate the timeline field.
    """
    data = word_times if isinstance(word_times, dict) else {}
    raw_timeline = data.get("timeline")
    if not isinstance(raw_timeline, dict):
        raw_timeline = {}
    duration = _finite(raw_timeline.get("duration"))
    if duration is None or duration <= 0:
        duration = _finite(data.get("duration"))
    if duration is None or duration <= 0:
        candidates = []
        candidate_heads = [raw_timeline.get("words"), data.get("e2e"), data.get("raw")]
        for head in candidate_heads:
            values = head if isinstance(head, (list, tuple)) else (_field(head, "words") if head is not None else None)
            try:
                values = tuple(values or ())
            except TypeError:
                values = ()
            for word in values:
                end = _finite(_field(word, "end"))
                if end is not None:
                    candidates.append(end)
        duration = max(candidates, default=0.0)
    duration = _clamped_duration(duration)
    timeline_words = raw_timeline.get("words")
    words = _words_from_heads(timeline_words, duration)
    if not words:
        words = timed_words(data, duration)
    peaks = _normalise_peaks(raw_timeline.get("peaks"))
    timeline = {"duration": duration, "peaks": peaks, "words": words}
    if raw_timeline.get("preview"):
        timeline["preview"] = raw_timeline["preview"]
    return timeline


def _prune_audition_cache(directory: Path, keep_path: Path) -> None:
    entries = []
    for candidate in directory.iterdir():
        if candidate == keep_path or candidate.suffix not in (".wav", ".flac"):
            continue
        try:
            stat = candidate.stat()
        except OSError:
            continue
        entries.append((stat.st_mtime, stat.st_size, candidate))
    entries.sort(key=lambda item: item[0], reverse=True)
    try:
        total_bytes = keep_path.stat().st_size if keep_path.exists() else 0
    except OSError:
        total_bytes = 0
    kept_count = 1
    for _mtime, size, candidate in entries:
        if kept_count < MAX_AUDITION_FILES and total_bytes + size <= MAX_AUDITION_BYTES:
            kept_count += 1
            total_bytes += size
        else:
            try:
                candidate.unlink(missing_ok=True)
            except OSError:
                pass


def _write_audition(wave, sample_rate, temp_dir):
    rate_value = _finite(sample_rate)
    if rate_value is None or rate_value <= 0:
        return None
    source = _wave_channels_samples(wave)
    if source is None:
        return None
    shape = _shape(source)
    if not shape or len(shape) != 2:
        return None
    channels, samples = shape
    if channels <= 0 or samples <= 0:
        return None
    rate = int(rate_value)
    directory = Path(temp_dir) / "drama3_audition"
    directory.mkdir(parents=True, exist_ok=True)
    # Large PCM files exceed RIFF's 32-bit length. FLAC retains the same
    # sample clock and supports seeking without that limit.
    fmt = "FLAC" if channels * samples * 2 >= 0xffffff00 else "WAV"
    digest = hashlib.sha256(f"{rate}/{channels}/".encode())
    with NamedTemporaryFile(dir=directory, suffix=".part", delete=False) as tmp:
        path = Path(tmp.name)
    try:
        with sf.SoundFile(path, "w", samplerate=rate, channels=channels, format=fmt, subtype="PCM_16") as out:
            for start in range(0, samples, 131072):
                block = _numpy_block(source, start, min(start + 131072, samples))
                block = np.nan_to_num(block, copy=True, nan=0.0, posinf=1.0, neginf=-1.0)
                pcm = np.ascontiguousarray(np.clip(np.rint(block.T * 32768.0), -32768, 32767), dtype="<i2")
                digest.update(memoryview(pcm).cast("B"))
                out.write(pcm)
        destination = directory / (digest.hexdigest() + "." + fmt.lower())
        if not destination.exists():
            try:
                path.replace(destination)
            except PermissionError:
                if not destination.exists():
                    raise
        try:
            os.utime(destination, None)
        except OSError:
            pass
        _prune_audition_cache(directory, destination)
        return {"filename": destination.name, "subfolder": directory.name, "type": "temp",
                "clip_url": "/drama3/audition/" + destination.name}
    finally:
        path.unlink(missing_ok=True)


def build_timeline(wave, sample_rate, word_times=None, preview_dir=None):
    """Build a fresh serialisable timeline from source samples and ASR data."""
    duration, peaks = source_peaks(wave, sample_rate)
    words = timed_words(word_times, duration)
    timeline = {"duration": duration, "peaks": peaks, "words": words}
    if preview_dir and duration > 0:
        try:
            preview = _write_audition(wave, sample_rate, preview_dir)
            if preview:
                timeline["preview"] = preview
        except (OSError, sf.LibsndfileError) as exc:
            logging.getLogger(__name__).warning("Could not cache timeline audio preview: %s", exc)
    return timeline


# Keep the American spelling available to small integrations/tests while the
# internal call sites retain the module's existing British spelling.
normalize_timeline = normalise_timeline

