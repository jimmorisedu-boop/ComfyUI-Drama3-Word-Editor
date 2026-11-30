# ComfyUI Drama 3 Word Editor

Локальный редактор речи в видео и WAV. GigaAM v4 расшифровывает русскую речь и находит границы слов. Вы выбираете, какие вхождения заменить, а Drama 3 генерирует речь для выбранных интервалов. Видеограф сохраняет готовый MP4 и отдельную дорожку FLAC.

**[Как пользоваться воркфлоу — пять шагов со скриншотами](docs/usage-ru.md)**

[Установка на Windows](#установка-на-windows) · [Модели](#модели) · [Первая замена в видео](#первая-замена-в-видео) · [Таймлайн](#таймлайн) · [Редактирование WAV](#редактирование-wav)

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

ComfyUI загружает редактор прямо из клонированной папки. Там же лежат готовые workflow. Для обновления редактора выполните `git -C ./custom_nodes/ComfyUI-Drama3-Word-Editor pull --ff-only`, затем перезапустите ComfyUI.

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

## Первая замена в видео

1. Перетащите в окно ComfyUI [workflow_infill_video.json](workflow_infill_video.json) из папки редактора. В **Source Video** загрузите своё видео со звуком. В **Long Video Audio Source** выберите тот же файл из списка. Для длинного видео включите **Use Audio-Only Decoding**, чтобы при получении звука обходиться без распаковки всех кадров.
2. В **Word Editor** нажмите **Transcribe**. Дождитесь текста в **Video Transcript**. В **Find** вставьте слово именно так, как его распознал GigaAM. В **Replace with** введите, что должно прозвучать.
3. Нажмите **Find Matches**. Раскройте число в **Matches**, чтобы увидеть время и соседние слова. При одном совпадении оставьте **Auto**. При нескольких выберите **All matches** для всех или **Choose…** и отметьте нужные. Кнопка **+ Add row** добавляет ещё одну замену.
4. Нажмите **Replace**. Готовый MP4 и FLAC появятся в `output/Drama3_T8/` вашей установки ComfyUI. Прослушайте результат в месте склейки.

![Строки поиска и три кнопки редактора](docs/images/editor.png)

На примере со скриншота GigaAM услышал «Каковая». Чтобы получить «Какая твоя профессия?», укажите `Каковая` в **Find** и `Какая` в **Replace with**. В своём видео ориентируйтесь на собственный транскрипт. [Пример заполненного графа](examples/cook-video-workflow.json)

## Таймлайн

После **Find Matches** нажмите **Timeline**. Под звуковой волной видны распознанные слова, а внизу, на дорожке **Edit intervals**, — цветные интервалы замен. Если дорожка пустая, вернитесь в редактор, заполните строку и выполните поиск.

![Выбран интервал фразы с 2,15 до 4,49 секунды на дорожке Edit intervals](docs/images/timeline.png)

- Щёлкните **цветной блок внизу**. По его краям появятся белые ручки. Потяните левую ручку для изменения начала, правую — для изменения конца. Точные значения можно ввести в **Start** и **End**.
- **Play selection** проигрывает выделенный кусок исходной дорожки. **Reset to auto** возвращает рассчитанные границы.
- **Edit phrase** открывает поле **Generated phrase** для выбранного интервала. Введите всю реплику, которая должна прозвучать между границами, включая нужные соседние слова.
- **Edit scope → Word context** захватывает соседние слова. **Pause to pause** ищет границы по паузам. **Target duration** подсказывает модели длину вставки. Темп и ударения оценивайте по готовому звуку.

![Поле Generated phrase для правки всей реплики](docs/images/phrase.png)

Если вставка заканчивается словом «повар», а сразу за правой границей в оригинале тоже звучит «повар», кнопка **Replace** предложит расширить интервал. **Extend to…** захватит исходное слово, **Keep range** сохранит вашу границу, **Cancel** вернёт к редактированию. Проверка ручной границы срабатывает при запуске из **Word Editor**.

![Выбор правой границы при возможном повторе слова](docs/images/guard.png)

## Редактирование WAV

Перетащите [workflow_infill.json](workflow_infill.json) в ComfyUI. Это простой граф для одной замены. Выберите запись в узле **Исходный WAV**, заполните поля в узле **Какое слово заменить**, затем нажмите обычную кнопку запуска графа. Для повторяющегося слова `first` выбирает первое вхождение, `last` — последнее. Расшифровку покажет **Что распознал GigaAM**, результат сохранится в FLAC.

Вставка генерируется в моно. Для стереодорожки мост копирует вставку в оба канала. При склейке он использует исходные отсчёты звука вне редактируемого участка. Кодирование итогового MP4 — отдельный этап.

## Файлы для API

Для API используйте [видеограф](workflow_infill_video_api.json), [WAV-граф](workflow_infill_real_audio_api.json) или [заполненный пример](examples/cook-video-api.json). Загрузите свой файл в `input/` ComfyUI и задайте его имя во входе загрузчика. В видеографе укажите одно и то же имя в `LoadVideo.inputs.file` и `LoadAudio.inputs.audio`. Основной видеошаблон открывается в режиме расшифровки. Для генерации в узле `Drama3ReplaceTranscriptWord` задайте `mode` равным `Заменить` и заполните `replacements_json` строкой JSON с правилами. Отправьте граф как значение поля `prompt` в теле запроса `POST /prompt`. Файлы в `examples/` содержат настройки для конкретного диалога. Исходное видео скачавший выбирает сам.

## Если что-то не заработало

| Симптом | Что проверить |
| --- | --- |
| ComfyUI показывает отсутствующие ноды | Откройте консоль запуска. Проверьте установку обоих расширений и зависимостей в Python, которым запускается ComfyUI. После установки перезапустите ComfyUI. |
| Есть ноды, но нет трёх кнопок | Откройте именно `workflow_infill_video.json` и обновите страницу браузера. |
| Загрузчик не видит Drama 3 | Сверьте имена и каталоги четырёх файлов с таблицей. В настройках загрузчика пути к двум heads начинаются с `diffusion_models/`. |
| GigaAM сообщает о пропущенных файлах | Откройте `models/asr/GigaAM-v4-rnnt/`. Внутри должны лежать, в частности, `config.json`, `modeling_gigaam.py`, `model.safetensors` и оба файла VAD. При ручной распаковке проверьте уровень вложенности. |
| В результатах поиска остался текст предыдущего видео | Выберите новый файл в обоих загрузчиках, снова нажмите **Transcribe**, затем **Find Matches**. |
| Сгенерированная фраза не прошла проверку | Прослушайте исходный интервал. Проверьте полный текст в **Edit phrase**, приблизьте границы к паузам или попробуйте другой seed. |
| Не хватает памяти | В комплектных графах кэш экспертов равен 4 ГБ, размещение — RAM. Начните с короткого ролика и одной замены. |

Версии и условия распространения зависимостей указаны в первоисточниках. [Плагин Drama 3 T8 v0.3.2](https://github.com/T8mars/Comfyui-Drama-3/tree/v0.3.2) · [Модель Drama 3](https://huggingface.co/t8star/Drama-3-Comfy) · [GigaAM v4](https://huggingface.co/ai-sage/GigaAM-v4)
