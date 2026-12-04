import test from "node:test";
import assert from "node:assert/strict";

function installDomShim() {
  class FakeEvent {
    constructor(type, props = {}) {
      this.type = type;
      this.defaultPrevented = false;
      this.propagationStopped = false;
      Object.assign(this, props);
    }
    preventDefault() { this.defaultPrevented = true; }
    stopPropagation() { this.propagationStopped = true; }
  }

  class FakeClassList {
    constructor(el) { this.el = el; this.set = new Set(); }
    add(...names) { names.forEach(n => this.set.add(n)); }
    remove(...names) { names.forEach(n => this.set.delete(n)); }
    contains(n) { return this.set.has(n); }
  }

  class FakeStyle {
    constructor() { this.map = new Map(); }
    setProperty(k, v) { this.map.set(k, String(v)); }
    getPropertyValue(k) { return this.map.get(k) ?? ""; }
  }

  class FakeCanvasContext {
    clearRect() {}
    fillRect() {}
    strokeRect() {}
    beginPath() {}
    moveTo() {}
    lineTo() {}
    closePath() {}
    stroke() {}
    fill() {}
    fillText() {}
    setTransform() {}
    measureText(text) { return { width: String(text).length * 7 }; }
  }

  class FakeElement {
    constructor(tagName) {
      this.tagName = String(tagName).toUpperCase();
      this.children = [];
      this.parentNode = null;
      this.listeners = new Map();
      this.dataset = {};
      this.attributes = new Map();
      this.style = new FakeStyle();
      this.classList = new FakeClassList(this);
      this.hidden = false;
      this.disabled = false;
      this.open = false;
      this.value = "";
      this.checked = false;
      this.textContent = "";
      this.title = "";
      this.clientWidth = 800;
      this.scrollLeft = 0;
      this.tabIndex = -1;
      this.readyState = 0;
      this.currentTime = 0;
      this.isConnected = true;
      this.playCalls = 0;
      this.pauseCalls = 0;
    }
    get className() { return [...this.classList.set].join(" "); }
    set className(val) {
      this.classList.set = new Set(String(val ?? "").split(/\s+/).filter(Boolean));
    }
    append(...nodes) {
      for (const n of nodes) {
        if (typeof n === "string") continue;
        n.parentNode = this;
        this.children.push(n);
      }
    }
    replaceChildren(...nodes) {
      this.children = [];
      this.append(...nodes);
    }
    remove() {
      if (this.parentNode) {
        this.parentNode.children = this.parentNode.children.filter(c => c !== this);
        this.parentNode = null;
      }
    }
    contains(node) {
      let cur = node;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentNode;
      }
      return false;
    }
    addEventListener(type, fn, opts = {}) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push({ fn, once: Boolean(opts?.once) });
    }
    removeEventListener(type, fn) {
      const list = this.listeners.get(type);
      if (!list) return;
      this.listeners.set(type, list.filter(entry => entry.fn !== fn));
    }
    dispatchEvent(event) {
      const ev = event instanceof FakeEvent ? event : new FakeEvent(event.type, event);
      ev.target ??= this;
      const list = [...(this.listeners.get(ev.type) ?? [])];
      for (const entry of list) {
        if (entry.once) this.removeEventListener(ev.type, entry.fn);
        entry.fn.call(this, ev);
      }
      return !ev.defaultPrevented;
    }
    setAttribute(name, val) { this.attributes.set(name, String(val)); }
    getAttribute(name) { return this.attributes.get(name) ?? null; }
    removeAttribute(name) {
      this.attributes.delete(name);
      if (name === "open") this.open = false;
      if (name === "src") this.src = "";
    }
    getBoundingClientRect() { return { left: 0, top: 0, width: 800, height: 320 }; }
    getContext() { return new FakeCanvasContext(); }
    focus() { document.activeElement = this; }
    scrollIntoView() {}
    showModal() { this.open = true; }
    close() { this.open = false; this.dispatchEvent(new FakeEvent("close")); }
    click() { this.dispatchEvent(new FakeEvent("click")); }
    load() {}
    play() { this.playCalls += 1; return Promise.resolve(); }
    pause() { this.pauseCalls += 1; }
    querySelectorAll(selector) {
      const results = [];
      const visit = node => {
        for (const child of node.children) {
          if (selector === 'input[type="checkbox"]' && child.tagName === "INPUT" && child.type === "checkbox") {
            results.push(child);
          }
          visit(child);
        }
      };
      visit(this);
      return results;
    }
    querySelector(selector) {
      const matchClass = selector.startsWith(".") ? selector.slice(1) : null;
      const visit = node => {
        for (const child of node.children) {
          if (matchClass && child.classList.contains(matchClass)) return child;
          const nested = visit(child);
          if (nested) return nested;
        }
        return null;
      };
      return visit(this);
    }
  }

  const head = new FakeElement("head");
  const body = new FakeElement("body");
  const document = {
    head,
    body,
    documentElement: body,
    activeElement: body,
    createElement: tag => new FakeElement(tag),
  };

  let registeredExtension = null;
  const winListeners = new Map();
  const win = {
    document,
    setTimeout,
    clearTimeout,
    requestAnimationFrame: cb => setTimeout(cb, 0),
    cancelAnimationFrame: id => clearTimeout(id),
    devicePixelRatio: 1,
    addEventListener(type, fn) {
      if (!winListeners.has(type)) winListeners.set(type, []);
      winListeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = winListeners.get(type);
      if (list) winListeners.set(type, list.filter(item => item !== fn));
    },
    comfyAPI: {
      app: {
        app: {
          registerExtension(ext) { registeredExtension = ext; },
          async queuePrompt() {},
        },
      },
    },
  };

  globalThis.window = win;
  globalThis.document = document;
  globalThis.HTMLElement = FakeElement;
  globalThis.ResizeObserver = class { observe() {} disconnect() {} };

  return { FakeEvent, document, getRegisteredExtension: () => registeredExtension };
}

const shim = installDomShim();
const { createEditTimeline } = await import("../custom_nodes/drama3_audio_bridge/web/edit_timeline.js");
await import("../custom_nodes/drama3_audio_bridge/web/word_actions.js");

test("edit_timeline handles Escape on dirty inputs without closing dialog and cleans audio listeners", async () => {
  const ranges = [];
  const tl = createEditTimeline({
    onRangeChange: (region, start, end) => ranges.push({ key: region.key, start, end }),
  });
  tl.setData(
    {
      duration: 5.0,
      peaks: [[-0.5, 0.5], [-0.4, 0.4]],
      words: [{ text: "привет", start: 1.0, end: 1.5 }],
      preview: { clip_url: "/drama3/audition/" + "a".repeat(64) + ".wav" },
    },
    [{ key: "k1", start: 1.0, end: 1.5, autoStart: 1.0, autoEnd: 1.5, text: "пока", rowIndex: 0, matchNumber: 1 }],
  );

  tl.button.click();
  const dialog = shim.document.body.children.find(el => el.classList.contains("drama-edit-timeline-dialog"));
  assert.ok(dialog?.open, "timeline dialog should open");

  const startInput = dialog.querySelector(".drama-edit-timeline-range-controls")?.children?.[0]?.children?.[0];
  const cancelButton = dialog.querySelector(".drama-edit-timeline-cancel");
  const playButton = dialog.querySelector(".drama-edit-timeline-play");
  const audio = dialog.children.find(el => el.tagName === "AUDIO");
  assert.ok(startInput && cancelButton && playButton && audio);

  // Dirty the Start input and press Escape -> cancels input edit without closing dialog.
  startInput.value = "1.20";
  startInput.dispatchEvent(new shim.FakeEvent("input"));
  assert.equal(cancelButton.disabled, false);

  const esc = new shim.FakeEvent("keydown", { key: "Escape" });
  startInput.dispatchEvent(esc);
  assert.equal(esc.propagationStopped, true);
  assert.equal(dialog.open, true);
  assert.equal(cancelButton.disabled, true);
  assert.equal(startInput.value, "1.00");

  // Trigger rapid Play selection before metadata arrives, then Stop -> listeners must not accumulate.
  audio.readyState = 0;
  playButton.click();
  playButton.click();
  assert.equal((audio.listeners.get("loadedmetadata") ?? []).length, 1);
  assert.equal((audio.listeners.get("canplay") ?? []).length, 1);
  dialog.querySelector(".drama-edit-timeline-stop").click();
  assert.equal((audio.listeners.get("loadedmetadata") ?? []).length, 0);
  assert.equal((audio.listeners.get("canplay") ?? []).length, 0);

  // Dialog cancel cancels dirty input first, then closes on a second cancel.
  startInput.value = "1.10";
  startInput.dispatchEvent(new shim.FakeEvent("input"));
  dialog.dispatchEvent(new shim.FakeEvent("cancel"));
  assert.equal(dialog.open, true);
  assert.equal(cancelButton.disabled, true);
  dialog.dispatchEvent(new shim.FakeEvent("cancel"));
  assert.equal(dialog.open, false);

  tl.dispose();
});

test("word_actions registers extension, validates persisted range_overrides, and runs boundary guard", () => {
  const ext = shim.getRegisteredExtension();
  assert.ok(ext);
  ext.setup();

  const widgets = [
    { name: "mode", value: "Расшифровать" },
    { name: "occurrence", value: "last" },
    { name: "original_word", value: "" },
    { name: "replacement_word", value: "" },
    { name: "selection", value: "" },
    {
      name: "replacements_json",
      value: JSON.stringify([
        {
          find: "старый",
          replace: "новый",
          selection: "1",
          range_overrides: {
            valid_key: [0.5, 1.2],
            bad_inverted: [2.0, 1.0],
            bad_negative: [-0.5, 1.0],
            bad_nan: [0.1, Number.NaN],
          },
        },
      ]),
    },
    { name: "edit_scope", value: "Pause to pause", options: { values: ["Word context", "Pause to pause"] } },
  ];

  let domRoot = null;
  let domOptions = null;
  let domWidget = null;
  const node = {
    id: 8,
    type: "Drama3ReplaceTranscriptWord",
    properties: { drama3_word_actions: true },
    widgets,
    getOutputNodes: () => [],
    setProperty(k, v) { this.properties[k] = v; },
    addDOMWidget(name, _tag, el, options) {
      domRoot = el;
      domOptions = options;
      const w = { name, serialize: false };
      domWidget = w;
      widgets.push(w);
      return w;
    },
  };

  ext.loadedGraphNode(node);
  assert.ok(domRoot);
  assert.ok(domOptions);
  assert.equal(domOptions.hideInPanel, true);
  assert.deepEqual(domOptions.surfaces, { canvas: "shown", vueNode: "shown", panel: "never" });

  // Simulate ComfyUI Right Side Panel / WidgetLegacy pinning widget.width = 220.
  domWidget.width = 220;
  domOptions.onDraw(domWidget);
  assert.equal(domWidget.width, undefined);

  domWidget.width = 220;
  domOptions.afterResize();
  assert.equal(domWidget.width, undefined);

  const saved = JSON.parse(widgets.find(w => w.name === "replacements_json").value);
  assert.deepEqual(saved[0].range_overrides, { valid_key: [0.5, 1.2] });

  // Simulate backend execution result returning matched phrase + timeline.
  node.onExecuted({
    drama3_matches: [{
      kind: "find",
      edit_scope: "Pause to pause",
      timeline: { duration: 3.0, peaks: [[-0.2, 0.2]], words: [{ text: "старый", start: 0.5, end: 1.0 }] },
      rows: [{
        index: 1,
        find: "старый",
        replacement: "новый",
        selection: "1",
        error: "",
        matches: [{
          number: 1,
          start: 0.5,
          end: 1.0,
          phrase_key: "valid_key",
          phrase_text: "новый",
          auto_start: 0.5,
          auto_end: 1.0,
          phrase_start: 0.5,
          phrase_end: 1.2,
          selected: true,
          context: "старый друг",
        }],
      }],
    }],
  });

  const textarea = domRoot.querySelector(".match-phrase");
  assert.ok(textarea);
  assert.equal(textarea.value, "новый");
  node.onRemoved();
});
