# ComfyUI Drama 3 T8 Audio and Video Word Editor

Публичная staging-сборка для точечной замены слов и коротких фраз в реальной
дорожке WAV или в аудиодорожке видео. Генерацию выполняет Drama-3 T8, а
локальную расшифровку и границы слов даёт GigaAM-v4 RNN-T. Исходные модели и
полная установка ComfyUI в этот репозиторий не входят.

Сборка проверена с ComfyUI 0.46, официальным плагином
[T8mars/Comfyui-Drama-3 v0.3.2](https://github.com/T8mars/Comfyui-Drama-3/tree/v0.3.2),
Python среды ComfyUI, PyTorch 2.8 с CUDA 12.8, RTX 4080 SUPER 16 GB и 64 GB
оперативной памяти. Это рабочий ориентир, а не универсальное требование по
VRAM. Для уже установленного PyTorch 2.8 с CUDA 12.8 обновление не требуется.

![Обзор видеографа, редактора слов и выхода MP4](docs/images/overview.png)

## Что делает мост

Официальный узел T8 `T8DramaInfill` принимает типизированный `Session` с
генерированным take. Узел `Drama3StereoInfillBridge` из этого репозитория
принимает обычный ComfyUI `AUDIO` и вставляет только сгенерированную середину
в исходную запись.

- Для условия модели берётся моно-смесь и временно приводится к нативным
  44,1 kHz. Выход возвращается к частоте исходника.
- Префикс и суффикс вне выбранного интервала копируются из исходных samples.
  Для FLAC это позволяет сохранить незатронутую часть PCM без повторного
  кодирования.
- Сгенерированная речь монофоническая и при стерео-источнике зеркалится в
  оба канала. Незатронутые каналы не пересоздаются.
- `Target duration` передаёт модели подсказку по длительности. Это не обещание
  естественного темпа или точного совпадения.
- Контекст для фраз ограничен. Для длинной записи не строится один
  неограниченный FIM-промпт.

Если проверка GigaAM не распознала сгенерированный take или не смогла
однозначно определить его границы, запуск может завершиться ошибкой даже при
исправных моделях. В таком случае сократите интервал, уточните фразу или
попробуйте другой seed.

## Содержимое репозитория

| Файл | Назначение |
| --- | --- |
| [`workflow_infill.json`](workflow_infill.json) | Готовый canvas для WAV с локальной расшифровкой, редактором и FLAC |
| [`workflow_infill_real_audio.json`](workflow_infill_real_audio.json) | Явная копия WAV-графа с теми же соединениями |
| [`workflow_infill_real_audio_api.json`](workflow_infill_real_audio_api.json) | API-форма WAV-графа без canvas-метаданных |
| [`workflow_infill_video.json`](workflow_infill_video.json) | Готовый canvas для замены аудио в видео и сохранения MP4 |
| [`workflow_infill_video_api.json`](workflow_infill_video_api.json) | API-форма видеографа |
| [`examples/cook-video-workflow.json`](examples/cook-video-workflow.json) | Демонстрация с несколькими строками и ручными интервалами |
| [`examples/cook-video-api.json`](examples/cook-video-api.json) | API-вариант демонстрации |
| `custom_nodes/drama3_audio_bridge/` | Мост, GigaAM-узлы, временная шкала и web-редактор |
| `docs/images/` | Скриншоты интерфейса из проверенного видеографа |

В demo workflow сохранены имена файлов из тестового примера. Перед запуском
выберите собственный файл в `Source Video` и не рассчитывайте на наличие
демонстрационного видео в каталоге `input`.

## Установка в существующий ComfyUI на Windows

Если ComfyUI ещё не установлен, начните с [официального репозитория
ComfyUI](https://github.com/Comfy-Org/ComfyUI) и его [Windows portable
инструкции](https://docs.comfy.org/installation/comfyui_portable_windows).
Ниже описана установка в уже распакованный portable-пакет или в обычное
активированное venv.

Ниже используется `<ComfyUI>` как каталог, в котором лежат `models`, `input`,
`output` и `custom_nodes`. `<Stage>` обозначает локальную копию этого
репозитория. Подставьте свои каталоги без добавления абсолютных путей в
workflow.

### 1. Установить официальный T8-плагин

Клонируйте официальный проект в каталог `custom_nodes` самого ComfyUI. Сам
staging-репозиторий скачайте отдельно, затем скопируйте из него только мост.
Пример ниже использует нейтральный каталог `D:\AI`, а не путь конкретного
оператора.

```powershell
$ComfyRoot = 'D:\AI\ComfyUI-Drama3\ComfyUI'
$StageRoot = 'D:\AI\ComfyUI-Drama3\ComfyUI-Drama3-Word-Editor'
git clone 'https://github.com/jimmorisedu-boop/ComfyUI-Drama3-Word-Editor.git' $StageRoot
git clone --branch v0.3.2 --depth 1 'https://github.com/T8mars/Comfyui-Drama-3.git' "$ComfyRoot/custom_nodes/ComfyUI-Drama3-T8"
Copy-Item "$StageRoot/custom_nodes/drama3_audio_bridge" "$ComfyRoot/custom_nodes/drama3_audio_bridge" -Recurse -Force
```

Папка должна заканчиваться на `custom_nodes/ComfyUI-Drama3-T8` и содержать
`__init__.py`, `drama3_t8/`, `requirements.txt` и `pyproject.toml`.

Этот публичный репозиторий является staging-обёрткой. Не клонируйте его
корень непосредственно в `custom_nodes`, иначе ComfyUI не найдёт узлы.

Перезапустите ComfyUI после копирования. Если узлы уже были загружены,
перезапуск процесса надёжнее, чем повторное обновление страницы.

### 2. Установить Python-зависимости

Команды выполняйте Python из той же среды, которой запускается ComfyUI. Для
portable-сборки это `python_embeded\python.exe` внутри portable-пакета.

```powershell
$ComfyRoot = 'D:\AI\ComfyUI-Drama3\ComfyUI'
$Python = 'D:\AI\ComfyUI-Drama3\python_embeded\python.exe'
Push-Location $ComfyRoot
& $Python -m pip install -r custom_nodes/ComfyUI-Drama3-T8/requirements.txt
& $Python -m pip install -r custom_nodes/drama3_audio_bridge/requirements.txt
Pop-Location
```

Для обычного venv активируйте его и используйте `python` из этого окружения.

```powershell
Set-Location 'D:\AI\ComfyUI-Drama3\ComfyUI'
.\.venv\Scripts\Activate.ps1
$Python = (Get-Command python).Source
& $Python -m pip install -r custom_nodes/ComfyUI-Drama3-T8/requirements.txt
& $Python -m pip install -r custom_nodes/drama3_audio_bridge/requirements.txt
```

Мост фиксирует совместимый стек `transformers==4.57.1`,
`tokenizers==0.22.2`, `huggingface-hub==0.36.2`, а также использует
`sentencepiece`, `omegaconf`, `soundfile`, `numpy`, `scipy` и `tqdm`.
Пакеты Torch и torchaudio должны приходить из среды ComfyUI и не требуют
обновления, если там уже установлен проверенный PyTorch 2.8 с CUDA 12.8.

`install.py` официального плагина устанавливает отдельный native runtime
R2T2. Этот workflow использует GigaAM для ASR и не требует R2T2. Запускайте
`install.py` только если отдельно включаете R2T2-возможности и следуете
инструкции upstream.

### 3. Установить FFmpeg

Установите сборку FFmpeg для Windows и добавьте в `PATH` каталог, в котором
находятся `ffmpeg.exe` и `ffprobe.exe`. Официальная страница загрузок
находится на [ffmpeg.org/download.html](https://ffmpeg.org/download.html).

Проверьте из той же консоли, из которой запускаете ComfyUI:

```powershell
ffmpeg -version
ffprobe -version
```

`ffmpeg` нужен для подгонки сгенерированного фрагмента и для аудио в
видеографе. `ffprobe` полезен для диагностики контейнера и потоков. Фильтр
`rubberband` необязателен, но улучшает подгонку длительности с сохранением
высоты тона. Если фильтра нет, мост использует штатный `atempo`.

```powershell
ffmpeg -hide_banner -filters | Select-String rubberband
```

### 4. Скачать Drama-3 T8

Используйте конвертированный репозиторий
[`t8star/Drama-3-Comfy`](https://huggingface.co/t8star/Drama-3-Comfy/tree/a080194b4b525a4b49efdd6c3d78a11fef75e179)
на ревизии `a080194b4b525a4b49efdd6c3d78a11fef75e179`. Для этого графа нужны
четыре файла.

| Файл | Куда положить относительно `<ComfyUI>` |
| --- | --- |
| `drama3-t8-w4a8.safetensors` | `models/diffusion_models/` |
| `drama3-text-head.safetensors` | `models/diffusion_models/` |
| `drama3-line-head.safetensors` | `models/diffusion_models/` |
| `drama3-codec.safetensors` | `models/vae/` |

Ориентировочный объём этих четырёх файлов около 27,2 GB. Скачивайте их через
`huggingface_hub`, чтобы не потерять большие файлы при частично оборванной
загрузке. Используйте `$ComfyRoot` и `$Python` из раздела зависимостей. Если
открыли новую PowerShell, задайте их снова. Для venv задайте
`$Python = (Get-Command python).Source` после активации.

```powershell
Set-Location $ComfyRoot
& $Python -c "from huggingface_hub import hf_hub_download; from pathlib import Path; r='a080194b4b525a4b49efdd6c3d78a11fef75e179'; root=Path.cwd(); [hf_hub_download(repo_id='t8star/Drama-3-Comfy', revision=r, filename=n, local_dir=str(root/'models'/'diffusion_models')) for n in ['drama3-t8-w4a8.safetensors','drama3-text-head.safetensors','drama3-line-head.safetensors']]; hf_hub_download(repo_id='t8star/Drama-3-Comfy', revision=r, filename='drama3-codec.safetensors', local_dir=str(root/'models'/'vae'))"
```

В узле `Drama 3 Model` оставьте `drama3-t8-w4a8.safetensors`,
`drama3-codec.safetensors` и относительные пути heads из workflow. Не
переименовывайте файлы без одновременного изменения полей загрузчика.

### 5. Скачать GigaAM-v4 RNN-T

Папка ASR должна называться ровно
`models/asr/GigaAM-v4-rnnt`. Используется ревизия
`9fe3ebf50c9e0cce5eed60d546938632238b6a96` репозитория
[`ai-sage/GigaAM-v4`](https://huggingface.co/ai-sage/GigaAM-v4/tree/9fe3ebf50c9e0cce5eed60d546938632238b6a96).
Нужны семь runtime-файлов из snapshot, включая VAD. Сохраняйте также
поставляемый `LICENSE` и возможный `README`.

```powershell
Set-Location $ComfyRoot
& $Python -c "from huggingface_hub import snapshot_download; from pathlib import Path; snapshot_download(repo_id='ai-sage/GigaAM-v4', revision='9fe3ebf50c9e0cce5eed60d546938632238b6a96', local_dir=str(Path.cwd()/'models'/'asr'/'GigaAM-v4-rnnt'))"
```

В каталоге после загрузки должны быть:

```text
config.json
e2e_tokenizer.model
raw_tokenizer.model
model.safetensors
modeling_gigaam.py
vad_config.json
vad.safetensors
LICENSE
```

Объём GigaAM вместе с VAD около 492 MB. Узел загружает модель локально и
принудительно использует CPU. Интернет или токены Hugging Face во время
работы ComfyUI не нужны.

## Открытие workflow

1. Запустите ComfyUI и откройте canvas через `Load` или перетащите JSON в
   окно.
2. Для WAV используйте [`workflow_infill.json`](workflow_infill.json).
   Загрузите WAV через узел `Исходный WAV` и проверьте выбранную модель.
3. Для видео используйте [`workflow_infill_video.json`](workflow_infill_video.json).
   Выберите файл в `Source Video`. Этот граф сохраняет изображение native
   узлами ComfyUI и заменяет только аудио.
4. В API-клиенте отправляйте соответствующий JSON из файлов с суффиксом
   `_api` в стандартный endpoint `/prompt` ComfyUI. Canvas-метаданные в API
   вариантах не нужны.

![Редактор слов внутри видеографа](docs/images/editor.png)

На скриншоте показаны строки `Find`, `Replace with`, `Apply to` и `Matches`,
а также три действия редактора. После выбора нового файла сначала выполняйте
`Transcribe`, затем `Find Matches`.

## Рабочий процесс для WAV

### Расшифровка

Откройте узел `GigaAM-v4 · Local transcription` или нажмите `Transcribe` в
редакторе. Расшифровка, слова и временные границы передаются в
`Drama3ReplaceTranscriptWord`. Для длинных файлов GigaAM сегментирует речь,
а план замены сохраняет локальный контекст выбранного слова.

### Поиск

Добавьте строку в `Word Editor`. В `Find` лучше вставить написание прямо из
`Video Transcript`, включая нужную фразу. В `Replace with` введите новую
фразу, затем нажмите `Find Matches`. В блоке статуса появятся номер вхождения,
секунды и несколько соседних слов.

![Найденная фраза и поле Generated phrase](docs/images/phrase.png)

Если транскрипт или строка изменились, старые границы считаются устаревшими.
Снова нажмите `Find Matches` перед `Replace`.

### Выбор повторов

В `Apply to` доступны автоматический выбор, все вхождения и ручной выбор.
Можно оставить одно найденное вхождение, выбрать `All matches` или нажать
`Choose` и отметить конкретные номера. В простом WAV-графе старое поле
`occurrence` оставляет выбор `first` или `last`, причём по умолчанию берётся
последнее вхождение.

### Замена и сохранение

Нажмите `Replace`. Редактор собирает единый непересекающийся план, а мост
генерирует только выбранные интервалы. Узел `SaveAudio` сохраняет результат в
FLAC под каталогом `output`, используя заданный `filename_prefix`.

Для повторяемого теста оставьте seed из workflow. Для другого варианта
измените seed и пересоздайте задачу. Прослушайте исходник и результат перед
публикацией, даже если все проверки прошли.

## Рабочий процесс для видео

Основной видеограф использует native-ноды ComfyUI 0.46
`LoadVideo`, `GetVideoComponents`, `ConcatenateVideo` и `SaveVideo`. Ноды
моста `Drama3ExtractVideoAudio` и `Drama3SaveVideoWithAudio` существуют для
отдельных графов, но в проверенном workflow не заменяют native video nodes.

1. В `Source Video` выберите исходный файл. Не применяйте к нему trim или
   crop до узлов моста.
2. `GetVideoComponents` передаёт исходную аудиодорожку в GigaAM.
3. Для длинного ролика выберите тот же файл в `Long Video Audio Source` и
   включите `Use Audio-Only Decoding`. Это уменьшает расход памяти на декодер
   кадров, но сам звук и ASR всё равно требуют RAM.
4. Нажмите `Transcribe`, проверьте `Video Transcript`, затем заполните строки
   и нажмите `Find Matches`.
5. Отметьте нужные повторы и нажмите `Replace`. Узел собирает новую аудио-
   дорожку, `ConcatenateVideo` возвращает её к исходному видео, а `SaveVideo`
   пишет MP4.

![Временная шкала с waveform, исходными словами и интервалами](docs/images/timeline.png)

Если native `LoadVideo` сообщает, что поток не file-backed или обрезан,
выберите исходный необрезанный файл заново. Интервалы редактирования должны
лежать внутри исходной временной шкалы.

## Интерфейс редактора

### Три действия

- `Transcribe` запускает локальный GigaAM и обновляет текст, слова и
  waveform.
- `Find Matches` заново находит каждую строку, показывает секунды и контекст.
  Это действие нужно повторить после смены исходного файла, текста или
  выбора вхождения.
- `Replace` проверяет строки, строит план и запускает Drama-3. Если найдены
  пересекающиеся или устаревшие интервалы, задача блокируется до обновления
  поиска.

### Строки

`Find` принимает слово или фразу из исходного транскрипта. `Replace with`
принимает новую фразу. `Apply to` выбирает область применения. `Matches`
показывает число и открывает список временных совпадений. Кнопка `×` удаляет
строку, `Add row` добавляет следующую.

![Строки редактора без результатов поиска](docs/images/editor.png)

### Область редактирования

`Word context` строит локальный контекст вокруг слов. `Pause to pause`
пытается использовать измеренный тихий участок от паузы до паузы. Пауза
ограничена, чтобы длинная запись не превратилась в неограниченный промпт.
Если точные границы паузы недоступны, редактор сообщает о fallback к
контексту слова.

`Target duration` передаёт выбранную длительность как подсказку модели. Даже
при включённой опции естественность темпа нужно проверять на слух.

### Timeline

Кнопка `Timeline` открывает выбранное совпадение. Нажмите цветной блок,
перетащите белые ручки и используйте `Play selection` для проверки исходника.
Поля `Start` и `End` принимают секунды. `Reset to auto` возвращает границы,
найденные GigaAM.

![Timeline с выбранным интервалом и белыми ручками](docs/images/timeline.png)

`Edit phrase` открывает поле Generated phrase. После ручной правки мост
проверяет именно введённую фразу в выбранном интервале. После любой такой
правки снова просмотрите статус строки и только затем нажимайте `Replace`.

### Повторяющееся слово

Если новая фраза может захватить следующее повторение, редактор показывает
защитное окно. Можно расширить интервал, оставить текущие границы или
отменить действие.

![Защита от захвата следующего повтора](docs/images/guard.png)

Эта защита вызывается только кнопкой `Replace` в интерфейсе Word Editor. Она
не является глобальным предохранителем для произвольного запуска очереди
ComfyUI. Перед общей кнопкой `Queue` всегда просматривайте строки и план.

## Длительные видео и память

Модель Drama-3 и кэш экспертов требуют много диска, RAM и VRAM. В готовых
workflow выставлены консервативные значения `expert_cache_gb=4`,
`expert_placement=ram`, `gdn_backend=torch`, `moe_backend=auto` и выключенный
CUDA Graph. Их можно менять после проверки на своей машине, но эти значения
не являются гарантией запуска на любой видеокарте.

Для длинных видео включайте `Use Audio-Only Decoding`, оставляйте контекст
замен локальным и не собирайте весь ролик в ручной `target_transcript`.
Памяти всё равно может не хватить, если одновременно загружены большая
модель, кэш экспертов и несколько декодированных дорожек.

## Ограничения, о которых стоит помнить

- ASR работает локально на CPU. Ошибки GigaAM в словах или границах требуют
  ручной правки текста и временной шкалы.
- Не каждый сгенерированный take проходит проверку повторной расшифровкой.
  Ошибка проверки не означает, что повреждены исходные модели.
- Модель работает с моно-сгенерированной речью. Стерео создаётся зеркальным
  upmix только для вставленного участка.
- `Target duration` является подсказкой, а не жёстким контрактом темпа.
- Контекст для фраз ограничен. Очень длинная фраза может не поместиться в
  `max_frames` или потребовать более короткого интервала.
- Успешное выполнение не заменяет прослушивание. Проверяйте шумы на стыках,
  темп, ударение и совпадение с изображением.

## Диагностика

### Узел не появился

Убедитесь, что официальный плагин лежит в
`ComfyUI/custom_nodes/ComfyUI-Drama3-T8`, а мост в
`ComfyUI/custom_nodes/drama3_audio_bridge`. Перезапустите ComfyUI и проверьте
консоль загрузки. Не помещайте staging-репозиторий целиком в `custom_nodes`.

### Не найдена модель

Проверьте четыре имени Drama-3 и два каталога `models/diffusion_models` и
`models/vae`. В `T8DramaLoader` относительные пути heads должны начинаться с
`diffusion_models/`. Видеограф не сможет начать генерацию без codec и
выбранного head.

### GigaAM сообщает о пропущенных файлах

Проверьте семь файлов в `models/asr/GigaAM-v4-rnnt`, особенно
`model.safetensors`, `vad.safetensors`, оба tokenizer-файла и оба JSON.
Папка не должна быть вложена повторно, например
`GigaAM-v4-rnnt/GigaAM-v4-rnnt`.

### Не найден FFmpeg

Добавьте каталог с `ffmpeg.exe` и `ffprobe.exe` в системный `PATH`, полностью
перезапустите ComfyUI и повторите задачу. Для диагностики повторите команды
из раздела установки в той же среде.

### Повторная замена не запускается

После изменения файла, Find, Replace или области нажмите `Find Matches`.
После ручной правки фразы или интервала не сбрасывайте её новым поиском.
Нажмите `Replace` и следуйте подсказке редактора. Если правила устарели,
редактор сам обновит временные границы и попросит нажать `Replace` ещё раз,
сохранив ручной override. Если появилось окно repeated word, сначала выберите
действие для границы. Если ASR take не прошёл проверку, сократите контекст и
попробуйте другой seed.

## Источники и лицензии

Код узлов T8 и их документация находятся в
[официальном upstream-проекте](https://github.com/T8mars/Comfyui-Drama-3/tree/v0.3.2).
Веса Drama-3 скачиваются из
[t8star/Drama-3-Comfy](https://huggingface.co/t8star/Drama-3-Comfy/tree/a080194b4b525a4b49efdd6c3d78a11fef75e179),
а ASR-файлы из
[ai-sage/GigaAM-v4](https://huggingface.co/ai-sage/GigaAM-v4/tree/9fe3ebf50c9e0cce5eed60d546938632238b6a96).
Сохраняйте `LICENSE` и notices, которые поставляются вместе с этими
репозиториями. Локальный GigaAM snapshot содержит собственный файл `LICENSE`.

Этот staging-репозиторий не включает веса, не хранит credentials и не
переопределяет условия upstream-моделей. Перед распространением результатов
проверьте условия Drama-3, ComfyUI, GigaAM и используемых сборок FFmpeg.

## Проверка установки

После перезапуска ComfyUI выполните короткую проверку.

1. В списке узлов найдите `T8DramaLoader`, `GigaAM-v4 · Local transcription`,
   `Drama 3 · Replace word in transcript` и `Drama 3 · Real WAV FIM bridge`.
2. Откройте WAV-граф, выберите короткий тестовый WAV и нажмите `Transcribe`.
3. Нажмите `Find Matches`, проверьте секунды, затем выполните одну замену.
4. Убедитесь, что FLAC появился в каталоге `output` и открывается обычным
   проигрывателем.
5. Для видео повторите тест на коротком file-backed MP4 и проверьте, что MP4
   сохраняет картинку, а изменяется только выбранный аудиоинтервал.

Если этот smoke test проходит, можно переходить к нескольким строкам,
`Pause to pause` и длинным видео.
