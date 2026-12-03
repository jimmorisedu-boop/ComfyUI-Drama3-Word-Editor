"""Serve the selected original PCM frames to the local Word Editor."""
import math
from pathlib import Path
import re
import struct

from aiohttp import web
import folder_paths
import soundfile as sf


async def audition(request):
    name = request.match_info["filename"]
    if not re.fullmatch(r"[a-f0-9]{64}\.(wav|flac)", name):
        raise web.HTTPNotFound()
    path = Path(folder_paths.get_temp_directory()) / "drama3_audition" / name
    if not path.is_file():
        raise web.HTTPNotFound(text="Run Find Matches again to prepare the original audio.")
    try:
        start = float(request.query["start"])
        end = float(request.query["end"])
    except (KeyError, ValueError, OverflowError):
        raise web.HTTPBadRequest(text="Provide numeric start and end times.")
    try:
        sound_file = sf.SoundFile(path)
    except FileNotFoundError:
        raise web.HTTPNotFound(text="Run Find Matches again to prepare the original audio.") from None
    except (sf.LibsndfileError, OSError) as exc:
        raise web.HTTPInternalServerError(text=f"Could not read prepared audio preview: {exc}") from exc
    with sound_file as audio:
        rate, channels = audio.samplerate, audio.channels
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end <= (audio.frames + 0.5) / rate):
            raise web.HTTPBadRequest(text="The selection must be inside the source clip.")
        first, last = round(start * rate), min(audio.frames, round(end * rate))
        block = channels * 2
        size = (last - first) * block
        if not 0 < size <= 0xffffffff - 36:
            raise web.HTTPBadRequest(text="Choose a shorter audio selection.")
        header = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", size + 36, b"WAVE",
                             b"fmt ", 16, 1, channels, rate, rate * block, block, 16, b"data", size)
        response = web.StreamResponse(headers={"Content-Type": "audio/wav", "Content-Length": str(size + 44),
                                               "Cache-Control": "private, no-store"})
        await response.prepare(request)
        if request.method == "HEAD":
            return response
        audio.seek(first)
        try:
            await response.write(header)
            while audio.tell() < last:
                frames = min(32768, last - audio.tell())
                chunk = bytes(audio.buffer_read(frames, dtype="int16"))
                if not chunk:
                    break
                await response.write(chunk)
            await response.write_eof()
        except (ConnectionResetError, BrokenPipeError):
            pass  # The user stopped playback or selected another interval.
        return response
