# Справочник нод `ComfyUI-Drama3-Word-Editor`

Все пользовательские ноды определены в пакете `custom_nodes/drama3_audio_bridge/` (категория **`T8/Drama3/Bridge`**, кроме portable-загрузчика в **`T8/Drama3`**).

---

## 1. `Drama3ExtractVideoAudio` — `Drama 3 · Extract video audio`

Извлекает исходную аудиодорожку из нативного видеопотока ComfyUI (`LoadVideo` / `VideoFromFile`) **без декодирования видеокадров**.

- **Входы:**
  - `video` (`VIDEO`): неперерезанный файл-источник от ноды `LoadVideo`. Программно собранные/обрезанные тензоры изображений отклоняются, так как для последующей сборки нужен стабильный исходный контейнер и таймлайн.
- **Выходы:**
  - `AUDIO`: `{"waveform": torch.Tensor [1, channels, samples], "sample_rate": int}` с оригинальной частотой дискретизации и числом каналов.

---

## 2. `Drama3GigaAMTranscribe` — `Drama 3 · GigaAM transcribe`

Локальная транскрибация русской речи на CPU через **GigaAM v4 RNNT** (`models/asr/GigaAM-v4-rnnt/`) с автоматической сегментацией тишины через встроенный VAD.

- **Входы:** `audio` (`AUDIO`).
- **Выходы:**
  - `text` (`STRING`): полный распознанный текст со знаками препинания.
  - `word_times` (`DRAMA3_ASR_WORD_TIMES`): посекундная разметка всех слов, используемая редактором и планировщиком границ.

---

## 3. `Drama3ReplaceTranscriptWord` — `Drama 3 · Replace word in transcript` (`Word Editor`)

Центральная интерактивная нода графа с кастомным JS-интерфейсом (`web/word_actions.js`, `web/edit_timeline.js`).

- **Входы:**
  - `transcript` (`STRING`): текст из `Drama3GigaAMTranscribe`.
  - `original_word` (*Find*), `replacement_word` (*Replace with*): одиночная замена или первая строка.
  - `occurrence` (`["last", "first"]`): поведение `Auto` по умолчанию.
  - `word_times` (`DRAMA3_ASR_WORD_TIMES`, опц.): словарь временных меток слов.
  - `selection` (*Match numbers*, опц.): индексы вхождений (`1`, `1,3-5`, `all`).
  - `mode` (*Action*): `Авто` / `Расшифровать` / `Найти вхождения` / `Заменить` (управляется кнопками **Transcribe**, **Find Matches**, **Replace**).
  - `replacements_json` (*Batch replacements (JSON)*, опц.): JSON-список многострочных правок (`+ Add row`), включая ручные правки текста (`phrase_overrides`) и границ (`range_overrides`).
  - `edit_scope` (*Edit scope*):
    - `Word context`: строит короткое окно прямо вокруг заменяемого слова/фразы (удобно для точечных замен 1–3,5 с без захвата лишних пауз).
    - `Pause to pause`: автоматически расширяет вставку до естественных пауз до и после реплики.
- **Выходы:**
  - `revised transcript` (`STRING`) — итоговый текст с учётом всех выбранных замен.
  - `start (s)`, `end (s)` (`FLOAT`) — границы первого интервала.
  - `edit preview` (`STRING`) — статус и найденные фрагменты для `PreviewAny`.
  - `replacement phrase` (`STRING`) — точная фраза первого заменяемого участка.
  - `word edit plan` (`DRAMA3_WORD_EDIT_PLAN`) — полный батч-план всех интервалов для моста генерации.

---

## 4. `Drama3StereoInfillBridge` — `Drama 3 · Stereo infill bridge`

Выполняет точечную генерацию замены голосом спикера через нативный движок **Drama 3 FIM** (`render_infill` + `engine._take`), сохраняя **побайтно без перекодирования** все нетронутые сэмплы исходного аудио. Сгенерированная моно-дорожка середины подгоняется и раскладывается обратно в оригинальные каналы и частоту.

- **Ключевые параметры:**
  - `engine` (`DRAMA3_T8_ENGINE`), `audio` (`AUDIO`), `target_transcript` (`STRING`), `word edit plan` (`DRAMA3_WORD_EDIT_PLAN`).
  - `preserve_duration` (по умолчанию `True`): подгоняет длину сгенерированной вставки к исходному слоту (`rubberband` или многоступенчатый `atempo` с сохранением высоты голоса) — **обязательно для видео-липсинка**.
  - `target_duration` (подсказка модели по длительности интервала).
  - `splice_preroll_seconds` (`0.04` с в рабочем графе): небольшой отступ перед левым краем вставки для мягкого согласного стыка.
  - `seed`, `seed_text`, `temperature`, `top_p`, `top_k`, `max_frames`, `target_speaker` (`auto` или `0..15`), `trim_generated_start_seconds`.
  - Для длинных клипов встроен bounded-отбор до 3 дублей с проверкой длительности (`0.68x–1.28x`) и обратной проверкой контекста.
- **Выходы:**
  - `AUDIO` — готовая склеенная аудиодорожка для `SaveAudio`, `Drama3SaveVideoWithAudio` или `Drama3LipSyncVideo`.
  - `STRING` — целевой транскрипт.
  - `applied_edits` (`STRING`) — JSON-манифест с частотой дискретизации, точной длиной сэмплов и интервалами для синхронной перерисовки губ.

---

## 5. `Drama3LipSyncVideo` — `Drama 3 · Lip sync applied edits (24 fps)`

Новая видео-выходная нода полного цикла с липсинком MiniMax H3:

- **Алгоритм работы:**
  1. Преобразует картинку исходного видео в постоянную сетку `24 fps` (выбор кадров по времени без смешивания).
  2. Читает `applied_edits` и обрабатывает только отрезки изменённой речи (+ поля перехода) — кадры за пределами вставок сохраняются из нормализованной 24 fps последовательности.
  3. Вызывает `H3FaceTrackCrop` (`face_yolov8m.pt`) вокруг заданной точки `(speaker_x, speaker_y)`, отслеживая выбранного говорящего на каждом кадре (кроп `640×640`).
  4. Сегментирует `human head` и защищённые перекрытия (`hand`, `telephone receiver`) через `SAM3_VideoTrack`.
  5. Строит маску нижней части лица; если маска сместилась на волосы/щёки или потеряла губы, автоматически восстанавливает область от челюсти до основания носа по `1k3d68.onnx`.
  6. Кодирует видео/аудио через VAE и запускает `MiniMaxH3` с пространственно-временным блендингом (`Latent transition (s)` по умолчанию `0.25 с` на каждом краю), затем вклеивает обратно через `H3FaceStitch`.
  7. При включённом `Auto retry lip glitches` (`True`) после рендера анализирует скачки текстуры губ и (если установлен MFA + `parsing_bisenet.pth` + `1k3d68.onnx`) смыкание на русских согласных `/м/`, `/б/`, `/п/`. При сбое перегенерирует проблемную фразу один раз со сдвигом сетки H3 и контактным приором губ.
  8. Муксит готовую картинку и отредактированный звук с корректными PTS-сдвигами и `+faststart`.

- **Параметры:**
  - `video` (`VIDEO`), `audio` (`AUDIO`), `applied_edits` (`STRING`).
  - `speaker_x`, `speaker_y` (`FLOAT`, `0..1`, слева/сверху): позиция лица нужного спикера в начале ролика.
  - `filename_prefix` (`STRING`, по умолчанию `Drama3_T8/output_lipsync`).
  - `latent_transition_seconds` (*Latent transition (s)*, `0.04..1.0`, по умолчанию `0.25`).
  - `auto_retry_lip_glitches` (*Auto retry lip glitches*, `BOOL`, по умолчанию `True`).

---

## 6. `Drama3SaveVideoWithAudio` — `Drama 3 · Save video with audio`

Быстрая вклейка отредактированной речи обратно в видеофайл **без липсинка H3 и без перекодирования видеопотока**:

- Использует `ffmpeg -c:v copy` (stream copy) и AAC `256k` (`+faststart`), сохраняя исходный FPS, битрейт видео, метаданные и длительность (без `-shortest`).
- При несовместимости исходного видеокодека с контейнером `.mp4` автоматически делает фоллбэк в `.mkv`.
- Используется в лёгком воркфлоу [`workflows/workflow_video_audio_only.json`](../workflows/workflow_video_audio_only.json).

---

## 7. `PortableDramaLoader` (`T8DramaLoader`) и `PortableDramaInfill`

Активируются автоматически при наличии файла `ComfyUI/user/drama3-portable.json` (`{"portable_root": "E:/AI/ComfyUI-Drama3"}`):

- Позволяют запускать **Word Editor** в старом хосте ComfyUI, делегируя инференс **Drama 3** внешнему portable Python через `portable_worker.py` и временный обмен `input.npy` / `request.json`.
- При прерывании выполнения ComfyUI корректно завершает внешний рабочий процесс.
