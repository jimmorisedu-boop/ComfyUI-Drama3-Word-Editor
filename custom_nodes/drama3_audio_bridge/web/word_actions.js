import { createEditTimeline } from "./edit_timeline.js";

const { app } = window.comfyAPI.app;

const actions = [
  ["Transcribe", "Расшифровать"],
  ["Find Matches", "Найти вхождения"],
  ["Replace", "Заменить"],
];

const styles = `
.drama-word-editor {
  --editor-text: var(--input-text, #ededed);
  --editor-field: var(--comfy-input-bg, #242424);
  --editor-surface: var(--comfy-menu-bg, #353535);
  --editor-border: var(--border-color, #585858);
  display: grid;
  grid-template-rows: auto minmax(0, 1fr) auto;
  gap: 7px;
  box-sizing: border-box;
  width: 100%;
  height: 100%;
  padding: 4px 5px 5px;
  color: var(--editor-text);
  font: 14px/1.35 system-ui, sans-serif;
  container-type: inline-size;
  user-select: text;
}
.drama-word-editor .rule-scroll {
  min-height: 0;
  overflow: auto;
  overscroll-behavior: contain;
  scrollbar-width: thin;
  scrollbar-gutter: stable;
  scroll-padding-block: 32px 5px;
  border-block: 1px solid color-mix(in srgb, var(--editor-text) 15%, transparent);
}
.drama-word-editor .rule-columns {
  display: grid;
  grid-template-columns: 20px minmax(0, 1fr) minmax(0, 1fr) clamp(74px, 18%, 108px) clamp(53px, 13%, 82px) 28px;
  align-items: center;
  gap: 6px;
  padding-inline: 2px;
}
.drama-word-editor .rule-head {
  position: sticky;
  top: 0;
  z-index: 1;
  padding-block: 5px;
  background: var(--editor-surface);
  font-size: 12px;
  font-weight: 600;
}
.drama-word-editor .rule { padding-block: 2px; }
.drama-word-editor .rule-index {
  text-align: right;
  font: 12px/1.35 ui-monospace, monospace;
  opacity: .66;
}
.drama-word-editor .rule-field { min-width: 0; }
.drama-word-editor .rule-field span { display: none; }
.drama-word-editor :is(input, select, textarea, button) {
  box-sizing: border-box;
  min-width: 0;
  min-height: 31px;
  border: 1px solid var(--editor-border);
  border-radius: 5px;
  background: var(--editor-field);
  color: inherit;
  font: inherit;
}
.drama-word-editor :is(input, select, textarea) { width: 100%; padding: 4px 6px; }
.drama-word-editor button { padding: 4px 7px; cursor: pointer; font-weight: 600; }
.drama-word-editor button:hover:not(:disabled) { filter: brightness(1.25); }
.drama-word-editor button:disabled { opacity: .5; cursor: default; }
.drama-word-editor :is(button, input, select, textarea):focus-visible {
  outline: 2px solid #75aafa;
  outline-offset: 1px;
}
.drama-word-editor button.primary { background: #2b609b; border-color: #5483b5; color: #fff; }
.drama-word-editor button.remove { padding: 0; font-size: 19px; font-weight: 400; }
.drama-word-editor button.rule-summary {
  width: 100%;
  padding-inline: 2px;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.drama-word-editor button.rule-summary[aria-expanded="true"] { border-color: #75aafa; }
.drama-word-editor button.rule-summary[data-error="true"] { border-color: #b57561; }
.drama-word-editor .rule-matches {
  margin: 4px 30px 4px 28px;
  padding: 5px 7px;
  background: color-mix(in srgb, var(--editor-field) 65%, transparent);
  border-radius: 5px;
}
.drama-word-editor .rule-help { margin: 1px 0 3px; overflow-wrap: anywhere; }
.drama-word-editor .rule-help[data-error="true"] { color: #f7ad8e; }
.drama-word-editor .match-list {
  max-height: 142px;
  overflow: auto;
  overscroll-behavior: contain;
  scrollbar-width: thin;
}
.drama-word-editor .match { display: grid; grid-template-columns: 18px max-content minmax(0, 1fr); align-items: start; gap: 6px; padding: 4px 0; }
.drama-word-editor .match span { overflow-wrap: anywhere; }
.drama-word-editor .match input { width: 16px; min-height: 0; height: 16px; margin: 1px 0 0; }
.drama-word-editor .match strong { font: 600 12px/1.45 ui-monospace, monospace; }
.drama-word-editor .match-check { width: 16px; min-height: 16px; }
.drama-word-editor .match-text { display: grid; min-width: 0; gap: 3px; }
.drama-word-editor .match-context { overflow-wrap: anywhere; }
.drama-word-editor .match-phrase-label { font-size: 11px; opacity: .72; }
.drama-word-editor .match-phrase { width: 100%; min-height: 42px; resize: vertical; padding: 4px 6px; line-height: 1.3; }
.drama-word-editor .match-phrase:disabled { opacity: .7; cursor: not-allowed; }
.drama-word-editor .match-actions { display: flex; align-items: center; gap: 5px; }
.drama-word-editor .match-reset,
.drama-word-editor .clear-overrides { min-height: 24px; padding: 2px 6px; font-size: 11px; }
.drama-word-editor .match-missing { font-size: 11px; opacity: .72; }
.drama-word-editor .match-filter { margin: 3px 0 4px; }
.drama-word-editor .run-actions { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; }
.drama-word-editor .rule-tools { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 11px; }
.drama-word-editor .rule-tools button { min-height: 27px; }
.drama-word-editor .edit-scope { display: inline-flex; align-items: center; gap: 5px; min-width: 0; white-space: nowrap; cursor: help; font-size: 12px; }
.drama-word-editor .edit-scope select { width: 128px; min-height: 27px; padding: 3px 5px; }
.drama-word-editor .target-duration { display: inline-flex; align-items: center; gap: 5px; white-space: nowrap; cursor: help; font-size: 12px; }
.drama-word-editor .target-duration input { width: 15px; height: 15px; min-height: 0; margin: 0; cursor: pointer; }
.drama-word-editor [hidden] { display: none !important; }
.drama-boundary-review { max-width: min(420px, 88vw); padding: 18px; color: var(--input-text, #eee); background: var(--comfy-menu-bg, #323232); border: 1px solid var(--border-color, #666); border-radius: 8px; font: 14px/1.45 system-ui, sans-serif; }
.drama-boundary-review::backdrop { background: #0008; }
.drama-boundary-review p { margin: 8px 0 16px; }
.drama-boundary-review footer { display: flex; flex-wrap: wrap; gap: 8px; }
.drama-boundary-review button { padding: 5px 9px; cursor: pointer; }
@container (max-width: 440px) {
  .drama-word-editor .rule-head { display: none; }
  .drama-word-editor .rule-scroll { scroll-padding-block-start: 5px; }
  .drama-word-editor .rule { padding-block: 5px; }
  .drama-word-editor .rule-columns {
    grid-template-columns: 16px minmax(0, 1fr) minmax(0, 1fr) 27px;
    grid-template-areas: "number find replace remove" ". scope matches remove";
    gap: 4px 5px;
  }
  .drama-word-editor .rule-index { grid-area: number; }
  .drama-word-editor .rule-find { grid-area: find; }
  .drama-word-editor .rule-replace { grid-area: replace; }
  .drama-word-editor .rule-scope { grid-area: scope; }
  .drama-word-editor .rule-status { grid-area: matches; }
  .drama-word-editor .rule-field span { display: block; padding: 0 1px 2px; font-size: 11px; }
  .drama-word-editor .remove { grid-area: remove; }
  .drama-word-editor .rule-matches { margin-inline: 20px 0; }
  .drama-word-editor .match { grid-template-columns: 18px minmax(0, 1fr); row-gap: 2px; }
  .drama-word-editor .match strong { grid-column: 2; }
  .drama-word-editor .match-text { grid-column: 2; }
}
`;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function button(text, className, onClick) {
  const node = element("button", className, text);
  node.type = "button";
  node.addEventListener("click", onClick);
  return node;
}

function readRows(data, values) {
  if (!data) {
    const row = { find: values.original_word, replace: values.replacement_word, selection: values.selection, phrase_overrides: {} };
    return row.find || row.replace ? [row] : [];
  }
  try {
    const rows = JSON.parse(data);
    if (Array.isArray(rows)) {
      return rows.map(row => ({
        find: String(row?.find ?? ""),
        replace: String(row?.replace ?? ""),
        selection: String(row?.selection ?? ""),
        phrase_overrides: normalizePhraseOverrides(row?.phrase_overrides),
        range_overrides: row?.range_overrides,
      }));
    }
  } catch (error) {
    console.warn("Drama 3 could not restore replacement rows:", error);
  }
  return [];
}

function normalizePhraseOverrides(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const normalized = Object.create(null);
  for (const [key, text] of Object.entries(value)) {
    if (key && typeof text === "string" && text.trim()) normalized[key] = text;
  }
  return normalized;
}

function phraseKey(match) {
  return match?.phrase_key == null ? "" : String(match.phrase_key);
}

function phraseText(match) {
  return match?.phrase_text == null ? "" : String(match.phrase_text);
}

function boundaryRepeat(region, timeline, regions) {
  if (!region.manual || !timeline?.words?.length) return null;
  const tokens = text => String(text).toLowerCase().replaceAll("ё", "е").match(/[\p{L}\p{N}]+/gu) ?? [];
  const phrase = tokens(region.text);
  if (!phrase.length) return null;
  const words = timeline.words;
  let lo = 0, hi = words.length;
  while (lo < hi) {
    const mid = Math.floor((lo + hi) / 2);
    if (words[mid].start < region.end - 0.005) lo = mid + 1;
    else hi = mid;
  }
  while (lo < words.length && !tokens(words[lo].text).length) lo++;
  const next = words[lo];
  if (!next || next.start - region.end > 0.35 || tokens(next.text)[0] !== phrase.at(-1)) return null;
  // Limit extension to a nearby word. ASR can give the final token a several-second trailing pause.
  const following = words[lo + 1];
  const limit = Math.min(timeline.duration, following?.start ?? Infinity,
    regions.find(other => other.key !== region.key && other.start >= region.end)?.start ?? Infinity);
  const end = Math.min(limit, Math.ceil(next.end * 100) / 100);
  return { word: next.text, start: next.start, end: end >= next.end - 0.005 && end - next.start <= 1.5 ? end : null };
}

function askBoundary(region, repeat) {
  const dialog = element("dialog", "drama-boundary-review");
  dialog.setAttribute("aria-label", "Possible repeated word");
  dialog.append(element("strong", null, "Possible repeated word"),
    element("p", null, `Row ${region.rowIndex + 1}: “${region.text.trim()}” ends at ${region.end.toFixed(2)} s. The same word starts in the original at ${repeat.start.toFixed(2)} s. Both may play.`));
  const footer = element("footer");
  dialog.append(footer);
  document.body.append(dialog);
  return new Promise(resolve => {
    function finish(choice) {
      dialog.close();
      dialog.remove();
      resolve(choice);
    }
    if (repeat.end !== null) footer.append(button(`Extend to ${repeat.end.toFixed(2)} s`, null, () => finish("extend")));
    footer.append(button("Keep range", null, () => finish("keep")), button("Cancel", null, () => finish("cancel")));
    dialog.addEventListener("cancel", event => { event.preventDefault(); finish("cancel"); });
    dialog.showModal();
  });
}

function phraseRange(match) {
  const rawStart = match?.phrase_start ?? match?.start;
  const rawEnd = match?.phrase_end ?? match?.end;
  if (rawStart == null || rawEnd == null) return "range unavailable";
  const start = Number(rawStart);
  const end = Number(rawEnd);
  if (!Number.isFinite(start) || !Number.isFinite(end)) return "range unavailable";
  return `${formatTime(start)}–${formatTime(end)}`;
}

function includesMatch(selection, number) {
  if (/^(all|все)$/i.test(selection)) return true;
  return selection.split(",").some(item => {
    const [start, end = start] = item.split("-").map(Number);
    return number >= start && number <= end;
  });
}

function formatTime(seconds) {
  const hundredths = Math.round(seconds * 100);
  const minutes = Math.floor(hundredths / 6000);
  const tail = ((hundredths % 6000) / 100).toFixed(2);
  return minutes ? `${minutes}:${tail.padStart(5, "0")}` : `${tail}s`;
}

function asBoolean(value) {
  return value === true || value === 1 || value === "1" || value === "true";
}

function findSlot(node, direction, name, type) {
  const finder = direction === "input" ? node?.findInputSlot : node?.findOutputSlot;
  if (typeof finder === "function") {
    const index = finder.call(node, name);
    if (Number.isInteger(index) && index >= 0) return index;
  }
  const slots = direction === "input" ? node?.inputs : node?.outputs;
  return (slots ?? []).findIndex(slot => slot?.name === name || slot?.type === type);
}

function findTargetDurationWidget(node) {
  const outputSlot = findSlot(node, "output", "word edit plan", "DRAMA3_WORD_EDIT_PLAN");
  if (outputSlot < 0) return null;

  const targets = typeof node.getOutputNodes === "function" ? node.getOutputNodes(outputSlot) ?? [] : [];
  for (const target of targets) {
    if (target?.type !== "Drama3StereoInfillBridge") continue;
    const editPlanSlot = findSlot(target, "input", "edit_plan", "DRAMA3_WORD_EDIT_PLAN");
    if (editPlanSlot < 0) continue;
    if (typeof target.getInputNode === "function" && target.getInputNode(editPlanSlot) !== node) continue;
    const widget = target.widgets?.find(item => item?.name === "target_duration");
    if (widget) return { node: target, widget };
  }
  return null;
}

app.registerExtension({
  name: "Drama3.VideoWordActions",
  setup() {
    document.head.append(element("style", null, styles));
  },
  loadedGraphNode(node) {
    if (node.type !== "Drama3ReplaceTranscriptWord" || !node.properties?.drama3_word_actions) return;

    const values = Object.fromEntries(node.widgets.map(widget => [widget.name, widget]));
    if (!values.replacements_json || !values.mode || values.drama3_word_actions) return;
    const hidden = ["mode", "occurrence", "original_word", "replacement_word", "selection", "replacements_json", "edit_scope"];
    for (const name of hidden) {
      const widget = values[name];
      if (!widget) continue;
      widget.hidden = true;
      widget.computeSize = () => [0, -4];
    }

    const root = element("div", "drama-word-editor");
    root.addEventListener("pointerdown", event => event.stopPropagation());
    root.addEventListener("dblclick", event => event.stopPropagation());
    root.addEventListener("keydown", event => event.stopPropagation());
    root.addEventListener("wheel", event => event.stopPropagation(), { passive: true });

    const heading = element("div", "rule-columns rule-head");
    heading.append(...["#", "Find", "Replace with", "Apply to", "Matches"].map(label => element("span", null, label)));
    const scroll = element("div", "rule-scroll");
    const list = element("div", "rule-list");
    scroll.append(heading, list);
    const tools = element("div", "rule-tools");
    const commandBar = element("div", "run-actions");
    const rows = [];
    const sharedPhraseOverrides = new Map();
    const phraseEditors = new Map();
    let openRow = null;
    let pendingQueue = null;
    let queueSerial = 0;
    let sourceTimeline = null;
    let matchedRules = "";

    function changeRange(region, start, end) {
      for (const row of rows) {
        const matches = row.result?.matches ?? [];
        if (!Object.hasOwn(row.rangeOverrides, region.key) && !matches.some(m => phraseKey(m) === region.key)) continue;
        if (start == null || end == null) delete row.rangeOverrides[region.key];
        else row.rangeOverrides[region.key] = [start, end];
        for (const match of matches) {
          if (phraseKey(match) !== region.key) continue;
          match.phrase_start = start ?? region.autoStart;
          match.phrase_end = end ?? region.autoEnd;
        }
        renderMatches(row, row.result);
      }
      sync();
      updateTimeline();
    }
    const timeline = createEditTimeline({
      onRangeChange: changeRange,
      onEdit(region) {
        const row = rows[region.rowIndex];
        const editor = row?.phraseEditors.find(item => item.key === region.key);
        if (!editor || editor.textarea.disabled) return;
        openDetails(row, true);
        if (row.filter.value) {
          row.filter.value = "";
          for (const entry of row.matchList.children) entry.hidden = false;
        }
        editor.textarea.focus({ preventScroll: true });
        editor.textarea.scrollIntoView({ block: "nearest", inline: "nearest" });
      },
    });

    function timelineRuleSignature() {
      return JSON.stringify([values.edit_scope?.value, rows.map(row =>
        [row.find.value.trim(), row.replace.value.trim(), row.selection])]);
    }

    function editRegions() {
      const regions = new Map();
      if (sourceTimeline && matchedRules === timelineRuleSignature()) {
        rows.forEach((row, rowIndex) => {
          if (row.phrasePreviewStale || row.result?.error) return;
          const matches = row.result?.matches ?? [];
          for (const match of matches) {
            const selected = match.selected ?? (row.selection
              ? includesMatch(row.selection, match.number) : matches.length === 1);
            const key = phraseKey(match);
            const autoStart = match.auto_start ?? match.phrase_start;
            const autoEnd = match.auto_end ?? match.phrase_end;
            // The server may snap a manual Pause-to-pause hint to measured
            // quiet boundaries.  Prefer the returned effective interval for
            // display; ``row.rangeOverrides`` remains the persisted user hint
            // that will be sent on the next queue run.
            const fallbackRange = row.rangeOverrides[key];
            const [start, end] = [
              match.phrase_start ?? fallbackRange?.[0] ?? match.start,
              match.phrase_end ?? fallbackRange?.[1] ?? match.end,
            ];
            if (!selected || !key || regions.has(key)
              || !Number.isFinite(start) || !Number.isFinite(end) || end <= start) continue;
            regions.set(key, { key, start, end, autoStart, autoEnd, rowIndex, matchNumber: match.number,
              text: sharedPhraseOverrides.get(key) ?? phraseText(match), manual: Object.hasOwn(row.rangeOverrides, key) });
          }
        });
      }
      return [...regions.values()].sort((a, b) => a.start - b.start);
    }

    function updateTimeline() {
      timeline.setData(sourceTimeline, editRegions());
    }

    timeline.button.addEventListener("click", updateTimeline, { capture: true });
    const previousRemoved = node.onRemoved;
    node.onRemoved = function (...args) {
      timeline.dispose();
      return previousRemoved?.apply(this, args);
    };

    function sync() {
      const rules = rows.map(row => {
        const overrides = Object.fromEntries(Object.entries(row.phraseOverrides).map(([key, text]) => [
          key,
          sharedPhraseOverrides.has(key) ? sharedPhraseOverrides.get(key) : text,
        ]).filter(([key, text]) => key && typeof text === "string"));
        const payload = { find: row.find.value, replace: row.replace.value, selection: row.selection };
        if (Object.keys(overrides).length) payload.phrase_overrides = overrides;
        if (Object.keys(row.rangeOverrides).length) payload.range_overrides = row.rangeOverrides;
        return payload;
      });
      const serialized = JSON.stringify(rules);
      if (values.replacements_json.value === serialized) return;
      values.replacements_json.value = serialized;
      values.replacements_json.callback?.(serialized);
      node.setDirtyCanvas?.(true, false);
    }

    function unregisterPhraseEditors(row) {
      for (const editor of row.phraseEditors ?? []) {
        const editors = phraseEditors.get(editor.key);
        editors?.delete(editor);
        if (editors && !editors.size) phraseEditors.delete(editor.key);
      }
      row.phraseEditors = [];
    }

    function registerPhraseEditor(row, editor) {
      if (!editor.key) return;
      if (!phraseEditors.has(editor.key)) phraseEditors.set(editor.key, new Set());
      phraseEditors.get(editor.key).add(editor);
      row.phraseEditors.push(editor);
    }

    function applyPhraseEditor(editor, preserveValue = false) {
      const custom = editor.key && sharedPhraseOverrides.has(editor.key)
        ? sharedPhraseOverrides.get(editor.key)
        : undefined;
      const hasCustom = typeof custom === "string";
      if (!preserveValue) editor.textarea.value = hasCustom ? custom : editor.automatic;
      editor.textarea.disabled = !editor.key || editor.stale;
      editor.textarea.placeholder = editor.stale
        ? "Selection changed; click Find Matches"
        : editor.automatic
          ? ""
          : editor.key
            ? "Automatic text unavailable; enter replacement"
            : "Automatic text unavailable";
      editor.reset.hidden = !hasCustom;
      editor.reset.disabled = !hasCustom;
      editor.entry.dataset.search = [editor.range, editor.context, editor.textarea.value]
        .join(" ").toLocaleLowerCase();
      if (editor.missing) {
        editor.missing.textContent = editor.stale
          ? "Selection changed; click Find Matches to refresh before editing."
          : !editor.key
          ? "Phrase identity unavailable; refresh Matches before editing."
          : editor.automatic
            ? ""
            : "Automatic phrase text unavailable; enter replacement text if needed.";
        editor.missing.hidden = !editor.missing.textContent;
      }
    }

    function refreshPhraseEditors(key, skipEditor = null) {
      for (const editor of phraseEditors.get(key) ?? []) {
        if (editor !== skipEditor) applyPhraseEditor(editor);
      }
    }

    function setPhraseOverride(row, key, text, automatic = "", skipEditor = null) {
      if (!key) return;
      const custom = String(text ?? "").trim() && String(text) !== automatic ? String(text) : null;
      if (custom == null) sharedPhraseOverrides.delete(key);
      else sharedPhraseOverrides.set(key, custom);
      for (const candidate of rows) {
        const hasKey = Object.prototype.hasOwnProperty.call(candidate.phraseOverrides, key)
          || (candidate.result?.matches ?? []).some(match => phraseKey(match) === key);
        if (!hasKey) continue;
        if (custom == null) delete candidate.phraseOverrides[key];
        else candidate.phraseOverrides[key] = custom;
      }
      refreshPhraseEditors(key, skipEditor);
    }

    function mergePhraseOverrides(row, overrides) {
      row.phraseOverrides = Object.create(null);
      for (const [key, text] of Object.entries(normalizePhraseOverrides(overrides))) {
        if (!sharedPhraseOverrides.has(key)) sharedPhraseOverrides.set(key, text);
        row.phraseOverrides[key] = sharedPhraseOverrides.get(key);
      }
    }

    function syncResultOverrides(row, matches) {
      for (const match of matches) {
        const key = phraseKey(match);
        if (!key) continue;
        if (sharedPhraseOverrides.has(key)) {
          row.phraseOverrides[key] = sharedPhraseOverrides.get(key);
        } else if (Object.prototype.hasOwnProperty.call(row.phraseOverrides, key)) {
          sharedPhraseOverrides.set(key, row.phraseOverrides[key]);
        }
      }
    }

    function markPhrasePreviewStale(row) {
      if (!row.result?.matches?.length) return;
      row.phrasePreviewStale = true;
      renderMatches(row, row.result);
    }

    function stalePhraseKeys(result) {
      const structured = Array.isArray(result?.stale_phrase_keys)
        ? result.stale_phrase_keys.filter(key => typeof key === "string" && key)
        : [];
      if (structured.length) return [...new Set(structured)];
      const error = String(result?.error ?? "");
      const match = error.match(/phrase\s+override\s+key\s+['"]([^'"]+)['"]/i);
      return match ? [match[1]] : [];
    }

    function clearPhraseOverrides(row, onlyKeys = null) {
      const keys = new Set(onlyKeys?.length ? onlyKeys : [...Object.keys(row.phraseOverrides), ...Object.keys(row.rangeOverrides)]);
      for (const key of keys) {
        sharedPhraseOverrides.delete(key);
        for (const candidate of rows) {
          delete candidate.phraseOverrides[key];
          delete candidate.rangeOverrides[key];
        }
        refreshPhraseEditors(key);
      }
      row.stalePhraseKeys = [];
      row.clearOverrides.hidden = true;
      sync();
    }

    function hasStalePhraseOverrideError(result) {
      if (stalePhraseKeys(result).length) return true;
      if (result?.phrase_override_error || result?.range_override_error) return true;
      return /(?:stale|outdated|unknown|invalid)[^.!\n]{0,80}(?:phrase[_ ]?(?:key|override)|identity)/i.test(String(result?.error ?? ""));
    }

    function updateLabels() {
      rows.forEach((row, index) => {
        const number = index + 1;
        row.index.textContent = String(number);
        row.find.setAttribute("aria-label", `Find, row ${number}`);
        row.replace.setAttribute("aria-label", `Replace with, row ${number}`);
        row.scope.setAttribute("aria-label", `Apply to, row ${number}`);
        row.remove.setAttribute("aria-label", `Remove row ${number}`);
        updateMatchSummary(row);
      });
    }

    function openDetails(row, reveal = false) {
      if (openRow) {
        openRow.details.hidden = true;
        openRow.summary.setAttribute("aria-expanded", "false");
      }
      openRow = row && !row.summary.disabled ? row : null;
      if (openRow) {
        openRow.details.hidden = false;
        openRow.summary.setAttribute("aria-expanded", "true");
        if (reveal) openRow.details.scrollIntoView({ block: "nearest", inline: "nearest" });
      }
    }

    function updateMatchSummary(row, matches = row.result?.matches ?? []) {
      const problem = !row.help.hidden;
      const error = problem && row.help.dataset.error === "true";
      const count = matches.length;
      const selected = count > 1 ? matches.filter(match => includesMatch(row.selection, match.number)).length : 0;
      row.summary.disabled = !count && !problem;
      row.summary.dataset.error = String(error);
      row.summary.textContent = error ? "Review" : selected ? `${selected}/${count}` : count ? String(count) : problem ? "Choose" : "—";
      const description = problem ? row.help.textContent : selected ? `${selected} of ${count} matches selected` : `${count} ${count === 1 ? "match" : "matches"}`;
      row.summary.title = description;
      row.summary.setAttribute("aria-label", `Row ${row.index.textContent}: ${description}`);
      if (row.summary.disabled && row === openRow) openDetails(null);
    }

    function renderMatches(row, result) {
      const matches = Array.isArray(result?.matches) ? result.matches : [];
      row.help.textContent = result?.error || "";
      row.help.dataset.error = String(Boolean(result?.error));
      row.help.hidden = !row.help.textContent;
      if (row.phrasePreviewStale && matches.length && !row.help.textContent) {
        row.help.textContent = "Selection changed. Click Find Matches to refresh generated phrases.";
        row.help.dataset.error = "false";
        row.help.hidden = false;
      }
      const staleKeys = stalePhraseKeys(result);
      if (staleKeys.length || result) row.stalePhraseKeys = staleKeys;
      row.clearOverrides.hidden = !(hasStalePhraseOverrideError(result) || row.stalePhraseKeys.length);
      row.clearOverrides.textContent = staleKeys.length ? "Clear stale phrase edit" : "Clear phrase edits";
      row.clearOverrides.setAttribute(
        "aria-label",
        staleKeys.length ? "Clear stale per-match phrase edits" : "Clear saved per-match phrase edits",
      );
      updateMatchSummary(row, matches);
      unregisterPhraseEditors(row);
      row.matchList.replaceChildren();
      syncResultOverrides(row, matches);

      for (const match of matches) {
        const entry = element("div", "match");
        const checkSlot = element("span", "match-check");
        const number = match.number ?? "?";
        // ``phrase_start``/``phrase_end`` are authoritative after the server
        // round trip (Pause-to-pause may have widened the raw manual hint to
        // measured quiet edges).  Before a result exists, they still carry
        // the local values updated by the timeline editor.
        const fallbackRange = row.rangeOverrides[phraseKey(match)];
        const bounds = [
          match.phrase_start ?? fallbackRange?.[0] ?? match.start,
          match.phrase_end ?? fallbackRange?.[1] ?? match.end,
        ];
        const range = phraseRange({ ...match, phrase_start: bounds[0], phrase_end: bounds[1] });
        const context = String(match.context ?? "Source context unavailable");
        const rangeLabel = element("strong", null, `#${number} · ${range}`);
        const text = element("div", "match-text");
        const contextNode = element("span", "match-context", context);
        if (!match.context) contextNode.classList.add("match-missing");
        const phraseLabel = element("span", "match-phrase-label", "Generated phrase");
        const textarea = element("textarea", "match-phrase");
        textarea.rows = 2;
        textarea.spellcheck = true;
        textarea.setAttribute("aria-label", `Generated text for match ${number}`);
        const matchKey = phraseKey(match);
        const automatic = phraseText(match);
        const missing = element("span", "match-missing");
        const actions = element("div", "match-actions");
        const reset = button("Reset", "match-reset", () => {
          setPhraseOverride(row, matchKey, null, automatic);
          sync();
        });
        reset.setAttribute("aria-label", `Reset match ${number} to automatic phrase`);
        const editor = {
          key: matchKey,
          automatic,
          stale: row.phrasePreviewStale,
          range: `#${number} · ${range}`,
          context,
          entry,
          textarea,
          reset,
          missing,
        };
        textarea.addEventListener("input", event => {
          event.stopPropagation();
          setPhraseOverride(row, matchKey, textarea.value, automatic, editor);
          applyPhraseEditor(editor, true);
          sync();
        });
        textarea.addEventListener("pointerdown", event => event.stopPropagation());
        textarea.addEventListener("click", event => event.stopPropagation());
        textarea.addEventListener("blur", () => {
          if (!textarea.value.trim()) {
            setPhraseOverride(row, matchKey, null, automatic);
            applyPhraseEditor(editor);
            sync();
          }
        });
        text.append(contextNode, phraseLabel, textarea, actions);
        actions.append(reset, missing);
        entry.append(checkSlot, rangeLabel, text);
        registerPhraseEditor(row, editor);
        applyPhraseEditor(editor);
        if (matches.length > 1) {
          const check = element("input");
          check.type = "checkbox";
          check.checked = includesMatch(row.selection, Number(match.number));
          check.setAttribute("aria-label", `Apply match ${number} in row ${row.index.textContent}`);
          check.addEventListener("change", () => {
            const checks = row.matchList.querySelectorAll('input[type="checkbox"]');
            const selected = matches.filter((item, index) => checks[index]?.checked);
            row.selection = selected.map(item => item.number).join(",");
            row.scope.value = "choose";
            row.phrasePreviewStale = true;
            renderMatches(row, row.result);
            sync();
          });
          checkSlot.append(check);
        }
        entry.dataset.search = [range, context, textarea.value].join(" ").toLocaleLowerCase();
        row.matchList.append(entry);
      }
      row.filter.hidden = matches.length <= 8;
      row.filter.value = "";
    }

    function addRow(data = {}, autofocus = false) {
      const line = element("section", "rule");
      const columns = element("div", "rule-columns");
      const find = element("input");
      find.value = data.find ?? "";
      find.title = find.value;
      find.placeholder = "Word or phrase";
      const replacement = element("input");
      replacement.value = data.replace ?? "";
      replacement.title = replacement.value;
      replacement.placeholder = "New text";
      const scope = element("select");
      for (const [value, label] of [["auto", "Auto"], ["all", "All matches"], ["choose", "Choose…"]]) {
        const option = element("option", null, label);
        option.value = value;
        scope.append(option);
      }
      const selection = data.selection ?? "";
      scope.value = /^(all|все)$/i.test(selection) ? "all" : selection ? "choose" : "auto";

      const help = element("p", "rule-help");
      help.hidden = true;
      help.setAttribute("role", "status");
      const details = element("div", "rule-matches");
      details.hidden = true;
      const summary = button("—", "rule-summary", () => openDetails(row === openRow ? null : row, true));
      summary.disabled = true;
      summary.setAttribute("aria-expanded", "false");
      const index = element("span", "rule-index");
      index.setAttribute("aria-hidden", "true");
      const filter = element("input", "match-filter");
      filter.type = "search";
      filter.placeholder = "Filter by time or text";
      filter.setAttribute("aria-label", "Filter matches");
      const matchList = element("div", "match-list");
      filter.addEventListener("input", () => {
        const term = filter.value.trim().toLocaleLowerCase();
        for (const entry of matchList.children) entry.hidden = !(entry.dataset.search ?? "").includes(term);
      });
      const clearOverrides = button("Clear phrase edits", "clear-overrides", () => clearPhraseOverrides(row, row.stalePhraseKeys));
      clearOverrides.hidden = true;
      clearOverrides.setAttribute("aria-label", "Clear saved per-match phrase edits");
      clearOverrides.title = "Remove saved per-match text and use automatic phrases on the next run.";
      details.append(help, clearOverrides, filter, matchList);

      const row = {
        find,
        replace: replacement,
        scope,
        index,
        help,
        details,
        summary,
        clearOverrides,
        filter,
        matchList,
        selection,
        result: null,
        phrasePreviewStale: false,
        stalePhraseKeys: [],
        phraseOverrides: Object.create(null),
        rangeOverrides: Object.assign(Object.create(null), Object.fromEntries(
          data.range_overrides && typeof data.range_overrides === "object" && !Array.isArray(data.range_overrides)
            ? Object.entries(data.range_overrides).filter(([, v]) =>
              Array.isArray(v) && v.length === 2 && v.every(Number.isFinite) && v[0] >= 0 && v[1] > v[0])
            : []
        )),
        phraseEditors: [],
      };
      mergePhraseOverrides(row, data.phrase_overrides);
      row.remove = button("×", "remove", () => {
        if (row === openRow) openDetails(null);
        unregisterPhraseEditors(row);
        rows.splice(rows.indexOf(row), 1);
        line.remove();
        if (!rows.length) addRow({}, true);
        updateLabels();
        sync();
      });
      row.remove.title = "Remove row";
      find.addEventListener("input", () => {
        find.title = find.value;
        row.selection = "";
        row.scope.value = "auto";
        row.result = null;
        row.phrasePreviewStale = false;
        renderMatches(row);
        sync();
      });
      replacement.addEventListener("input", () => {
        replacement.title = replacement.value;
        row.result = null;
        row.phrasePreviewStale = false;
        renderMatches(row);
        sync();
      });
      scope.addEventListener("change", () => {
        row.selection = scope.value === "all" ? "all" : "";
        row.phrasePreviewStale = Boolean(row.result?.matches?.length);
        renderMatches(row, row.result);
        if (scope.value === "all" && !row.phrasePreviewStale) row.help.hidden = true;
        if (scope.value === "choose" && !(row.result?.matches?.length)) {
          row.help.hidden = false;
          row.help.dataset.error = "false";
          row.help.textContent = "Click Find Matches, then tick the occurrences to change.";
        }
        updateMatchSummary(row);
        if (scope.value === "choose") openDetails(row, true);
        sync();
      });

      function field(label, name, input) {
        const group = element("div", `rule-field rule-${name}`);
        const caption = element("span", null, label);
        caption.setAttribute("aria-hidden", "true");
        group.append(caption, input);
        return group;
      }

      columns.append(index, field("Find", "find", find), field("Replace with", "replace", replacement),
        field("Apply to", "scope", scope), field("Matches", "status", summary), row.remove);
      line.append(columns, details);
      list.append(line);
      rows.push(row);
      updateLabels();
      if (autofocus) find.focus();
    }

    tools.append(button("+ Add row", null, () => {
      addRow({}, true);
      sync();
    }));
    const editScopeWidget = values.edit_scope;
    if (editScopeWidget) {
      const editScopeLabel = element("label", "edit-scope");
      const editScopeSelect = element("select");
      const nativeValues = Array.isArray(editScopeWidget.options?.values) && editScopeWidget.options.values.length >= 2
        ? editScopeWidget.options.values.slice(0, 2)
        : ["Word context", "Pause to pause"];
      const editScopeOptions = [
        { label: "Word context", value: nativeValues.find(value => /word|context/i.test(String(value))) ?? nativeValues[0] },
        { label: "Pause to pause", value: nativeValues.find(value => /pause/i.test(String(value))) ?? nativeValues[1] },
      ];
      editScopeLabel.title = "Choose the audio context used around each word edit.";
      editScopeSelect.setAttribute("aria-label", "Edit scope");
      editScopeSelect.id = `drama3-edit-scope-${node.id ?? "word"}`;
      editScopeLabel.htmlFor = editScopeSelect.id;
      for (const optionValue of editScopeOptions) {
        const option = element("option", null, optionValue.label);
        option.value = optionValue.value;
        editScopeSelect.append(option);
      }
      const savedValue = node.properties.drama3_edit_scope;
      const initialOption = editScopeOptions.find(option => option.value === savedValue || option.label === savedValue)
        ?? editScopeOptions.find(option => option.value === editScopeWidget.value || option.label === editScopeWidget.value)
        ?? editScopeOptions[0];
      const initialValue = initialOption.value;
      if (editScopeWidget.value !== initialValue) {
        editScopeWidget.value = initialValue;
        editScopeWidget.callback?.(initialValue);
      }
      editScopeSelect.value = initialValue;
      editScopeSelect.addEventListener("change", () => {
        const value = editScopeSelect.value;
        node.setProperty("drama3_edit_scope", value);
        editScopeWidget.value = value;
        editScopeWidget.callback?.(value);
        node.setDirtyCanvas?.(true, false);
        rows.forEach(markPhrasePreviewStale);
      });
      editScopeLabel.append(element("span", null, "Edit scope"), editScopeSelect);
      tools.append(editScopeLabel);
    }
    const targetDuration = findTargetDurationWidget(node);
    if (targetDuration) {
      const targetDurationHelp = "Ask the model to generate audio matching the selected slot duration.";
      const targetDurationLabel = element("label", "target-duration");
      targetDurationLabel.title = targetDurationHelp;
      const targetDurationInput = element("input");
      targetDurationInput.type = "checkbox";
      const savedValue = node.properties.drama3_target_duration;
      if (typeof savedValue === "boolean" && asBoolean(targetDuration.widget.value) !== savedValue) {
        targetDuration.widget.value = savedValue;
        targetDuration.widget.callback?.(savedValue);
      }
      targetDurationInput.checked = asBoolean(targetDuration.widget.value);
      targetDurationInput.title = targetDurationHelp;
      targetDurationInput.setAttribute("aria-label", "Target duration");
      targetDurationInput.addEventListener("change", () => {
        const value = targetDurationInput.checked;
        node.setProperty("drama3_target_duration", value);
        targetDuration.widget.value = value;
        targetDuration.widget.callback?.(value);
        targetDuration.node.setDirtyCanvas?.(true, false);
        node.setDirtyCanvas?.(true, false);
      });
      targetDurationLabel.append(targetDurationInput, element("span", null, "Target duration"));
      tools.append(targetDurationLabel);
    }
    tools.append(timeline.button);

    function rowIdentity(row) {
      return {
        find: String(row.find.value ?? "").trim(),
        replace: String(row.replace.value ?? "").trim(),
        selection: String(row.selection ?? "").trim(),
        scope: String(row.scope.value ?? ""),
        editScope: String(node.properties?.drama3_edit_scope ?? values.edit_scope?.value ?? ""),
      };
    }

    function sameRowIdentity(row, snapshot) {
      const current = rowIdentity(row);
      return current.find === snapshot.find
        && current.replace === snapshot.replace
        && current.selection === snapshot.selection
        && current.scope === snapshot.scope
        && current.editScope === snapshot.editScope;
    }

    function outputRowMatches(row, outputRow) {
      const replacement = outputRow?.replacement ?? outputRow?.replace;
      if (!outputRow || outputRow.find == null || replacement == null || outputRow.selection == null
        || !sameRowIdentity(row, {
        find: outputRow.find,
        replace: replacement,
        selection: outputRow.selection,
        scope: row.scope.value,
        editScope: rowIdentity(row).editScope,
      })) return false;
      return true;
    }

    const buttons = actions.map(([label, mode]) => button(label, label === "Replace" ? "primary" : null, async () => {
      if (label === "Replace" && rows.some(row => Object.keys(row.rangeOverrides).length)) {
        if (!sourceTimeline || matchedRules !== timelineRuleSignature()) {
          guardNote.textContent = "Refreshing word timings. Click Replace again after Find Matches finishes.";
          guardNote.hidden = false;
          buttons[1].click();
          return;
        }
        const regions = editRegions();
        const extensions = [];
        for (const region of regions) {
          const repeat = boundaryRepeat(region, sourceTimeline, regions);
          if (!repeat) continue;
          const choice = await askBoundary(region, repeat);
          if (choice === "extend") {
            extensions.push([region, repeat.end]);
          } else if (choice !== "keep") return;
        }
        for (const [region, end] of extensions) changeRange(region, region.start, end);
        guardNote.hidden = true;
      }
      sync();
      values.mode.value = mode;
      values.mode.callback?.(mode);
      const request = {
        id: ++queueSerial,
        mode,
        rows: rows.map(row => ({ row, identity: rowIdentity(row) })),
      };
      pendingQueue = request;
      for (const control of buttons) control.disabled = true;
      try {
        await app.queuePrompt(0, 1);
      } finally {
        if (pendingQueue === request) pendingQueue = null;
        for (const control of buttons) control.disabled = false;
      }
    }));
    commandBar.append(...buttons);
    const guardNote = element("span", "rule-help");
    guardNote.setAttribute("role", "status");
    guardNote.hidden = true;
    tools.append(guardNote);

    const previous = node.onExecuted;
    node.onExecuted = function (output) {
      previous?.apply(this, arguments);
      const result = output?.drama3_matches?.[0];
      if (!result) return;
      const request = pendingQueue;
      if (request && (rows.length !== request.rows.length
        || request.rows.some(snapshot => !rows.includes(snapshot.row) || !sameRowIdentity(snapshot.row, snapshot.identity)))) {
        if (pendingQueue === request) pendingQueue = null;
        return;
      }
      const byIndex = new Map((Array.isArray(result.rows) ? result.rows : []).map(item => [item.index, item]));
      rows.forEach((row, index) => {
        const match = byIndex.get(index + 1);
        row.result = outputRowMatches(row, match) ? match : null;
        row.phrasePreviewStale = false;
      });
      sourceTimeline = result.timeline ?? null;
      const rulesMatch = [...byIndex].every(([index]) => rows[index - 1]?.result)
        && rows.every(row => !(row.find.value.trim() || row.replace.value.trim()) || row.result);
      const scopeMatches = !result.edit_scope || result.edit_scope === values.edit_scope?.value;
      matchedRules = result.kind !== "transcribe" && rulesMatch && scopeMatches ? timelineRuleSignature() : "";
      if (!guardNote.hidden && matchedRules) guardNote.textContent = "Word timings ready. Click Replace to check the ranges.";
      updateTimeline();
      const unresolved = rows.find(row => row.result?.error || (row.result?.matches?.length > 1 && !row.selection));
      for (const row of rows) renderMatches(row, row.result);
      sync();
      if (unresolved) openDetails(unresolved, true);
      if (pendingQueue === request) pendingQueue = null;
    };

    const legacy = Object.fromEntries(["original_word", "replacement_word", "selection"].map(name => [name, values[name]?.value ?? ""]));
    const saved = readRows(values.replacements_json.value, legacy);
    (saved.length ? saved : [{}]).forEach(row => addRow(row));
    root.append(tools, scroll, commandBar);
    let widget;
    widget = node.addDOMWidget("drama3_word_actions", "div", root, {
      serialize: false,
      hideInPanel: true,
      surfaces: { canvas: "shown", vueNode: "shown", panel: "never" },
      getMinHeight: () => 328,
      onDraw(w) {
        if (w && w.width !== undefined) w.width = undefined;
      },
      afterResize() {
        if (this && this.width !== undefined) this.width = undefined;
        if (widget && widget.width !== undefined) widget.width = undefined;
      },
    });
    widget.serialize = false;
    sync();
  },
});
