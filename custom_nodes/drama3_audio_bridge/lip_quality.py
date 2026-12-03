"""Detect isolated lip texture changes on the selected speaker at 24 fps."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
import logging
import math

import av
import cv2
import numpy as np


log = logging.getLogger(__name__)
FPS = 24
# Residual contrast in 8-bit luma. Also require an outlier relative to this phrase.
MIN_CONTRAST = 255 * .05
_KERNEL = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
_U = np.linspace(.04, .96, 88, dtype=np.float32)
_V = np.linspace(-.135, .135, 26, dtype=np.float32)


@lru_cache(maxsize=1)
def _read_onnx(path_str: str):
    return cv2.dnn.readNetFromONNX(path_str)


def load_landmarks():
    import folder_paths
    roots = [Path(folder_paths.models_dir) / "insightface"]
    roots.extend(Path(p) for p in folder_paths.folder_names_and_paths.get("insightface", ([],))[0])
    for root in roots:
        for sub in ("models/buffalo_l", "buffalo_l"):
            path = root / sub / "1k3d68.onnx"
            if path.is_file():
                return _read_onnx(str(path))
    log.warning("Lip landmarks unavailable: models/insightface/models/buffalo_l/1k3d68.onnx is missing.")
    return None


def record_face_boxes(boxes, times, transform):
    """Map the H3-selected face from its crop canvas onto the displayed source."""
    cw, ch = transform["canvas"]
    for i, (crop, face, detected) in enumerate(zip(transform["boxes"], transform["face_rect"],
                                                   transform["detected"], strict=True)):
        if not detected:
            continue
        t = times[transform["source"][i]]
        x, y, w, h = crop
        u, v, fw, fh = face
        boxes.setdefault(round(t * FPS), (x + u*w/cw, y + v*h/ch, fw*w/cw, fh*h/ch))


def _visible_lip_curve(u, height):
    # At a turned-away corner the last segment can double back entirely
    # outside the sampled strip. Only folds that reach the strip are ambiguous.
    lower = np.minimum(u[:-1], u[1:])
    upper = np.maximum(u[:-1], u[1:])
    touching = np.flatnonzero((lower <= _U[-1]) & (upper >= _U[0]))
    if not touching.size:
        return None
    visible = slice(touching[0], touching[-1]+2)
    segment = u[visible]
    if segment[0] > _U[0] or segment[-1] < _U[-1] or np.any(np.diff(segment) <= 0):
        return None
    return np.interp(_U, segment, height[visible])


def face_landmarks(image, box, model):
    x, y, w, h = box
    side = 1.5 * max(w, h)
    if min(w, h) < 24 or not math.isfinite(side):
        return None
    origin = np.array([x + (w-side)/2, y + (h-side)/2], dtype=np.float32)
    affine = np.eye(2, 3, dtype=np.float32) * (192 / side)
    affine[:, 2] = -origin * (192 / side)
    crop = cv2.warpAffine(image, affine, (192, 192))
    # Buffalo-L accepts RGB intensities in [0,255] and regresses 68 points last.
    model.setInput(cv2.dnn.blobFromImage(crop))
    out = np.asarray(model.forward()).reshape(-1)
    if out.size < 68 * 3 or out.size % 3 != 0:
        return None
    points = (out.reshape(-1, 3)[-68:, :2] + 1) * (side/2) + origin
    axis = points[54] - points[48]
    width = np.linalg.norm(axis)
    if not .09*w < width < .9*w or not np.isfinite(points).all():
        return None
    mouth = points[48:68]
    if (mouth < 1).any() or (mouth >= [image.shape[1]-1, image.shape[0]-1]).any():
        return None
    return points


def _lip_strips(image, box, model):
    points = face_landmarks(image, box, model)
    if points is None:
        return None
    axis = points[54] - points[48]
    width = np.linalg.norm(axis)
    normal = np.array([-axis[1], axis[0]]) / width
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    strips = []
    for ring in ([48, 49, 50, 51, 52, 53, 54], [48, 59, 58, 57, 56, 55, 54]):
        offsets = points[ring] - points[48]
        u = offsets @ axis / width**2
        curve = _visible_lip_curve(u, offsets @ normal / width)
        if curve is None:
            return None
        grid = points[48] + _U[:, None]*axis + (curve + _V[:, None])[:, :, None]*normal*width
        strip = cv2.remap(gray, grid.astype(np.float32), None, cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
        strips.append(strip - cv2.GaussianBlur(strip, (0, 0), 3))
    aperture = np.linalg.norm(points[66] - points[62]) / width
    return strips, float(aperture)


def _impulse(previous, center, following):
    # Ignore small registration errors. Count only contrast outside BOTH neighbors'
    # ranges, sustained over a small patch rather than a single noisy pixel.
    low = np.minimum(cv2.erode(previous, _KERNEL), cv2.erode(following, _KERNEL))
    high = np.maximum(cv2.dilate(previous, _KERNEL), cv2.dilate(following, _KERNEL))
    excess = np.maximum(np.maximum(low-center, center-high), 0.)
    residual = np.sqrt(cv2.blur(excess**2, (7, 5)))
    # A normal transition (e.g. teeth appearing) has different flanking
    # pictures. An isolated double edge has similar flanks at that location.
    flank_change = np.sqrt(cv2.blur((previous-following)**2, (7, 5)))
    return max(0., float((residual - .25*flank_change)[3:-3, 4:-4].max()))


def observe_picture(path, ranges, boxes, model):
    """Read edited regions only. Store scalar measurements, not video frames."""
    observed = {}
    with av.open(str(path)) as clip:
        stream = clip.streams.video[0]
        for start, stop in ranges:
            if start >= stop:
                continue
            clip.seek(math.floor(Fraction(max(0, start-1), FPS) / stream.time_base), stream=stream)
            neighbors = deque(maxlen=3)
            for frame in clip.decode(stream):
                if frame.pts is None:
                    continue
                i = round(frame.pts * frame.time_base * FPS)
                if i < start-1:
                    continue
                if i > stop:
                    break
                sample = None
                if i in boxes:
                    rgb = np.rot90(frame.to_ndarray(format="rgb24"), round((frame.rotation or 0)/90))
                    sample = _lip_strips(rgb, boxes[i], model)
                if sample is None:
                    neighbors.clear()
                    continue
                neighbors.append((i, *sample))
                if len(neighbors) != 3 or neighbors[0][0] != i-2:
                    continue
                left, middle, right = neighbors
                pulses = [_impulse(a, b, c) for a, b, c in zip(left[1], middle[1], right[1])]
                # A brief real closure (e.g. /p/ or /m/) can differ from both neighbors.
                if middle[2] < min(left[2], right[2]) - .065:
                    pulses = [0., 0.]
                observed[middle[0]] = (np.asarray(pulses), middle[2])
    return observed


@dataclass
class PhraseScore:
    contrast: dict
    aperture: dict
    threshold: float
    frame_count: int

    @property
    def suspect(self):
        return [i for i, value in self.contrast.items() if value > self.threshold]


def score_phrase(reference, rendered, bounds, threshold=None):
    contrast, aperture = {}, {}
    for i in range(*bounds):
        if i in reference and i in rendered:
            pulses, aperture[i] = rendered[i]
            contrast[i] = float(np.maximum(0., pulses-reference[i][0]).max())
    if threshold is None:
        values = np.array(list(contrast.values()))
        threshold = MIN_CONTRAST
        if values.size:
            median = np.median(values)
            threshold = max(threshold, median + 5*1.4826*np.median(np.abs(values-median)))
    return PhraseScore(contrast, aperture, threshold, bounds[1]-bounds[0])


def _audio_agreement(aperture, loudness):
    # Coarse guard: speech activity versus lip opening, not a phoneme recognizer.
    if len(loudness) < 12 or np.ptp(loudness) < 8 or np.std(aperture) < .015:
        return None
    corr = float(np.corrcoef(aperture, loudness)[0, 1])
    return corr if math.isfinite(corr) else None


def prefer_retry(first, retry, wave, rate, audio_origin, first_contacts=(), retry_contacts=()):
    suspects = first.suspect
    common = sorted(first.contrast.keys() & retry.contrast.keys())
    recovered = False
    for a, b in zip(first_contacts, retry_contacts, strict=True):
        if a.phone != b.phone or (a.state == "closed" and b.state != "closed"):
            return False
        if b.state == "missed" and a.state != "missed":
            return False
        if a.state == "missed":
            if not a.gaps or not b.gaps:
                return False
            if not a.gaps.keys() <= b.gaps.keys():
                return False
            if min(b.gaps.values()) > min(a.gaps.values()) + .025:
                return False
            recovered |= b.state == "closed"
    if not (suspects or recovered):
        return False
    if not set(suspects).issubset(common) or len(common) < .95*len(first.contrast):
        return False
    if len(common) < max(3, .5*first.frame_count):
        return False
    # Use the SAME threshold. Fix the original spikes and reject any newly flagged frame.
    if set(retry.suspect) - set(suspects):
        return False
    if any(retry.contrast[i] >= min(first.threshold, .8*first.contrast[i]) for i in suspects):
        return False
    loudness = []
    for i in common:
        start = max(0, round((Fraction(i, FPS)-audio_origin)*rate))
        end = max(0, round((Fraction(i+1, FPS)-audio_origin)*rate))
        samples = wave[..., start:end]
        power = float(samples.square().mean()) if samples.numel() else 0.
        loudness.append(10*math.log10(max(power, 1e-9)))
    loudness = np.clip(loudness, -65., 0.)
    a, b = [np.array([s.aperture[i] for i in common]) for s in (first, retry)]
    old_spread, new_spread = (np.ptp(np.percentile(v, [10, 90])) for v in (a, b))
    if old_spread > .08 and new_spread < .5*old_spread:
        return False
    # A voiced nasal can be loud while the lips are sealed. A verified
    # phoneme-level recovery is a stronger timing signal than RMS loudness.
    if recovered:
        return True
    old_sync, new_sync = (_audio_agreement(v, loudness) for v in (a, b))
    return old_sync is None or (new_sync is not None and new_sync >= old_sync-.12)
