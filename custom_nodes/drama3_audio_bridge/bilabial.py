"""Align Russian bilabials to the edited audio and inspect the visible inner mouth."""
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import av
import cv2
import numpy as np
import soundfile
import torch
from scipy.signal import resample_poly

from .lip_quality import FPS, face_landmarks

log = logging.getLogger(__name__)
_FACE_TEMPLATE = np.float32([[192.981, 239.947], [318.903, 240.194], [256.634, 314.019],
                            [201.261, 371.410], [313.089, 371.151]])
_CLOSED_GAP = .025
_OPEN_GAP = .06


@dataclass(frozen=True)
class Phone:
    word: str
    sound: str
    start: Fraction
    end: Fraction


def _mfa():
    root = Path(os.environ.get("DRAMA3_MFA_HOME") or
                Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local/share")) / "Drama3/mfa")
    acoustic, dictionary = root / "russian_mfa.zip", root / "russian_mfa.dict"
    if not acoustic.is_file() or not dictionary.is_file():
        raise FileNotFoundError(f"Missing russian_mfa.zip or russian_mfa.dict in {root}")
    pixi = shutil.which("pixi")
    if pixi and (root / "pixi.toml").is_file():
        command = [pixi, "run", "--no-install", "--manifest-path", str(root / "pixi.toml"), "mfa"]
    elif shutil.which("mfa"):
        command = [shutil.which("mfa")]
    else:
        raise FileNotFoundError("Cannot find the MFA executable or its installed Pixi environment")
    return command, acoustic, dictionary


def _align(samples, rate, transcript, settings):
    command, acoustic, dictionary = settings
    if samples.numel() == 0:
        return []
    words = re.findall(r"[\w]+", transcript.lower())
    if not any(re.search("[мбп]", w) for w in words):
        return []
    with tempfile.TemporaryDirectory(prefix="drama3-phones-") as tmp:
        d = Path(tmp)
        divisor = math.gcd(rate, 16000)
        mono = samples.detach().cpu().float().mean(0).numpy()
        soundfile.write(d / "audio.wav", resample_poly(mono, 16000//divisor, rate//divisor),
                        16000, subtype="PCM_16")
        (d / "speech.lab").write_text(" ".join(words), encoding="utf8")
        wanted = set(words)
        matched = set()
        with dictionary.open(encoding="utf8") as src, (d / "subset.dict").open("w", encoding="utf8") as dst:
            for line in src:
                entry = line.partition("\t")[0]
                if entry in wanted:
                    dst.write(line)
                    matched.add(entry)
        if not (d / "subset.dict").stat().st_size:
            raise ValueError("No recognized words in the Russian pronunciation dictionary")
        if wanted - matched:
            log.warning("No MFA dictionary pronunciation; words excluded from contact scoring: %s",
                        ", ".join(sorted(wanted - matched)))
        cache = Path(tempfile.gettempdir()) / "drama3-numba"
        cache.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(
            [*command, "align_one", str(d/"audio.wav"), str(d/"speech.lab"), str(d/"subset.dict"),
             str(acoustic), str(d/"phones.json"), "--output_format", "json", "--num_jobs", "1",
             "--no_use_mp", "--no_use_postgres", "--single_speaker"],
            env=os.environ | {"MFA_ROOT_DIR": str(d/"mfa"), "NUMBA_CACHE_DIR": str(cache),
                              "PYTHONUTF8": "1", "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180,
            check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            raise RuntimeError("MFA: " + result.stdout.decode("utf8", errors="replace")[-700:])
        payload = json.loads((d/"phones.json").read_text(encoding="utf8"))
    tiers = payload.get("tiers") if isinstance(payload, dict) else None
    if not isinstance(tiers, dict) or "words" not in tiers or "phones" not in tiers:
        raise ValueError("MFA output is missing words/phones tiers.")
    word_entries = tiers["words"].get("entries") if isinstance(tiers["words"], dict) else None
    phone_entries = tiers["phones"].get("entries") if isinstance(tiers["phones"], dict) else None
    if not isinstance(word_entries, list) or not isinstance(phone_entries, list):
        raise ValueError("MFA tiers have unexpected format.")
    phones = []
    for left, right, sound in phone_entries:
        if not re.fullmatch("[mbp][ʲː]*", sound) or left >= right:
            continue
        middle = (left + right)/2
        word = next((w for a, b, w in word_entries if a <= middle < b), "")
        if word and not word.startswith("<"):
            phones.append(Phone(word, sound, Fraction(str(left)), Fraction(str(right))))
    return phones


def align_edits(wave, rate, spans, transcript):
    """Emit phones on the audio clock. Preserve partial phones at edit boundaries."""
    settings = _mfa()
    duration = Fraction(wave.shape[-1], rate)
    if isinstance(transcript, str) and transcript.strip() and duration <= 30:
        phones = _align(wave[0], rate, transcript, settings)
        return [[p for p in phones if p.start < b and p.end > a] for a, b in spans]
    from .transcript import _transcribe_wave
    groups = []
    for start, end in spans:
        found = []
        left = start
        while left < end:
            right = min(left+20, end)
            offset = max(0, round((left-1)*rate))
            samples = wave[0, :, offset:min(wave.shape[-1], round((right+1)*rate))]
            if samples.shape[-1] == 0:
                left = right
                continue
            raw = _transcribe_wave(samples, rate).get("raw")
            text = (getattr(raw, "text", "") or "").strip()
            if not text:
                left = right
                continue
            origin = Fraction(offset, rate)
            for p in _align(samples, rate, text, settings):
                a, b = p.start+origin, p.end+origin
                if a < end and b > start and (left == start or a >= left) and a < right:
                    found.append(Phone(p.word, p.sound, a, b))
            left = right
        groups.append(found)
    return groups


@lru_cache(maxsize=1)
def _load_parser_cached(path_str: str):
    from facexlib.parsing.bisenet import BiSeNet
    model = BiSeNet(19)
    state = torch.load(path_str, map_location="cpu", weights_only=True)
    if isinstance(state, dict) and "state_dict" in state:
        state = state["state_dict"]
    model.load_state_dict(state)
    return model.eval()


def load_parser():
    import folder_paths
    roots = [Path(folder_paths.models_dir)/"face_parsing"]
    roots.extend(Path(p) for p in folder_paths.folder_names_and_paths.get("face_parsing", ([],))[0])
    path = next((r/"parsing_bisenet.pth" for r in roots if (r/"parsing_bisenet.pth").is_file()), None)
    if path is None:
        raise FileNotFoundError("Missing models/face_parsing/parsing_bisenet.pth")
    return _load_parser_cached(str(path))


def phone_frames(phone, bounds, audio_origin):
    # Include one anticipatory picture and the exposures overlapping the acoustic phone.
    start = math.floor((phone.start + audio_origin)*FPS) - 1
    stop = math.ceil((phone.end + audio_origin)*FPS)
    return range(max(start, bounds[0]), min(stop, bounds[1]))


def _dark_cavity(light, upper, lower, valid, width):
    # A parser can join the lip labels across a shadowed open mouth. Look for
    # one continuous dark band, relative to the local colour of BOTH lips.
    thickness = []
    margin = light.shape[1] // 5
    for j in range(margin, light.shape[1]-margin):
        if not valid[j]:
            continue
        top = np.flatnonzero(upper[:, j])[0]
        bottom = np.flatnonzero(lower[:, j])[-1]
        column = light[:, j]
        upper_lip = column[max(0,top-2):min(bottom,top+max(3,round(.055*width)))+1]
        lower_lip = column[max(top,bottom-max(3,round(.07*width))):bottom+3]
        if upper_lip.size == 0 or lower_lip.size == 0:
            continue
        lip_light = min(np.percentile(upper_lip,70), np.percentile(lower_lip,70))
        dark = column[top:bottom+1] < .60*lip_light
        edges = np.flatnonzero(np.diff(np.r_[False, dark, False]))
        thickness.append(max(edges[1::2]-edges[::2], default=0))
    return float(np.median(thickness)/width) if thickness else 0.


def _opening(rgb, points, parser):
    keypoints = np.vstack((points[36:42].mean(0), points[42:48].mean(0), points[[30,48,54]]))
    affine = cv2.estimateAffinePartial2D(keypoints, _FACE_TEMPLATE, method=cv2.LMEDS)[0]
    if affine is None:
        return None
    aligned = cv2.warpAffine(rgb, affine, (512,512))
    im = torch.from_numpy(aligned).permute(2,0,1).float().div_(255)
    mean = im.new_tensor([.485,.456,.406])[:,None,None]
    std = im.new_tensor([.229,.224,.225])[:,None,None]
    with torch.inference_mode():
        label = parser(((im-mean)/std)[None])[0][0].argmax(0).numpy()
    corners = cv2.transform(points[[48,54]][None], affine)[0]
    width = float(np.linalg.norm(corners[1]-corners[0]))
    if not math.isfinite(width) or width < 4.0:
        return None
    center = corners.mean(0)
    # Sample perpendicular to the lip axis, including teeth and dark open space.
    axis = (corners[1]-corners[0])/width
    normal = np.array([-axis[1], axis[0]])
    u = np.linspace(-.30,.30,33)
    v = np.arange(-math.ceil(.52*width), math.ceil(.52*width)+1)
    grid = center + u[:,None]*width*axis + v[:,None,None]*normal
    labels = cv2.remap(label.astype("uint8"), grid.astype("float32"), None, cv2.INTER_NEAREST)
    upper, lower = labels == 12, labels == 13
    top_edge = len(v)-1-upper[::-1].argmax(0)
    lower_edge = lower.argmax(0)
    valid = upper.any(0) & lower.any(0) & (lower_edge > top_edge)
    if valid.sum() < .6*len(u):
        return None
    distance = lower_edge-top_edge-1
    gap = float(np.median(distance[valid]) / width)
    if gap <= _CLOSED_GAP:
        inner = cv2.transform(points[None,61:68], affine)[0]
        landmark_gap = np.median((inner[4:][::-1] - inner[:3]) @ normal)/width
        if landmark_gap >= _OPEN_GAP:
            light = cv2.remap(cv2.cvtColor(aligned, cv2.COLOR_RGB2GRAY),
                              grid.astype("float32"), None, cv2.INTER_LINEAR)
            gap = max(gap, _dark_cavity(light, upper, lower, valid, width))
    return gap


def measure(path, groups, ranges, audio_origin, boxes, landmarks, parser):
    wanted = sorted({i for phones, bounds in zip(groups, ranges) for p in phones
                     for i in phone_frames(p, bounds, audio_origin)})
    gaps = {}
    if not wanted:
        return gaps

    def score_frame(index, frame):
        rgb = np.rot90(frame.to_ndarray(format="rgb24"), round((frame.rotation or 0) / 90))
        points = face_landmarks(rgb, boxes[index], landmarks)
        if points is not None:
            gap = _opening(rgb, points, parser)
            if gap is not None:
                gaps[index] = gap

    with av.open(str(path)) as clip:
        stream = clip.streams.video[0]
        frames = iter(())
        buffered = None
        last = -2
        for i in wanted:
            if i not in boxes:
                continue
            if buffered is not None:
                buf_n, buf_frame = buffered
                if i < buf_n:
                    last = i
                    continue
                buffered = None
                if i == buf_n:
                    score_frame(i, buf_frame)
                    last = i
                    continue
                last = buf_n
            if i != last + 1:
                clip.seek(math.floor(Fraction(i, FPS) / stream.time_base), stream=stream)
                frames = clip.decode(stream)
            for frame in frames:
                if frame.pts is None:
                    continue
                n = round(frame.pts * (frame.time_base or stream.time_base) * FPS)
                if n < i:
                    continue
                if n > i:
                    buffered = (n, frame)
                    break
                score_frame(i, frame)
                break
            last = i
    return gaps


@dataclass
class Contact:
    phone: Phone
    gaps: dict
    state: str


def contacts(phones, bounds, audio_origin, gaps):
    result = []
    for phone in phones:
        frames = phone_frames(phone, bounds, audio_origin)
        seen = {i:gaps[i] for i in frames if i in gaps}
        best = min(seen.values(), default=math.inf)
        if best <= _CLOSED_GAP:
            state = "closed"
        elif seen and len(seen) == len(frames) and best >= _OPEN_GAP:
            state = "missed"
        else:
            state = "uncertain"
        result.append(Contact(phone, seen, state))
    return result
