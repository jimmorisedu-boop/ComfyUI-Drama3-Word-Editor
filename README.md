# Drama-3 T8 real-WAV infill staging

This folder contains a ComfyUI 0.46 canvas/API pair for Drama-3 T8 `v0.3.2`
and a small bridge extension. It does not contain model weights or an active
ComfyUI installation.

## Host layout expected by the parent runtime

- ComfyUI root: `E:/AI/ComfyUI-Drama3/ComfyUI`
- input: `E:/AI/ComfyUI-Drama3/ComfyUI/input/01_fiasko_bratan_audio.wav`
- main model: `models/diffusion_models/drama3-t8-w4a8.safetensors`
- heads: `models/diffusion_models/drama3-text-head.safetensors` and
  `models/diffusion_models/drama3-line-head.safetensors`
- codec: `models/vae/drama3-codec.safetensors`
- official plugin: pinned upstream `T8mars/Comfyui-Drama-3` `v0.3.2`
- bridge install: copy `custom_nodes/drama3_audio_bridge/` into
  `E:/AI/ComfyUI-Drama3/ComfyUI/custom_nodes/drama3_audio_bridge/`

Load the canvas `workflow_infill.json` (the explicit
`workflow_infill_real_audio.json` copy is kept for clarity), or enqueue the API
graph in `workflow_infill_real_audio_api.json`.

## Video variant

Open Drama 3 - Video Word Editor or import workflow_infill_video.json.
Choose a file in Source Video and click Transcribe to read Video Transcript.
Add a row per replacement. Enter the old phrase in Find and the new phrase in
Replace with. Find Matches shows the timestamps and context inline for each row.
If a phrase repeats, choose All matches or tick the desired occurrences.
Replace applies every row to the original transcript in one MP4. Resolve any
conflicting or incomplete row before rendering.

The graph uses native Load Video, Get Video Components, Concatenate Video and
Save Video nodes. For long clips, select the same file in Long Video Audio Source
and enable Use Audio-Only Decoding.
The API variant is «workflow_infill_video_api.json». The replacement mode writes
MP4 and FLAC under «output/Drama3_T8/».

## Automatic transcription

Enter the original word or phrase and its replacement in «Какое слово заменить». Local GigaAM-v4 RNN-T transcribes the source WAV, locates the chosen occurrence, and passes the revised transcript and edit interval to Drama 3. The last occurrence is selected by default. Choose `first` to edit the first occurrence. The preview shows the selected interval, and the graph checks the generated lead-in for extra speech before the replacement.

Install the pinned `ai-sage/GigaAM-v4` RNN-T files under `ComfyUI/models/asr/GigaAM-v4-rnnt`. This installation uses revision `9fe3ebf50c9e0cce5eed60d546938632238b6a96`. The ASR node loads those files on the CPU.

The ComfyUI run on the original Fiasko clip found both instances of `фиаско`, replaced the last one and saved `output/Drama3_T8/fiasko_gigaam_48k_00001.flac`. The output decoded as 48 kHz stereo. Sample comparisons matched outside 10.54–11.10 seconds, and an independent GigaAM pass recognized `это продакшн, братан` in the result.

## Why the bridge exists

The upstream `T8DramaInfill` canvas node accepts a typed Session containing a
generated take. It cannot consume a real `LoadAudio` waveform. The bridge uses
the same v0.3.2 native FIM prompt and `engine._take` path, but keeps the source
audio as ComfyUI `AUDIO`: it downmixes/resamples only a conditioning view to
native 44.1 kHz, generates the selected middle, resamples that middle back to
the source rate, and copies the untouched source prefix/suffix samples into the
final stereo output.

The checked-in defaults are the requested 10.58–11.10 s selection, complete
revised Russian transcript, W4A8 with RAM experts and a conservative 4 GB
expert cache, and `preserve_duration=true`. Seed 2026 uses natural FIM duration, trims 0.18 seconds from the generated lead-in, and fits only the generated portion to 10.54–11.10 seconds with FFmpeg atempo. The generated dialogue is mono and is mirrored into both output channels;
untouched source channels remain unchanged. `SaveAudio` emits lossless FLAC.

## Local validation performed

- JSON parse: both workflow files parse as strict JSON.
- Python syntax: `custom_nodes/drama3_audio_bridge/__init__.py` and `bridge.py`
  compile with `py -3 -m py_compile` in the available environment.
- Source WAV inspected read-only: 2-channel PCM16, 48 kHz, 651264 samples,
  13.568 s; SHA-256
  `e6e2880cbd2da08e8db154f23a0a7c2442f3ffe37dd9e447ef90fa72622b4df9`.

The active host run verified the complete local ASR and Drama 3 graph. Model files live in the ComfyUI installation.
