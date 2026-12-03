# ComfyUI Drama 3 Word Editor

Один воркфлоу для замены слов в видео. GigaAM v4 расшифровывает русскую речь, вы выбираете нужные вхождения, а Drama 3 генерирует речь для выбранных интервалов. На выходе — MP4 и отдельная дорожка FLAC.

**[Скачать воркфлоу для ComfyUI](workflow_infill_video.json)** · **[Как пользоваться — пять шагов со скриншотами](docs/usage-ru.md)**

[Установка на Windows](#установка-на-windows) · [Модели](#модели) · [Если что-то не заработало](#если-что-то-не-заработало)

![Видеограф ComfyUI с открытым примером замены](docs/images/overview.png)

## Установка на Windows

Понадобятся рабочая установка ComfyUI, Git, FFmpeg и около 28 ГБ на модели аудиоредактора и отдельный комплект моделей H3 для видео. Проверенная конфигурация — ComfyUI 0.46.0, плагин Drama 3 T8 v0.3.2, PyTorch 2.8 с CUDA 12.8, RTX 4080 SUPER с 16 ГБ видеопамяти и 64 ГБ оперативной памяти. [Скачать ComfyUI portable](https://docs.comfy.org/installation/comfyui_portable_windows) · [Git для Windows](https://git-scm.com/downloads/win) · [Сборки FFmpeg](https://ffmpeg.org/download.html)

**Откуда выполнять команды.** В Проводнике откройте папку своей установки ComfyUI, в которой рядом лежат `main.py`, `custom_nodes` и `models`. В portable-сборке это внутренняя папка `ComfyUI`. Введите `powershell` в адресной строке Проводника и нажмите Enter. Выполняйте следующие шаги в этом окне. Все пути ниже отсчитываются от открытой папки.

### 1. Установите аудиоредактор и Drama 3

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

GigaAM выполняет распознавание на CPU. Для работы с видео добавьте в `PATH` папку сборки FFmpeg, где лежат обе программы. Откройте PowerShell заново, если меняли `PATH`, и снова задайте `$Python` командой выше.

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

## Липсинк H3

Для рендера MP4 в той же установке ComfyUI должны работать узлы MiniMax H3, SAM3, H3 FaceRefine и MiniMax H3 LongMedia из графа `H3_Lips_Auto_SyncFix.json`. Файлы уже настроенной установки можно подключить через `extra_model_paths.yaml`. [H3 FaceRefine](https://github.com/Carasibana/ComfyUI-H3-FaceRefine) · [MiniMax H3 LongMedia](https://github.com/vizart-vj/ComfyUI-MiniMax-H3-LongMedia)

| Каталог в `models/` | Файлы из исходного графа H3 |
| --- | --- |
| `diffusion_models/Minimax/` | `minimax_h3_ref2va_pruned_int8_convrot.safetensors` |
| `text_encoders/Minimax/` | `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` |
| `vae/Minimax/` | `minimax_h3_video_vae_fp16.safetensors`, `minimax_h3_audio_vae_fp32.safetensors` |
| `checkpoints/` | `sam3.1_multiplex_fp16.safetensors` |
| `ultralytics/bbox/` | `face_yolov8m.pt` |

Если Drama 3 и H3 установлены в двух Windows portable-сборках, редактор можно запустить прямо из этой папки. Скрипт подключает существующие ноды и модели к Python сборки Drama 3. Для путей по умолчанию достаточно команды `.\start_lipsync.ps1`. Для других каталогов укажите оба пути:

```powershell
.\start_lipsync.ps1 -DramaPortable 'E:/AI/ComfyUI-Drama3' -H3Comfy 'F:/AI/ComfyUI_art_v5_311/ComfyUI'
```

Нода **Lip Sync · Output MP4 (24 fps)** переводит видео в постоянные 24 кадра/с до трекинга лица. Она выбирает кадры по времени без смешивания. H3 обрабатывает лицо и сохраняет MP4 на этой же сетке. Звук сохраняет исходный темп. В этой ноде координаты **speaker_x** и **speaker_y** задают положение нужного лица в начале фрагмента. Значения от 0 до 1 отсчитываются слева и сверху. Оставьте **preserve_duration** включённым. H3 получает звук из готовой склейки, включая паузы и стыки. Параметр **Latent transition (s)** задаёт длительность входа и выхода внутри вставки. По умолчанию это 0,25 с с каждой стороны. Для короткой реплики переход автоматически сокращается. На границах H3 плавно смешивает латенты исходного лица и новой артикуляции до декодирования. За пределами вставок выбранные при переводе в 24 кадра/с кадры сохраняются без потерь. Это увеличивает размер MP4.

Перед генерацией нода проверяет, накрывает ли маска губы выбранного человека. Если маска ушла на волосы или щёки, нода восстанавливает её по контуру нижней челюсти, носа и губ. Эта область используется и при генерации, и при вклейке. Маска перекрывающих лицо объектов продолжает действовать.

**Auto retry lip glitches** включён по умолчанию. После первого рендера нода проверяет скачки текстуры и смыкания губ на русских /м/, /б/ и /п/. Montreal Forced Aligner выравнивает текст с **готовой звуковой дорожкой**. Для старых манифестов и длинных записей GigaAM распознаёт дорожку с контекстом вокруг вставки. В проверку входят согласные внутри слов и мягкие варианты. Окно измерения включает кадр перед согласным и ограничено границами вставки.

Нода измеряет просвет между внутренними краями губ на итоговом изображении. Порог смыкания составляет 2,5% ширины рта. Если парсер соединяет губы, а лицевые ориентиры всё ещё показывают открытый рот, дополнительная проверка измеряет ширину тёмной полосы между губами. Если просвет во всех кадрах окна составляет хотя бы 6%, нода отмечает пропуск. При промежуточном результате или недостатке данных она записывает неопределённый статус. При пропуске или скачке текстуры нода один раз перегенерирует фразу со сдвигом окна H3. Для пропущенного согласного входная поза текущего кадра подсказывает модели смыкание. Изображение проходит обычную генерацию и вклейку. Нода оценивает оба готовых прохода и выбирает фразу целиком. В консоли видны слово, время, покадровый просвет и выбор дубля. Если единственный повод для повтора — пропущенный согласный, принять повтор можно только после подтверждённого смыкания.

Для проверки нужны `models/insightface/models/buffalo_l/1k3d68.onnx`, `models/face_parsing/parsing_bisenet.pth` и Python-пакет `facexlib`. Установите MFA 3.x через conda-forge. Нода находит `mfa` в PATH или запускает готовое окружение Pixi из `%LOCALAPPDATA%/Drama3/mfa/pixi.toml`. Для Linux по умолчанию используется `~/.local/share/Drama3/mfa`. Разместите в этом каталоге [русскую акустическую модель](https://github.com/MontrealCorpusTools/mfa-models/releases/tag/acoustic-russian_mfa-v3.1.0) и [словарь](https://github.com/MontrealCorpusTools/mfa-models/releases/tag/dictionary-russian_mfa-v3.1.0) под именами `russian_mfa.zip` и `russian_mfa.dict`. Путь переопределяется через `DRAMA3_MFA_HOME`. При отсутствии MFA или парсера губ продолжается обычная проверка текстуры. При отсутствии модели ориентиров сохраняется первый проход.

## Как открыть воркфлоу

Перетащите файл [workflow_infill_video.json](workflow_infill_video.json) в окно ComfyUI. В **Source Video** загрузите свой ролик со звуком. В **Word Editor** нажмите **Transcribe**, укажите замену и нажмите **Find Matches**. Выберите нужное вхождение и нажмите **Replace**. Готовый MP4 и дорожка FLAC появятся в `output/Drama3_T8/`.

[Пошаговая инструкция со скриншотами — выбор повторов, редактирование фразы и работа с таймлайном](docs/usage-ru.md)

## Если что-то не заработало

| Симптом | Что проверить |
| --- | --- |
| ComfyUI показывает отсутствующие ноды | Откройте консоль запуска. Проверьте установку расширений и зависимостей в Python, которым запускается ComfyUI. После установки перезапустите ComfyUI. |
| Есть ноды, но нет трёх кнопок | Откройте именно `workflow_infill_video.json` и обновите страницу браузера. |
| Загрузчик не видит Drama 3 | Сверьте имена и каталоги четырёх файлов с таблицей. В настройках загрузчика пути к двум heads начинаются с `diffusion_models/`. |
| GigaAM сообщает о пропущенных файлах | Откройте `models/asr/GigaAM-v4-rnnt/`. Внутри должны лежать, в частности, `config.json`, `modeling_gigaam.py`, `model.safetensors` и оба файла VAD. При ручной распаковке проверьте уровень вложенности. |
| В результатах поиска остался текст предыдущего видео | Выберите новый файл в **Source Video**, снова нажмите **Transcribe**, затем **Find Matches**. |
| Сгенерированная фраза не прошла проверку | Прослушайте исходный интервал. Проверьте полный текст в **Edit phrase**, приблизьте границы к паузам или попробуйте другой seed. |
| Не хватает памяти | В воркфлоу кэш экспертов равен 4 ГБ, размещение — RAM. Начните с короткого ролика и одной замены. |

Версии и условия распространения зависимостей указаны в первоисточниках. [Плагин Drama 3 T8 v0.3.2](https://github.com/T8mars/Comfyui-Drama-3/tree/v0.3.2) · [Модель Drama 3](https://huggingface.co/t8star/Drama-3-Comfy) · [GigaAM v4](https://huggingface.co/ai-sage/GigaAM-v4)
