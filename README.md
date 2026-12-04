# ComfyUI Drama 3 Word Editor & H3 Lip Sync

**Локальный текстовый редактор речи в видео для ComfyUI:** автоматическая расшифровка русской речи (**GigaAM v4**), визуальный выбор слов и пауз на таймлайне (**Word Editor**), точная генерация вставки голосом спикера (**Drama 3 T8**) и опциональный **нейросетевой липсинк губ (`MiniMax H3 + SAM3`, 24 fps)** с автоматической проверкой артефактов и смыкания русских губно-губных `/м/`, `/б/`, `/п/`.

Репозиторий вырос из минимального звукового инпейнта в законченный пайплайн для замены фраз в готовых видеороликах — как с полной перерисовкой артикуляции лица (`Lip Sync`), так и в быстром аудио-режиме без перекодирования видеопотока.

**[Основной воркфлоу: речь + липсинк H3](workflow_infill_video.json)** · **[Быстрый воркфлоу: только звук без H3](workflows/workflow_video_audio_only.json)** · **[API-граф для скриптов](workflows/workflow_infill_video_api.json)**  
**[Справочник всех нод](docs/nodes-ru.md)** · **[Пошаговая инструкция со скриншотами](docs/usage-ru.md)** · **[Видеопримеры «Было → Стало»](#видеопримеры-было--стало)**

[Что нового](#что-нового-после-чистого-аудио-инпейнта) · [Установка с нуля](#установка-на-windows-под-ключ) · [Загрузка всех моделей](#модели-и-скрипты-загрузки) · [Две portable-сборки](#запуск-из-двух-portable-установок) · [Решение проблем](#если-что-то-не-заработало)

---

## Что нового после чистого аудио-инпейнта

1. **Интеграция MiniMax H3 + SAM3 Lip Sync (`Drama3LipSyncVideo`):**
   - Видео аккуратно нормализуется к постоянным `24 fps` только на длине клипа, а нейросеть перерисовывает **исключительно нижнюю часть лица внутри заменённых интервалов** (кроп `640×640`), оставляя остальной кадр и фон без потери качества.
   - Автоматическая защита рук и телефона в кадре (`hand`, `telephone receiver` через `SAM3_VideoTrack`), восстановление маски губ по 68 лицевым ориентирам `1k3d68.onnx` при промахе сегментации и плавное смешивание латентов `Latent transition (s)` по краям склейки.
2. **Автоповтор при артефактах губ и пропущенных `/м/`, `/б/`, `/п/` (`Auto retry lip glitches`):**
   - После рендера результат проверяется на резкие скачки текстуры, а при установленных MFA + `parsing_bisenet.pth` + `1k3d68.onnx` — на реальное смыкание губ на русских би-лабиальных звуках (`[мбп]`). При дефекте фраза автоматически перегенерируется со сдвинутой сеткой H3 и контактным приором губ.
3. **Удобный UI-редактор (`Word Editor` + `Timeline`):**
   - Многострочные замены (`+ Add row`), выбор конкретных вхождений (`Auto` / `All matches` / `Choose…`), интерактивный таймлайн с прослушиванием исходника **Play selection**, ручное редактирование границ, редактор полной фразы **Generated phrase** и защита от дублирующихся слов на стыке (**Extend to…**).
4. **Два готовых сценария и headless API:**
   - Полный `workflow_infill_video.json` (Drama 3 + H3 Lip Sync) и лёгкий `workflows/workflow_video_audio_only.json` (`Drama3SaveVideoWithAudio`, без H3/SAM3/Qwen3VL), а также готовый API-шаблон `workflows/workflow_infill_video_api.json`.
5. **Поддержка portable-установок:**
   - Скрипт [`start_lipsync.ps1`](start_lipsync.ps1) объединяет два отдельных ComfyUI portable (среду Drama 3 и среду H3), а ноды `PortableDramaLoader` / `PortableDramaInfill` позволяют выносить генерацию Drama 3 в отдельный Python-воркер.

---

## Видеопримеры «Было → Стало»

Все 6 примеров ниже сняты на реальных длинных (`13 с`) фрагментах русскоязычных видео с RuTube: замена слова выполнена в середине живой фразы через `Word Editor` (`Word context`), видео прошло полный прогон `Drama 3 + H3 Lip Sync (24 fps)` и подтверждено обратной проверкой **GigaAM ASR**.

![Сравнительный контактный лист «Было / Стало» на 6 русскоязычных роликах](docs/images/lipsync_ab_sheet.png)

- **Сводный видеоролик «Было → Стало» (все 6 примеров подряд, 132.6 с, 1280×720 24 fps, со звуком и крупным планом губ `440×440`):**
  - В репозитории: [`docs/videos/web6_all_ab_reel.mp4`](docs/videos/web6_all_ab_reel.mp4) (`23.45 MB`)
  - Прямая ссылка / предпросмотр (GitHub Release `v0.4.0`): https://github.com/jimmorisedu-boop/ComfyUI-Drama3-Word-Editor/releases/download/v0.4.0/web6_all_ab_reel.mp4
- **Видеогайд по интерфейсу `Word Editor` (68 с, 6 сцен от загрузки до готового MP4):**
  - В репозитории: [`docs/videos/word_editor_ui_guide.mp4`](docs/videos/word_editor_ui_guide.mp4) (`6.52 MB`)
  - Прямая ссылка (GitHub Release `v0.4.0`): https://github.com/jimmorisedu-boop/ComfyUI-Drama3-Word-Editor/releases/download/v0.4.0/word_editor_ui_guide.mp4

| # | Ролик / спикер | Замена слова | Окно правки | Сравнение A/B в репозитории | ASR после рендера |
| --- | --- | --- | --- | --- | --- |
| 1 | Татьяна Черниговская (`1280×720`) | `отдельная` → **`секретная`** | `5.56–8.18 с` | [`ab_01_chernigovskaya.mp4`](docs/videos/ab_01_chernigovskaya.mp4) | «Это вообще **секретная** тема…» |
| 2 | Владимир Сурдин (`1920×1080`) | `сигнал` → **`объект`** | `8.80–10.62 с` | [`ab_02_surdin.mp4`](docs/videos/ab_02_surdin.mp4) | «Значит, и **объект** тоже наш…» |
| 3 | Анастасия Герда (`1920×1080`) | `аварию` → **`историю`** | `5.10–7.66 с` | [`ab_03_gerda_podcast.mp4`](docs/videos/ab_03_gerda_podcast.mp4) | «…может попасть в **историю**…» |
| 4 | Станислав Дробышевский (`1920×1080`) | `норку` → **`ямку`** | `9.88–11.40 с` | [`ab_04_drobyshevsky.mp4`](docs/videos/ab_04_drobyshevsky.mp4) | «…но опять же **ямку** не выкопаешь…» |
| 5 | Марина Могилко (`1920×1080`) | `ютиться` → **`прятаться`** | `5.68–7.06 с` | [`ab_05_mogilko.mp4`](docs/videos/ab_05_mogilko.mp4) | «…надо как-то **прятаться** в номере…» |
| 6 | Топа / Utopia Show (`1920×1008`) | `мракобесы` → **`фантазёры`** | `4.86–6.30 с` | [`ab_06_utopia.mp4`](docs/videos/ab_06_utopia.mp4) | «…как настоящие **фантазёры**…» |

---

## Новые ноды и воркфлоу

### Воркфлоу

| Файл | Назначение | Какие модели нужны | Выход |
| --- | --- | --- | --- |
| [`workflow_infill_video.json`](workflow_infill_video.json) | **Основной:** замена слов в речи + липсинк губ MiniMax H3 | Drama 3 + GigaAM v4 + MiniMax H3 + SAM3.1 + YOLO/FaceRefine | MP4 `24 fps` с липсинком + FLAC |
| [`workflows/workflow_video_audio_only.json`](workflows/workflow_video_audio_only.json) | **Быстрый audio-only:** замена слов без H3 и перекодирования видео | Только Drama 3 + GigaAM v4 | MP4/MKV (stream-copy видео + новый звук) + FLAC |
| [`workflows/workflow_infill_video_api.json`](workflows/workflow_infill_video_api.json) | **API Prompt:** готовый шаблон для `/prompt` (batch / CLI) | Drama 3 + GigaAM v4 + H3 | MP4 `24 fps` + FLAC |

### Ноды пакета (`T8/Drama3/Bridge`)

Подробное описание каждого порта, параметров и внутренней механики — в [`docs/nodes-ru.md`](docs/nodes-ru.md).

| Node ID | Отображаемое имя | Роль в графе |
| --- | --- | --- |
| `Drama3ExtractVideoAudio` | `Drama 3 · Extract video audio` | Извлекает исходную аудиодорожку из `LoadVideo` без декодирования кадров |
| `Drama3GigaAMTranscribe` | `Drama 3 · GigaAM transcribe` | Расшифровывает речь локально (CPU) через **GigaAM v4 RNNT** с таймингами каждого слова и авто-VAD |
| `Drama3ReplaceTranscriptWord` | `Drama 3 · Replace word in transcript` | UI-виджет **Word Editor**: поиск/батч-замена слов, режимы `Pause to pause` и `Word context`, интерактивный `Timeline` |
| `Drama3StereoInfillBridge` | `Drama 3 · Stereo infill bridge` | Точечная генерация замены через Drama 3 FIM с сохранением нетронутых участков исходника и формированием `applied_edits` |
| `Drama3LipSyncVideo` | `Drama 3 · Lip sync applied edits (24 fps)` | Перевод в 24 fps, трекинг лица выбранного спикера (`speaker_x`/`speaker_y`), SAM3 маска с защитой рук/телефона, H3 рендер, авто-повтор дефектов |
| `Drama3SaveVideoWithAudio` | `Drama 3 · Save video with audio` | Быстрая вклейка отредактированного звука без пересчёта видеопотока (MP4, фоллбэк в MKV) |
| `T8DramaLoader` / `PortableDramaInfill` | `Drama 3 · Portable Model` | Запуск Drama 3 в изолированном portable Python-окружении через `user/drama3-portable.json` |

---

## Установка на Windows «под ключ»

> **Рекомендуемая конфигурация:** Windows 10/11, **ComfyUI >= 0.46.0** (со встроенными `nodes_minimax_h3.py` и `nodes_sam3.py`), Git, FFmpeg (`ffmpeg` + `ffprobe` в `PATH`), PyTorch >= 2.8 (CUDA 12.8+), GPU ≥ 16 ГБ VRAM и ≥ 64 ГБ ОЗУ для полного режима с липсинком H3 (для `workflows/workflow_video_audio_only.json` достаточно ~28 ГБ места под Drama 3 + GigaAM и 8–12 ГБ VRAM).
>
> Скачать базовые инструменты: [ComfyUI portable](https://docs.comfy.org/installation/comfyui_portable_windows) · [Git для Windows](https://git-scm.com/downloads/win) · [Сборки FFmpeg](https://ffmpeg.org/download.html)

**Откуда выполнять команды:** откройте в Проводнике внутреннюю папку вашей установки ComfyUI (`ComfyUI/`, где лежат `main.py`, `custom_nodes` и `models`), введите `powershell` в адресной строке и нажмите Enter. Все команды ниже выполняются относительно этой папки.

### 1. Клонируйте расширения в `custom_nodes/`

Обязательны для **любого** режима (`Drama 3` + наш `Word Editor`), а два пакета H3 нужны для **липсинка видео**:

```powershell
# 1. Базовый плагин Drama 3 v0.3.2 и наш Word Editor (нужны всегда)
git clone --branch v0.3.2 --depth 1 https://github.com/T8mars/Comfyui-Drama-3.git ./custom_nodes/ComfyUI-Drama3-T8
git clone https://github.com/jimmorisedu-boop/ComfyUI-Drama3-Word-Editor.git ./custom_nodes/ComfyUI-Drama3-Word-Editor

# 2. Ноды MiniMax H3 LongMedia и H3 FaceRefine (нужны для Lip Sync в workflow_infill_video.json)
git clone https://github.com/vizart-vj/ComfyUI-MiniMax-H3-LongMedia.git ./custom_nodes/ComfyUI-MiniMax-H3-LongMedia
git clone https://github.com/Carasibana/ComfyUI-H3-FaceRefine.git ./custom_nodes/ComfyUI-H3-FaceRefine
```

Для обновления нашего редактора позже:
```powershell
git -C ./custom_nodes/ComfyUI-Drama3-Word-Editor pull --ff-only
```

> Если раньше вы вручную копировали папку `drama3_audio_bridge` в `custom_nodes/`, уберите старую копию за пределы `custom_nodes/`, чтобы ComfyUI загружал плагин один раз из `ComfyUI-Drama3-Word-Editor`.

### 2. Установите Python-зависимости и FFmpeg

Выберите свой Python (одна из двух строк):

```powershell
# Для Windows portable:
$Python = (Resolve-Path -LiteralPath '../python_embeded/python.exe').Path

# Для системного Python / venv (если используете его вместо portable):
# $Python = (Get-Command python -CommandType Application).Source
```

Установите зависимости:

```powershell
# Базовые зависимости Drama 3 + Word Editor (аудио и ASR)
& $Python -m pip install -r ./custom_nodes/ComfyUI-Drama3-T8/requirements.txt
& $Python -m pip install -r ./custom_nodes/ComfyUI-Drama3-Word-Editor/requirements.txt

# Дополнительно для H3 Lip Sync, трекинга лица и авто-проверки смыкания губ:
& $Python -m pip install -r ./custom_nodes/ComfyUI-Drama3-Word-Editor/requirements-lipsync.txt
```

Проверьте, что `ffmpeg` и `ffprobe` доступны из терминала:

```powershell
ffmpeg -version
ffprobe -version
```

---

## Модели и скрипты загрузки

### Таблица всех моделей

| Назначение | Репозиторий / источник | Файл(ы) | Папка в `ComfyUI/models/` |
| --- | --- | --- | --- |
| **Drama 3 LLM (аудио)** | [`t8star/Drama-3-Comfy`](https://huggingface.co/t8star/Drama-3-Comfy/tree/a080194b4b525a4b49efdd6c3d78a11fef75e179) | `drama3-t8-w4a8.safetensors`, `drama3-text-head.safetensors`, `drama3-line-head.safetensors` | `models/diffusion_models/` |
| **Drama 3 Codec (аудио)** | [`t8star/Drama-3-Comfy`](https://huggingface.co/t8star/Drama-3-Comfy/tree/a080194b4b525a4b49efdd6c3d78a11fef75e179) | `drama3-codec.safetensors` | `models/vae/` |
| **GigaAM v4 ASR (CPU)** | [`ai-sage/GigaAM-v4`](https://huggingface.co/ai-sage/GigaAM-v4/tree/9fe3ebf50c9e0cce5eed60d546938632238b6a96) | Весь снимок репозитория (`model.safetensors`, код, VAD, токенизатор) | `models/asr/GigaAM-v4-rnnt/` |
| **MiniMax H3 DiT (видео)** | [`Comfy-Org/MiniMax-H3`](https://huggingface.co/Comfy-Org/MiniMax-H3) | `diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors` | `models/diffusion_models/Minimax/` |
| **Qwen3-VL-32B H3 Encoder** | [`Comfy-Org/MiniMax-H3`](https://huggingface.co/Comfy-Org/MiniMax-H3) | `text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` | `models/text_encoders/Minimax/` |
| **MiniMax H3 Video & Audio VAE** | [`Comfy-Org/MiniMax-H3`](https://huggingface.co/Comfy-Org/MiniMax-H3) | `vae/minimax_h3_video_vae_fp16.safetensors`, `vae/minimax_h3_audio_vae_fp32.safetensors` | `models/vae/Minimax/` |
| **SAM 3.1 (маски головы и рук)** | [`Comfy-Org/sam3.1`](https://huggingface.co/Comfy-Org/sam3.1) | `checkpoints/sam3.1_multiplex_fp16.safetensors` | `models/checkpoints/` |
| **YOLOv8 Face Detector** | [`Bingsu/adetailer`](https://huggingface.co/Bingsu/adetailer) | `face_yolov8m.pt` | `models/ultralytics/bbox/` |
| **68 лицевых ориентиров *(опц.)*** | [`public-data/insightface`](https://huggingface.co/public-data/insightface) | `models/buffalo_l/1k3d68.onnx` | `models/insightface/models/buffalo_l/` |
| **BiSeNet парсер губ *(опц.)*** | [`facexlib v0.2.0`](https://github.com/xinntao/facexlib/releases/download/v0.2.0/parsing_bisenet.pth) | `parsing_bisenet.pth` | `models/face_parsing/` |

### Готовый скрипт автоматической загрузки моделей (PowerShell)

**Шаг А — Базовые модели для аудио-замены (~28 ГБ, обязательны):**

```powershell
@'
from huggingface_hub import hf_hub_download, snapshot_download

revision = "a080194b4b525a4b49efdd6c3d78a11fef75e179"
for filename, folder in {
    "drama3-t8-w4a8.safetensors": "models/diffusion_models",
    "drama3-text-head.safetensors": "models/diffusion_models",
    "drama3-line-head.safetensors": "models/diffusion_models",
    "drama3-codec.safetensors": "models/vae",
}.items():
    hf_hub_download("t8star/Drama-3-Comfy", filename=filename, revision=revision, local_dir=folder)

snapshot_download(
    "ai-sage/GigaAM-v4",
    revision="9fe3ebf50c9e0cce5eed60d546938632238b6a96",
    local_dir="models/asr/GigaAM-v4-rnnt",
)
'@ | & $Python -
```

**Шаг Б — Модели H3 Lip Sync, SAM3, детектор лиц и парсер губ (нужны для `workflow_infill_video.json`):**

```powershell
@'
import os, shutil, urllib.request
from pathlib import Path
from huggingface_hub import hf_hub_download

def download_exact(repo, repo_file, target_dir):
    os.makedirs(target_dir, exist_ok=True)
    cached = hf_hub_download(repo, filename=repo_file)
    dst = Path(target_dir) / Path(repo_file).name
    if not dst.exists():
        shutil.copy2(cached, dst)

download_exact("Comfy-Org/MiniMax-H3", "diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors", "models/diffusion_models/Minimax")
download_exact("Comfy-Org/MiniMax-H3", "text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", "models/text_encoders/Minimax")
download_exact("Comfy-Org/MiniMax-H3", "vae/minimax_h3_video_vae_fp16.safetensors", "models/vae/Minimax")
download_exact("Comfy-Org/MiniMax-H3", "vae/minimax_h3_audio_vae_fp32.safetensors", "models/vae/Minimax")
download_exact("Comfy-Org/sam3.1", "checkpoints/sam3.1_multiplex_fp16.safetensors", "models/checkpoints")
download_exact("Bingsu/adetailer", "face_yolov8m.pt", "models/ultralytics/bbox")

# Опционально (для авто-ремонта маски нижней части лица и проверки /м/, /б/, /п/):
download_exact("public-data/insightface", "models/buffalo_l/1k3d68.onnx", "models/insightface/models/buffalo_l")
os.makedirs("models/face_parsing", exist_ok=True)
bisenet_dst = Path("models/face_parsing/parsing_bisenet.pth")
if not bisenet_dst.exists():
    urllib.request.urlretrieve("https://github.com/xinntao/facexlib/releases/download/v0.2.0/parsing_bisenet.pth", bisenet_dst)
'@ | & $Python -
```

### Настройка Montreal Forced Aligner (MFA) для проверки русских смычных `/м/`, `/б/`, `/п/` *(опционально)*

Если установлен **MFA 3.x** (через `conda-forge` в `PATH` или через `pixi` в `%LOCALAPPDATA%/Drama3/mfa/pixi.toml`, на Linux — `~/.local/share/Drama3/mfa`), `Drama3LipSyncVideo` дополнительно проверяет реальное смыкание губ на согласных `[мбп]` по готовой звуковой дорожке:

1. Скачайте [русскую акустическую модель (`russian_mfa` v3.1.0)](https://github.com/MontrealCorpusTools/mfa-models/releases/tag/acoustic-russian_mfa-v3.1.0) и [словарь произношений (`russian_mfa` v3.1.0)](https://github.com/MontrealCorpusTools/mfa-models/releases/tag/dictionary-russian_mfa-v3.1.0).
2. Положите их под именами `russian_mfa.zip` и `russian_mfa.dict` в `%LOCALAPPDATA%\Drama3\mfa\` (путь можно переопределить переменной окружения `DRAMA3_MFA_HOME`).
3. Если MFA или `parsing_bisenet.pth` не установлены, нода не падает — просто продолжает проверку по скачкам текстуры; если нет `1k3d68.onnx`, сохраняется первый проход H3.

---

## Запуск из двух portable-установок

Если Drama 3 и H3 уже стоят у вас в двух разных portable-сборках Windows, не нужно дублировать ~40 ГБ моделей — используйте скрипт [`start_lipsync.ps1`](start_lipsync.ps1) прямо из корня этого репозитория:

```powershell
# С путями по умолчанию (E:/AI/ComfyUI-Drama3 и F:/AI/ComfyUI_art_v5_311/ComfyUI, порт 8215):
.\start_lipsync.ps1

# Со своими путями и без автооткрытия браузера:
.\start_lipsync.ps1 -DramaPortable 'E:/AI/ComfyUI-Drama3' -H3Comfy 'F:/AI/ComfyUI_art_v5_311/ComfyUI' -Port 8215 -NoBrowser
```

Скрипт генерирует временный `--extra-model-paths-config` (JSON/YAML) и запускает ComfyUI с белым списком нужных `custom_nodes` (`ComfyUI-Drama3-Word-Editor`, `ComfyUI-Drama3-T8`, `ComfyUI-H3-FaceRefine`, `ComfyUI-MiniMax-H3-LongMedia`).

### Изолированный portable-воркер для старых версий ComfyUI

Если ваш основной интерфейс ComfyUI работает на более старом ядре без поддержки новейших пакетов `Drama 3`, положите в `ComfyUI/user/drama3-portable.json` строку вида:

```json
{
  "portable_root": "E:/AI/ComfyUI-Drama3"
}
```

Тогда при загрузке расширения вместо `Drama3StereoInfillBridge` автоматически активируются `PortableDramaLoader` (`T8DramaLoader`) и `PortableDramaInfill`, перенаправляя генерацию аудио в отдельный подпроцесс `portable_worker.py`.

---

## Как пользоваться (кратко)

1. Перетащите [`workflow_infill_video.json`](workflow_infill_video.json) (с липсинком) или [`workflows/workflow_video_audio_only.json`](workflows/workflow_video_audio_only.json) (только звук) в окно ComfyUI.
2. В ноде **Source Video** загрузите видео со звуком (для H3 лучше 1 говорящий в кадре без резких склеек внутри заменяемой фразы).
3. В **Word Editor** нажмите **Transcribe** → увидите расшифровку в **Video Transcript**.
4. Введите **Find** → **Replace with** (при необходимости добавьте ещё строки через **+ Add row**) и нажмите **Find Matches**.
   - Для цельной фразы от паузы до паузы выберите `Pause to pause`; для точной замены внутри длинного монолога — `Word context` с длиной фразы `~1–3.5 с` и контекстом хотя бы `1–3 с` до/после.
   - Нажмите **Timeline**, чтобы сдвинуть белые ручки границ, прослушать исходник через **Play selection** и при необходимости поправить **Generated phrase**.
5. При использовании **Lip Sync · Output MP4 (24 fps)** проверьте нормализованные координаты центра говорящего `speaker_x` и `speaker_y` (`0..1` слева/сверху), затем нажмите синюю кнопку **Replace**.
6. Готовый MP4 и отдельная дорожка FLAC появятся в `output/Drama3_T8/`.

Подробная иллюстрированная инструкция с разбором таймлайна и защиты от повтора слов — в [`docs/usage-ru.md`](docs/usage-ru.md).

---

## Практические советы и решение проблем

### Советы для длинных видео и пакетного рендера
- **Длина вставки:** оптимально выбирать реплики длительностью `1.0–3.5 с` близкого количества слогов. На слишком коротких окнах (`< 0.6 с`) слоги могут смазываться, а длинные пробросы середины незаконченного предложения без паузы в конце иногда заставляют модель «договаривать» до конца ролика.
- **Память GPU/RAM на серии роликов (Windows, 16 ГБ VRAM / 64 ГБ RAM):** последовательная загрузка Qwen3-VL-32B, MiniMax H3, VideoVAE, Drama 3 и SAM 3.1 накапливает `PrivatePageCount` процесса ComfyUI. При прогоне нескольких H3-роликов подряд рекомендуется вызывать `POST /free` (`{"unload_models": true, "free_memory": true}`) между задачами либо перезапускать процесс раз в 1–2 тяжёлых клипа во избежание `tiled VAE OOM`.

### Частые ошибки

| Симптом | Что проверить |
| --- | --- |
| ComfyUI показывает отсутствующие ноды | Проверьте все 4 папки в `custom_nodes/` и установку `requirements.txt` + `requirements-lipsync.txt` именно в Python вашего ComfyUI; перезапустите сервер. |
| В ноде **Word Editor** нет 3 кнопок | Загрузите именно [`workflow_infill_video.json`](workflow_infill_video.json) (или [`workflows/workflow_video_audio_only.json`](workflows/workflow_video_audio_only.json)) и обновите страницу (`Ctrl+F5`). |
| Загрузчик не видит Drama 3 | Сверьте имена 4 файлов в `models/diffusion_models/` и `models/vae/`. В полях `text_head_path` / `line_head_path` путь начинается с `diffusion_models/`. |
| Ошибка `Missing <file>.safetensors in models/...` при липсинке | Проверьте подпапки `Minimax/` внутри `diffusion_models/`, `text_encoders/`, `vae/`, а также `checkpoints/sam3.1_multiplex_fp16.safetensors` и `ultralytics/bbox/face_yolov8m.pt`. |
| GigaAM сообщает о пропущенных файлах | Откройте `models/asr/GigaAM-v4-rnnt/` — внутри без лишней вложенной папки должны лежать `config.json`, `modeling_gigaam.py`, `model.safetensors` и файлы VAD. |
| Липсинк применился не на того человека в кадре | Уточните `speaker_x` и `speaker_y` (`0..1`) в ноде `Lip Sync · Output MP4 (24 fps)` точно по центру нужного лица. |
| При замене слова фраза ускорилась или обрезалась | Выберите чуть более законченную фразу (`1.2–3.5 с`), переключитесь с `Pause to pause` на `Word context` и проверьте края на **Timeline**. |

---

## Тесты для разработчиков

```powershell
# Python unit & integration tests (36+ проверок: bridge, transcript, lip-retry, audition, workflows):
& $Python -m pytest tests

# Frontend JS tests (Word Editor DOMWidget layout, timeline listeners, boundary guard):
node --test tests/test_web_frontend.mjs
```

Лицензии и первоисточники моделей и нод: [Drama 3 T8 v0.3.2](https://github.com/T8mars/Comfyui-Drama-3/tree/v0.3.2) · [Drama 3 Weights](https://huggingface.co/t8star/Drama-3-Comfy) · [GigaAM v4](https://huggingface.co/ai-sage/GigaAM-v4) · [MiniMax H3](https://huggingface.co/Comfy-Org/MiniMax-H3) · [ComfyUI-MiniMax-H3-LongMedia](https://github.com/vizart-vj/ComfyUI-MiniMax-H3-LongMedia) · [ComfyUI-H3-FaceRefine](https://github.com/Carasibana/ComfyUI-H3-FaceRefine)
