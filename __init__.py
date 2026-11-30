"""ComfyUI entry point when the repository is cloned into custom_nodes."""

from .custom_nodes.drama3_audio_bridge import comfy_entrypoint

WEB_DIRECTORY = "./custom_nodes/drama3_audio_bridge/web"

__all__ = ["comfy_entrypoint", "WEB_DIRECTORY"]
