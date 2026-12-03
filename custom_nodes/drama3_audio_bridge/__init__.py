"""ComfyUI bridge for running Drama-3 T8 FIM on real source audio.

The upstream v0.3.2 canvas infill node consumes a generated ``Session`` take.
This tiny extension keeps the source as ComfyUI ``AUDIO`` instead, calls the
same native FIM prompt/generation path, and composites only the generated
middle back into the original waveform.  It is intentionally separate from
the upstream Drama-3 package so the pinned installation remains untouched.
"""

from comfy_api.latest import ComfyExtension

from .bridge import Drama3StereoInfillBridge
from .lipsync import Drama3LipSyncVideo
from .transcript import Drama3GigaAMTranscribe, Drama3ReplaceTranscriptWord
from .video import Drama3ExtractVideoAudio, Drama3SaveVideoWithAudio


WEB_DIRECTORY = "./web"


class Drama3AudioBridgeExtension(ComfyExtension):
    async def get_node_list(self):
        from .portable import PortableDramaInfill, PortableDramaLoader, portable_config
        audio_nodes = ([PortableDramaLoader, PortableDramaInfill] if portable_config().is_file()
                       else [Drama3StereoInfillBridge])
        return [
            *audio_nodes,
            Drama3GigaAMTranscribe,
            Drama3ReplaceTranscriptWord,
            Drama3ExtractVideoAudio,
            Drama3SaveVideoWithAudio,
            Drama3LipSyncVideo,
        ]


async def comfy_entrypoint():
    from server import PromptServer
    from .audition import audition
    instance = getattr(PromptServer, "instance", None)
    if instance is not None:
        instance.routes.get("/drama3/audition/{filename}")(audition)
    return Drama3AudioBridgeExtension()


__all__ = ["Drama3AudioBridgeExtension", "comfy_entrypoint"]
