/*
 * Drama 3 edit timeline.
 *
 * This file intentionally has no dependency on word_actions.js. ComfyUI loads
 * the extension web files as ES modules, so the public factory is a named export.
 */

const TIMELINE_STYLE = `
.drama-edit-timeline-dialog {
  --dt-text: var(--input-text, #ededed);
  --dt-muted: color-mix(in srgb, var(--dt-text) 68%, transparent);
  --dt-field: var(--comfy-input-bg, #242424);
  --dt-surface: var(--comfy-menu-bg, #353535);
  --dt-border: var(--border-color, #5b5b5b);
  --dt-accent: #75aafa;
  box-sizing: border-box;
  width: min(1120px, calc(100vw - 24px));
  max-width: calc(100vw - 24px);
  height: min(var(--dt-dialog-height, 440px), calc(100dvh - 24px));
  max-height: calc(100dvh - 24px);
  padding: 0;
  border: 1px solid var(--dt-border);
  border-radius: 9px;
  background: var(--dt-surface);
  color: var(--dt-text);
  box-shadow: 0 18px 65px rgb(0 0 0 / 52%);
  font: 14px/1.35 system-ui, sans-serif;
}
.drama-edit-timeline-dialog::backdrop { background: rgb(0 0 0 / 64%); }
.drama-edit-timeline-shell {
  display: grid;
  grid-template-rows: auto auto auto 34px minmax(0, 1fr) auto;
  min-width: 0;
  min-height: 0;
  width: 100%;
  height: 100%;
}
.drama-edit-timeline-toolbar {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
  padding: 9px 10px 8px;
  border-bottom: 1px solid color-mix(in srgb, var(--dt-text) 15%, transparent);
}
.drama-edit-timeline-toolbar > :first-child { min-width: 0; }
.drama-edit-timeline-status {
  overflow: hidden;
  min-width: 0;
  flex: 1 1 auto;
  color: var(--dt-muted);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.drama-edit-timeline-zoom {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex: 0 0 auto;
}
.drama-edit-timeline-zoom-value {
  min-width: 66px;
  color: var(--dt-muted);
  font: 11px/1.3 ui-monospace, SFMono-Regular, Consolas, monospace;
  text-align: center;
  white-space: nowrap;
}
.drama-edit-timeline-dialog :is(button) {
  box-sizing: border-box;
  min-height: 29px;
  border: 1px solid var(--dt-border);
  border-radius: 5px;
  padding: 4px 8px;
  background: var(--dt-field);
  color: inherit;
  cursor: pointer;
  font: inherit;
  font-weight: 600;
}
.drama-edit-timeline-dialog button:hover:not(:disabled) { filter: brightness(1.2); }
.drama-edit-timeline-dialog button:disabled { opacity: .47; cursor: default; }
.drama-edit-timeline-dialog :is(button, canvas):focus-visible {
  outline: 2px solid var(--dt-accent);
  outline-offset: 1px;
}
.drama-edit-timeline-edit { border-color: #5483b5 !important; background: #2b609b !important; color: #fff !important; }
.drama-edit-timeline-close { margin-left: 2px; }
.drama-edit-timeline-hint {
  min-height: 20px;
  padding: 4px 10px 5px;
  color: var(--dt-muted);
  font-size: 12px;
  overflow-wrap: anywhere;
}
.drama-edit-timeline-hint[data-error="true"] { color: #f7ad8e; }
.drama-edit-timeline-range-controls {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
  padding: 5px 10px 6px;
  border-bottom: 1px solid color-mix(in srgb, var(--dt-text) 12%, transparent);
  color: var(--dt-muted);
  font-size: 12px;
}
.drama-edit-timeline-range-controls label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
}
.drama-edit-timeline-range-controls input[type="number"] {
  box-sizing: border-box;
  width: 78px;
  min-height: 27px;
  border: 1px solid var(--dt-border);
  border-radius: 4px;
  padding: 3px 5px;
  background: var(--dt-field);
  color: inherit;
  font: 12px ui-monospace, SFMono-Regular, Consolas, monospace;
}
.drama-edit-timeline-range-controls input[type="number"]:disabled { opacity: .48; }
.drama-edit-timeline-range-controls .drama-edit-timeline-play { border-color: #4b887b; }
.drama-edit-timeline-range-controls .drama-edit-timeline-stop { border-color: #8a6560; }
.drama-edit-timeline-range-controls .drama-edit-timeline-reset { margin-left: auto; }
.drama-edit-timeline-handle {
  cursor: ew-resize;
}
.drama-edit-timeline-ruler-viewport {
  min-width: 0;
  overflow: hidden;
  border-bottom: 1px solid color-mix(in srgb, var(--dt-text) 17%, transparent);
  background: color-mix(in srgb, var(--dt-field) 66%, transparent);
}
.drama-edit-timeline-ruler-canvas,
.drama-edit-timeline-main-canvas {
  display: block;
  width: 100%;
}
.drama-edit-timeline-scroll {
  min-width: 0;
  min-height: 0;
  overflow-x: auto;
  overflow-y: hidden;
  overscroll-behavior: contain;
  scrollbar-width: thin;
  scrollbar-gutter: stable;
  background: var(--dt-field);
}
.drama-edit-timeline-scroll-content {
  position: relative;
  min-width: 100%;
  height: 100%;
}
.drama-edit-timeline-main-canvas {
  position: sticky;
  top: 0;
  left: 0;
  height: 100%;
  min-height: 260px;
  cursor: crosshair;
  touch-action: none;
  user-select: none;
}
.drama-edit-timeline-footer {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  min-height: 31px;
  padding: 6px 10px 8px;
  border-top: 1px solid color-mix(in srgb, var(--dt-text) 15%, transparent);
  color: var(--dt-muted);
  font-size: 12px;
}
.drama-edit-timeline-footer > span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.drama-edit-timeline-key {
  margin-left: auto;
  white-space: nowrap;
}
@media (max-width: 620px) {
  .drama-edit-timeline-dialog { width: calc(100vw - 12px); max-width: calc(100vw - 12px); max-height: calc(100dvh - 12px); }
  .drama-edit-timeline-toolbar { flex-wrap: wrap; gap: 5px; padding: 7px; }
  .drama-edit-timeline-status { order: 10; flex-basis: 100%; }
  .drama-edit-timeline-footer { padding-inline: 7px; }
  .drama-edit-timeline-range-controls { padding-inline: 7px; }
  .drama-edit-timeline-range-controls .drama-edit-timeline-reset { margin-left: 0; }
  .drama-edit-timeline-key { display: none; }
}
`;

const TIMELINE_COLORS = [
  "#d88c64", "#67b7a9", "#ae8bd8", "#d0a64f", "#5fa3d6", "#c87394",
  "#81b968", "#d47952", "#6ea7c9", "#b98bc8",
];

const MIN_ZOOM = 12;
const MAX_ZOOM = 260;
const MAX_CONTENT_WIDTH = 120000;
const MAX_WORD_ROWS = 8;
const WORD_ROW_HEIGHT = 28;
const REGION_ROW_HEIGHT = 27;
const RULER_HEIGHT = 34;
const MIN_INTERVAL_SECONDS = 0.04;
const HANDLE_HIT_PX = 11;

function finiteNumber(value, fallback = 0) {
  const number = Number(value);
  return Number.isFinite(number) ? number : fallback;
}

function clamp(value, minimum, maximum) {
  return Math.max(minimum, Math.min(maximum, value));
}

function formatSeconds(seconds, showFraction = false) {
  const value = Math.max(0, finiteNumber(seconds));
  const hours = Math.floor(value / 3600);
  const minutes = Math.floor((value % 3600) / 60);
  const remaining = value % 60;
  const whole = Math.floor(remaining);
  if (hours > 0) {
    const base = `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(whole).padStart(2, "0")}`;
    return showFraction && remaining % 1 >= 0.01 ? `${base}.${String(Math.round((remaining % 1) * 100)).padStart(2, "0")}` : base;
  }
  const base = `${String(minutes).padStart(2, "0")}:${String(whole).padStart(2, "0")}`;
  return showFraction && remaining % 1 >= 0.01 ? `${base}.${String(Math.round((remaining % 1) * 100)).padStart(2, "0")}` : base;
}

function chooseTickStep(pixelsPerSecond) {
  const candidates = [0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600];
  return candidates.find(step => step * pixelsPerSecond >= 68) ?? candidates[candidates.length - 1];
}

function normalizeTimeline(input) {
  const source = input && typeof input === "object" ? input : {};
  const sourceWords = Array.isArray(source.words) ? source.words : [];
  const words = sourceWords.map((word, index) => ({
    text: String(word?.text ?? ""),
    start: Math.max(0, finiteNumber(word?.start)),
    end: Math.max(0, finiteNumber(word?.end, finiteNumber(word?.start))),
    index,
  })).filter(word => word.text || word.end > word.start);
  words.forEach(word => {
    if (word.end < word.start) [word.start, word.end] = [word.end, word.start];
  });
  const peaks = Array.isArray(source.peaks)
    ? source.peaks.map(pair => {
      if (!Array.isArray(pair)) return null;
      const minimum = finiteNumber(pair[0]);
      const maximum = finiteNumber(pair[1], minimum);
      return minimum <= maximum ? [minimum, maximum] : [maximum, minimum];
    }).filter(Boolean)
    : [];
  const furthest = Math.max(
    0,
    ...words.map(word => word.end),
    ...peaks.length ? [finiteNumber(source.duration)] : [],
  );
  const requestedDuration = finiteNumber(source.duration);
  const duration = Math.max(0, requestedDuration > 0 ? requestedDuration : furthest);
  return { duration, peaks, words, preview: source.preview && typeof source.preview === "object" ? source.preview : null };
}

function normalizeRegions(input, duration) {
  if (!Array.isArray(input)) return [];
  const normalized = input.map((region, sourceIndex) => {
    const rawStart = finiteNumber(region?.start);
    const rawEnd = finiteNumber(region?.end, rawStart);
    const start = clamp(Math.min(rawStart, rawEnd), 0, duration || Math.max(rawStart, rawEnd, 0));
    const end = clamp(Math.max(rawStart, rawEnd), 0, duration || Math.max(rawStart, rawEnd, 0));
    const autoStartValue = region?.autoStart == null ? start : finiteNumber(region.autoStart, start);
    const autoEndValue = region?.autoEnd == null ? end : finiteNumber(region.autoEnd, end);
    const autoStart = clamp(Math.min(autoStartValue, autoEndValue), 0, duration || Math.max(autoStartValue, autoEndValue, 0));
    const autoEnd = clamp(Math.max(autoStartValue, autoEndValue), 0, duration || Math.max(autoStartValue, autoEndValue, 0));
    return {
      key: region?.key == null ? "" : String(region.key),
      start,
      end,
      autoStart,
      autoEnd,
      text: String(region?.text ?? ""),
      rowIndex: Math.max(0, Math.floor(finiteNumber(region?.rowIndex))),
      matchNumber: region?.matchNumber == null ? "" : String(region.matchNumber),
      index: sourceIndex,
      source: region,
    };
  }).filter(region => region.end >= region.start);
  normalized.forEach((region, index) => { region.index = index; });
  return normalized;
}

export function createEditTimeline(options = {}) {
  if (typeof document === "undefined") {
    throw new Error("createEditTimeline requires a document");
  }
  const onEdit = typeof options.onEdit === "function" ? options.onEdit : () => {};
  const onRangeChange = typeof options.onRangeChange === "function" ? options.onRangeChange : () => {};
  let disposed = false;
  let dialogOpen = false;
  let returnFocus = null;
  let model = normalizeTimeline(null);
  let timelineSource = null;
  let regions = [];
  let selectedIndex = -1;
  let hoverIndex = -1;
  let zoom = 64;
  let zoomSource;
  let zoomInitialized = false;
  let timelineScale = 64;
  let contentWidth = 0;
  let viewportWidth = 0;
  let canvasHeight = 320;
  let wordRows = 1;
  let regionRows = 1;
  let wordLayout = [];
  let regionLayout = [];
  let resizeObserver = null;
  let renderFrame = 0;
  let rangeDrag = null;
  let rangeInputDirty = false;
  let audio = null;
  let audioPreviewKey = "";
  let audioPlaybackToken = 0;
  let audioStopTimer = 0;
  let audioUsingSlicedPreview = false;
  let audioCutoffTime = 0;
  let clearAudioReadyListeners = null;
  const scheduleFrame = callback => typeof window.requestAnimationFrame === "function"
    ? window.requestAnimationFrame(callback)
    : window.setTimeout(callback, 0);
  const cancelFrame = frame => typeof window.cancelAnimationFrame === "function"
    ? window.cancelAnimationFrame(frame)
    : window.clearTimeout(frame);

  const style = document.createElement("style");
  style.dataset.dramaEditTimeline = "true";
  style.textContent = TIMELINE_STYLE;
  (document.head || document.documentElement).append(style);

  const button = document.createElement("button");
  button.type = "button";
  button.className = "drama-edit-timeline-open";
  button.textContent = "Timeline";
  button.title = "Open timeline (transcribe audio first to populate it)";
  button.setAttribute("aria-label", "Open audio timeline");

  const dialog = document.createElement("dialog");
  dialog.className = "drama-edit-timeline-dialog";
  dialog.setAttribute("aria-label", "Audio timeline");

  const shell = document.createElement("div");
  shell.className = "drama-edit-timeline-shell";
  const toolbar = document.createElement("div");
  toolbar.className = "drama-edit-timeline-toolbar";
  const status = document.createElement("span");
  status.className = "drama-edit-timeline-status";
  status.setAttribute("aria-live", "polite");
  const zoomGroup = document.createElement("span");
  zoomGroup.className = "drama-edit-timeline-zoom";
  const zoomOut = document.createElement("button");
  zoomOut.type = "button";
  zoomOut.textContent = "−";
  zoomOut.title = "Zoom out";
  zoomOut.setAttribute("aria-label", "Zoom out");
  const zoomValue = document.createElement("span");
  zoomValue.className = "drama-edit-timeline-zoom-value";
  zoomValue.setAttribute("aria-live", "polite");
  const zoomIn = document.createElement("button");
  zoomIn.type = "button";
  zoomIn.textContent = "+";
  zoomIn.title = "Zoom in";
  zoomIn.setAttribute("aria-label", "Zoom in");
  zoomGroup.append(zoomOut, zoomValue, zoomIn);
  const editButton = document.createElement("button");
  editButton.type = "button";
  editButton.className = "drama-edit-timeline-edit";
  editButton.textContent = "Edit phrase";
  editButton.title = "Select a colored interval, then edit its phrase";
  editButton.disabled = true;
  const closeButton = document.createElement("button");
  closeButton.type = "button";
  closeButton.className = "drama-edit-timeline-close";
  closeButton.textContent = "Close";
  closeButton.title = "Close timeline";
  toolbar.append(status, zoomGroup, editButton, closeButton);

  const hint = document.createElement("div");
  hint.className = "drama-edit-timeline-hint";
  hint.setAttribute("aria-live", "polite");

  const rangeControls = document.createElement("div");
  rangeControls.className = "drama-edit-timeline-range-controls";
  const startLabel = document.createElement("label");
  startLabel.textContent = "Start";
  const startInput = document.createElement("input");
  startInput.type = "number";
  startInput.step = "0.01";
  startInput.min = "0";
  startInput.inputMode = "decimal";
  startInput.setAttribute("aria-label", "Selection start in seconds");
  startLabel.append(startInput);
  const endLabel = document.createElement("label");
  endLabel.textContent = "End";
  const endInput = document.createElement("input");
  endInput.type = "number";
  endInput.step = "0.01";
  endInput.min = "0";
  endInput.inputMode = "decimal";
  endInput.setAttribute("aria-label", "Selection end in seconds");
  endLabel.append(endInput);
  const playButton = document.createElement("button");
  playButton.type = "button";
  playButton.className = "drama-edit-timeline-play";
  playButton.textContent = "Play selection";
  playButton.setAttribute("aria-label", "Play selected interval");
  const stopButton = document.createElement("button");
  stopButton.type = "button";
  stopButton.className = "drama-edit-timeline-stop";
  stopButton.textContent = "Stop";
  stopButton.setAttribute("aria-label", "Stop selection playback");
  stopButton.disabled = true;
  const cancelButton = document.createElement("button");
  cancelButton.type = "button";
  cancelButton.className = "drama-edit-timeline-cancel";
  cancelButton.textContent = "Cancel";
  cancelButton.setAttribute("aria-label", "Cancel interval adjustment");
  cancelButton.disabled = true;
  const resetButton = document.createElement("button");
  resetButton.type = "button";
  resetButton.className = "drama-edit-timeline-reset";
  resetButton.textContent = "Reset to auto";
  resetButton.setAttribute("aria-label", "Reset selected interval to automatic range");
  rangeControls.append(startLabel, endLabel, playButton, stopButton, cancelButton, resetButton);

  const rulerViewport = document.createElement("div");
  rulerViewport.className = "drama-edit-timeline-ruler-viewport";
  const rulerCanvas = document.createElement("canvas");
  rulerCanvas.className = "drama-edit-timeline-ruler-canvas";
  rulerCanvas.setAttribute("aria-hidden", "true");
  rulerViewport.append(rulerCanvas);

  const scroll = document.createElement("div");
  scroll.className = "drama-edit-timeline-scroll";
  scroll.tabIndex = 0;
  scroll.setAttribute("aria-label", "Scrollable audio timeline");
  const scrollContent = document.createElement("div");
  scrollContent.className = "drama-edit-timeline-scroll-content";
  const mainCanvas = document.createElement("canvas");
  mainCanvas.className = "drama-edit-timeline-main-canvas";
  mainCanvas.tabIndex = 0;
  mainCanvas.setAttribute("role", "img");
  mainCanvas.setAttribute("aria-label", "Audio waveform, source words, and edit intervals");
  scrollContent.append(mainCanvas);
  scroll.append(scrollContent);

  const footer = document.createElement("div");
  footer.className = "drama-edit-timeline-footer";
  const footerText = document.createElement("span");
  footerText.textContent = "Start/End fields accept seconds.";
  const footerKey = document.createElement("span");
  footerKey.className = "drama-edit-timeline-key";
  footerKey.textContent = "Esc closes";
  footer.append(footerText, footerKey);

  shell.append(toolbar, hint, rangeControls, rulerViewport, scroll, footer);
  dialog.append(shell);
  audio = document.createElement("audio");
  audio.preload = "metadata";
  audio.hidden = true;
  audio.setAttribute("aria-hidden", "true");
  dialog.append(audio);
  document.body.append(dialog);

  function addListener(target, event, handler, optionsArg) {
    target.addEventListener(event, handler, optionsArg);
    return () => target.removeEventListener(event, handler, optionsArg);
  }
  const cleanups = [];
  const listen = (target, event, handler, optionsArg) => cleanups.push(addListener(target, event, handler, optionsArg));

  function setCanvasSize(canvas, width, height) {
    const ratio = Math.max(1, Math.min(3, window.devicePixelRatio || 1));
    canvas.width = Math.max(1, Math.round(width * ratio));
    canvas.height = Math.max(1, Math.round(height * ratio));
    canvas.style.width = `${Math.max(1, width)}px`;
    canvas.style.height = `${Math.max(1, height)}px`;
    let context = null;
    try { context = canvas.getContext("2d"); } catch { /* canvas is optional in DOM test harnesses */ }
    if (!context) return null;
    context?.setTransform(ratio, 0, 0, ratio, 0, 0);
    return context;
  }

  function chooseInitialZoom() {
    if (!model.duration) return 64;
    const targetSeconds = model.duration <= 32 ? model.duration : 28;
    const fit = viewportWidth > 0 ? (viewportWidth * 0.96) / targetSeconds : 64;
    return clamp(Math.round(fit / 4) * 4, MIN_ZOOM, MAX_ZOOM);
  }

  function recomputeLayout() {
    // Keep the time scale authoritative. If a short clip does not fill the
    // viewport, the remaining area is intentionally blank rather than
    // stretching its timestamps to fit.
    contentWidth = Math.min(MAX_CONTENT_WIDTH, model.duration * zoom);
    timelineScale = model.duration > 0 ? contentWidth / model.duration : zoom;
    const wordEntries = model.words.slice().sort((a, b) => a.start - b.start || a.end - b.end || a.index - b.index);
    const laneEnd = [];
    const labelEnd = [];
    wordLayout = wordEntries.map(word => {
      const desiredWidth = clamp(18 + Array.from(word.text).length * 7.1, 28, 240);
      const nominalX = timeToX(word.start);
      const timedEndX = timeToX(Math.max(word.end, word.start + .015));
      let lane = -1;
      for (let candidate = 0; candidate < MAX_WORD_ROWS; candidate += 1) {
        if ((laneEnd[candidate] ?? -Infinity) <= nominalX + .5
          && (labelEnd[candidate] ?? -Infinity) <= nominalX + 2) {
          lane = candidate;
          break;
        }
      }
      if (lane < 0) {
        lane = laneEnd.length < MAX_WORD_ROWS
          ? laneEnd.length
          : labelEnd.indexOf(Math.min(...labelEnd));
      }
      laneEnd[lane] = Math.max(laneEnd[lane] ?? 0, timedEndX);
      labelEnd[lane] = nominalX + desiredWidth;
      return { ...word, lane, labelX: nominalX, labelWidth: desiredWidth };
    });
    wordRows = Math.max(1, Math.min(MAX_WORD_ROWS, laneEnd.length || 1));

    const regionEnd = [];
    regionLayout = regions.slice().sort((a, b) => a.start - b.start || a.end - b.end || a.index - b.index).map(region => {
      let lane = 0;
      while (lane < 6 && (regionEnd[lane] ?? -Infinity) > region.start + 0.0005) lane += 1;
      if (lane >= 6) lane = region.index % 6;
      regionEnd[lane] = Math.max(regionEnd[lane] ?? 0, region.end);
      return { ...region, lane };
    });
    regionRows = Math.max(1, Math.min(6, regionEnd.length || 1));
    canvasHeight = Math.max(290, 15 + 68 + 20 + wordRows * WORD_ROW_HEIGHT + 19 + regionRows * REGION_ROW_HEIGHT + 24);
    scrollContent.style.width = `${Math.max(viewportWidth, contentWidth)}px`;
    scrollContent.style.height = `${canvasHeight}px`;
    scrollContent.style.minHeight = `${canvasHeight}px`;
    mainCanvas.style.width = `${Math.max(1, viewportWidth)}px`;
    mainCanvas.style.height = `${canvasHeight}px`;
    dialog.style.setProperty("--dt-dialog-height", `${canvasHeight + 178}px`);
    zoomValue.textContent = `${Math.round(zoom)} px/s`;
    zoomOut.disabled = zoom <= MIN_ZOOM + 0.01;
    zoomIn.disabled = zoom >= MAX_ZOOM - 0.01;
  }

  function timeToX(seconds) {
    return clamp(seconds, 0, model.duration || 0) * timelineScale;
  }

  function availableIntervalMinimum() {
    return model.duration > 0 ? Math.min(MIN_INTERVAL_SECONDS, model.duration) : MIN_INTERVAL_SECONDS;
  }

  function previewEndpoint(preview) {
    if (!preview || typeof preview !== "object") return "";
    const clip = typeof preview.clip_url === "string" ? preview.clip_url.trim() : "";
    if (clip) return clip;
    const filename = typeof preview.filename === "string" ? preview.filename : "";
    if (!filename) return "";
    const params = new URLSearchParams();
    params.set("filename", filename);
    if (preview.subfolder != null) params.set("subfolder", String(preview.subfolder));
    if (preview.type != null) params.set("type", String(preview.type));
    const comfyApi = globalThis.comfyAPI?.api ?? globalThis.api;
    let endpoint = "/view";
    try {
      if (typeof comfyApi?.apiURL === "function") endpoint = comfyApi.apiURL("/view") || endpoint;
    } catch { /* fall back to Comfy's relative /view endpoint */ }
    return `${endpoint}${endpoint.includes("?") ? "&" : "?"}${params.toString()}`;
  }

  function previewUrlForRange(preview, start, end) {
    const endpoint = previewEndpoint(preview);
    if (!endpoint) return "";
    const clip = typeof preview?.clip_url === "string" && preview.clip_url.trim();
    if (!clip) return endpoint;
    const joiner = endpoint.includes("?") ? "&" : "?";
    return `${endpoint}${joiner}start=${encodeURIComponent(start.toFixed(6))}&end=${encodeURIComponent(end.toFixed(6))}`;
  }

  const practicalHint = "Click a colored block, drag its white handles, then press Play selection.";
  function setPlaybackMessage(text, isError = false) {
    if (!text) return;
    hint.textContent = text;
    hint.dataset.error = isError ? "true" : "false";
  }

  function stopPlayback() {
    audioPlaybackToken += 1;
    clearAudioReadyListeners?.();
    clearAudioReadyListeners = null;
    if (audioStopTimer) {
      window.clearTimeout(audioStopTimer);
      audioStopTimer = 0;
    }
    audioCutoffTime = 0;
    if (!audio) return;
    try { audio.pause(); } catch { /* media can be unavailable in test DOMs */ }
    stopButton.disabled = true;
    hint.textContent = practicalHint;
    hint.dataset.error = "false";
  }

  function sourcePreviewKey(preview) {
    if (!preview || typeof preview !== "object") return "";
    return [preview.clip_url, preview.filename, preview.subfolder, preview.type].map(value => String(value ?? "")).join("\u0001");
  }

  function ensureAudioSource(preview) {
    const key = sourcePreviewKey(preview);
    if (key === audioPreviewKey) return Boolean(audio?.src || previewEndpoint(preview));
    stopPlayback();
    audioPreviewKey = key;
    if (!audio) return false;
    const endpoint = previewEndpoint(preview);
    audioUsingSlicedPreview = Boolean(preview?.clip_url);
    if (!endpoint) {
      audio.removeAttribute("src");
      return false;
    }
    // The source is attached only when playback starts. This avoids making a
    // network request (and buffering a long recording) merely by opening the
    // timeline.
    audio.removeAttribute("src");
    audio.load?.();
    return true;
  }

  function rangeBounds(index) {
    const region = regions[index];
    const duration = Math.max(0, model.duration);
    const minimum = availableIntervalMinimum();
    if (!region) return { minStart: 0, maxEnd: duration, minimum };
    const ordered = regions.slice().sort((a, b) => a.start - b.start || a.end - b.end || a.index - b.index);
    const position = ordered.findIndex(item => item.index === index);
    const previous = position > 0 ? ordered[position - 1] : null;
    const next = position >= 0 && position < ordered.length - 1 ? ordered[position + 1] : null;
    let minStart = clamp(previous ? previous.end : 0, 0, duration);
    let maxEnd = clamp(next ? next.start : duration, 0, duration);
    // Legacy payloads may contain overlapping intervals. Keep an edit usable
    // by falling back to this interval's current span instead of inverting
    // the keyboard/drag limits.
    if (maxEnd - minStart < minimum) {
      minStart = clamp(Math.min(region.start, region.end - minimum), 0, Math.max(0, duration - minimum));
      maxEnd = clamp(Math.max(region.end, region.start + minimum), minimum, duration || minimum);
      if (maxEnd - minStart < minimum) {
        minStart = 0;
        maxEnd = duration;
      }
    }
    return { minStart, maxEnd, minimum };
  }

  function normalizeRangeForIndex(index, start, end) {
    const region = regions[index];
    if (!region) return null;
    const bounds = rangeBounds(index);
    const duration = Math.max(0, model.duration);
    let nextStart = clamp(finiteNumber(start, region.start), 0, duration);
    let nextEnd = clamp(finiteNumber(end, region.end), 0, duration);
    if (nextEnd < nextStart) [nextStart, nextEnd] = [nextEnd, nextStart];
    nextStart = clamp(nextStart, bounds.minStart, Math.max(bounds.minStart, bounds.maxEnd - bounds.minimum));
    nextEnd = clamp(nextEnd, Math.min(bounds.maxEnd, nextStart + bounds.minimum), bounds.maxEnd);
    if (nextEnd - nextStart < bounds.minimum) {
      nextEnd = Math.min(bounds.maxEnd, nextStart + bounds.minimum);
      nextStart = Math.max(bounds.minStart, nextEnd - bounds.minimum);
    }
    return { start: nextStart, end: nextEnd };
  }

  function syncRangeControls() {
    const selected = selectedIndex >= 0 ? regions[selectedIndex] : null;
    const enabled = Boolean(selected);
    startInput.disabled = !enabled;
    endInput.disabled = !enabled;
    playButton.disabled = !enabled;
    cancelButton.disabled = !rangeDrag && !rangeInputDirty;
    resetButton.disabled = !enabled || !selected
      || (Math.abs(selected.start - selected.autoStart) < 0.0005
        && Math.abs(selected.end - selected.autoEnd) < 0.0005);
    if (!selected) {
      rangeInputDirty = false;
      cancelButton.disabled = !rangeDrag;
      startInput.value = "";
      endInput.value = "";
      return;
    }
    startInput.max = String(Math.max(0, model.duration));
    endInput.max = String(Math.max(0, model.duration));
    if (!rangeInputDirty) {
      startInput.value = selected.start.toFixed(2);
      endInput.value = selected.end.toFixed(2);
    }
  }

  function drawRuler() {
    const context = setCanvasSize(rulerCanvas, Math.max(1, viewportWidth), RULER_HEIGHT);
    if (!context) return;
    context.clearRect(0, 0, viewportWidth, RULER_HEIGHT);
    context.fillStyle = "rgba(17, 17, 17, .12)";
    context.fillRect(0, 0, viewportWidth, RULER_HEIGHT);
    const offset = scroll.scrollLeft;
    const step = chooseTickStep(timelineScale);
    const startTick = Math.max(0, Math.floor((offset / timelineScale) / step) - 1);
    const endTick = Math.ceil(((offset + viewportWidth) / timelineScale) / step) + 1;
    context.font = "11px ui-monospace, SFMono-Regular, Consolas, monospace";
    context.textBaseline = "top";
    for (let tick = startTick; tick <= endTick; tick += 1) {
      const seconds = tick * step;
      if (seconds > model.duration + step * 0.25) break;
      const x = timeToX(seconds) - offset + 0.5;
      const major = tick % (step < 1 ? 2 : 1) === 0;
      context.strokeStyle = major ? "rgba(235, 235, 235, .45)" : "rgba(235, 235, 235, .22)";
      context.lineWidth = 1;
      context.beginPath();
      context.moveTo(x, major ? 9 : 16);
      context.lineTo(x, RULER_HEIGHT);
      context.stroke();
      if (major && x > -50 && x < viewportWidth + 50) {
        context.fillStyle = "rgba(237, 237, 237, .82)";
        context.fillText(formatSeconds(seconds, step < 1), x + 4, 5);
      }
    }
  }

  function displayText(context, value, width) {
    const text = String(value ?? "");
    if (width <= 8) return "";
    if (context.measureText(text).width <= width) return text;
    let result = "";
    for (const character of text) {
      if (context.measureText(`${result}${character}…`).width > width) break;
      result += character;
    }
    return result ? `${result}…` : "";
  }

  function drawMain() {
    const context = setCanvasSize(mainCanvas, Math.max(1, viewportWidth), canvasHeight);
    if (!context) return;
    context.clearRect(0, 0, viewportWidth, canvasHeight);
    const offset = scroll.scrollLeft;
    const visibleStart = offset / Math.max(1, timelineScale);
    const visibleEnd = (offset + viewportWidth) / Math.max(1, timelineScale);
    context.fillStyle = "#1c1c1c";
    context.fillRect(0, 0, viewportWidth, canvasHeight);

    const step = chooseTickStep(timelineScale);
    const startTick = Math.max(0, Math.floor(visibleStart / step) - 1);
    const endTick = Math.ceil(visibleEnd / step) + 1;
    context.lineWidth = 1;
    for (let tick = startTick; tick <= endTick; tick += 1) {
      const seconds = tick * step;
      if (seconds > model.duration + step * 0.25) break;
      const x = timeToX(seconds) - offset + 0.5;
      context.strokeStyle = tick % (step < 1 ? 2 : 1) === 0 ? "rgba(235, 235, 235, .10)" : "rgba(235, 235, 235, .045)";
      context.beginPath();
      context.moveTo(x, 0);
      context.lineTo(x, canvasHeight);
      context.stroke();
    }

    const waveformTop = 15;
    const waveformHeight = 68;
    context.fillStyle = "rgba(20, 20, 20, .70)";
    context.fillRect(0, waveformTop, viewportWidth, waveformHeight);
    // Tie each exact edit interval to the audio it will replace.
    for (const region of regionLayout) {
      if (region.end < visibleStart || region.start > visibleEnd) continue;
      const x = timeToX(region.start) - offset;
      const width = Math.max(2, timeToX(region.end) - timeToX(region.start));
      const color = TIMELINE_COLORS[Math.abs(region.rowIndex) % TIMELINE_COLORS.length];
      context.globalAlpha = region.index === selectedIndex ? .23 : .09;
      context.fillStyle = color;
      context.fillRect(x, waveformTop, width, waveformHeight);
    }
    context.globalAlpha = 1;
    context.fillStyle = "rgba(237, 237, 237, .55)";
    context.font = "11px system-ui, sans-serif";
    context.fillText("Waveform", 8, waveformTop + 13);
    const center = waveformTop + waveformHeight / 2 + 7;
    context.strokeStyle = "rgba(237, 237, 237, .18)";
    context.beginPath();
    context.moveTo(0, center + .5);
    context.lineTo(viewportWidth, center + .5);
    context.stroke();
    if (model.peaks.length) {
      let maximumAbs = 0;
      for (const pair of model.peaks) maximumAbs = Math.max(maximumAbs, Math.abs(pair[0]), Math.abs(pair[1]));
      maximumAbs = maximumAbs || 1;
      const firstSample = Math.max(0, Math.floor(visibleStart / Math.max(model.duration, 0.0001) * model.peaks.length) - 2);
      const lastSample = Math.min(model.peaks.length, Math.ceil(visibleEnd / Math.max(model.duration, 0.0001) * model.peaks.length) + 2);
      context.strokeStyle = "#62b6a6";
      context.lineWidth = 1;
      context.beginPath();
      for (let index = firstSample; index < lastSample; index += 1) {
        const pair = model.peaks[index];
        const x = (index + .5) / model.peaks.length * contentWidth - offset;
        const top = center - clamp(pair[1] / maximumAbs, -1, 1) * (waveformHeight * .38);
        const bottom = center - clamp(pair[0] / maximumAbs, -1, 1) * (waveformHeight * .38);
        context.moveTo(x, top);
        context.lineTo(x, bottom);
      }
      context.stroke();
      // A filled, low-opacity envelope keeps very quiet speech visible without
      // inventing amplitude samples.
      context.globalAlpha = .13;
      context.fillStyle = "#62b6a6";
      context.beginPath();
      for (let index = firstSample; index < lastSample; index += 1) {
        const pair = model.peaks[index];
        const x = (index + .5) / model.peaks.length * contentWidth - offset;
        const top = center - clamp(pair[1] / maximumAbs, -1, 1) * (waveformHeight * .38);
        if (index === firstSample) context.moveTo(x, top); else context.lineTo(x, top);
      }
      for (let index = lastSample - 1; index >= firstSample; index -= 1) {
        const pair = model.peaks[index];
        const x = (index + .5) / model.peaks.length * contentWidth - offset;
        const bottom = center - clamp(pair[0] / maximumAbs, -1, 1) * (waveformHeight * .38);
        context.lineTo(x, bottom);
      }
      context.closePath();
      context.fill();
      context.globalAlpha = 1;
    } else {
      context.fillStyle = "rgba(237, 237, 237, .46)";
      context.font = "12px system-ui, sans-serif";
      context.fillText("Waveform unavailable — transcribe or load audio to populate peaks", 8, center + 5);
    }

    const wordsTop = waveformTop + waveformHeight + 20;
    context.fillStyle = "rgba(237, 237, 237, .58)";
    context.font = "11px system-ui, sans-serif";
    context.fillText("Original words", 8, wordsTop - 7);
    context.font = "12px system-ui, sans-serif";
    context.textBaseline = "middle";
    for (const word of wordLayout) {
      if (word.end < visibleStart - .1 || word.start > visibleEnd + .1) continue;
      const x = timeToX(word.start) - offset;
      const endX = timeToX(Math.max(word.end, word.start + .015)) - offset;
      const timingWidth = Math.max(2, endX - x);
      const labelX = word.labelX - offset;
      const labelWidth = Math.max(28, word.labelWidth);
      const y = wordsTop + word.lane * WORD_ROW_HEIGHT;
      context.fillStyle = "rgba(91, 110, 132, .24)";
      context.fillRect(labelX, y, labelWidth, WORD_ROW_HEIGHT - 4);
      // The thin timing bar is always drawn at the true audio interval even
      // when its readable label is shifted away from a very short word.
      context.fillStyle = word.lane % 2 ? "#78a8c4" : "#638ca9";
      context.fillRect(x, y + WORD_ROW_HEIGHT - 7, timingWidth, 3);
      context.fillStyle = "rgba(237, 237, 237, .90)";
      const label = displayText(context, word.text, labelWidth - 8);
      if (label) context.fillText(label, labelX + 4, y + (WORD_ROW_HEIGHT - 4) / 2);
    }

    const regionsTop = wordsTop + wordRows * WORD_ROW_HEIGHT + 19;
    context.fillStyle = "rgba(237, 237, 237, .58)";
    context.font = "11px system-ui, sans-serif";
    context.textBaseline = "alphabetic";
    context.fillText("Edit intervals", 8, regionsTop - 7);
    context.font = "12px system-ui, sans-serif";
    context.textBaseline = "middle";
    context.textAlign = "center";
    regionLayout.forEach(region => {
      if (region.end < visibleStart - .1 || region.start > visibleEnd + .1) return;
      const x = timeToX(region.start) - offset;
      const endX = timeToX(Math.max(region.end, region.start + .015)) - offset;
      const width = Math.max(2, endX - x);
      const y = regionsTop + region.lane * REGION_ROW_HEIGHT;
      const color = TIMELINE_COLORS[Math.abs(region.rowIndex) % TIMELINE_COLORS.length];
      const selected = region.index === selectedIndex;
      context.globalAlpha = selected ? 1 : .82;
      context.fillStyle = color;
      context.fillRect(x, y, width, REGION_ROW_HEIGHT - 4);
      context.globalAlpha = 1;
      if (selected || region.index === hoverIndex) {
        context.strokeStyle = "#fff";
        context.lineWidth = 2;
        context.strokeRect(x + 1, y + 1, Math.max(1, width - 2), REGION_ROW_HEIGHT - 6);
      }
      const marker = `${region.matchNumber ? `#${region.matchNumber} ` : ""}${region.text}`.trim();
      context.fillStyle = "#101010";
      const label = displayText(context, marker, width - 8);
      if (label) context.fillText(label, x + width / 2, y + (REGION_ROW_HEIGHT - 4) / 2);
      if (selected || region.index === hoverIndex) {
        // Edge handles remain visible even for very short intervals. They are
        // drawn as high-contrast grips and are hit-tested in source-time space
        // below, so zooming and horizontal scrolling do not change behavior.
        const handleTop = y - 3;
        const handleBottom = y + REGION_ROW_HEIGHT - 1;
        for (const handleX of [x, x + width]) {
          context.fillStyle = selected ? "#fff" : "rgba(255,255,255,.76)";
          context.fillRect(handleX - 3, handleTop, 6, handleBottom - handleTop);
          context.strokeStyle = "#202020";
          context.lineWidth = 1;
          context.strokeRect(handleX - 3.5, handleTop + .5, 7, handleBottom - handleTop - 1);
          context.fillStyle = "#202020";
          context.fillRect(handleX - 1, handleTop + 4, 2, Math.max(2, handleBottom - handleTop - 8));
        }
      }
    });
    context.textAlign = "start";
    if (selectedIndex >= 0) {
      const region = regionLayout.find(item => item.index === selectedIndex);
      if (!region) return;
      const x = timeToX(region.start) - offset;
      context.strokeStyle = "rgba(255,255,255,.72)";
      context.lineWidth = 1;
      context.beginPath();
      context.moveTo(x + .5, 0);
      context.lineTo(x + .5, canvasHeight);
      context.stroke();
    }
  }

  function render() {
    renderFrame = 0;
    if (disposed) return;
    const measured = scroll.clientWidth || rulerViewport.clientWidth || 760;
    if (measured !== viewportWidth) {
      const previousCenter = (scroll.scrollLeft + viewportWidth / 2) / Math.max(1, timelineScale);
      viewportWidth = measured;
      recomputeLayout();
      scroll.scrollLeft = Math.max(0, previousCenter * timelineScale - viewportWidth / 2);
    } else {
      recomputeLayout();
    }
    drawRuler();
    drawMain();
    updateStatus();
  }

  function requestRender() {
    if (renderFrame || disposed) return;
    renderFrame = scheduleFrame(render);
  }

  function updateStatus() {
    if (!model.duration && !model.words.length && !model.peaks.length) {
      status.textContent = "No transcript timeline loaded";
      hint.textContent = `${practicalHint} · Transcribe audio to populate the timeline.`;
      hint.dataset.error = "false";
    } else if (selectedIndex >= 0 && regions[selectedIndex]) {
      const region = regions[selectedIndex];
      const matchLabel = region.matchNumber ? ` · match ${region.matchNumber}` : "";
      status.textContent = `${region.text || "Selected interval"} · ${formatSeconds(region.start, true)}–${formatSeconds(region.end, true)}${matchLabel}`;
      hint.textContent = practicalHint;
      hint.dataset.error = "false";
      dialog.setAttribute("aria-label", `Audio timeline: ${region.text || "selected interval"}${matchLabel}`);
      editButton.setAttribute("aria-label", `Edit phrase ${region.text || "selected interval"}${matchLabel}`);
    } else if (regions.length) {
      status.textContent = `${formatSeconds(model.duration)} · ${regions.length} edit interval${regions.length === 1 ? "" : "s"}`;
      hint.textContent = `${practicalHint} · Click a colored interval to select it.`;
      hint.dataset.error = "false";
      dialog.setAttribute("aria-label", "Audio timeline with edit intervals");
      editButton.setAttribute("aria-label", "Edit selected phrase");
    } else {
      status.textContent = `${formatSeconds(model.duration)} · original transcript`;
      hint.textContent = `${practicalHint} · No edit intervals yet.`;
      hint.dataset.error = "false";
      dialog.setAttribute("aria-label", "Audio timeline with original transcript");
      editButton.setAttribute("aria-label", "Edit selected phrase");
    }
    editButton.disabled = selectedIndex < 0 || !regions[selectedIndex];
    syncRangeControls();
    mainCanvas.setAttribute("aria-label", `Audio timeline, ${formatSeconds(model.duration)}${regions.length ? `, ${regions.length} edit intervals` : ""}`);
  }

  function findRegionAt(clientX, clientY) {
    const rect = mainCanvas.getBoundingClientRect();
    const x = clientX - rect.left + scroll.scrollLeft;
    const y = clientY - rect.top;
    const wordsTop = 15 + 68 + 20;
    const regionsTop = wordsTop + wordRows * WORD_ROW_HEIGHT + 19;
    if (y < regionsTop || y > regionsTop + regionRows * REGION_ROW_HEIGHT) return -1;
    const lane = Math.floor((y - regionsTop) / REGION_ROW_HEIGHT);
    let fallback = -1;
    for (let index = regionLayout.length - 1; index >= 0; index -= 1) {
      const region = regionLayout[index];
      if (region.lane !== lane) continue;
      if (x >= timeToX(region.start) && x <= timeToX(region.end)) return region.index;
      if (Math.abs(x - timeToX(region.start)) < 5 || Math.abs(x - timeToX(region.end)) < 5) fallback = region.index;
    }
    return fallback;
  }

  function findHandleAt(clientX, clientY) {
    const rect = mainCanvas.getBoundingClientRect();
    const x = clientX - rect.left + scroll.scrollLeft;
    const y = clientY - rect.top;
    const wordsTop = 15 + 68 + 20;
    const regionsTop = wordsTop + wordRows * WORD_ROW_HEIGHT + 19;
    if (y < regionsTop - 5 || y > regionsTop + regionRows * REGION_ROW_HEIGHT + 3) return null;
    const lane = Math.floor((y - regionsTop) / REGION_ROW_HEIGHT);
    const candidates = regionLayout.filter(region => region.lane === lane);
    for (let i = candidates.length - 1; i >= 0; i -= 1) {
      const candidate = candidates[i];
      const laneTop = regionsTop + candidate.lane * REGION_ROW_HEIGHT;
      if (y < laneTop - 5 || y > laneTop + REGION_ROW_HEIGHT) continue;
      const startX = timeToX(candidate.start);
      const endX = timeToX(candidate.end);
      const startDistance = Math.abs(x - startX);
      const endDistance = Math.abs(x - endX);
      if (startDistance <= HANDLE_HIT_PX && startDistance <= endDistance) return { index: candidate.index, edge: "start" };
      if (endDistance <= HANDLE_HIT_PX) return { index: candidate.index, edge: "end" };
    }
    return null;
  }

  function timeFromClientX(clientX) {
    const rect = mainCanvas.getBoundingClientRect();
    return clamp((clientX - rect.left + scroll.scrollLeft) / Math.max(1, timelineScale), 0, model.duration || 0);
  }

  function findWordAt(clientX, clientY) {
    const rect = mainCanvas.getBoundingClientRect();
    const x = clientX - rect.left + scroll.scrollLeft;
    const y = clientY - rect.top;
    const wordsTop = 15 + 68 + 20;
    const lane = Math.floor((y - wordsTop) / WORD_ROW_HEIGHT);
    if (lane < 0 || lane >= wordRows) return null;
    for (let index = wordLayout.length - 1; index >= 0; index -= 1) {
      const word = wordLayout[index];
      if (word.lane !== lane) continue;
      const labelEnd = word.labelX + word.labelWidth;
      const timedEnd = timeToX(Math.max(word.end, word.start + .015));
      if (x >= word.labelX && x <= labelEnd) return word;
      if (x >= timeToX(word.start) && x <= timedEnd) return word;
    }
    return null;
  }

  function select(index, focusCanvas = false) {
    stopPlayback();
    if (!regions.length) {
      selectedIndex = -1;
    } else {
      selectedIndex = (index + regions.length) % regions.length;
    }
    hoverIndex = -1;
    if (selectedIndex >= 0) {
      const region = regions[selectedIndex];
      const left = timeToX(region.start) - viewportWidth * .28;
      const right = timeToX(region.end) - viewportWidth * .72;
      if (scroll.scrollLeft > left || scroll.scrollLeft < right) {
        scroll.scrollLeft = clamp((timeToX(region.start) + timeToX(region.end)) / 2 - viewportWidth / 2, 0, Math.max(0, contentWidth - viewportWidth));
      }
    }
    if (focusCanvas) mainCanvas.focus();
    rangeInputDirty = false;
    syncRangeControls();
    requestRender();
  }

  function reportRangeChange(index, start, end, reset = false) {
    const region = regions[index];
    if (!region) return false;
    const normalized = reset
      ? normalizeRangeForIndex(index, region.autoStart, region.autoEnd)
      : normalizeRangeForIndex(index, start, end);
    if (!normalized) return false;
    const changed = Math.abs(region.start - normalized.start) >= 0.0005
      || Math.abs(region.end - normalized.end) >= 0.0005;
    if (!changed && !reset) {
      rangeInputDirty = false;
      syncRangeControls();
      requestRender();
      return false;
    }
    regions[index] = { ...region, start: normalized.start, end: normalized.end };
    rangeInputDirty = false;
    syncRangeControls();
    requestRender();
    try {
      onRangeChange(region.source ?? region, reset ? null : normalized.start, reset ? null : normalized.end);
    } catch (error) {
      setPlaybackMessage(error?.message || "Could not save interval range", true);
    }
    return true;
  }

  function cancelRangeDrag() {
    if (!rangeDrag) return;
    const { index, originalStart, originalEnd, pointerId } = rangeDrag;
    rangeDrag = null;
    cancelButton.disabled = true;
    mainCanvas.classList.remove("drama-edit-timeline-handle");
    mainCanvas.style.cursor = "crosshair";
    if (pointerId != null) {
      try { mainCanvas.releasePointerCapture?.(pointerId); } catch { /* optional pointer capture */ }
    }
    if (regions[index]) {
      regions[index] = { ...regions[index], start: originalStart, end: originalEnd };
    }
    stopPlayback();
    syncRangeControls();
    requestRender();
  }

  function finishRangeDrag(commit = true) {
    if (!rangeDrag) return;
    const { index, originalStart, originalEnd, pointerId } = rangeDrag;
    const finalRegion = regions[index];
    rangeDrag = null;
    cancelButton.disabled = true;
    mainCanvas.classList.remove("drama-edit-timeline-handle");
    mainCanvas.style.cursor = "crosshair";
    if (pointerId != null) {
      try { mainCanvas.releasePointerCapture?.(pointerId); } catch { /* optional pointer capture */ }
    }
    if (!finalRegion) return;
    if (!commit) {
      regions[index] = { ...finalRegion, start: originalStart, end: originalEnd };
      syncRangeControls();
      requestRender();
      return;
    }
    if (Math.abs(finalRegion.start - originalStart) < 0.0005
      && Math.abs(finalRegion.end - originalEnd) < 0.0005) {
      syncRangeControls();
      requestRender();
      return;
    }
    try {
      onRangeChange(finalRegion.source ?? finalRegion, finalRegion.start, finalRegion.end);
    } catch (error) {
      setPlaybackMessage(error?.message || "Could not save interval range", true);
    }
    syncRangeControls();
    requestRender();
  }

  function beginRangeDrag(event, handle) {
    const region = regions[handle.index];
    if (!region || (event.button != null && event.button !== 0)) return;
    rangeInputDirty = false;
    stopPlayback();
    select(handle.index, true);
    rangeDrag = {
      index: handle.index,
      edge: handle.edge,
      pointerId: event.pointerId,
      originalStart: region.start,
      originalEnd: region.end,
    };
    cancelButton.disabled = false;
    try { mainCanvas.setPointerCapture?.(event.pointerId); } catch { /* unsupported in test DOMs */ }
    event.preventDefault();
    event.stopPropagation();
    mainCanvas.classList.add("drama-edit-timeline-handle");
  }

  function updateRangeDrag(event) {
    if (!rangeDrag || event.pointerId !== rangeDrag.pointerId) return false;
    const region = regions[rangeDrag.index];
    if (!region) return false;
    const bounds = rangeBounds(rangeDrag.index);
    const seconds = timeFromClientX(event.clientX);
    let nextStart = region.start;
    let nextEnd = region.end;
    if (rangeDrag.edge === "start") {
      nextStart = clamp(seconds, bounds.minStart, Math.max(bounds.minStart, region.end - bounds.minimum));
    } else {
      nextEnd = clamp(seconds, Math.min(bounds.maxEnd, region.start + bounds.minimum), bounds.maxEnd);
    }
    const normalized = normalizeRangeForIndex(rangeDrag.index, nextStart, nextEnd);
    if (!normalized) return false;
    regions[rangeDrag.index] = { ...region, start: normalized.start, end: normalized.end };
    syncRangeControls();
    requestRender();
    event.preventDefault();
    return true;
  }

  function commitInputRange(edge = document.activeElement === startInput ? "start" : "end") {
    if (selectedIndex < 0 || !regions[selectedIndex]) return;
    stopPlayback();
    const region = regions[selectedIndex];
    const bounds = rangeBounds(selectedIndex);
    const fieldValue = String(edge === "start" ? startInput.value : endInput.value).trim();
    const raw = fieldValue === "" ? (edge === "start" ? region.start : region.end)
      : finiteNumber(fieldValue, edge === "start" ? region.start : region.end);
    let nextStart = region.start;
    let nextEnd = region.end;
    if (edge === "start") {
      nextStart = clamp(raw, bounds.minStart, Math.max(bounds.minStart, region.end - bounds.minimum));
    } else {
      nextEnd = clamp(raw, Math.min(bounds.maxEnd, region.start + bounds.minimum), bounds.maxEnd);
    }
    const normalized = normalizeRangeForIndex(selectedIndex, nextStart, nextEnd);
    if (!normalized) return;
    reportRangeChange(selectedIndex, normalized.start, normalized.end);
  }

  function cancelInputRange() {
    stopPlayback();
    rangeInputDirty = false;
    syncRangeControls();
    requestRender();
  }

  async function playSelection() {
    if (selectedIndex < 0 || !regions[selectedIndex]) {
      setPlaybackMessage("Select an interval first", true);
      return;
    }
    const selected = regions[selectedIndex];
    const start = clamp(selected.start, 0, model.duration || selected.start);
    const end = clamp(selected.end, start, model.duration || selected.end);
    if (end - start < Math.min(MIN_INTERVAL_SECONDS, model.duration || MIN_INTERVAL_SECONDS)) {
      setPlaybackMessage("Selection is too short to play", true);
      return;
    }
    if (!ensureAudioSource(model.preview)) {
      setPlaybackMessage("No preview audio is available", true);
      return;
    }
    stopPlayback();
    const token = ++audioPlaybackToken;
    const sliced = Boolean(model.preview?.clip_url);
    audioUsingSlicedPreview = sliced;
    audioCutoffTime = end;
    const endpoint = previewUrlForRange(model.preview, start, end);
    if (!endpoint || !audio) {
      setPlaybackMessage("No preview audio is available", true);
      return;
    }
    try {
      // clip_url is a server-side, sample-accurate slice. The /view fallback
      // streams the original WAV and seeks to the requested offset.
      let started = false;
      const begin = () => {
        if (started || disposed || token !== audioPlaybackToken) return;
        started = true;
        clearAudioReadyListeners?.();
        clearAudioReadyListeners = null;
        try { audio.currentTime = sliced ? 0 : start; } catch { /* wait for metadata */ }
        const playPromise = audio.play?.();
        if (playPromise && typeof playPromise.catch === "function") {
          playPromise.catch(error => {
            if (token !== audioPlaybackToken || disposed) return;
            stopPlayback();
            setPlaybackMessage(error?.message || "Preview playback was blocked", true);
          });
        }
        stopButton.disabled = false;
        if (!sliced) {
          const length = Math.max(.04, end - start);
          audioStopTimer = window.setTimeout(() => {
            if (token === audioPlaybackToken) stopPlayback();
          }, Math.ceil(length * 1000) + 180);
        }
      };
      const onReady = () => begin();
      audio.addEventListener("loadedmetadata", onReady, { once: true });
      audio.addEventListener("canplay", onReady, { once: true });
      clearAudioReadyListeners = () => {
        audio.removeEventListener("loadedmetadata", onReady);
        audio.removeEventListener("canplay", onReady);
      };
      audio.src = endpoint;
      audio.load?.();
      if (audio.readyState >= 1 || audio.readyState == null) begin();
      setPlaybackMessage(`Playing ${formatSeconds(start, true)}–${formatSeconds(end, true)}`);
    } catch (error) {
      stopPlayback();
      setPlaybackMessage(error?.message || "Could not load preview audio", true);
    }
  }

  function closeDialog() {
    if (!dialogOpen) return;
    cancelRangeDrag();
    stopPlayback();
    dialogOpen = false;
    if (dialog.open) {
      if (typeof dialog.close === "function") dialog.close();
      else dialog.removeAttribute("open");
    }
    const target = returnFocus;
    returnFocus = null;
    scheduleFrame(() => {
      if (!target || !target.isConnected) return;
      // onEdit may have focused the matching textarea. Preserve that focus;
      // restore the trigger only when native dialog teardown left focus on body.
      const active = document.activeElement;
      if (!active || active === document.body || dialog.contains(active)) target.focus();
    });
  }

  function editSelected() {
    if (selectedIndex < 0 || !regions[selectedIndex]) return;
    const selected = regions[selectedIndex];
    closeDialog();
    // The callback receives the original object supplied to setData when one
    // exists, so parent editors can use their existing identity maps.
    onEdit(selected.source ?? selected);
  }

  function openDialog() {
    if (disposed) return;
    returnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : button;
    if (selectedIndex < 0 && regions.length) selectedIndex = 0;
    if (!dialogOpen) {
      dialogOpen = true;
      try {
        if (typeof dialog.showModal === "function") dialog.showModal(); else dialog.setAttribute("open", "");
      } catch {
        dialog.setAttribute("open", "");
      }
      // A dialog has no measurable client width while hidden. Measure after
      // showModal so the first fit uses the real desktop/narrow viewport.
      viewportWidth = scroll.clientWidth || scroll.getBoundingClientRect().width || rulerViewport.clientWidth || 760;
      if (!zoomInitialized) {
        zoom = chooseInitialZoom();
        zoomSource = timelineSource;
        zoomInitialized = true;
      }
      recomputeLayout();
    }
    requestRender();
    scheduleFrame(() => {
      if (!dialogOpen) return;
      select(selectedIndex >= 0 ? selectedIndex : 0, false);
      if (selectedIndex >= 0) mainCanvas.focus(); else closeButton.focus();
    });
  }

  function setZoom(nextZoom) {
    const oldScale = timelineScale;
    const anchor = (scroll.scrollLeft + viewportWidth / 2) / Math.max(1, oldScale);
    zoom = clamp(Math.round(nextZoom / 4) * 4, MIN_ZOOM, MAX_ZOOM);
    recomputeLayout();
    scroll.scrollLeft = clamp(anchor * timelineScale - viewportWidth / 2, 0, Math.max(0, contentWidth - viewportWidth));
    requestRender();
  }

  function setData(timeline, nextRegions) {
    if (disposed) return;
    const selectedKey = selectedIndex >= 0 ? regions[selectedIndex]?.key : "";
    const selectedSource = selectedIndex >= 0 ? regions[selectedIndex]?.source : null;
    const previousSelectedIndex = selectedIndex;
    const previousTimeline = timelineSource;
    const previousDuration = model.duration;
    if (timeline !== timelineSource) {
      model = normalizeTimeline(timeline);
      timelineSource = timeline;
      if (!previousTimeline) {
        zoomSource = null;
        zoomInitialized = false;
      } else if (Math.abs(previousDuration - model.duration) > 0.0005) {
        zoomSource = null;
        zoomInitialized = false;
      }
    }
    regions = normalizeRegions(nextRegions, model.duration);
    rangeInputDirty = false;
    const byKey = selectedKey ? regions.findIndex(region => region.key === selectedKey) : -1;
    const bySource = byKey < 0 && selectedSource ? regions.findIndex(region => region.source === selectedSource) : -1;
    selectedIndex = byKey >= 0 ? byKey : bySource >= 0
      ? bySource
      : regions.length ? clamp(previousSelectedIndex, 0, regions.length - 1) : -1;
    if (sourcePreviewKey(model.preview) !== audioPreviewKey || selectedIndex < 0
      || (selectedKey && regions[selectedIndex]?.key !== selectedKey)) stopPlayback();
    button.title = model.duration || model.words.length || model.peaks.length
      ? "Open audio timeline"
      : "Open timeline (transcribe audio first to populate it)";
    recomputeLayout();
    updateStatus();
    requestRender();
  }

  listen(button, "click", openDialog);
  listen(closeButton, "click", closeDialog);
  listen(zoomOut, "click", () => setZoom(zoom / 1.45));
  listen(zoomIn, "click", () => setZoom(zoom * 1.45));
  listen(editButton, "click", editSelected);
  listen(dialog, "cancel", event => {
    event.preventDefault();
    if (rangeDrag) cancelRangeDrag();
    else if (rangeInputDirty) cancelInputRange();
    else closeDialog();
  });
  listen(dialog, "close", () => stopPlayback());
  listen(dialog, "click", event => {
    if (event.target === dialog) closeDialog();
  });
  listen(scroll, "scroll", () => {
    drawRuler();
    drawMain();
  }, { passive: true });
  listen(playButton, "click", playSelection);
  listen(stopButton, "click", stopPlayback);
  listen(cancelButton, "click", () => {
    if (rangeDrag) cancelRangeDrag();
    else cancelInputRange();
  });
  listen(resetButton, "click", () => {
    if (selectedIndex < 0 || !regions[selectedIndex]) return;
    stopPlayback();
    reportRangeChange(selectedIndex, regions[selectedIndex].autoStart, regions[selectedIndex].autoEnd, true);
  });
  listen(startInput, "change", () => commitInputRange("start"));
  listen(endInput, "change", () => commitInputRange("end"));
  listen(startInput, "input", () => {
    if (selectedIndex >= 0) {
      rangeInputDirty = true;
      cancelButton.disabled = false;
    }
  });
  listen(endInput, "input", () => {
    if (selectedIndex >= 0) {
      rangeInputDirty = true;
      cancelButton.disabled = false;
    }
  });
  listen(startInput, "keydown", event => {
    if (event.key === "Enter") { event.preventDefault(); commitInputRange("start"); }
    else if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); cancelInputRange(); }
  });
  listen(endInput, "keydown", event => {
    if (event.key === "Enter") { event.preventDefault(); commitInputRange("end"); }
    else if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); cancelInputRange(); }
  });
  listen(audio, "error", () => {
    if (!disposed) {
      stopPlayback();
      setPlaybackMessage("Preview audio could not be loaded", true);
    }
  });
  listen(audio, "waiting", () => {
    if (!disposed) setPlaybackMessage("Loading preview audio…");
  });
  listen(audio, "playing", () => {
    if (disposed || !audioCutoffTime) return;
    stopButton.disabled = false;
    setPlaybackMessage("Playing the selected original audio.");
  });
  listen(audio, "timeupdate", () => {
    if (!disposed && !audioUsingSlicedPreview && audioCutoffTime > 0
      && Number.isFinite(audio.currentTime) && audio.currentTime >= audioCutoffTime - 0.015) {
      stopPlayback();
    }
  });
  listen(audio, "ended", () => stopPlayback());
  listen(mainCanvas, "pointerdown", event => {
    if (event.button != null && event.button !== 0) return;
    const handle = findHandleAt(event.clientX, event.clientY);
    if (handle) {
      beginRangeDrag(event, handle);
      return;
    }
    const hit = findRegionAt(event.clientX, event.clientY);
    if (hit >= 0) select(hit, true);
  });
  listen(mainCanvas, "pointermove", event => {
    if (rangeDrag) {
      updateRangeDrag(event);
      mainCanvas.style.cursor = "ew-resize";
      return;
    }
    const handle = findHandleAt(event.clientX, event.clientY);
    const hit = findRegionAt(event.clientX, event.clientY);
    const word = hit < 0 ? findWordAt(event.clientX, event.clientY) : null;
    mainCanvas.style.cursor = handle ? "ew-resize" : "crosshair";
    if (hit !== hoverIndex) {
      hoverIndex = hit;
      const hoveredRegion = hit >= 0 ? regionLayout.find(region => region.index === hit) : null;
      if (hoveredRegion) {
        const region = hoveredRegion;
        mainCanvas.title = `${region.text || "Edit interval"} · ${formatSeconds(region.start, true)}–${formatSeconds(region.end, true)}${region.matchNumber ? ` · match ${region.matchNumber}` : ""}`;
      } else if (word) {
        mainCanvas.title = `${word.text} · ${formatSeconds(word.start, true)}–${formatSeconds(word.end, true)}`;
      } else {
        mainCanvas.removeAttribute("title");
      }
      drawMain();
    } else if (hit < 0) {
      if (word) mainCanvas.title = `${word.text} · ${formatSeconds(word.start, true)}–${formatSeconds(word.end, true)}`;
      else mainCanvas.removeAttribute("title");
    }
  });
  listen(mainCanvas, "pointerup", event => {
    if (!rangeDrag || event.pointerId !== rangeDrag.pointerId) return;
    finishRangeDrag(true);
    mainCanvas.style.cursor = "crosshair";
    mainCanvas.classList.remove("drama-edit-timeline-handle");
  });
  listen(mainCanvas, "pointercancel", event => {
    if (!rangeDrag || event.pointerId !== rangeDrag.pointerId) return;
    cancelRangeDrag();
    mainCanvas.style.cursor = "crosshair";
    mainCanvas.classList.remove("drama-edit-timeline-handle");
  });
  listen(mainCanvas, "lostpointercapture", event => {
    if (rangeDrag && event.pointerId === rangeDrag.pointerId) cancelRangeDrag();
  });
  // Pointer capture is the primary path. Window listeners keep dragging
  // usable in browsers/test harnesses that expose pointer events but do not
  // implement setPointerCapture.
  listen(window, "pointermove", event => {
    if (rangeDrag && event.target !== mainCanvas) updateRangeDrag(event);
  });
  listen(window, "pointerup", event => {
    if (rangeDrag && event.target !== mainCanvas && event.pointerId === rangeDrag.pointerId) finishRangeDrag(true);
  });
  listen(window, "pointercancel", event => {
    if (rangeDrag && event.target !== mainCanvas && event.pointerId === rangeDrag.pointerId) cancelRangeDrag();
  });
  listen(mainCanvas, "pointerleave", () => {
    hoverIndex = -1;
    mainCanvas.removeAttribute("title");
    drawMain();
  });
  listen(mainCanvas, "click", event => {
    const hit = findRegionAt(event.clientX, event.clientY);
    if (hit >= 0) select(hit, true);
  });
  listen(mainCanvas, "keydown", event => {
    if (event.key === "Escape") {
      event.preventDefault();
      if (rangeDrag) cancelRangeDrag();
      else closeDialog();
    } else if (event.key === "Enter" || event.key === " ") {
      if (selectedIndex >= 0) {
        event.preventDefault();
        editSelected();
      }
    } else if (event.key === "ArrowRight" || event.key === "ArrowDown") {
      if (regions.length) {
        event.preventDefault();
        select(selectedIndex < 0 ? 0 : selectedIndex + 1, true);
      }
    } else if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
      if (regions.length) {
        event.preventDefault();
        select(selectedIndex < 0 ? regions.length - 1 : selectedIndex - 1, true);
      }
    } else if (event.key === "Home") {
      event.preventDefault();
      scroll.scrollLeft = 0;
      requestRender();
    } else if (event.key === "End") {
      event.preventDefault();
      scroll.scrollLeft = Math.max(0, contentWidth - viewportWidth);
      requestRender();
    } else if (event.key === "+" || event.key === "=") {
      event.preventDefault();
      setZoom(zoom * 1.45);
    } else if (event.key === "-" || event.key === "_") {
      event.preventDefault();
      setZoom(zoom / 1.45);
    }
  });
  listen(window, "resize", requestRender);
  if (typeof ResizeObserver === "function") {
    resizeObserver = new ResizeObserver(requestRender);
    resizeObserver.observe(scroll);
  }

  function dispose() {
    if (disposed) return;
    cancelRangeDrag();
    stopPlayback();
    disposed = true;
    if (renderFrame) cancelFrame(renderFrame);
    resizeObserver?.disconnect();
    cleanups.splice(0).forEach(cleanup => cleanup());
    if (dialog.open) {
      if (typeof dialog.close === "function") dialog.close();
      else dialog.removeAttribute("open");
    }
    audio?.removeAttribute("src");
    audio?.load?.();
    dialog.remove();
    style.remove();
  }

  setData(null, []);
  return { button, setData, dispose };
}

