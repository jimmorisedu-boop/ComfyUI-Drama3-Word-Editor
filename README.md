# ComfyUI Drama 3 Word Editor

Один воркфлоу для замены слов в видео. GigaAM v4 расшифровывает русскую речь, вы выбираете нужные вхождения, а Drama 3 генерирует речь для выбранных интервалов. На выходе — MP4 и отдельная дорожка FLAC.

**[Скачать воркфлоу для ComfyUI](https://raw.githubusercontent.com/jimmorisedu-boop/ComfyUI-Drama3-Word-Editor/main/workflow_infill_video.json)** · **[Как пользоваться — пять шагов со скриншотами](docs/usage-ru.md)**

[Установка на Windows](#установка-на-windows) · [Модели](#модели) · [Если что-то не заработало](#если-что-то-не-заработало)

![Видеограф ComfyUI с открытым примером замены](docs/images/overview.png)

## Установка на Windows

Понадобятся рабочая установка ComfyUI, Git, FFmpeg и около 28 ГБ на модели. Проверенная конфигурация — ComfyUI 0.46.0, плагин Drama 3 T8 v0.3.2, PyTorch 2.8 с CUDA 12.8, RTX 4080 SUPER с 16 ГБ видеопамяти и 64 ГБ оперативной памяти. [Скачать ComfyUI portable](https://docs.comfy.org/installation/comfyui_portable_windows) · [Git для Windows](https://git-scm.com/downloads/win) · [Сборки FFmpeg](https://ffmpeg.org/download.html)

**Откуда выполнять команды.** В Проводнике откройте папку своей установки ComfyUI, в которой рядом лежат `main.py`, `custom_nodes` и `models`. В portable-сборке это внутренняя папка `ComfyUI`. Введите `powershell` в адресной строке Проводника и нажмите Enter. Выполняйте следующие шаги в этом окне. Все пути ниже отсчитываются от открытой папки.

### 1. Установите два расширения

Для первой установки выполните обе команды. Если официальный T8 v0.3.2 уже установлен, пропустите первую команду. Если раньше вы вручную копировали папку `drama3_audio_bridge`, перед переходом на установку через Git перенесите старую копию за пределы `custom_nodes`, чтобы ComfyUI загрузил редактор один раз.

```powershell
git clone --branch v0.3.2 --depth 1 https://github.com/T8mars/Comfyui-Drama-3.git ./custom_nodes/ComfyUI-Drama3-T8
git clone https://github.com/jimmorisedu-boop/ComfyUI-Drama3-Word-Editor.git ./custom_nodes/ComfyUI-Drama3-Word-Editor
```

ComfyUI загружает редактор прямо из клонированной папки. Там же лежит файл `workflow_infill_video.json`. Для обновления редактора выполните `git -C ./custom_nodes/ComfyUI-Drama3-Word-Editor pull --ff-only`, затем перезапустите ComfyUI.

### 2. Установите зависимости в Python вашего ComfyUI

Выберите команду для своей установки и выполните её **один раз**.

**Windows portable** — берём интерпретатор из соседней папки `python_embeded`:

```powershell
$Python = (Resolve-Path -LiteralPath '../python_embeded/python.exe').Path
```

**Обычная установка** — активируйте окружение, из которого запускаете ComfyUI, в текущем окне PowerShell:

```powershell
$Python = (Get-Command python -CommandType Application).Source
```

Установите зависимости обоих расширений. Если уже установленный T8 лежит под другим именем, укажите его каталог в первой команде.

```powershell
& $Python -m pip install -r ./custom_nodes/ComfyUI-Drama3-T8/requirements.txt
& $Python -m pip install -r ./custom_nodes/ComfyUI-Drama3-Word-Editor/requirements.txt
```

Для этого workflow достаточно GigaAM. Он выполняет распознавание на CPU. Для работы с видео добавьте в `PATH` папку сборки FFmpeg, где лежат обе программы. Откройте PowerShell заново, если меняли `PATH`, и снова задайте `$Python` командой выше.

```powershell
ffmpeg -version
ffprobe -version
```

## Модели

Для Drama 3 нужны четыре файла (около 27,2 ГБ). Для GigaAM нужен снимок модели целиком (около 492 МБ), включая код модели, токенизаторы и VAD. Ниже указаны версии, использованные при проверке. [Файлы Drama 3](https://huggingface.co/t8star/Drama-3-Comfy/tree/a080194b4b525a4b49efdd6c3d78a11fef75e179) · [Файлы GigaAM v4](https://huggingface.co/ai-sage/GigaAM-v4/tree/9fe3ebf50c9e0cce5eed60d546938632238b6a96)

| Что скачать | Куда положить в ComfyUI |
| --- | --- |
| `drama3-t8-w4a8.safetensors` | `models/diffusion_models/` |
| `drama3-text-head.safetensors` | `models/diffusion_models/` |
| `drama3-line-head.safetensors` | `models/diffusion_models/` |
| `drama3-codec.safetensors` | `models/vae/` |
| Содержимое снимка `ai-sage/GigaAM-v4` | `models/asr/GigaAM-v4-rnnt/` |

Чтобы автоматически разложить файлы по этим папкам, вставьте блок целиком в то же окно PowerShell. При ручной загрузке используйте ссылки и таблицу выше.

```powershell
@'
from huggingface_hub import hf_hub_download, snapshot_download

revision = "a080194b4b525a4b49efdd6c3d78a11fef75e179"
files = {
    "drama3-t8-w4a8.safetensors": "models/diffusion_models",
    "drama3-text-head.safetensors": "models/diffusion_models",
    "drama3-line-head.safetensors": "models/diffusion_models",
    "drama3-codec.safetensors": "models/vae",
}
for filename, folder in files.items():
    hf_hub_download("t8star/Drama-3-Comfy", filename=filename,
                    revision=revision, local_dir=folder)

snapshot_download("ai-sage/GigaAM-v4",
                  revision="9fe3ebf50c9e0cce5eed60d546938632238b6a96",
                  local_dir="models/asr/GigaAM-v4-rnnt")
'@ | & $Python -
```

Перезапустите ComfyUI и обновите страницу браузера, чтобы загрузились ноды и редактор.

## Как открыть воркфлоу

Перетащите файл [workflow_infill_video.json](workflow_infill_video.json) в окно ComfyUI. В **Source Video** загрузите свой ролик со звуком. Выберите тот же файл в **Long Video Audio Source**. В **Word Editor** нажмите **Transcribe**, укажите замену и нажмите **Find Matches**. Выберите нужное вхождение и нажмите **Replace**. Готовый MP4 и дорожка FLAC появятся в `output/Drama3_T8/`.

[Пошаговая инструкция со скриншотами — выбор повторов, редактирование фразы и работа с таймлайном](docs/usage-ru.md)

## Если что-то не заработало

| Симптом | Что проверить |
| --- | --- |
| ComfyUI показывает отсутствующие ноды | Откройте консоль запуска. Проверьте установку обоих расширений и зависимостей в Python, которым запускается ComfyUI. После установки перезапустите ComfyUI. |
| Есть ноды, но нет трёх кнопок | Откройте именно `workflow_infill_video.json` и обновите страницу браузера. |
| Загрузчик не видит Drama 3 | Сверьте имена и каталоги четырёх файлов с таблицей. В настройках загрузчика пути к двум heads начинаются с `diffusion_models/`. |
| GigaAM сообщает о пропущенных файлах | Откройте `models/asr/GigaAM-v4-rnnt/`. Внутри должны лежать, в частности, `config.json`, `modeling_gigaam.py`, `model.safetensors` и оба файла VAD. При ручной распаковке проверьте уровень вложенности. |
| В результатах поиска остался текст предыдущего видео | Выберите новый файл в обоих загрузчиках, снова нажмите **Transcribe**, затем **Find Matches**. |
| Сгенерированная фраза не прошла проверку | Прослушайте исходный интервал. Проверьте полный текст в **Edit phrase**, приблизьте границы к паузам или попробуйте другой seed. |
| Не хватает памяти | В воркфлоу кэш экспертов равен 4 ГБ, размещение — RAM. Начните с короткого ролика и одной замены. |

Версии и условия распространения зависимостей указаны в первоисточниках. [Плагин Drama 3 T8 v0.3.2](https://github.com/T8mars/Comfyui-Drama-3/tree/v0.3.2) · [Модель Drama 3](https://huggingface.co/t8star/Drama-3-Comfy) · [GigaAM v4](https://huggingface.co/ai-sage/GigaAM-v4)
