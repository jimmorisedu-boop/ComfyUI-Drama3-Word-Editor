"""H3_Lips_Auto_SyncFix's tracked 640px lower-face pass for a bounded source clip."""
from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache
import math
import logging
from pathlib import PurePosixPath

import cv2
import folder_paths
import numpy as np
import torch
import torch.nn.functional as F
from comfy_api.latest import io
from nodes import NODE_CLASS_MAPPINGS
from . import lip_quality


log = logging.getLogger(__name__)


PROMPT = (
    "The tracked person in the source crop speaks or listens according to the supplied "
    "target audio. Preserve the reference appearance, original head pose, facial proportions, "
    "eyes, forehead, skin texture, lighting, camera, clothing, hands and foreground objects. "
    "Use natural lip, teeth, cheek, chin and lower-jaw articulation synchronized to the "
    "supplied speech. During silence, let the lips rest naturally together."
)


def _run(name, *args, **kwargs):
    cls = NODE_CLASS_MAPPINGS.get(name)
    if cls is None:
        raise RuntimeError(f"Missing {name}. Install the H3 / SAM3 nodes listed in the Word Editor README.")
    if issubclass(cls, io.ComfyNode):
        return cls.execute(*args, **kwargs).result
    node = cls()
    return getattr(node, node.FUNCTION)(*args, **kwargs)


def _weight(folder, basename):
    for filename in folder_paths.get_filename_list(folder):
        if PurePosixPath(filename.replace(chr(92), "/")).name == basename:
            return filename
    raise FileNotFoundError(f"Missing {basename} in ComfyUI models/{folder}.")


@lru_cache(maxsize=1)
def _models():
    model, = _run("UNETLoader", _weight("diffusion_models", "minimax_h3_ref2va_pruned_int8_convrot.safetensors"), "default")
    clip, = _run("CLIPLoader", _weight("text_encoders", "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"), "minimax", "default")
    video_vae, = _run("VAELoader", _weight("vae", "minimax_h3_video_vae_fp16.safetensors"))
    audio_vae, = _run("VAELoader", _weight("vae", "minimax_h3_audio_vae_fp32.safetensors"))
    shifted, = _run("MiniMaxH3SigmaShift", model, 12, 3)
    return shifted, clip, video_vae, audio_vae


@lru_cache(maxsize=1)
def _segmentation():
    sam, clip, _ = _run("CheckpointLoaderSimple", _weight("checkpoints", "sam3.1_multiplex_fp16.safetensors"))
    head, = _run("CLIPTextEncode", clip, "human head")
    hand, = _run("CLIPTextEncode", clip, "hand")
    phone, = _run("CLIPTextEncode", clip, "telephone receiver")
    protected, = _run("ConditioningCombine", hand, phone)
    return sam, head, protected


@contextmanager
def regional_renderer():
    """Reuse model handles across splices, release them before the next Drama run."""
    try:
        yield synthesize
    finally:
        _models.cache_clear()
        _segmentation.cache_clear()
        try:
            from comfy import model_management
            model_management.soft_empty_cache()
        except ImportError:
            pass


def _track(images, sam, conditioning, max_objects):
    track, = _run("SAM3_VideoTrack", images, sam, conditioning=conditioning,
                  detection_threshold=0.35, max_objects=max_objects, detect_interval=5)
    mask, = _run("SAM3_TrackToMask", track, "")
    return mask


def _grow(mask, radius):
    grown, = _run("GrowMask", mask, radius, True)
    return grown


def _mouth_repairs(crops, transform, base):
    """Recover a missed mouth in tracked crop coordinates, before occlusion masking."""
    try:
        model = lip_quality.load_landmarks()
    except cv2.error as exc:
        log.warning("Cannot check mouth coverage: %s", exc)
        return {}
    if model is None:
        return {}
    repairs = {}
    for i, rect in enumerate(transform["face_rect"]):
        if not transform["detected"][i]:
            continue
        image = crops[i].detach().mul(255).round().byte().cpu().numpy()
        points = lip_quality.face_landmarks(image, rect, model)
        if points is None:
            continue
        lips = cv2.convexHull(points[48:60].round().astype(np.int32))
        x, y, w, h = cv2.boundingRect(lips)
        height, img_width = base.shape[1], base.shape[2]
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(img_width, x + w), min(height, y + h)
        if x1 <= x0 or y1 <= y0:
            continue
        interior = np.zeros((h, w), np.uint8)
        cv2.fillConvexPoly(interior, lips - [x, y], 1)
        mask_slice = interior[y0 - y : y1 - y, x0 - x : x1 - x] != 0
        if not mask_slice.any():
            continue
        coverage = float(base[i, y0:y1, x0:x1].detach().cpu().numpy()[mask_slice].mean())
        if coverage >= .9:
            continue
        # Include motion room above and below the visible lip, even when closed.
        # The hull follows the jaw and nose base through head turns.
        lower = np.concatenate((points[2:15], points[31:36], points[48:60]))
        hull = cv2.convexHull(lower.round().astype(np.int32))
        face = np.zeros(image.shape[:2], np.float32)
        cv2.fillConvexPoly(face, hull, 1.)
        width = float(np.linalg.norm(points[54] - points[48]))
        feather = max(1., width * .06)
        face = cv2.GaussianBlur(face, (0, 0), feather)
        # Fade the fallback in as SAM loses coverage; leave reliable frames exact.
        weight = min(1., (.9 - float(coverage)) / .35)
        repairs[i] = (torch.from_numpy(face).to(base), weight)
    return repairs


def _repair_regions(region, repairs, protected):
    for i, (lower_face, weight) in repairs.items():
        fallback = (lower_face - protected[i]).clamp(0, 1)
        region[i].lerp_(fallback, weight)
    return region


def _contact_prior(crops, transform, weights, protected):
    """Compress the current frame's oral opening in the encoder input only."""
    try:
        model = lip_quality.load_landmarks()
    except cv2.error as exc:
        log.warning("Cannot apply bilabial contact prior: %s", exc)
        return crops
    if model is None:
        return crops
    prior = crops.clone()
    for i, weight in enumerate(weights):
        if not weight or not transform["detected"][i]:
            continue
        rgb = crops[i].detach().cpu().numpy()
        points = lip_quality.face_landmarks((rgb*255).round().astype("uint8"),
                                           transform["face_rect"][i], model)
        if points is None:
            continue
        origin = points[60]
        axis = points[64] - origin
        width = np.linalg.norm(axis)
        if width < 6:
            continue
        axis = axis / width
        normal = np.array([-axis[1], axis[0]], dtype=np.float32)
        top = points[[60, 61, 62, 63, 64]] - origin
        bottom = points[[60, 67, 66, 65, 64]] - origin
        if np.any(np.diff(top @ axis) <= 0) or np.any(np.diff(bottom @ axis) <= 0):
            continue
        # Limit the inverse warp to the lips and nearby skin. The surrounding
        # crop and the unmodified reference retain identity, pose and background.
        ring = points[48:60]
        left, above = np.maximum(0, np.floor(ring.min(0) - width*.48)).astype(int)
        right, below = np.minimum(rgb.shape[1::-1], np.ceil(ring.max(0) + width*.48)).astype(int)
        if right <= left or below <= above:
            continue
        yy, xx = np.mgrid[above:below, left:right].astype(np.float32)
        u = (xx - origin[0])*axis[0] + (yy - origin[1])*axis[1]
        v = (xx - origin[0])*normal[0] + (yy - origin[1])*normal[1]
        hi = np.interp(u, top @ axis, top @ normal)
        lo = np.interp(u, bottom @ axis, bottom @ normal)
        shrink = np.maximum(0, lo - hi - .35) * weight
        upper, lower = hi + .40*shrink, lo - .60*shrink
        inside_shift = hi - v + (v - upper)*(lo - hi) / np.maximum(.35, lower - upper)
        upper_shift = (hi - upper) * np.clip(1 - (upper - v)/(.40*width), 0, 1)
        lower_shift = (lo - lower) * np.clip(1 - (v - lower)/(.45*width), 0, 1)
        shift = np.where(v < upper, upper_shift, np.where(v > lower, lower_shift, inside_shift))
        shift[(u <= 0) | (u >= width)] = 0
        grid = np.stack([xx + shift*normal[0], yy + shift*normal[1]], axis=-1).astype(np.float32)
        changed = torch.from_numpy(cv2.remap(rgb, grid, None, cv2.INTER_LINEAR)).to(prior)
        visible = (1 - protected[i, above:below, left:right]).to(prior)[..., None]
        prior[i, above:below, left:right].lerp_(changed, visible)
    return prior


def _token_strength(frame_strength, token_count):
    from comfy.ldm.minimax.model import FRAME_PER_TOKEN
    # Each H3 token represents either one or four displayed frames. Pool on
    # those boundaries, including the final padding, rather than uniform time bins.
    widths = [FRAME_PER_TOKEN[i % len(FRAME_PER_TOKEN)] for i in range(token_count)]
    return torch.stack([x.mean() for x in frame_strength.split(widths)]).view(1, 1, -1, 1, 1)


def _generate(crops, mask, audio, frame_strength, reference=None):
    from comfy.nested_tensor import NestedTensor
    # The caller supplies a short window plus handles. Pad to the native
    # 5+17k grid exactly as in the reference graph; discard padding after decode.
    length = 5 + 17 * math.ceil((max(22, len(crops))-5)/17)
    extra = length - len(crops)
    frames = torch.cat((crops, crops[-1:].expand(extra, -1, -1, -1)))
    mask = torch.cat((mask, mask[-1:].expand(extra, -1, -1)))
    rate = audio["sample_rate"]
    size = round(length * rate / 24)
    wave = audio["waveform"][..., :size]
    drive = {"waveform": F.pad(wave, (0, size-wave.shape[-1])), "sample_rate": rate}

    model, clip, vae, audio_vae = _models()
    positive, target = _run("MiniMaxH3ReferenceToVideo", clip, PROMPT, 640, 640, length,
                            vae=vae, audio_vae=audio_vae,
                            ref_images={"ref_image_0": crops[:1] if reference is None else reference})[:2]
    video = _run("MiniMaxH3LatentLabVideoEncode", vae, frames, "crop_or_pad_last", "none", target_av=target)[0]
    source = _run("MiniMaxH3LatentLabReplaceStream", target, video, "strict", "start", 1.0, "video")[0]
    speech = _run("MiniMaxH3LatentLabAudioEncode", audio_vae, drive, "crop_or_pad_silence", target_av=source)[0]
    locked = _run("MiniMaxH3LatentLabLipSyncSetup", source, speech, "strict", "start", 1.0, 0.0)[0]
    regional = _run("MiniMaxH3LatentLabVideoInpaint", locked, mask, 1.0, 0.0, 0.0, "minimum")[0]
    original = video["samples"]
    spatial, audio_mask = regional["noise_mask"].unbind()
    temporal = _token_strength(F.pad(frame_strength, (0, extra)), original.shape[2]).to(spatial)
    spatial = F.avg_pool3d(spatial.float(), (1, 3, 3), stride=1, padding=(0, 1, 1)).to(spatial)
    region_weight = spatial * temporal
    regional["noise_mask"] = NestedTensor((region_weight.sqrt(), audio_mask))
    noise, = _run("RandomNoise", 42)
    guider, = _run("BasicGuider", model, positive)
    sampler, = _run("KSamplerSelect", "res_multistep")
    sigmas, = _run("BasicScheduler", model, "simple", 20, 0.65)
    result = _run("SamplerCustomAdvanced", noise, guider, sampler, sigmas, regional)[0]
    predicted, _ = result["samples"].unbind()
    joined = torch.lerp(original.to(predicted), predicted, region_weight.to(predicted))
    decoded, = _run("VAEDecode", vae, {"samples": joined})
    if len(decoded) < len(crops):
        raise RuntimeError("H3 returned fewer frames than the applied edit.")
    return decoded[:len(crops), ..., :3]


def synthesize(images, audio, fps, *, speaker_x, speaker_y, edit_strength,
               phase_shift=0, track_callback=None, closure_strength=None):
    """Track, generate and composite on the same 24 fps picture sequence."""
    if fps != 24:
        raise ValueError("H3 requires a source normalized to 24 fps before face tracking.")
    height, width = images.shape[1:3]
    crops, transform = _run(
        "H3FaceTrackCrop", images, "face_yolov8m.pt", 0.35, 1.5, 640, 640,
        "manual", 21, 51, "gaussian", "per_frame", select="closest_to_xy",
        X=round(speaker_x*(width-1)), Y=round(speaker_y*(height-1)), identity_track=False,
    )[:2]
    if len(crops) != len(images) or not any(transform.get("detected", [])):
        raise ValueError("The selected face could not be tracked on the source timeline.")
    if track_callback is not None:
        track_callback(transform)

    sam, head_text, protected_text = _segmentation()
    head = _track(crops, sam, head_text, 1)
    protected = _grow(_track(crops, sam, protected_text, 4), 12)
    # Original 640x640 mask: lower 340 rows, 64px feather at the upper edge.
    ramp = ((torch.arange(640, dtype=head.dtype, device=head.device)-299)/64).clamp(0, 1).view(1, 640, 1)
    base = _grow(head, 24)*ramp
    repairs = _mouth_repairs(crops, transform, base)
    region = _repair_regions((base - protected).clamp(0, 1), repairs, protected)
    if repairs:
        log.info("Rebuilt lower-face mask from landmarks on %d/%d tracked frames.", len(repairs), len(crops))
    del base
    if not torch.any(region):
        raise ValueError("SAM3 found no visible lower face at the selected speaker position.")
    # Shift the H3 token grid only. The caller supplies the matching audio slots.
    # Retain the original reference, face track and source timestamps.
    if len(crops) == 0:
        raise ValueError("H3 requires a nonempty source clip.")
    if phase_shift > 0 and phase_shift >= len(crops):
        raise ValueError("phase_shift exceeds available frames in clip.")
    prior = _contact_prior(crops, transform, closure_strength, protected) if closure_strength else crops
    if phase_shift > 0:
        part = _generate(prior[phase_shift:], region[phase_shift:], audio,
                         edit_strength[phase_shift:], reference=crops[:1])
        generated = torch.cat((crops[:phase_shift], part))
    elif phase_shift < 0:
        padding = -phase_shift
        extended = torch.cat((crops[:1].expand(padding, -1, -1, -1), prior))
        mask = torch.cat((region[:1].expand(padding, -1, -1), region))
        strength = F.pad(edit_strength, (padding, 0))
        generated = _generate(extended, mask, audio, strength, reference=crops[:1])[padding:]
    else:
        generated = _generate(prior, region, audio, edit_strength, reference=crops[:1])
    generated = generated.clamp(0, 1)
    new_head = _track(generated, sam, head_text, 1)
    union = torch.maximum(head, new_head)
    blend = (_grow(union, 16)-protected).clamp(0, 1)*ramp
    _repair_regions(blend, repairs, protected)
    source_strength = torch.as_tensor(edit_strength, device=blend.device,
                                      dtype=blend.dtype).clamp(0, 1)
    if source_strength.numel() != len(crops):
        raise ValueError("Lip-sync strength must have one value per source frame.")
    source_strength = source_strength.reshape(len(crops))
    masks = (blend * source_strength.view(-1, 1, 1)).clamp(0, 1)
    return _run("H3FaceStitch", images[..., :3], generated, transform, "full_crop",
                0, 6, 0.0, 1.0, "fade_out", masks=masks,
                feather_scales_with_crop=False)[0].clamp(0, 1)
