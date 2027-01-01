// Chess Arena — frontend application controller.

import { api } from "./api.js";
import { Board } from "./board.js";
import { createPieceSvg, isWhiteSymbol } from "./pieces.js";

const $ = (id) => document.getElementById(id);
const cap = (s) => (s ? s[0].toUpperCase() + s.slice(1) : "");

let providers = [];
let provMeta = new Map();
let state = null;
let board = null;
let ws = null;
let wsRetry = 0;
let reconnectTimer = null;
let pollTimer = null;
let clockBase = null;
let resultShownFor = null;
let pendingPromotion = null;
let activeTab = "history";
let lastChatSeq = 0;
let settingsClock = null;
let setupClock = null;
let localTimer = null;

let currentActivity = null;
let activityOpen = false;
let contextOpen = false;
let contextSide = "white";
let localOptions = {};
let memoryMatches = [];
let memorySelected = null;
let audioCtx = null;
let activeNav = "play";
let spectateMatches = null;
let historyMatches = null;
let historySelected = null;
let historyBoard = null;

const els = { white: null, black: null };
const sideKind = { white: "ai", black: "ai" };

// ------------------------------------------------------- arena options model
const OPTIONS_STORAGE_KEY = "chessArenaOptionsV1";
const OPTION_DEFS = [
  { key: "activity_panel", type: "bool", label: "Thinking & activity panel", def: true },
  { key: "streaming", type: "bool", label: "Stream output by default", def: true },
  { key: "ai_commentary", type: "bool", label: "Optional AI commentary (max 10 words)", def: true },
  { key: "post_game_reviews", type: "bool", label: "Post-game final reviews", def: true },
  { key: "previous_match_memory", type: "bool", label: "Persistent match memory", def: true },
  { key: "undo", type: "bool", label: "Human undo (Human vs AI only)", def: true },
  {
    key: "memory_scope",
    type: "select",
    label: "Memory scope",
    def: "shared",
    options: [
      ["shared", "Shared (both players)"],
      ["isolated", "Isolated per player"],
    ],
  },
  { key: "memory_budget_chars", type: "number", label: "Memory context budget (chars)", def: 7000, min: 500, max: 60000, step: 500 },
  { key: "time_warnings", type: "bool", label: "Dynamic time warnings", def: true },
  { key: "animations", type: "bool", label: "Board & result animations", def: true },
  { key: "sound", type: "bool", label: "Sound effects", def: false },
  { key: "provider_retries", type: "number", label: "Provider retries (0–10)", def: 3, min: 0, max: 10, step: 1 },
  { key: "invalid_retries", type: "number", label: "Invalid-move retries (0–10)", def: 5, min: 0, max: 10, step: 1 },
  { key: "retry_delay_s", type: "number", label: "Retry base delay (s, blank = default)", def: null, min: 0, max: 60, step: 0.5, nullable: true },
];
const optionInputs = { setup: {}, settings: {} };

function defaultOptions() {
  const out = {};
  for (const def of OPTION_DEFS) out[def.key] = def.def;
  return out;
}

function loadSavedOptions() {
  const out = defaultOptions();
  try {
    const raw = window.localStorage.getItem(OPTIONS_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object") {
        for (const def of OPTION_DEFS) {
          if (Object.prototype.hasOwnProperty.call(parsed, def.key)) out[def.key] = parsed[def.key];
        }
      }
    }
  } catch {
    /* localStorage unavailable — defaults are fine */
  }
  return out;
}

function saveOptions(opts) {
  try {
    window.localStorage.setItem(OPTIONS_STORAGE_KEY, JSON.stringify(opts));
  } catch {
    /* ignore quota / privacy mode */
  }
}

function buildOptionsUI(container, slot) {
  if (!container) return;
  container.innerHTML = "";
  optionInputs[slot] = {};
  for (const def of OPTION_DEFS) {
    const label = document.createElement("label");
    label.className = "option-item" + (def.type === "bool" ? " option-bool" : "");
    const span = document.createElement("span");
    span.textContent = def.label;
    label.appendChild(span);
    let input;
    if (def.type === "bool") {
      input = document.createElement("input");
      input.type = "checkbox";
      input.checked = Boolean(def.def);
    } else if (def.type === "select") {
      input = document.createElement("select");
      for (const [val, text] of def.options) {
        const o = document.createElement("option");
        o.value = val;
        o.textContent = text;
        input.appendChild(o);
      }
      input.value = def.def;
    } else {
      input = document.createElement("input");
      input.type = "number";
      input.min = String(def.min);
      input.max = String(def.max);
      input.step = String(def.step);
      if (def.nullable) input.placeholder = "default";
      input.value = def.def === null || def.def === undefined ? "" : String(def.def);
    }
    input.dataset.optionKey = def.key;
    input.setAttribute("aria-label", def.label);
    label.appendChild(input);
    container.appendChild(label);
    optionInputs[slot][def.key] = input;
  }
}

function writeOptionsTo(slot, opts) {
  const inputs = optionInputs[slot] || {};
  for (const def of OPTION_DEFS) {
    const input = inputs[def.key];
    if (!input) continue;
    const val = Object.prototype.hasOwnProperty.call(opts, def.key) ? opts[def.key] : def.def;
    if (def.type === "bool") input.checked = Boolean(val);
    else input.value = val === null || val === undefined ? "" : String(val);
  }
}

function readOptionsFrom(slot) {
  const inputs = optionInputs[slot] || {};
  const out = {};
  for (const def of OPTION_DEFS) {
    const input = inputs[def.key];
    if (!input) continue;
    if (def.type === "bool") {
      out[def.key] = Boolean(input.checked);
    } else if (def.type === "select") {
      out[def.key] = input.value;
    } else {
      const raw = input.value.trim();
      if (raw === "") {
        if (def.nullable) out[def.key] = null;
        continue;
      }
      const num = Number(raw);
      out[def.key] = Number.isFinite(num) ? num : raw;
    }
  }
  return out;
}

function applyLocalOptions(opts) {
  localOptions = { ...defaultOptions(), ...(opts || {}) };
  if (typeof soundPrefs !== "undefined") {
    soundPrefs.enabled = Boolean(localOptions.sound);
    if (typeof window.__workSoundSync === "function") window.__workSoundSync();
  }
  const animationsOn = localOptions.animations !== false;
  document.body.classList.toggle("animations-off", !animationsOn);
  document.body.classList.toggle("sound-on", Boolean(localOptions.sound));
  const panel = $("activity-panel");
  if (panel) panel.hidden = localOptions.activity_panel === false;
}

// ------------------------------------------------------------------ helpers
function fmtDuration(sec) {
  if (sec === null || sec === undefined) return "unlimited";
  const s = Math.max(0, Number(sec));
  if (!Number.isFinite(s)) return "∞";
  if (s < 60) {
    if (Math.abs(s - Math.round(s)) < 0.05) return `${Math.round(s)}s`;
    return `${s.toFixed(1)}s`;
  }
  const total = Math.ceil(s);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const r = total % 60;
  if (h) return `${h}h ${String(m).padStart(2, "0")}m`;
  if (r === 0) return `${m}m`;
  return `${m}m ${String(r).padStart(2, "0")}s`;
}

function fmtClock(sec) {
  if (sec === null || sec === undefined) return "∞";
  const s = Math.max(0, Number(sec));
  if (sec !== null && sec < 10) return `${s.toFixed(1)}s`;
  const total = Math.ceil(s);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const r = total % 60;
  if (h) return `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
  return `${m}:${String(r).padStart(2, "0")}`;
}

function fmtMs(ms) {
  if (ms === null || ms === undefined) return "—";
  const n = Number(ms);
  if (!Number.isFinite(n)) return "—";
  if (n < 1000) return `${Math.round(n)} ms`;
  return `${(n / 1000).toFixed(2)} s`;
}

function levelLabel(level) {
  const map = {
    auto: "Auto",
    off: "Off (disable thinking)",
    minimal: "Minimal",
    low: "Low",
    medium: "Medium",
    high: "High",
    xhigh: "Extra High",
    max: "Max",
    ultra: "Ultra",
  };
  return map[level] || cap(level);
}

function timeStr(ts) {
  try {
    return new Date(ts * 1000).toLocaleTimeString([], { hour12: false });
  } catch {
    return "";
  }
}

function toast(message, kind = "", ttl = 4000) {
  const container = $("toast-container");
  if (!container) return;
  const el = document.createElement("div");
  el.className = `toast ${kind}`.trim();
  el.textContent = String(message || "");
  container.appendChild(el);
  setTimeout(() => {
    el.style.opacity = "0";
    el.style.transition = "opacity 0.3s ease";
    setTimeout(() => el.remove(), 320);
  }, ttl);
}

function openModal(id) {
  const el = $(id);
  if (el) el.hidden = false;
}
function closeModal(id) {
  if (id === "settings-modal" && currentWorkPage === "settings") return;
  if (id === "memory-modal" && currentWorkPage === "ai-memory") return;
  const el = $(id);
  if (el) el.hidden = true;
}

// ------------------------------------------------------------- setup panels
function getSideEls(side) {
  const p = $(`${side}-setup`);
  return {
    panel: p,
    segBtns: [...p.querySelectorAll(".seg-btn")],
    aiFields: p.querySelector(".ai-fields"),
    humanFields: p.querySelector(".human-fields"),
    provider: p.querySelector(".f-provider"),
    base: p.querySelector(".f-base"),
    key: p.querySelector(".f-key"),
    envHint: p.querySelector(".env-hint"),
    model: p.querySelector(".f-model"),
    datalist: $(`${side}-model-list`),
    refresh: p.querySelector(".f-refresh"),
    effort: p.querySelector(".f-effort"),
    test: p.querySelector(".f-test"),
    capNote: p.querySelector(".cap-note"),
    temp: p.querySelector(".f-temp"),
    maxtok: p.querySelector(".f-maxtok"),
    manual: p.querySelector(".f-manual"),
    manualParam: p.querySelector(".f-manual-param"),
    stream: p.querySelector(".f-stream"),
    genTimeout: p.querySelector(".f-gen-timeout"),
    connectTimeout: p.querySelector(".f-connect-timeout"),
    headerTimeout: p.querySelector(".f-header-timeout"),
    firstTokenTimeout: p.querySelector(".f-first-token-timeout"),
    idleTimeout: p.querySelector(".f-idle-timeout"),
    testResult: p.querySelector(".test-result"),
  };
}

function renderCapabilities(side, caps, model) {
  const e = els[side];
  const prev = e.effort.value || "auto";
  e.effort.innerHTML = "";
  const autoOpt = document.createElement("option");
  autoOpt.value = "auto";
  if (caps && caps.supported) {
    autoOpt.textContent = caps.default
      ? `Auto (provider default: ${caps.default})`
      : "Auto (provider default)";
  } else {
    autoOpt.textContent = "Auto (no reasoning controls detected)";
  }
  e.effort.appendChild(autoOpt);
  if (caps && caps.supported) {
    for (const lv of caps.levels || []) {
      const o = document.createElement("option");
      o.value = lv;
      o.textContent = levelLabel(lv);
      e.effort.appendChild(o);
    }
  }
  const stillThere = [...e.effort.options].some((o) => o.value === prev);
  e.effort.value = stillThere ? prev : "auto";

  if (caps && caps.supported) {
    const levels = (caps.levels || []).map(levelLabel).join(", ");
    let text = `Reasoning levels: ${levels} · source: ${caps.source}`;
    if (caps.note) text += ` — ${caps.note}`;
    e.capNote.textContent = text;
    e.capNote.className = "cap-note " + (caps.detected ? "detected" : "manual");
  } else if (caps && caps.note) {
    e.capNote.textContent = caps.note;
    e.capNote.className = "cap-note";
  } else {
    e.capNote.textContent =
      "Reasoning effort not detected — only Auto is available. Use Advanced for a manual override.";
    e.capNote.className = "cap-note";
  }
}

function providerPayload(side) {
  const e = els[side];
  const p = {
    provider: e.provider.value,
    base_url: e.base.value.trim(),
    api_key: e.key.value.trim(),
    model: e.model.value.trim(),
  };
  if (e.manual.value.trim()) {
    p.manual_reasoning_levels = e.manual.value.trim();
    if (e.manualParam.value) p.manual_reasoning_parameter = e.manualParam.value;
  }
  p.stream = Boolean(e.stream && e.stream.checked);
  const timeouts = [
    ["connect_timeout", e.connectTimeout],
    ["header_timeout", e.headerTimeout],
    ["first_token_timeout", e.firstTokenTimeout],
    ["idle_timeout", e.idleTimeout],
  ];
  for (const [key, input] of timeouts) {
    if (!input || input.value.trim() === "") continue;
    const num = Number(input.value);
    if (Number.isFinite(num)) p[key] = num;
  }
  return p;
}

function applyProvider(side) {
  const e = els[side];
  const kind = e.provider.value;
  const meta = provMeta.get(kind) || {};
  e.base.value = meta.default_base_url || "";
  e.base.placeholder = meta.default_base_url || "https://…";
  e.envHint.textContent = meta.has_env_key ? `env ${meta.api_key_env} available` : "";
  e.model.value = "";
  e.datalist.innerHTML = "";
  e.model.placeholder = kind === "colab" ? "Auto-detect from tunnel (optional)" : "Select or type a model id";
  e.testResult.hidden = true;
  renderCapabilities(side, null, "");
  if (typeof invalidateWorkCheck === "function") { invalidateWorkCheck(side, false); if (currentWorkPage === "new-match") renderWorkWizard(); }
}

async function loadModels(side, { silent = false } = {}) {
  const e = els[side];
  e.refresh.disabled = true;
  try {
    const data = await api("/api/providers/models", { method: "POST", body: providerPayload(side) });
    if (!data.ok) {
      if (!silent) {
        e.capNote.textContent = data.error || "Could not list models.";
        e.capNote.className = "cap-note error";
      }
      return;
    }
    const models = data.models || [];
    e.datalist.innerHTML = "";
    for (const m of models) {
      const o = document.createElement("option");
      o.value = m.id;
      o.label = m.name || m.id;
      e.datalist.appendChild(o);
    }
    if (!e.model.value && models.length && e.provider.value !== "colab") {
      e.model.value = models[0].id;
    }
    await loadCapabilities(side);
    if (typeof workWizardCheck === "function") { const wc = workWizardCheck(side); wc.discoveredModels = models.map((m) => ({ id: m.id, name: m.name || m.id })); wc.models = models.length; wc.model = (e.model.value || "").trim(); }
    if (!silent) {
      e.capNote.textContent = `Found ${models.length} model(s)${e.provider.value === "colab" ? " on the tunnel" : ""}.`;
      e.capNote.className = "cap-note detected";
      soundPlay("model");
      if (currentWorkPage === "new-match") renderWorkWizard();
    }
  } catch (err) {
    if (!silent) {
      e.capNote.textContent = err.message;
      e.capNote.className = "cap-note error";
    }
  } finally {
    e.refresh.disabled = false;
  }
}

async function loadCapabilities(side) {
  const e = els[side];
  const payload = providerPayload(side);
  if (!payload.model && payload.provider !== "colab") {
    renderCapabilities(side, null, "");
    return;
  }
  try {
    const data = await api("/api/providers/capabilities", { method: "POST", body: payload });
    if (data.ok) renderCapabilities(side, data.capabilities, data.model || payload.model);
  } catch {
    renderCapabilities(side, null, payload.model);
  }
}

async function testConnection(side, opts = {}) {
  const e = els[side];
  const verifyInference = opts.verifyInference !== false;
  e.test.disabled = true;
  e.test.textContent = verifyInference ? "Connecting & verifying…" : "Testing…";
  e.testResult.hidden = false;
  e.testResult.className = "test-result";
  e.testResult.textContent = verifyInference ? "Discovering models and running a real inference probe…" : "Contacting provider…";
  const wc = workWizardCheck(side);
  wc.model = (e.model.value || "").trim(); wc.error = "";
  try {
    const payload = providerPayload(side);
    payload.verify_inference = verifyInference;
    payload.inference_stream = true;
    payload.inference_timeout = 30;
    const data = await api("/api/providers/test", { method: "POST", body: payload });
    const models = data.models || [];
    wc.discoveredModels = models.map((m) => ({ id: m.id, name: m.name || m.id }));
    wc.models = models.length;
    const ck = {};
    for (const c of data.checks || []) ck[c.name] = c;
    const stOf = (name) => { const c = ck[name]; if (!c) return null; return c.status === "verified" ? "ok" : c.status === "failed" ? "fail" : null; };
    wc.endpoint = stOf("Endpoint reachable") || (data.connection_ok ? "ok" : (data.ok ? "ok" : "fail"));
    wc.auth = stOf("Authentication successful") || (data.connection_ok || data.ok ? "ok" : (data.connection_health && data.connection_health.auth === false ? "fail" : null));
    if (!verifyInference) wc.inference = null;
    const inf = data.inference_health || {};
    if (verifyInference) {
      const infStatus = stOf("Inference verified");
      wc.inference = infStatus || (inf.tested ? (inf.ok ? "ok" : "fail") : "fail");
      const strStatus = stOf("Streaming verified");
      wc.streaming = strStatus || (inf.tested ? (inf.ok ? (inf.streaming ? "ok" : "warn") : "fail") : "fail");
      wc.inferenceModel = (e.model.value || "").trim();
      if (wc.inference !== "ok") wc.error = inf.error || data.error || data.message || "Inference verification failed";
    }
    if (data.models && data.models.length) {
      e.datalist.innerHTML = "";
      for (const m of data.models) {
        const o = document.createElement("option");
        o.value = m.id;
        o.label = m.name || m.id;
        e.datalist.appendChild(o);
      }
      if (!e.model.value && data.ok) {
        const detected = data.details && data.details.detected_model;
        if (detected) e.model.value = detected;
        else if (e.provider.value !== "colab") e.model.value = data.models[0].id;
      }
    }
    if (data.capabilities) renderCapabilities(side, data.capabilities, e.model.value);
    wc.model = (e.model.value || "").trim();
    if (verifyInference) wc.inferenceModel = wc.model;
    if (wc.endpoint !== "ok" && data.ok) wc.endpoint = "ok";
    if (wc.auth !== "ok" && data.ok) wc.auth = "ok";
    const ok = data.ok && (!verifyInference || wc.inference === "ok");
    e.testResult.className = "test-result " + (ok ? "ok" : "fail");
    e.testResult.innerHTML = "";
    const msg = document.createElement("div");
    msg.textContent = (data.ok ? "✓ " : "✕ ") + (data.message || data.error || "No response");
    e.testResult.appendChild(msg);
    const steps = document.createElement("div");
    steps.className = "wiz-chips";
    steps.style.marginTop = "6px";
    for (const c of data.checks || []) {
      const cls = c.status === "verified" ? "ok" : c.status === "failed" ? "fail" : "pending";
      const span = document.createElement("span");
      span.className = "health-chip " + cls;
      span.textContent = (cls === "ok" ? "✓ " : cls === "fail" ? "✕ " : "… ") + c.name + (c.detail ? " · " + c.detail : "");
      steps.appendChild(span);
    }
    if (steps.children.length) e.testResult.appendChild(steps);
    if (data.latency_ms !== null && data.latency_ms !== undefined) {
      const lat = document.createElement("div");
      lat.className = "hint small";
      lat.style.marginTop = "5px";
      lat.textContent = `Latency ${Math.round(data.latency_ms)} ms` + (data.models ? ` · ${data.models.length} model(s)` : "");
      e.testResult.appendChild(lat);
    }
    soundPlay(ok ? "connect_ok" : "connect_fail");
  } catch (err) {
    wc.endpoint = "fail"; wc.auth = null; wc.inference = "fail"; wc.streaming = null; wc.model = (e.model.value || "").trim(); wc.inferenceModel = wc.model; wc.error = err.message || String(err);
    e.testResult.className = "test-result fail";
    e.testResult.textContent = "✕ " + err.message;
    soundPlay("connect_fail");
  } finally {
    e.test.disabled = false;
    e.test.textContent = "Test connection";
    saveWorkDraft();
    if (currentWorkPage === "new-match") renderWorkWizard();
  }
}

function setKind(side, kind) {
  sideKind[side] = kind;
  const e = els[side];
  for (const b of e.segBtns) b.classList.toggle("active", b.dataset.kind === kind);
  e.aiFields.hidden = kind !== "ai";
  e.humanFields.hidden = kind !== "human";
  if (typeof syncWorkGameMode === "function") syncWorkGameMode();
}

function collectPlayer(side) {
  const e = els[side];
  if (sideKind[side] === "human") {
    return { kind: "human", display_name: "Human" };
  }
  const p = providerPayload(side);
  p.kind = "ai";
  p.reasoning_effort = e.effort.value || "auto";
  if (e.temp.value.trim() !== "") {
    const t = Number(e.temp.value);
    if (!Number.isFinite(t) || t < 0 || t > 2) {
      throw new Error(`${cap(side)}: temperature must be a number between 0 and 2.`);
    }
    p.temperature = t;
  }
  if (e.maxtok.value.trim() !== "") {
    const mt = Number(e.maxtok.value);
    if (!Number.isFinite(mt) || mt < 1 || !Number.isInteger(mt)) {
      throw new Error(`${cap(side)}: max tokens must be a positive integer.`);
    }
    p.max_tokens = mt;
  }
  if (e.genTimeout && e.genTimeout.value.trim() !== "") {
    p.generation_timeout = Number(e.genTimeout.value);
  }
  return p;
}

// --------------------------------------------------------- clock controls
function makeClockControls(cfg) {
  const container = cfg.container;
  const radios = [...container.querySelectorAll(`input[name="${cfg.radioName}"]`)];
  const totalField = $(cfg.totalField);
  const moveField = $(cfg.moveField);
  const totalValue = $(cfg.totalValue);
  const totalUnit = $(cfg.totalUnit);
  const moveValue = $(cfg.moveValue);
  const moveUnit = $(cfg.moveUnit);
  const hint = $(cfg.hint);
  totalValue.step = "any";
  moveValue.step = "any";

  function mode() {
    const r = radios.find((x) => x.checked);
    return r ? Number(r.value) : 1;
  }
  function readRaw() {
    return {
      mode: mode(),
      totalValue: Number(totalValue.value),
      totalUnit: Number(totalUnit.value),
      moveValue: Number(moveValue.value),
      moveUnit: Number(moveUnit.value),
    };
  }
  function validate(raw) {
    const m = raw.mode;
    const total = m === 3 || m === 4 ? raw.totalValue * raw.totalUnit : null;
    const move = m === 2 || m === 4 ? raw.moveValue * raw.moveUnit : null;
    if ((m === 3 || m === 4) && (!Number.isFinite(total) || total <= 0)) {
      return { valid: false, message: "Enter a positive total match time.", total_limit: null, move_limit: null, mode: m };
    }
    if ((m === 2 || m === 4) && (!Number.isFinite(move) || move <= 0)) {
      return { valid: false, message: "Enter a positive per-move time.", total_limit: null, move_limit: null, mode: m };
    }
    if (m === 4 && move > total / 4 + 1e-9) {
      return {
        valid: false,
        message: `Move time (${fmtDuration(move)}) cannot exceed ¼ of total time (${fmtDuration(total)}). Maximum move time is ${fmtDuration(total / 4)}.`,
        total_limit: total,
        move_limit: move,
        mode: m,
      };
    }
    let message = "";
    if (m === 1) message = "No deadlines. Stall detection surfaces slow requests without forfeiting.";
    else if (m === 2) message = `Each move gets ${fmtDuration(move)} with dynamic warnings.`;
    else if (m === 3) message = `Match ends after ${fmtDuration(total)}; the player who captured more pieces wins.`;
    else message = `Total ${fmtDuration(total)} · move ${fmtDuration(move)} · max move time ${fmtDuration(total / 4)}.`;
    return { valid: true, message, total_limit: total, move_limit: move, mode: m };
  }
  function update() {
    const raw = readRaw();
    const m = raw.mode;
    totalField.hidden = !(m === 3 || m === 4);
    moveField.hidden = !(m === 2 || m === 4);
    const v = validate(raw);
    hint.textContent = v.message;
    hint.className = "clock-hint" + (v.valid ? "" : " error");
    if (cfg.onChange) cfg.onChange(raw, v);
    return v;
  }
  function setFromLimits(totalLimit, moveLimit, m) {
    for (const r of radios) r.checked = Number(r.value) === Number(m);
    if (totalLimit !== null && totalLimit !== undefined) {
      if (totalLimit >= 3600 && Math.abs(totalLimit % 3600) < 1e-6) {
        totalUnit.value = "3600";
        totalValue.value = totalLimit / 3600;
      } else {
        totalUnit.value = "60";
        totalValue.value = totalLimit / 60;
      }
    }
    if (moveLimit !== null && moveLimit !== undefined) {
      if (moveLimit >= 60 && Math.abs(moveLimit % 60) < 1e-6) {
        moveUnit.value = "60";
        moveValue.value = moveLimit / 60;
      } else {
        moveUnit.value = "1";
        moveValue.value = moveLimit;
      }
    }
    update();
  }
  radios.forEach((r) => r.addEventListener("change", update));
  [totalValue, moveValue, totalUnit, moveUnit].forEach((el) => {
    el.addEventListener("input", update);
    el.addEventListener("change", update);
  });
  return { update, readRaw, validate, setFromLimits, get mode() { return mode(); } };
}

// ------------------------------------------------------------ setup / views
function showSetup() {
  closeModal("result-modal");
  state = null;
  clockBase = null;
  navigateWork("new-match");
}

function showGameView() {
  navigateWork("arena");
}

async function loadProviders() {
  const data = await api("/api/providers");
  providers = data.providers || [];
  provMeta = new Map(providers.map((p) => [p.kind, p]));
}

function initSetup() {
  for (const side of ["white", "black"]) {
    els[side] = getSideEls(side);
    const e = els[side];
    e.provider.innerHTML = "";
    for (const p of providers) {
      const o = document.createElement("option");
      o.value = p.kind;
      o.textContent = p.label;
      e.provider.appendChild(o);
    }
    const preferred = providers.find((p) => p.has_env_key) || providers.find((p) => p.kind === "ollama") || providers[0];
    if (preferred) e.provider.value = preferred.kind;
    applyProvider(side);
    setKind(side, "ai");

    e.segBtns.forEach((b) =>
      b.addEventListener("click", () => {
        setKind(side, b.dataset.kind);
        $("setup-error").textContent = "";
      })
    );
    e.provider.addEventListener("change", () => {
      e.key.value = "";
      applyProvider(side);
      $("setup-error").textContent = "";
    });
    e.model.addEventListener("change", () => loadCapabilities(side));
    e.manual.addEventListener("change", () => loadCapabilities(side));
    e.manualParam.addEventListener("change", () => loadCapabilities(side));
    e.refresh.addEventListener("click", () => loadModels(side));
    e.test.addEventListener("click", () => testConnection(side));
  }
  setupClock = makeClockControls({
    container: $("setup-clock-modes"),
    radioName: "clock-mode",
    totalField: "total-field",
    totalValue: "total-value",
    totalUnit: "total-unit",
    moveField: "move-field",
    moveValue: "move-value",
    moveUnit: "move-unit",
    hint: "clock-hint",
  });
  setupClock.update();
  buildOptionsUI($("setup-options-grid"), "setup");
  buildOptionsUI($("settings-options-grid"), "settings");
  const savedOptions = loadSavedOptions();
  writeOptionsTo("setup", savedOptions);
  writeOptionsTo("settings", savedOptions);
  applyLocalOptions(savedOptions);
  for (const side of ["white", "black"]) {
    const panel = $(`${side}-setup`);
    if (!panel) continue;
    const e = els[side];
    const refresh = (ev) => {
      if (ev && ev.target && ev.target.matches && ev.target.matches(".f-base,.f-model,.f-key")) {
        invalidateWorkCheck(side, false);
      }
      saveWorkDraft();
      if (currentWorkPage === "new-match") renderWorkWizard();
      if (currentWorkPage === "providers") renderProvidersWork();
    };
    panel.addEventListener("input", refresh);
    panel.addEventListener("change", refresh);
    e.provider.addEventListener("change", () => { invalidateWorkCheck(side, false); soundPlay("provider"); saveWorkDraft(); renderWorkWizard(); });
    e.effort.addEventListener("change", () => { soundPlay("reasoning"); saveWorkDraft(); if (currentWorkPage === "new-match") renderWorkWizard(); });
  }
  syncWorkGameMode();
}

async function startGame() {
  const errEl = $("setup-error");
  errEl.textContent = "";
  if (currentWorkPage === "new-match") {
    const werr = workWizardStepError(6);
    if (werr) { errEl.textContent = werr; const we = $("wizard-error"); if (we) we.textContent = werr; return; }
  }
  if (sideKind.white === "human" && sideKind.black === "human") {
    errEl.textContent = "Choose at least one AI player (AI vs AI or Human vs AI).";
    return;
  }
  const clock = setupClock.update();
  if (!clock.valid) {
    errEl.textContent = clock.message;
    return;
  }
  let white;
  let black;
  try {
    white = collectPlayer("white");
    black = collectPlayer("black");
  } catch (err) {
    errEl.textContent = err.message;
    return;
  }
  for (const [side, cfg] of [["white", white], ["black", black]]) {
    if (cfg.kind !== "ai") continue;
    if (!cfg.provider) {
      errEl.textContent = `${cap(side)}: choose a provider.`;
      return;
    }
    if (cfg.provider !== "colab" && !cfg.model) {
      errEl.textContent = `${cap(side)}: choose or type a model id (use Refresh models to discover them).`;
      return;
    }
    if ((cfg.provider === "colab" || cfg.provider === "custom") && !cfg.base_url) {
      errEl.textContent = `${cap(side)}: enter the ${cfg.provider === "colab" ? "Colab tunnel URL" : "base URL"}.`;
      return;
    }
    for (const key of ["generation_timeout", "connect_timeout", "header_timeout", "first_token_timeout", "idle_timeout"]) {
      if (cfg[key] !== undefined && (!Number.isFinite(cfg[key]) || cfg[key] <= 0 || cfg[key] > 3600)) {
        errEl.textContent = `${cap(side)}: ${key.replace(/_/g, " ")} must be a positive number up to 3600 seconds.`;
        return;
      }
    }
  }
  const options = readOptionsFrom("setup");
  const btn = $("btn-start");
  btn.disabled = true;
  btn.textContent = "Starting…";
  try {
    await api("/api/game/new", {
      method: "POST",
      body: { white, black, clock: { total_limit: clock.total_limit, move_limit: clock.move_limit }, options },
    });
    saveOptions(options);
    applyLocalOptions(options);
    const started = await api("/api/game/start", { method: "POST", body: {} });
    setState(started.state);
    navigateWork("arena");
    soundPlay("game_start");
    toast("Game started.", "ok");
  } catch (err) {
    errEl.textContent = err.message;
  } finally {
    btn.disabled = false;
    btn.textContent = "Start Game";
  }
}

// ------------------------------------------------------------ mid-game swap
let swapCaps = null;
function swapProviderPayload() {
  return {
    side: $("swap-side").value,
    provider: $("swap-provider").value,
    base_url: $("swap-base").value.trim(),
    api_key: $("swap-key").value.trim(),
    model: $("swap-model").value.trim(),
    reasoning_effort: $("swap-effort").value || "auto",
    stream: Boolean($("swap-stream") && $("swap-stream").checked),
  };
}
function renderSwapEffort(caps) {
  const sel = $("swap-effort");
  const prev = sel.value || "auto";
  sel.innerHTML = "";
  const opts = ["auto"].concat(caps && caps.supported ? caps.levels || [] : []);
  for (const lv of opts) {
    const o = document.createElement("option");
    o.value = lv;
    o.textContent = levelLabel(lv);
    sel.appendChild(o);
  }
  sel.value = opts.includes(prev) ? prev : "auto";
}
function swapApplyProviderMeta() {
  const kind = $("swap-provider").value;
  const meta = provMeta.get(kind) || {};
  $("swap-base").value = meta.default_base_url || "";
  $("swap-base").placeholder = kind === "colab" ? "https://your-tunnel.trycloudflare.com" : (meta.default_base_url || "https://…");
  $("swap-url-label").textContent = kind === "colab" ? "Google Colab tunnel URL" : "Base URL";
  $("swap-model").value = "";
  $("swap-model").placeholder = kind === "colab" ? "Auto-detect from tunnel (optional)" : "Select or type a model id";
  $("swap-model-list").innerHTML = "";
  $("swap-result").hidden = true;
  $("swap-key").value = "";
  $("swap-key").placeholder = kind === "colab" ? "Optional API key (if tunnel requires one)" : ((kind === "ollama" || kind === "lmstudio") ? "Optional API key" : "Leave blank to keep the current key, or paste a new key");
  swapCaps = null;
  renderSwapEffort(null);
}
function swapLoadSide(side) {
  const player = state && state.players ? state.players[side] : null;
  if (!player) return;
  const isAi = player.kind === "ai";
  $("swap-human-note").hidden = isAi;
  $("swap-ai-fields").hidden = !isAi;
  $("swap-error").textContent = "";
  $("swap-result").hidden = true;
  if (!isAi) return;
  $("swap-provider").value = player.provider || "custom";
  const meta = provMeta.get(player.provider) || {};
  $("swap-base").value = player.base_url || meta.default_base_url || "";
  $("swap-base").placeholder = player.provider === "colab" ? "https://your-tunnel.trycloudflare.com" : (meta.default_base_url || "https://…");
  $("swap-url-label").textContent = player.provider === "colab" ? "Google Colab tunnel URL" : "Base URL";
  $("swap-key").value = "";
  $("swap-key").placeholder = "Leave blank to keep the current key, or paste a new key";
  $("swap-model").value = player.model || "";
  $("swap-model").placeholder = player.provider === "colab" ? "Auto-detect from tunnel (optional)" : "Select or type a model id";
  $("swap-model-list").innerHTML = "";
  swapCaps = player.capabilities || null;
  renderSwapEffort(swapCaps);
  $("swap-effort").value = player.reasoning_effort || "auto";
  if (![...$("swap-effort").options].some((o) => o.value === $("swap-effort").value)) $("swap-effort").value = "auto";
  if ($("swap-stream")) $("swap-stream").checked = player.stream !== false;
}
function openSwapModal() {
  if (!state) return;
  const w = state.players && state.players.white;
  const b = state.players && state.players.black;
  if (!(w && w.kind === "ai") && !(b && b.kind === "ai")) {
    toast("No AI player to swap.", "error", 4000);
    return;
  }
  const defaultSide = w && w.kind === "ai" ? "white" : "black";
  $("swap-side").value = defaultSide;
  swapLoadSide(defaultSide);
  openModal("swap-modal");
}
async function swapRefreshModels() {
  const payload = swapProviderPayload();
  $("swap-result").hidden = false;
  $("swap-result").className = "test-result";
  $("swap-result").textContent = "Loading models…";
  try {
    const data = await api("/api/providers/models", { method: "POST", body: payload });
    if (!data.ok) {
      $("swap-result").className = "test-result fail";
      $("swap-result").textContent = "✕ " + (data.error || "Could not list models.");
      return;
    }
    const models = data.models || [];
    $("swap-model-list").innerHTML = "";
    for (const m of models) {
      const o = document.createElement("option");
      o.value = m.id;
      o.label = m.name || m.id;
      $("swap-model-list").appendChild(o);
    }
    if (!$("swap-model").value && models.length && $("swap-provider").value !== "colab") $("swap-model").value = models[0].id;
    await swapLoadCaps();
    $("swap-result").className = "test-result ok";
    $("swap-result").textContent = `Found ${models.length} model(s).`;
  } catch (err) {
    $("swap-result").className = "test-result fail";
    $("swap-result").textContent = "✕ " + err.message;
  }
}
async function swapLoadCaps() {
  const payload = swapProviderPayload();
  if (!payload.model && payload.provider !== "colab") { renderSwapEffort(null); return; }
  try {
    const data = await api("/api/providers/capabilities", { method: "POST", body: payload });
    if (data.ok) {
      swapCaps = data.capabilities;
      renderSwapEffort(swapCaps);
      if (swapCaps && swapCaps.note) $("swap-result").textContent = (($("swap-result").textContent || "") + " " + swapCaps.note).trim();
    }
  } catch (e) { /* ignore */ }
}
async function swapTest() {
  const payload = swapProviderPayload();
  $("swap-result").hidden = false;
  $("swap-result").className = "test-result";
  $("swap-result").textContent = "Testing…";
  try {
    const data = await api("/api/providers/test", { method: "POST", body: payload });
    if (data.capabilities) { swapCaps = data.capabilities; renderSwapEffort(swapCaps); }
    $("swap-result").className = "test-result " + (data.ok ? "ok" : "fail");
    let msg = (data.ok ? "✓ " : "✕ ") + (data.message || data.error || "No response");
    if (data.latency_ms != null) msg += ` · ${Math.round(data.latency_ms)} ms`;
    $("swap-result").textContent = msg;
  } catch (err) {
    $("swap-result").className = "test-result fail";
    $("swap-result").textContent = "✕ " + err.message;
  }
}
async function applySwap() {
  const errEl = $("swap-error");
  errEl.textContent = "";
  const side = $("swap-side").value;
  const payload = swapProviderPayload();
  payload.side = side;
  if (!payload.api_key) delete payload.api_key;
  const btn = $("swap-apply");
  btn.disabled = true;
  try {
    const data = await api("/api/game/swap_player", { method: "POST", body: payload });
    if (data.state) setState(data.state);
    closeModal("swap-modal");
    toast(`${cap(side)} swapped to ${payload.model || "new model"} — board and clocks unchanged.`, "ok");
  } catch (err) {
    errEl.textContent = err.message;
  } finally {
    btn.disabled = false;
  }
}
function initSwapModal() {
  const sel = $("swap-provider");
  sel.innerHTML = "";
  for (const p of providers) {
    const o = document.createElement("option");
    o.value = p.kind;
    o.textContent = p.label;
    sel.appendChild(o);
  }
}

// ------------------------------------------------- mid-game reasoning effort
function refreshLiveEffortControls() {
  if (!state || !state.players) return;
  const sideSel = $("effort-live-side");
  const sel = $("effort-live-select");
  const btn = $("effort-live-apply");
  if (!sideSel || !sel || !btn) return;
  const side = sideSel.value === "black" ? "black" : "white";
  const player = state.players[side];
  sel.innerHTML = "";
  if (!player || player.kind !== "ai") {
    const o = document.createElement("option");
    o.value = "auto";
    o.textContent = "Human player (no model)";
    sel.appendChild(o);
    sel.disabled = true;
    btn.disabled = true;
    return;
  }
  sel.disabled = false;
  btn.disabled = false;
  const caps = player.capabilities;
  const opts = ["auto"].concat(caps && caps.supported ? caps.levels || [] : []);
  for (const lv of opts) {
    const o = document.createElement("option");
    o.value = lv;
    o.textContent = levelLabel(lv);
    sel.appendChild(o);
  }
  const current = player.reasoning_effort || "auto";
  sel.value = opts.includes(current) ? current : "auto";
}

async function applyLiveEffort() {
  if (!state) return;
  const side = $("effort-live-side").value === "black" ? "black" : "white";
  const level = $("effort-live-select").value || "auto";
  const player = state.players && state.players[side];
  if (!player || player.kind !== "ai") {
    toast("This player is Human — no reasoning effort to change.", "error", 4000);
    return;
  }
  if (level === (player.reasoning_effort || "auto")) {
    toast(`Reasoning effort is already ${level} for ${side}.`, "", 3000);
    return;
  }
  const btn = $("effort-live-apply");
  btn.disabled = true;
  try {
    const data = await api("/api/game/reasoning", { method: "POST", body: { side, reasoning_effort: level } });
    if (data.state) setState(data.state);
    toast(`${cap(side)} reasoning effort → ${level}`, "ok");
  } catch (err) {
    toast(err.message, "error", 5000);
  } finally {
    btn.disabled = false;
  }
}

// ---------------------------------------------------------------- game view
function playerName(side) {
  if (!state) return cap(side);
  const p = state.players && state.players[side];
  return p ? p.display_name || p.model || cap(side) : cap(side);
}

function renderStrips() {
  for (const side of ["white", "black"]) {
    const strip = $(`strip-${side}`);
    const player = (state.players && state.players[side]) || {};
    const isAi = player.kind === "ai";
    const nameEl = strip.querySelector(".strip-name");
    const metaEl = strip.querySelector(".strip-meta");
    const capEl = strip.querySelector(".strip-captures");
    const badgeEl = strip.querySelector(".strip-badge");
    const timeoutEl = strip.querySelector(".timeout-chip");
    const dots = strip.querySelector(".thinking-dots");
    nameEl.textContent = player.display_name || (isAi ? player.model : "Human") || cap(side);
    metaEl.innerHTML = "";
    if (isAi) {
      const modelSpan = document.createElement("span");
      modelSpan.className = "strip-model";
      modelSpan.textContent = `${player.provider_label || player.provider || ""} · ${player.model || ""}`;
      metaEl.appendChild(modelSpan);
      const effort = player.reasoning_effort || "auto";
      const chip = document.createElement("span");
      chip.className = "effort-chip";
      const caps = player.capabilities;
      let label = effort;
      if (effort === "auto") {
        label = caps && caps.supported && caps.default ? `auto (${caps.default})` : "auto";
      }
      chip.textContent = `reasoning: ${label}`;
      metaEl.appendChild(chip);
    } else {
      metaEl.textContent = "Human player — moves played on the board";
    }
    // Captured pieces.
    capEl.innerHTML = "";
    const captured = (state.captured && state.captured[side]) || [];
    for (const sym of captured) {
      const svg = createPieceSvg(sym);
      svg.classList.add("mini-piece");
      capEl.appendChild(svg);
    }
    // Active/thinking state.
    strip.classList.toggle("active", state.state === "running" && state.active_side === side);
    const isThinking = state.thinking && state.thinking_side === side;
    dots.hidden = !isThinking;
    badgeEl.className = "strip-badge";
    badgeEl.textContent = "";
    badgeEl.hidden = true;
    if (state.state === "finished" && state.result) {
      badgeEl.hidden = false;
      if (state.result.winner === side) {
        badgeEl.classList.add("win");
        badgeEl.textContent = "Winner";
      } else if (state.result.winner) {
        badgeEl.classList.add("lose");
        badgeEl.textContent = "Lost";
      } else {
        badgeEl.textContent = "Draw";
      }
    } else if (state.state === "paused") {
      badgeEl.hidden = false;
      badgeEl.textContent = "Paused";
    } else if (isThinking) {
      badgeEl.hidden = false;
      badgeEl.textContent = "Thinking";
    } else if (state.state === "running" && state.active_side === side) {
      badgeEl.hidden = false;
      badgeEl.textContent = isAi ? "To move" : "Your move";
    }
    const tc = Number(player.timeout_count || 0);
    if (timeoutEl) {
      timeoutEl.hidden = tc <= 0;
      timeoutEl.textContent = tc > 0 ? `⏱ ${tc} timeout${tc === 1 ? "" : "s"}` : "";
      timeoutEl.title = tc > 0 ? `${cap(side)} has used ${tc} move-time skip${tc === 1 ? "" : "s"}` : "";
    }
  }
}

function updateStripClocks(c) {
  if (!state) return;
  for (const side of ["white", "black"]) {
    const el = $(`${side}-strip-clock`);
    if (!el) continue;
    const strip = $(`strip-${side}`);
    const active = state.state === "running" && state.active_side === side;
    el.classList.remove("warning", "danger");
    let text = "∞";
    let pct = 1;
    let rem = null;
    if (c.total_limit !== null && c.total_limit !== undefined) {
      rem = Math.max(0, c.remaining_total ?? 0);
      pct = c.total_limit > 0 ? rem / c.total_limit : 0;
      text = fmtClock(rem);
    } else if (c.move_limit !== null && c.move_limit !== undefined) {
      const moveRem = Math.max(0, c.remaining_move ?? 0);
      if (active) {
        rem = moveRem;
        pct = c.move_limit > 0 ? moveRem / c.move_limit : 0;
        text = fmtClock(moveRem);
      } else {
        text = fmtClock(c.move_limit);
      }
    }
    if (rem !== null && state.state === "running") {
      if (rem <= 5 || pct <= 0.04) el.classList.add("danger");
      else if (rem <= 20 || pct <= 0.15) el.classList.add("warning");
    }
    el.textContent = text;
    el.title = `${cap(side)} clock`;
    if (strip) {
      const player = (state.players && state.players[side]) || {};
      const tc = Number(player.timeout_count || 0);
      strip.classList.toggle("has-timeout", tc > 0);
    }
  }
}

function updateThinkingBox() {
  const box = $("thinking-box");
  if (!state) return;
  const thinking = Boolean(state.thinking);
  box.hidden = !thinking;
  if (thinking) {
    const req = state.active_request || {};
    const name = playerName(state.thinking_side);
    $("thinking-text").textContent = `${cap(state.thinking_side)} · ${name} is thinking (attempt ${req.attempt || 1})`;
  }
}

function renderActivity() {
  const panel = $("activity-panel");
  if (!panel) return;
  const opts = (state && state.options) || localOptions || {};
  if (opts.activity_panel === false) {
    panel.hidden = true;
    return;
  }
  panel.hidden = false;
  const body = $("activity-body");
  const toggle = $("btn-activity-toggle");
  if (body) body.hidden = !activityOpen;
  if (toggle) {
    toggle.setAttribute("aria-expanded", String(activityOpen));
    toggle.textContent = activityOpen ? "Hide Think" : "Open Think";
  }
  const act = currentActivity || (state && state.activity) || null;
  const meta = $("activity-meta");
  const note = $("activity-note");
  const rLabel = $("activity-reasoning-label");
  const rEl = $("activity-reasoning");
  const cLabel = $("activity-content-label");
  const cEl = $("activity-content");
  if (!meta || !note || !rEl || !cEl) return;
  if (!act) {
    meta.textContent = "No active model request.";
    note.textContent = "Reasoning/activity appears only when the provider actually exposes it — nothing is fabricated.";
    rLabel.hidden = true;
    rEl.hidden = true;
    cLabel.hidden = true;
    cEl.hidden = true;
    rEl.textContent = "";
    cEl.textContent = "";
    return;
  }
  const bits = [];
  bits.push(cap(act.side || ""));
  if (act.model) bits.push(act.model);
  if (act.provider) bits.push(act.provider);
  bits.push(`stage ${act.stage || "request_sent"}`);
  if (act.attempt) bits.push(`attempt ${act.attempt}`);
  if (act.elapsed_s !== null && act.elapsed_s !== undefined) bits.push(`${fmtDuration(act.elapsed_s)} elapsed`);
  if (act.ttft_ms !== null && act.ttft_ms !== undefined) bits.push(`first output ${fmtMs(act.ttft_ms)}`);
  if (act.chunks) bits.push(`${act.chunks} content chunk(s)`);
  if (act.reasoning_chunks) bits.push(`${act.reasoning_chunks} reasoning chunk(s)`);
  if (act.done) bits.push("done");
  meta.textContent = bits.join(" · ");
  note.textContent = act.note || (act.reasoning_exposed
    ? "Provider-exposed reasoning/activity output."
    : "Provider did not expose reasoning text; only real progress and streamed response output are shown.");
  const rText = act.reasoning_text || "";
  const showR = Boolean(act.reasoning_exposed || rText);
  rLabel.hidden = !showR;
  rEl.hidden = !showR;
  rEl.textContent = rText || (act.reasoning_exposed ? "Waiting for exposed reasoning…" : "");
  const cText = act.content_preview || "";
  const showC = Boolean(cText);
  cLabel.hidden = !showC;
  cEl.hidden = !showC;
  cEl.textContent = cText;
  if (showR) rEl.scrollTop = rEl.scrollHeight;
  if (showC) cEl.scrollTop = cEl.scrollHeight;
}

function ctxMoveText(mv) {
  if (!mv) return "none (no accepted chess move yet)";
  return `${mv.uci} (SAN: ${mv.san}) — move ${mv.move_number || "?"} · ${cap(mv.color || mv.side || "")}`;
}

function renderContextInspector() {
  const panel = $("ai-context-panel");
  if (!panel) return;
  panel.hidden = false;
  const body = $("context-body");
  const toggle = $("btn-context-toggle");
  if (body) body.hidden = !contextOpen;
  if (toggle) {
    toggle.setAttribute("aria-expanded", String(contextOpen));
    toggle.textContent = contextOpen ? "Hide AI Context" : "Open AI Context";
  }
  if (!contextOpen) return;
  if (!state) {
    const summary = $("context-summary"), fields = $("context-fields"), promptEl = $("context-prompt"), sysEl = $("context-system");
    if (summary) summary.textContent = "No active match. Start a match on New Match to inspect the exact context transmitted to each model — board snapshot, legal moves, clocks, event history and prompt.";
    if (fields) fields.textContent = "";
    if (promptEl) promptEl.textContent = "";
    if (sysEl) sysEl.textContent = "";
    return;
  }
  const player = (state.players && state.players[contextSide]) || null;
  const summary = $("context-summary");
  const fields = $("context-fields");
  const promptEl = $("context-prompt");
  const sysEl = $("context-system");
  if (player && player.kind === "human") {
    summary.textContent = `${cap(contextSide)} is Human — no AI prompt is sent for this side.`;
    fields.textContent = ""; promptEl.textContent = ""; sysEl.textContent = "";
    return;
  }
  const ctx = state.ai_contexts && state.ai_contexts[contextSide];
  if (!ctx) {
    summary.textContent = `${cap(contextSide)} AI has not received a request yet in this match.`;
    fields.textContent = ""; promptEl.textContent = ""; sysEl.textContent = "";
    return;
  }
  summary.textContent = `${cap(contextSide)} · ${ctx.model || "?"} (${ctx.provider || "?"}) · turn ${ctx.turn_id || "?"} · board version ${ctx.board_state_version ?? "?"} · snapshot ${ctx.snapshot_timestamp || "?"}`;
  const lines = [];
  lines.push(`ACTIVE PLAYER: ${ctx.active_player || "?"} · SIDE TO MOVE: ${ctx.side_to_move || "?"}`);
  lines.push(`MATCH: ${ctx.match_id || "?"} · TURN ID: ${ctx.turn_id || "?"} · BOARD STATE VERSION: ${ctx.board_state_version ?? "?"} · SNAPSHOT ID: ${ctx.snapshot_id || "?"}`);
  lines.push(`REASONING EFFORT: ${ctx.reasoning_effort || "auto"} · LEGAL MOVES: ${(ctx.legal_moves || []).length}`);
  lines.push(`REMAINING MOVE TIME: ${ctx.remaining_move == null ? "unlimited" : ctx.remaining_move + "s"} · REMAINING TOTAL TIME: ${ctx.remaining_total == null ? "unlimited" : ctx.remaining_total + "s"}`);
  lines.push("");
  lines.push(`FEN: ${ctx.fen}`);
  lines.push(`BOARD HASH: ${ctx.board_hash}`);
  lines.push("");
  lines.push("ASCII BOARD:");
  lines.push(ctx.ascii_board || "");
  lines.push("");
  lines.push("STRUCTURED PIECE MAPPING:");
  lines.push(JSON.stringify(ctx.pieces || {}, null, 2));
  lines.push("");
  lines.push("SQUARE MAP (64 squares):");
  const sq = ctx.square_map || {};
  const items = Object.keys(sq).map((k) => `${k}=${sq[k]}`);
  for (let i = 0; i < items.length; i += 8) lines.push("  " + items.slice(i, i + 8).join(", "));
  lines.push("");
  lines.push(`IN CHECK: ${JSON.stringify(ctx.in_check || {})} · STATUS: ${ctx.game_status || "?"}`);
  lines.push(`CASTLING: ${ctx.castling_xfen || "-"} · EN PASSANT: ${ctx.en_passant || "none"} · HALF-MOVE: ${ctx.halfmove_clock} · FULLMOVE: ${ctx.fullmove_number}`);
  lines.push("");
  lines.push(`LATEST ACCEPTED CHESS MOVE: ${ctxMoveText(ctx.latest_move)}`);
  lines.push(`LAST MOVE BY WHITE: ${ctxMoveText(ctx.last_accepted_move_by_white)}`);
  lines.push(`LAST MOVE BY BLACK: ${ctxMoveText(ctx.last_accepted_move_by_black)}`);
  lines.push(`YOUR LAST CHESS MOVE: ${ctxMoveText(ctx.previous_move_by_current_player)}`);
  lines.push(`OPPONENT LAST CHESS MOVE: ${ctxMoveText(ctx.previous_move_by_opponent)}`);
  lines.push("");
  lines.push(`RECENT CHESS HISTORY (SAN): ${((ctx.recent_moves || []).map((m) => m.san).join(" ")) || "(none)"}`);
  lines.push("");
  lines.push(`TIMEOUT COUNTS: ${JSON.stringify(ctx.timeout_count || {})}`);
  const tEvents = (ctx.timeout_events && ctx.timeout_events.length) ? ctx.timeout_events : (state.timeout_events || []).slice(-5);
  lines.push("TIMEOUT / SKIP EVENTS:");
  if (tEvents.length) {
    for (const ev of tEvents) {
      const data = ev.data && typeof ev.data === "object" ? ev.data : ev;
      lines.push(`  - ${data.event || data.event_type || "timeout"} · ${data.player || data.side || "?"} · move ${data.move_number ?? "?"} · skipped · no chess move · count ${data.timeout_count_for_player ?? data.timeout_count_for_side ?? "?"}`);
    }
  } else lines.push("  (none)");
  lines.push("");
  lines.push(`LEGAL MOVES (UCI, ${(ctx.legal_moves || []).length}): ${(ctx.legal_moves || []).join(" ") || "(none)"}`);
  lines.push("");
  lines.push("RECENT APPLICATION EVENT HISTORY:");
  const eventHist = state.event_history || [];
  for (const ev of eventHist.slice(-12)) lines.push(`  - ${ev.event_type} · ${ev.side || ev.player || ""} · ${ev.reason || ""}`);
  lines.push("");
  lines.push(`CHESS HISTORY: ${(state.chess_history || []).length} accepted move(s) · EVENT HISTORY: ${eventHist.length} event(s)`);
  fields.textContent = lines.join("\n");
  promptEl.textContent = ctx.user_prompt || "";
  sysEl.textContent = ctx.system_prompt || "";
}

function renderClocks(c) {
  const totalCard = $("total-clock-card");
  const moveCard = $("move-clock-card");
  const running = state && state.state === "running";

  totalCard.className = "clock-card";
  totalCard.classList.toggle("active", running && c.total_limit !== null);
  if (c.total_limit === null) {
    totalCard.classList.add("unlimited");
    $("total-clock").textContent = "∞";
    $("total-clock-sub").textContent = `Elapsed ${fmtDuration(c.elapsed_total)} · Unlimited`;
  } else {
    const rem = Math.max(0, c.remaining_total ?? 0);
    const pct = c.total_limit > 0 ? rem / c.total_limit : 0;
    if (rem <= 5 || pct <= 0.04) totalCard.classList.add("danger");
    else if (pct <= 0.15) totalCard.classList.add("warning");
    $("total-clock").textContent = fmtClock(rem);
    $("total-clock-sub").textContent = `Elapsed ${fmtDuration(c.elapsed_total)} · Limit ${fmtDuration(c.total_limit)}`;
    $("total-clock-bar").style.width = `${Math.max(0, Math.min(100, pct * 100))}%`;
  }

  moveCard.className = "clock-card";
  moveCard.classList.toggle("active", running && c.move_limit !== null);
  if (c.move_limit === null) {
    moveCard.classList.add("unlimited");
    $("move-clock").textContent = "∞";
    $("move-clock-sub").textContent = `Elapsed ${fmtDuration(c.elapsed_move)} · Unlimited`;
  } else {
    const rem = Math.max(0, c.remaining_move ?? 0);
    const pct = c.move_limit > 0 ? rem / c.move_limit : 0;
    if (rem <= 5 || pct <= 0.05) moveCard.classList.add("danger");
    else if (rem <= 20 || pct <= 0.15) moveCard.classList.add("warning");
    $("move-clock").textContent = fmtClock(rem);
    $("move-clock-sub").textContent = `Elapsed ${fmtDuration(c.elapsed_move)} · Limit ${fmtDuration(c.move_limit)}`;
    $("move-clock-bar").style.width = `${Math.max(0, Math.min(100, pct * 100))}%`;
  }
  updateStripClocks(c);
}

function renderClocksInterpolated() {
  if (!state || !clockBase) return;
  const now = performance.now();
  const delta = clockBase.state === "running" ? Math.max(0, (now - clockBase.at) / 1000) : 0;
  const c = clockBase.clock;
  const view = {
    ...c,
    elapsed_total: (c.elapsed_total || 0) + delta,
    elapsed_move: (c.elapsed_move || 0) + delta,
    remaining_total: c.remaining_total === null || c.remaining_total === undefined ? null : Math.max(0, c.remaining_total - delta),
    remaining_move: c.remaining_move === null || c.remaining_move === undefined ? null : Math.max(0, c.remaining_move - delta),
  };
  renderClocks(view);
  const elapsedEl = $("match-elapsed");
  if (elapsedEl) {
    elapsedEl.textContent = `Match elapsed: ${fmtDuration(view.elapsed_total || 0)} · ${state.state}`;
  }
  if (clockBase.thinking) {
    const elapsed = (clockBase.thinkingElapsed || 0) + delta;
    $("thinking-elapsed").textContent = fmtDuration(elapsed);
  }
}

function timeoutSummaryText(st) {
  const ps = (st && st.players) || {};
  const w = (ps.white && ps.white.timeout_count) || 0;
  const b = (ps.black && ps.black.timeout_count) || 0;
  return `Timeouts: White ${w} · Black ${b}`;
}

// ------------------------------------------------------ navigation & views
const WORK_PAGE_NAMES = ["arena", "new-match", "ai-players", "providers", "match-rules", "history", "analytics", "ai-memory", "live-thinking", "context", "provider-health", "settings", "help"];
let currentWorkPage = null;
let workDiagnostics = null;
let analyticsLoaded = false;
let workMonitorTab = "live-thinking";
let lastMoveSoundKey = "";
let lastEndSoundKey = "";

function workPageFromHash() {
  const raw = (location.hash || "").replace(/^#\/?/, "").trim();
  return WORK_PAGE_NAMES.includes(raw) ? raw : "new-match";
}
function escapeHtmlText(v) {
  return String(v === null || v === undefined ? "" : v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function setNavActive(name) {
  activeNav = name;
  document.querySelectorAll(".sidebar .nav-item[data-nav]").forEach((el) => {
    const active = el.dataset.nav === name;
    el.classList.toggle("active", active);
    if (active) el.setAttribute("aria-current", "page");
    else el.removeAttribute("aria-current");
  });
}
function updateNavStatus() {
  const pill = $("nav-status");
  const text = $("nav-status-text");
  if (pill) pill.classList.remove("busy");
  if (!text) return;
  if (!state || state.state === "idle") text.textContent = "Idle";
  else if (state.state === "running") {
    const side = state.active_side || state.turn || "white";
    text.textContent = `${cap(side)} to move`;
    if (pill) pill.classList.add("busy");
  } else if (state.state === "paused") text.textContent = "Paused";
  else if (state.state === "finished") text.textContent = "Finished";
  else text.textContent = cap(state.state);
}
function showOnlyView(name) {
  for (const el of document.querySelectorAll("main .page")) {
    el.hidden = el.dataset.page !== name;
  }
  currentWorkPage = name;
  setNavActive(name);
}
function renderNewMatchSummary() { if ($("new-match-wizard")) renderWorkWizard(); }
function syncWorkGameMode() {
  const isHumanW = sideKind.white === "human", isHumanB = sideKind.black === "human";
  const val = isHumanW && isHumanB ? "human_vs_human" : (isHumanW || isHumanB ? "human_vs_ai" : "ai_vs_ai");
  const radios = [...document.querySelectorAll('input[name="wizard-match-type"]')];
  radios.forEach((r) => { r.checked = r.value === val; });
  const hint = $("setup-mode-hint");
  if (hint) {
    if (val === "human_vs_human") { hint.textContent = "Human vs Human is not supported — keep at least one AI player."; hint.style.color = "var(--danger-text)"; }
    else if (val === "human_vs_ai") { hint.textContent = `Human vs AI — you play ${isHumanW ? "White" : "Black"}; human undo is available for your moves.`; hint.style.color = ""; }
    else { hint.textContent = "AI vs AI — both sides are models; undo is disabled."; hint.style.color = ""; }
  }
  if (currentWorkPage === "new-match") renderNewMatchSummary();
  if (currentWorkPage === "providers") renderProvidersWork();
}
function renderProvidersWork() {
  for (const side of ["white", "black"]) {
    const kind = sideKind[side];
    const k = $(`wp-${side}-kind`), m = $(`wp-${side}-model`);
    if (k) k.textContent = kind === "human" ? "Human player" : "AI Model";
    if (m) {
      if (kind === "human") m.textContent = "Plays directly on the board";
      else {
        const e = els[side];
        const prov = e && e.provider ? e.provider.value : "";
        const meta = provMeta.get(prov);
        m.textContent = `${meta ? meta.label : prov} · ${e && e.model ? (e.model.value || "no model selected") : "—"} · effort ${e && e.effort ? (e.effort.value || "auto") : "auto"}`;
      }
    }
  }
  if (workDiagnostics) {
    const sum = $("wp-health-summary");
    if (sum) {
      const summary = workDiagnostics.summary || [];
      const failing = summary.filter((r) => r.lifecycle === "failed" || r.lifecycle === "degraded").length;
      sum.textContent = summary.length ? `${summary.length} model(s) tracked · ${failing} failing` : "No calls yet";
    }
  }
}
async function loadProviderHealth() {
  const sum = $("wh-summary"), cards = $("wh-cards"), callsEl = $("wh-calls"), countEl = $("wh-count");
  if (cards) cards.innerHTML = '<div class="diag-empty">Loading provider diagnostics…</div>';
  try {
    const data = await api("/api/providers/diagnostics?limit=200");
    workDiagnostics = data;
    const summary = data.summary || [];
    const calls = data.calls || [];
    if (sum) {
      const ok = summary.reduce((n, r) => n + (r.successes || 0), 0);
      const fail = summary.reduce((n, r) => n + (r.failures || 0), 0);
      const retries = summary.reduce((n, r) => n + (r.retries || 0), 0);
      const intr = summary.reduce((n, r) => n + (r.streaming_interruptions || 0), 0);
      sum.textContent = `${ok} successes · ${retries} retries · ${fail} failures · ${intr} streaming interruptions`;
    }
    if (cards) {
      if (!summary.length) {
        cards.innerHTML = '<div class="diag-empty">No provider calls recorded yet. Run a connection test on AI Players or start a match; transient retries and inference probes are tracked separately from connection health.</div>';
      } else {
        cards.innerHTML = summary.map((h) => {
          const lifecycle = h.lifecycle || "idle";
          const badge = lifecycle === "failed" ? "danger" : lifecycle === "degraded" || lifecycle === "recovering" ? "warning" : "success";
          return `<div class="diag-card">
            <div class="diag-card-head"><strong>${escapeHtmlText(h.provider)} · ${escapeHtmlText(h.model || "—")}</strong><span class="badge ${badge}">${escapeHtmlText(lifecycle)}</span></div>
            <div class="diag-endpoint mono">${escapeHtmlText(h.endpoint || "—")}</div>
            <div class="diag-chips"><span class="badge neutral">${h.calls || 0} calls</span><span class="badge ${h.failures ? "warning" : "success"}">${h.successes || 0} ok / ${h.failures || 0} failed</span><span class="badge neutral">recovery: ${escapeHtmlText(h.recovery_status || "unknown")}</span></div>
            <div class="diag-metrics">
              <span>Calls <b class="mono">${h.calls || 0}</b></span><span>Retries <b class="mono">${h.retry_count || 0}</b></span>
              <span>Avg latency <b class="mono">${h.latency_ms_avg != null ? h.latency_ms_avg + " ms" : "—"}</b></span><span>TTFT avg <b class="mono">${h.ttft_ms_avg != null ? h.ttft_ms_avg + " ms" : "—"}</b></span>
              <span>Stream interruptions <b class="mono">${h.streaming_interruptions || 0}</b></span><span>Lifecycle <b>${escapeHtmlText(lifecycle)}</b></span>
            </div>
            <div class="diag-last">Last success: <span class="mono">${escapeHtmlText(h.last_success || "—")}</span> · Last failure: <span class="mono">${escapeHtmlText(h.last_failure || "—")}</span>${h.last_error_category ? ` · Error category: <b>${escapeHtmlText(h.last_error_category)}</b>` : ""}</div>
          </div>`;
        }).join("");
      }
    }
    if (countEl) countEl.textContent = String(calls.length);
    if (callsEl) callsEl.textContent = calls.map((c) => JSON.stringify(c)).join("\n") || "No provider call records yet.";
    const sideStatus = $("sidebar-provider-status");
    if (sideStatus) sideStatus.textContent = summary.length ? `Providers: ${summary.length} tracked · ${summary.filter((r) => r.lifecycle === "failed" || r.lifecycle === "degraded").length} failing` : "Server edition · provider calls logged";
    if (currentWorkPage === "providers") renderProvidersWork();
  } catch (err) {
    if (cards) cards.innerHTML = `<div class="diag-empty">Could not load provider diagnostics: ${escapeHtmlText(err.message)}</div>`;
    if (sum) sum.textContent = "Diagnostics unavailable.";
  }
}
function renderAnalyticsFromRecords(records) {
  const summary = $("analytics-summary"), body = $("analytics-body");
  if (!summary || !body) return;
  summary.innerHTML = "";
  body.innerHTML = "";
  let totalPlies = 0, totalDur = 0, totalMistakes = 0;
  const ids = new Map();
  for (const rec of records) {
    const res = rec.result || {};
    let winner = res.winner;
    if (winner === "w") winner = "white";
    if (winner === "b") winner = "black";
    totalPlies += Array.isArray(rec.moves) ? rec.moves.length : 0;
    totalDur += Number(rec.duration_s || 0);
    totalMistakes += (rec.key_mistakes || []).length;
    for (const side of ["white", "black"]) {
      const p = rec[side] || {};
      const name = p.name || p.display_name || p.model || (p.kind === "human" ? "Human" : side);
      const key = p.identity_key || (p.kind === "human" ? "human" : `${p.provider || ""}:${p.model || name}`).toLowerCase();
      if (!ids.has(key)) ids.set(key, { name, provider: p.kind === "human" ? "human" : (p.provider || ""), games: 0, wins: 0, losses: 0, draws: 0, illegal: 0, timeouts: 0, providerErrors: 0, parsing: 0, respSum: 0, respN: 0 });
      const row = ids.get(key);
      row.games++;
      if (!winner) row.draws++; else if (winner === side) row.wins++; else row.losses++;
      const st = (rec.stats && rec.stats[side]) || {};
      row.illegal += Number(st.illegal_attempts || 0);
      row.timeouts += Number(st.timeouts || 0);
      row.providerErrors += Number(st.provider_errors || 0);
      row.parsing += Number(st.parsing_failures || 0);
      if (st.avg_response_ms != null && Number.isFinite(Number(st.avg_response_ms))) { row.respSum += Number(st.avg_response_ms); row.respN++; }
    }
  }
  const avgDur = records.length ? totalDur / records.length : 0;
  const cards = [
    ["Saved matches", String(records.length), records.length ? "Completed games stored by the server" : "Finish a match to populate analytics"],
    ["Accepted plies", String(totalPlies), "Across all saved matches"],
    ["Average duration", records.length ? fmtDuration(avgDur) : "—", "From recorded results"],
    ["Recorded incidents", String(totalMistakes), "Rejected moves, timeouts, provider errors"],
  ];
  for (const [label, value, sub] of cards) {
    const c = memEl("div", "analytics-card");
    c.append(memEl("div", "ac-label", label), memEl("div", "ac-value", value), memEl("div", "ac-sub", sub));
    summary.appendChild(c);
  }
  if (!records.length) {
    const p = memEl("div", "analytics-panel");
    p.appendChild(memEl("div", "memory-empty", "No saved matches yet. Finish an AI match and its players, latency and recorded mistakes will be aggregated here."));
    const btn = memEl("button", "btn btn-primary btn-sm", "Start a match");
    btn.type = "button";
    btn.addEventListener("click", () => navigateWork("new-match"));
    p.appendChild(btn);
    body.appendChild(p);
    return;
  }
  const rows = [...ids.values()].sort((a, b) => b.games - a.games || b.wins - a.wins);
  const panel1 = memEl("div", "analytics-panel");
  panel1.appendChild(memEl("div", "panel-title", "Player & model performance"));
  let html = '<table class="analytics-table"><thead><tr><th>Identity</th><th>Provider</th><th class="num">Games</th><th class="num">W-L-D</th><th class="num">Win %</th><th class="num">Avg response</th><th class="num">Illegal</th><th class="num">Timeouts</th><th class="num">Provider err</th></tr></thead><tbody>';
  for (const r of rows) {
    const winPct = r.games ? Math.round((r.wins / r.games) * 100) : 0;
    const avgResp = r.respN ? Math.round(r.respSum / r.respN) + " ms" : "—";
    html += `<tr><td>${escapeHtmlText(r.name)}</td><td>${escapeHtmlText(r.provider)}</td><td class="num">${r.games}</td><td class="num">${r.wins}-${r.losses}-${r.draws}</td><td class="num">${winPct}%</td><td class="num">${escapeHtmlText(avgResp)}</td><td class="num">${r.illegal}</td><td class="num">${r.timeouts}</td><td class="num">${r.providerErrors}</td></tr>`;
  }
  html += "</tbody></table>";
  panel1.innerHTML += html;
  body.appendChild(panel1);
  const withResp = rows.filter((r) => r.respN > 0 && r.respSum / r.respN > 0).sort((a, b) => (b.respSum / b.respN) - (a.respSum / a.respN));
  const panel2 = memEl("div", "analytics-panel");
  panel2.appendChild(memEl("div", "panel-title", "Average model response latency"));
  if (!withResp.length) panel2.appendChild(memEl("div", "memory-empty small", "No response latency recorded for saved matches yet."));
  else {
    const max = Math.max(...withResp.map((r) => r.respSum / r.respN));
    for (const r of withResp) {
      const avg = r.respSum / r.respN;
      const bar = memEl("div", "bar-row");
      bar.appendChild(memEl("span", "", r.name));
      const track = memEl("div", "bar-track"), fill = memEl("div", "bar-fill");
      fill.style.width = Math.max(4, Math.round((avg / max) * 100)) + "%";
      track.appendChild(fill);
      bar.append(track, memEl("span", "mono", Math.round(avg) + " ms"));
      panel2.appendChild(bar);
    }
  }
  body.appendChild(panel2);
  const panel3 = memEl("div", "analytics-panel");
  panel3.appendChild(memEl("div", "panel-title", "Recent matches"));
  let rh = '<table class="analytics-table"><thead><tr><th>Date</th><th>Players</th><th>Result</th><th class="num">Plies</th><th class="num">Duration</th><th class="num">Mistakes</th></tr></thead><tbody>';
  for (const rec of records.slice(-8).reverse()) {
    const res = rec.result || {};
    rh += `<tr><td class="mono">${escapeHtmlText(rec.finished_at || rec.saved_at ? fmtDate(rec.finished_at || rec.saved_at) : "—")}</td><td>${escapeHtmlText(playerLabelFor(rec, "white") + " vs " + playerLabelFor(rec, "black"))}</td><td>${escapeHtmlText(res.text || res.result_text || "—")}</td><td class="num">${(rec.moves || []).length}</td><td class="num">${escapeHtmlText(rec.duration_s != null ? fmtDuration(rec.duration_s) : "—")}</td><td class="num">${(rec.key_mistakes || []).length}</td></tr>`;
  }
  rh += "</tbody></table>";
  panel3.innerHTML += rh;
  body.appendChild(panel3);
}
async function renderWorkAnalytics() {
  const summary = $("analytics-summary"), body = $("analytics-body");
  if (!summary || !body) return;
  summary.innerHTML = "";
  body.innerHTML = '<div class="analytics-panel"><div class="memory-empty">Loading saved match analytics…</div></div>';
  try {
    const data = await api("/api/memory/search?limit=500");
    analyticsLoaded = true;
    renderAnalyticsFromRecords(data.matches || []);
  } catch (err) {
    summary.innerHTML = "";
    body.innerHTML = `<div class="analytics-panel"><div class="memory-empty">Could not load analytics: ${escapeHtmlText(err.message)}</div></div>`;
  }
}
function prepareSettingsPage() {
  const modal = $("settings-modal");
  if (modal) modal.hidden = false;
  const note = $("settings-live-note"), btn = $("btn-apply-clock");
  if (state && state.state !== "idle") {
    const c = state.clock || {};
    if (settingsClock) settingsClock.setFromLimits(c.total_limit, c.move_limit, c.mode || 1);
    writeOptionsTo("settings", state.options || localOptions);
    if (note) note.textContent = "Change time controls mid-match. Elapsed total time is preserved, both AI players are notified with the new limits, and an in-flight AI request is cancelled and resubmitted with the updated context.";
    if (btn) btn.disabled = false;
  } else {
    if (note) note.textContent = "No active match. Start a match on New Match to change live clocks and options here; default clock and options can be edited on Match Rules.";
    if (btn) btn.disabled = true;
  }
  const err = $("settings-error");
  if (err) err.textContent = "";
}
function selectWorkMonitor(tab, shouldScroll) {
  if (!["live-thinking", "context", "provider-health"].includes(tab)) tab = "live-thinking";
  workMonitorTab = tab;
  document.querySelectorAll("[data-monitor-tab]").forEach((b) => b.classList.toggle("active", b.dataset.monitorTab === tab));
  document.querySelectorAll("[data-monitor-pane]").forEach((p) => { p.hidden = p.dataset.monitorPane !== tab; });
  const panelId = { "live-thinking": "activity-panel", context: "ai-context-panel", "provider-health": "wh-panel" }[tab];
  const panel = $(panelId);
  if (panel) panel.hidden = false;
  if (tab === "live-thinking") { activityOpen = true; renderActivity(); }
  else if (tab === "context") { contextOpen = true; renderContextInspector(); }
  else loadProviderHealth();
  if (shouldScroll) {
    const m = $("arena-monitor");
    if (m && m.scrollIntoView) m.scrollIntoView({ behavior: "smooth", block: "start" });
  }
}
async function showWorkPage(name) {
  if (!WORK_PAGE_NAMES.includes(name)) name = "new-match";
  showOnlyView(name);
  const arenaEmpty = $("arena-empty");
  if (arenaEmpty) arenaEmpty.hidden = !!(state && state.state && state.state !== "idle");
  const memoryModal = $("memory-modal"), settingsModal = $("settings-modal");
  if (memoryModal) memoryModal.hidden = name !== "ai-memory";
  if (settingsModal) settingsModal.hidden = name !== "settings";
  const monitorActive = name === "arena" && !!(state && state.state && state.state !== "idle");
  const monitorEl = $("arena-monitor");
  if (monitorEl) monitorEl.hidden = !monitorActive;
  const panelCfgs = [
    { id: "activity-panel", page: "live-thinking", mount: "arena-mount-thinking" },
    { id: "ai-context-panel", page: "context", mount: "arena-mount-context" },
    { id: "wh-panel", page: "provider-health", mount: "arena-mount-health" },
  ];
  for (const cfg of panelCfgs) {
    const el = $(cfg.id);
    if (!el) continue;
    if (!el._home) el._home = el.parentElement;
    if (monitorActive) {
      const m = $(cfg.mount);
      if (m && el.parentElement !== m) m.appendChild(el);
      el.hidden = false;
    } else if (name === cfg.page) {
      if (el._home && el.parentElement !== el._home) el._home.appendChild(el);
      el.hidden = false;
    } else {
      if (el._home && el.parentElement !== el._home) el._home.appendChild(el);
      el.hidden = true;
    }
  }
  if (monitorActive) {
    selectWorkMonitor(workMonitorTab || "live-thinking", false);
  } else {
    if (name === "live-thinking") { activityOpen = true; renderActivity(); }
    if (name === "context") { contextOpen = true; renderContextInspector(); }
    if (name === "provider-health") loadProviderHealth();
  }
  renderWorkWizard();
  if (name === "providers") { renderProvidersWork(); loadProviderHealth(); }
  if (name === "history") { closeHistoryDetail(); loadHistoryView(); }
  if (name === "analytics") renderWorkAnalytics();
  if (name === "ai-memory") { openMemoryEmbedded(); }
  if (name === "settings") prepareSettingsPage();
  const shell = $("app-shell");
  if (shell) shell.classList.remove("sidebar-open");
  const menuBtn = $("btn-menu");
  if (menuBtn) menuBtn.setAttribute("aria-expanded", "false");
  updateNavStatus();
  updateSidebarMatchCount();
}
function navigateWork(name, opts) {
  const target = WORK_PAGE_NAMES.includes(name) ? name : "new-match";
  if (!opts || !opts.fromHash) {
    const want = "#/" + target;
    if (location.hash !== want) {
      try { history.pushState(null, "", want); } catch (e) { location.hash = want; }
    }
  }
  showWorkPage(target);
  if (!opts || !opts.keepScroll) window.scrollTo({ top: 0, behavior: "auto" });
}
function updateSidebarMatchCount() {
  const el = $("sidebar-match-count");
  if (!el) return;
  api("/api/memory/search?limit=1").then((d) => {
    const n = d.total !== undefined ? d.total : (d.matches || []).length;
    el.textContent = `${n} saved match${n === 1 ? "" : "s"}`;
  }).catch(() => {});
}
function setSidebarCollapsedWork(collapsed) {
  const shell = $("app-shell");
  if (!shell) return;
  shell.classList.toggle("collapsed", !!collapsed);
  try { localStorage.setItem("chessArenaSidebarCollapsed", collapsed ? "1" : "0"); } catch (e) { /* ignore */ }
}
function bindWorkShell() {
  document.querySelectorAll("[data-nav]").forEach((el) => {
    if (el.dataset.navBound) return;
    if (el.id === "btn-new-match" || el.id === "btn-settings" || el.id === "btn-memory") return;
    el.dataset.navBound = "1";
    el.addEventListener("click", (ev) => {
      if (el.tagName === "A" && el.getAttribute("href")) ev.preventDefault();
      navigateWork(el.dataset.nav);
    });
  });
  const collapse = $("btn-sidebar-collapse");
  if (collapse) {
    collapse.addEventListener("click", () => {
      const shell = $("app-shell");
      setSidebarCollapsedWork(!(shell && shell.classList.contains("collapsed")));
    });
    try { if (localStorage.getItem("chessArenaSidebarCollapsed") === "1") setSidebarCollapsedWork(true); } catch (e) { /* ignore */ }
  }
  const menu = $("btn-menu"), scrim = $("sidebar-scrim"), shell = $("app-shell");
  if (menu && shell) menu.addEventListener("click", () => {
    const open = !shell.classList.contains("sidebar-open");
    shell.classList.toggle("sidebar-open", open);
    menu.setAttribute("aria-expanded", String(open));
  });
  if (scrim && shell) scrim.addEventListener("click", () => {
    shell.classList.remove("sidebar-open");
    if (menu) menu.setAttribute("aria-expanded", "false");
  });
  document.querySelectorAll("[data-monitor-tab]").forEach((btn) => {
    btn.addEventListener("click", () => selectWorkMonitor(btn.dataset.monitorTab, false));
  });
  const setMode = (mode) => {
    if (mode === "ai_vs_ai") { setKind("white", "ai"); setKind("black", "ai"); }
    else if (mode === "human_white") { setKind("white", "human"); setKind("black", "ai"); }
    else if (mode === "human_black") { setKind("white", "ai"); setKind("black", "human"); }
    syncWorkGameMode(); saveWorkDraft();
    navigateWork("new-match");
    workWizard.step = 1; renderWorkWizard();
  };
  const hBtn = $("arena-human-ai"); if (hBtn) hBtn.addEventListener("click", () => { if (state && state.state !== "idle" && !window.confirm("Start setting up a new match? The current match stays until you press Start Game.")) return; setMode("human_white"); });
  const aBtn = $("arena-ai-vs-ai"); if (aBtn) aBtn.addEventListener("click", () => { if (state && state.state !== "idle" && !window.confirm("Start setting up a new match? The current match stays until you press Start Game.")) return; setMode("ai_vs_ai"); });
  const whRefresh = $("wh-refresh");
  if (whRefresh) whRefresh.addEventListener("click", loadProviderHealth);
  const clearMem = $("settings-clear-memory");
  if (clearMem) clearMem.addEventListener("click", async () => {
    if (!window.confirm("Clear ALL saved match records, reviews and comments? This cannot be undone.")) return;
    try {
      const data = await api("/api/memory", { method: "DELETE", body: {} });
      if (data && data.state) setState(data.state);
      toast(`Cleared ${data.cleared ?? 0} match record(s).`, "ok");
      updateSidebarMatchCount();
    } catch (err) { toast(err.message, "error", 5000); }
  });
  const refreshSettings = $("settings-reset-live");
  if (refreshSettings) refreshSettings.addEventListener("click", () => prepareSettingsPage());
  window.addEventListener("hashchange", () => {
    const p = workPageFromHash();
    if (p !== currentWorkPage) navigateWork(p, { fromHash: true });
  });
  window.addEventListener("popstate", () => {
    const p = workPageFromHash();
    if (p !== currentWorkPage) navigateWork(p, { fromHash: true });
  });
}
async function openMemoryEmbedded() {
  const modal = $("memory-modal");
  if (!modal) return;
  modal.hidden = false;
  $("memory-status").textContent = "Loading match history…";
  await refreshMemoryList();
}

function sideInfoFor(rec, side) {
  if (!rec) return {};
  if (rec.players && rec.players[side]) return rec.players[side];
  return rec[side] || {};
}
function playerLabelFor(rec, side) {
  const p = sideInfoFor(rec, side);
  if (p.kind === "human") return p.name || p.display_name || "Human";
  return p.display_name || p.name || p.model || cap(side);
}
function playerSubFor(rec, side) {
  const p = sideInfoFor(rec, side);
  if (p.kind === "human") return "Human";
  return [p.provider_label || p.provider, p.model].filter(Boolean).join(" · ") || "AI";
}
function lastMoveText(rec) {
  if (rec && Array.isArray(rec.history) && rec.history.length) {
    const m = rec.history[rec.history.length - 1];
    return `Last move: ${m.san || m.uci || "—"}`;
  }
  const detail = rec && rec.moves_detail;
  if (Array.isArray(detail) && detail.length) {
    const m = detail[detail.length - 1];
    return `Last move: ${m.san || m.uci || "—"}`;
  }
  const moves = (rec && rec.moves) || [];
  return moves.length ? `Last move: ${moves[moves.length - 1]}` : "No moves yet";
}

async function loadHistoryView() {
  const list = $("history-list");
  if (!list) return;
  list.innerHTML = "";
  const loading = document.createElement("div");
  loading.className = "history-empty";
  loading.textContent = "Loading saved matches…";
  list.appendChild(loading);
  try {
    const data = await api("/api/memory/search?limit=100");
    historyMatches = data.matches || [];
  } catch (err) {
    list.innerHTML = "";
    const fail = document.createElement("div");
    fail.className = "history-empty";
    fail.textContent = "Could not load match history: " + err.message;
    list.appendChild(fail);
    return;
  }
  renderHistoryRows();
}

function renderHistoryRows() {
  const list = $("history-list");
  if (!list) return;
  list.innerHTML = "";
  const rows = Array.isArray(historyMatches) ? historyMatches : [];
  if (!rows.length) {
    const empty = document.createElement("div");
    empty.className = "history-empty";
    empty.textContent = "No saved matches yet — finish a game to see it here.";
    list.appendChild(empty);
    return;
  }
  const head = document.createElement("div");
  head.className = "history-header";
  head.innerHTML = "<div>Date</div><div>Players</div><div>Result</div><div>Duration</div><div></div>";
  list.appendChild(head);
  for (const rec of rows) {
    const row = document.createElement("div");
    row.className = "history-row";
    const date = document.createElement("div");
    date.className = "history-date";
    date.textContent = fmtDate(rec.finished_at || rec.saved_at);
    const players = document.createElement("div");
    players.className = "history-players";
    players.textContent = `${playerLabelFor(rec, "white")} vs ${playerLabelFor(rec, "black")}`;
    const result = document.createElement("div");
    result.className = "history-result";
    const res = rec.result || {};
    result.textContent = res.text || res.result_text || "—";
    const meta = document.createElement("div");
    meta.className = "history-meta";
    const duration = rec.duration_s !== undefined && rec.duration_s !== null ? fmtDuration(rec.duration_s) : "—";
    const mistakes = Array.isArray(rec.key_mistakes) ? rec.key_mistakes.length : (rec.mistake_count || 0);
    meta.textContent = `${duration} · ${mistakes} mistake${mistakes === 1 ? "" : "s"}`;
    const actions = document.createElement("div");
    const view = document.createElement("button");
    view.type = "button";
    view.className = "btn btn-ghost btn-sm";
    view.textContent = "View";
    const id = String(rec.id || rec.match_id || "");
    view.addEventListener("click", () => openHistoryDetail(id));
    actions.appendChild(view);
    row.append(date, players, result, meta, actions);
    list.appendChild(row);
  }
}

async function openHistoryDetail(id) {
  if (!id) return;
  const detail = $("history-detail");
  const list = $("history-list");
  if (!detail) return;
  detail.hidden = false;
  if (list) list.hidden = true;
  detail.innerHTML = "";
  const loading = document.createElement("div");
  loading.className = "history-empty";
  loading.textContent = "Loading match record…";
  detail.appendChild(loading);
  try {
    const data = await api(`/api/memory/${encodeURIComponent(id)}`);
    historySelected = data.match || null;
  } catch (err) {
    detail.innerHTML = "";
    const fail = document.createElement("div");
    fail.className = "history-empty";
    fail.textContent = "Could not load match: " + err.message;
    detail.appendChild(fail);
    return;
  }
  renderHistoryDetail();
}

function closeHistoryDetail() {
  const detail = $("history-detail");
  const list = $("history-list");
  if (detail) {
    detail.hidden = true;
    detail.innerHTML = "";
  }
  if (list) list.hidden = false;
  historySelected = null;
  historyBoard = null;
}

function copyTextToClipboard(text, okMessage) {
  const value = String(text || "");
  if (!value) return;
  const done = () => toast(okMessage || "Copied to clipboard.", "ok");
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(value).then(done).catch(() => fallbackCopy(value, done));
  } else {
    fallbackCopy(value, done);
  }
}

function fallbackCopy(value, done) {
  const ta = document.createElement("textarea");
  ta.value = value;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  try {
    document.execCommand("copy");
    done();
  } catch {
    toast("Copy failed — select and copy manually.", "error");
  }
  ta.remove();
}

function downloadJsonRecord(rec, id) {
  const blob = new Blob([JSON.stringify(rec, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `chess_arena_${id || "match"}.json`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function renderHistoryDetail() {
  const detail = $("history-detail");
  const rec = historySelected;
  if (!detail || !rec) return;
  detail.innerHTML = "";
  const id = String(rec.id || rec.match_id || "");
  const res = rec.result || {};
  const head = document.createElement("div");
  head.className = "history-detail-head";
  const back = document.createElement("button");
  back.type = "button";
  back.className = "btn btn-ghost btn-sm";
  back.textContent = "← Back to history";
  back.addEventListener("click", () => {
    closeHistoryDetail();
    if (historyMatches === null) loadHistoryView();
    else renderHistoryRows();
  });
  const titleWrap = document.createElement("div");
  const h = document.createElement("h3");
  h.textContent = `${playerLabelFor(rec, "white")} vs ${playerLabelFor(rec, "black")}`;
  const sub = document.createElement("div");
  sub.className = "history-detail-sub";
  const duration = rec.duration_s !== undefined && rec.duration_s !== null ? fmtDuration(rec.duration_s) : "—";
  sub.textContent = `${fmtDate(rec.finished_at || rec.saved_at)} · ${res.text || res.result_text || "—"} · ${duration}`;
  titleWrap.append(h, sub);
  const actions = document.createElement("div");
  actions.className = "history-detail-actions";
  const copyPgn = document.createElement("button");
  copyPgn.type = "button";
  copyPgn.className = "btn btn-ghost btn-sm";
  copyPgn.textContent = "Copy PGN";
  copyPgn.addEventListener("click", () => copyTextToClipboard(rec.pgn || "", "PGN copied to clipboard."));
  const dlJson = document.createElement("button");
  dlJson.type = "button";
  dlJson.className = "btn btn-ghost btn-sm";
  dlJson.textContent = "Download JSON";
  dlJson.addEventListener("click", () => downloadJsonRecord(rec, id));
  actions.append(copyPgn, dlJson);
  head.append(back, titleWrap, actions);
  detail.appendChild(head);

  const layout = document.createElement("div");
  layout.className = "history-detail-grid";
  const boardCol = document.createElement("div");
  boardCol.className = "history-board-col";
  const boardHead = document.createElement("div");
  boardHead.className = "memory-section-title";
  boardHead.textContent = "Final position";
  const shell = document.createElement("div");
  shell.className = "board-shell";
  const boardEl = document.createElement("div");
  boardEl.className = "board";
  boardEl.setAttribute("aria-label", "Final board position (read-only)");
  shell.appendChild(boardEl);
  boardCol.append(boardHead, shell);
  if (rec.final_fen) {
    historyBoard = new Board(boardEl, {});
    historyBoard.setState({
      fen: rec.final_fen,
      legal_moves: [],
      turn: res.winner === "black" ? "white" : "black",
      history: [],
      mode: "review",
      state: "finished",
      human_side: null,
      in_check: false,
    });
  } else {
    boardEl.classList.add("history-board-empty");
    boardEl.textContent = "Final position not saved for this match.";
  }
  layout.appendChild(boardCol);

  const info = document.createElement("div");
  info.className = "history-info";
  const metaFacts = [];
  if (res.reason) metaFacts.push(`Reason: ${String(res.reason).replace(/_/g, " ")}`);
  if (rec.time_control) metaFacts.push(`Time control: ${typeof rec.time_control === "string" ? rec.time_control : JSON.stringify(rec.time_control)}`);
  if (rec.undo_count) metaFacts.push(`Human undos: ${rec.undo_count}`);
  const mistakes = rec.key_mistakes || [];
  if (mistakes.length) {
    info.appendChild(memEl("div", "memory-section-title", "Recorded mistakes / incidents"));
    const ul = document.createElement("ul");
    ul.className = "memory-list-plain";
    for (const m of mistakes) {
      const li = document.createElement("li");
      li.textContent = `${cap(m.player || "")} · ${String(m.kind || "event").replace(/_/g, " ")}: ${m.note || ""}`;
      ul.appendChild(li);
    }
    info.appendChild(ul);
  } else {
    info.appendChild(memEl("div", "memory-facts", "No recorded mistakes or incidents."));
  }
  if (metaFacts.length) info.appendChild(memEl("div", "memory-facts", metaFacts.join(" · ")));

  const movesTitle = memEl("div", "memory-section-title", "Moves");
  info.appendChild(movesTitle);
  const moves = Array.isArray(rec.moves) && rec.moves.length
    ? rec.moves.join(" ")
    : (Array.isArray(rec.moves_detail) ? rec.moves_detail.map((m) => m.san || m.uci || "").join(" ") : "");
  info.appendChild(memEl("pre", "memory-moves", moves || "No moves recorded."));

  const comments = rec.comments || [];
  info.appendChild(memEl("div", "memory-section-title", "Comment timeline"));
  if (!comments.length) {
    info.appendChild(memEl("div", "memory-empty small", "No table-talk comments in this match."));
  } else {
    const tl = memEl("div", "memory-comments history-timeline");
    for (const c of comments) {
      const line = memEl("div", "memory-comment");
      const author = memEl("strong", "history-comment-author", `${cap(c.author || c.side || c.sender || "player")}: `);
      line.append(author, document.createTextNode(c.text || ""));
      tl.appendChild(line);
    }
    info.appendChild(tl);
  }
  layout.appendChild(info);
  detail.appendChild(layout);

  const reviewsTitle = memEl("div", "memory-section-title", "Final reviews");
  detail.appendChild(reviewsTitle);
  const reviews = rec.reviews || [];
  if (!reviews.length) {
    detail.appendChild(memEl("div", "memory-empty small", "No final reviews saved for this match."));
  } else {
    const grid = memEl("div", "history-reviews");
    for (const side of ["white", "black"]) {
      const r = reviews.find((x) => (x.side || x.author) === side);
      if (!r) continue;
      const box = memEl("div", "memory-review");
      box.appendChild(memEl("div", "mr-author", `${cap(side)} · ${r.model || playerLabelFor(rec, side)} — final review`));
      box.appendChild(memEl("div", "mr-text", r.text || `Review unavailable: ${r.error || "provider error"}`));
      grid.appendChild(box);
    }
    for (const r of reviews) {
      const side = r.side || r.author;
      if (side === "white" || side === "black") continue;
      const box = memEl("div", "memory-review");
      box.appendChild(memEl("div", "mr-author", `${cap(side || "AI")} — final review`));
      box.appendChild(memEl("div", "mr-text", r.text || `Review unavailable: ${r.error || "provider error"}`));
      grid.appendChild(box);
    }
    detail.appendChild(grid);
  }
  if (rec.pgn) {
    detail.appendChild(memEl("div", "memory-section-title", "PGN"));
    detail.appendChild(memEl("pre", "memory-pgn", rec.pgn));
  }
}

// ---------------------------------------------- guided New Match wizard + sound
const WORK_WIZARD_KEY = "chessArenaWorkWizardDraftV1";
const WORK_START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";
let workWizard = { step: 1, ack: { white: false, black: false }, checks: { white: null, black: null } };
let workWizardRestored = false;
let soundPrefs = { enabled: false, volume: 0.7, moves: true, events: true, ui: true };
let workAudioCtx = null;
const workSoundLastAt = {};
function loadWorkSoundPrefs() {
  try {
    const raw = localStorage.getItem("chessArenaSoundV1");
    if (raw) {
      const d = JSON.parse(raw);
      if (d && typeof d === "object") {
        soundPrefs.enabled = d.enabled !== false;
        soundPrefs.volume = Math.max(0, Math.min(1, Number(d.volume) || 0.7));
        soundPrefs.moves = d.moves !== false; soundPrefs.events = d.events !== false; soundPrefs.ui = d.ui !== false;
      }
    }
  } catch {}
}
function saveWorkSoundPrefs() { try { localStorage.setItem("chessArenaSoundV1", JSON.stringify(soundPrefs)); } catch {} }
function workSoundCtx() {
  if (workAudioCtx) return workAudioCtx;
  const Ctx = window.AudioContext || window.webkitAudioContext;
  if (!Ctx) return null;
  try { workAudioCtx = new Ctx(); } catch { return null; }
  return workAudioCtx;
}
function workSoundTone(ctx, freq, dur, type, gain, delay, slideTo) {
  const t0 = ctx.currentTime + (delay || 0);
  const osc = ctx.createOscillator(), g = ctx.createGain();
  osc.type = type || "sine"; osc.frequency.setValueAtTime(freq, t0);
  if (slideTo) osc.frequency.exponentialRampToValueAtTime(Math.max(30, slideTo), t0 + dur);
  g.gain.setValueAtTime(0.0001, t0);
  g.gain.exponentialRampToValueAtTime(Math.max(0.0002, gain * (soundPrefs.volume || 0.7) * 0.11), t0 + 0.008);
  g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
  osc.connect(g); g.connect(ctx.destination); osc.start(t0); osc.stop(t0 + dur + 0.03);
}
function soundPlay(name) {
  if (!soundPrefs.enabled) return;
  const map = {
    move: ["moves", [[190, .07, "sine", .8, 0, 140]]],
    capture: ["moves", [[130, .11, "triangle", 1, 0, 85], [300, .045, "square", .25, .005, 190]]],
    castle: ["moves", [[195, .055, "sine", .75, 0, 160], [195, .055, "sine", .75, .085, 160]]],
    promotion: ["moves", [[523, .09, "triangle", .7, 0], [659, .09, "triangle", .7, .08], [784, .14, "triangle", .8, .16]]],
    check: ["events", [[740, .08, "sine", .7, 0], [988, .13, "sine", .75, .085]]],
    checkmate: ["events", [[523, .12, "triangle", .8, 0], [659, .12, "triangle", .8, .11], [784, .12, "triangle", .8, .22], [1047, .22, "triangle", .9, .33]]],
    game_start: ["events", [[392, .1, "sine", .7, 0], [523, .12, "sine", .75, .1], [659, .16, "sine", .8, .2]]],
    game_end: ["events", [[523, .12, "triangle", .75, 0], [659, .12, "triangle", .75, .1], [784, .22, "triangle", .85, .2]]],
    win: ["events", [[523, .1, "triangle", .75, 0], [659, .1, "triangle", .75, .09], [784, .12, "triangle", .8, .18], [1047, .24, "triangle", .9, .28]]],
    lose: ["events", [[392, .14, "sine", .7, 0], [330, .16, "sine", .7, .13], [262, .24, "sine", .75, .27]]],
    draw: ["events", [[440, .12, "sine", .65, 0], [440, .16, "sine", .65, .13]]],
    nav: ["ui", [[420, .035, "sine", .35, 0, 390]]],
    ui_click: ["ui", [[310, .03, "sine", .25, 0, 280]]],
    provider: ["ui", [[400, .055, "triangle", .4, 0, 460]]],
    model: ["ui", [[520, .055, "sine", .4, 0, 560]]],
    reasoning: ["ui", [[500, .06, "triangle", .4, 0, 540]]],
    connect_ok: ["ui", [[523, .07, "sine", .55, 0], [784, .12, "sine", .6, .07]]],
    connect_fail: ["ui", [[220, .09, "triangle", .55, 0, 180], [180, .14, "triangle", .55, .08, 150]]],
    notify: ["ui", [[660, .045, "sine", .35, 0, 640]]],
  };
  const def = map[name] || map.ui_click;
  if (def[0] === "moves" && !soundPrefs.moves) return;
  if (def[0] === "events" && !soundPrefs.events) return;
  if (def[0] === "ui" && !soundPrefs.ui) return;
  const now = Date.now();
  if (workSoundLastAt[name] && now - workSoundLastAt[name] < 30) return;
  workSoundLastAt[name] = now;
  try {
    const ctx = workSoundCtx(); if (!ctx) return;
    if (ctx.state === "suspended") ctx.resume().catch(() => {});
    for (const t of def[1]) workSoundTone(ctx, t[0], t[1], t[2], t[3], t[4] || 0, t[5]);
  } catch {}
}
function playTone(freq, dur = 0.09, kind = "sine", gainValue = 0.05) {
  // Compatibility shim for existing event handlers; maps old calls to the sound system.
  if (freq <= 200) soundPlay("connect_fail");
  else if (freq >= 600) soundPlay("move");
  else soundPlay("notify");
}
function bindWorkSoundUI() {
  loadWorkSoundPrefs();
  const opts = (state && state.options) || localOptions || {};
  if (typeof opts.sound === "boolean") soundPrefs.enabled = opts.sound;
  const sync = () => {
    const en = $("sound-enabled"), vol = $("sound-volume");
    if (en) en.checked = !!soundPrefs.enabled;
    if (vol) vol.value = String(Math.round((soundPrefs.volume || 0.7) * 100));
    const set = (id, v) => { const el = $(id); if (el) el.checked = !!v; };
    set("sound-cat-moves", soundPrefs.moves); set("sound-cat-events", soundPrefs.events); set("sound-cat-ui", soundPrefs.ui);
    document.querySelectorAll('[data-option-key="sound"]').forEach((cb) => { cb.checked = !!soundPrefs.enabled; });
  };
  window.__workSoundSync = sync;
  sync();
  const en = $("sound-enabled");
  if (en) en.addEventListener("change", () => {
    soundPrefs.enabled = en.checked; saveWorkSoundPrefs();
    localOptions = { ...localOptions, sound: en.checked };
    saveOptions(localOptions);
    document.body.classList.toggle("sound-on", en.checked);
    sync();
  });
  document.querySelectorAll('[data-option-key="sound"]').forEach((cb) => cb.addEventListener("change", () => {
    soundPrefs.enabled = cb.checked; saveWorkSoundPrefs(); sync();
  }));
  const vol = $("sound-volume");
  if (vol) vol.addEventListener("input", () => { soundPrefs.volume = Math.max(0, Math.min(1, Number(vol.value) / 100)); saveWorkSoundPrefs(); });
  const wire = (id, k) => { const el = $(id); if (el) el.addEventListener("change", () => { soundPrefs[k] = el.checked; saveWorkSoundPrefs(); }); };
  wire("sound-cat-moves", "moves"); wire("sound-cat-events", "events"); wire("sound-cat-ui", "ui");
  const pv = (id, n) => { const el = $(id); if (el) el.addEventListener("click", () => { if (!soundPrefs.enabled) { toast("Enable sound first to preview sounds.", ""); return; } soundPlay(n); }); };
  pv("sound-preview-move", "move"); pv("sound-preview-capture", "capture"); pv("sound-preview-end", "win");
  document.addEventListener("pointerdown", () => { try { const c = workSoundCtx(); if (c && c.state === "suspended") c.resume().catch(() => {}); } catch {} }, { passive: true });
  document.addEventListener("click", (ev) => {
    const nav = ev.target.closest && ev.target.closest(".nav-item[data-nav]");
    if (nav) { soundPlay("nav"); return; }
    const btn = ev.target.closest && ev.target.closest(".btn,.mode-card,.mtab,.tab-btn,.seg-btn");
    if (btn && !btn.disabled) soundPlay("ui_click");
  });
}
function workWizardAiSides() { return ["white", "black"].filter((s) => sideKind[s] === "ai"); }
function workWizardCheck(side) {
  if (!workWizard.checks[side]) workWizard.checks[side] = { endpoint: null, auth: null, models: null, model: "", inference: null, streaming: null, inferenceModel: "", error: "", discoveredModels: [] };
  return workWizard.checks[side];
}
function invalidateWorkCheck(side, keepDiscovered) {
  const old = workWizard.checks[side];
  workWizard.checks[side] = { endpoint: null, auth: null, models: null, model: "", inference: null, streaming: null, inferenceModel: "", error: "", discoveredModels: keepDiscovered && old ? old.discoveredModels || [] : [] };
  workWizard.ack[side] = false;
}
function workWizardVerified(side) {
  if (sideKind[side] !== "ai") return true;
  const e = els[side], model = (e && e.model ? e.model.value : "").trim();
  const chk = workWizard.checks[side];
  return !!(chk && model && chk.model === model && chk.inferenceModel === model && chk.inference === "ok");
}
function workWizardStepError(step) {
  if (step === 1) return (sideKind.white === "human" && sideKind.black === "human") ? "Choose at least one AI player." : "";
  if (step === 2) {
    const sides = workWizardAiSides();
    if (!sides.length) return "Choose at least one AI player.";
    for (const side of sides) {
      const e = els[side];
      const prov = e.provider.value, base = e.base.value.trim(), model = e.model.value.trim(), key = e.key.value.trim();
      if (!prov) return `${cap(side)}: choose a provider.`;
      if ((prov === "colab" || prov === "custom") && !base) return `${cap(side)}: enter the ${prov === "colab" ? "Colab tunnel URL" : "base URL"}.`;
      if (base && !/^https?:\/\//i.test(base)) return `${cap(side)}: Base URL must start with http:// or https://.`;
      if ((prov === "tokenharbor" || prov === "openrouter") && !key && !(e.envHint && /available/i.test(e.envHint.textContent || ""))) return `${cap(side)}: enter the API key (or configure the server env key).`;
      if (prov !== "colab" && !model) return `${cap(side)}: discover/select a model.`;
      if (!workWizardVerified(side) && !workWizard.ack[side]) return `${cap(side)}: run “Connect & discover models” and verify inference, or tick the acknowledgement to continue unverified.`;
    }
    return "";
  }
  if (step === 3) {
    for (const side of workWizardAiSides()) {
      const opts = els[side] && els[side].effort ? [...els[side].effort.options].map((o) => o.value) : ["auto"];
      if (!opts.includes(els[side].effort.value || "auto")) return `${cap(side)}: choose a supported reasoning level.`;
    }
    return "";
  }
  if (step === 4) { const v = setupClock.update(); return v.valid ? "" : v.message; }
  if (step === 5) return "";
  if (step === 6) { for (let s = 1; s <= 5; s++) { const e = workWizardStepError(s); if (e) return e; } return ""; }
  return "";
}
function workWizChip(label, state, detail) {
  const cls = state === "ok" ? "ok" : state === "fail" ? "fail" : state ? "warn" : "pending";
  const icon = cls === "ok" ? "✓" : cls === "fail" ? "✕" : cls === "warn" ? "!" : "…";
  return `<span class="health-chip ${cls}"><b>${icon}</b> ${escapeHtmlText(label)}${detail ? ` <em>${escapeHtmlText(detail)}</em>` : ""}</span>`;
}
function mountWorkPlayers(where) {
  const grid = $("work-players-grid"); if (!grid) return;
  const target = where === "wizard" ? $("wizard-providers-mount") : $("ai-players-mount");
  if (target && grid.parentElement !== target) target.appendChild(grid);
}
function mountWorkExtras() {
  const onPage = currentWorkPage === "new-match";
  const step = onPage ? workWizard.step : 0;
  const clockPanel = $("match-rules-clock-panel");
  if (clockPanel) {
    if (!clockPanel._home) clockPanel._home = clockPanel.parentElement;
    const target = step === 4 ? $("wizard-clock-mount") : clockPanel._home;
    if (target && clockPanel.parentElement !== target) target.appendChild(clockPanel);
  }
  const optPanel = $("options-setup");
  if (optPanel) {
    if (!optPanel._home) optPanel._home = optPanel.parentElement;
    const target = step === 5 ? $("wizard-features-mount") : optPanel._home;
    if (target && optPanel.parentElement !== target) target.appendChild(optPanel);
  }
  for (const side of ["white", "black"]) {
    const e = els[side], panel = e && e.panel ? e.panel.querySelector("details.advanced") : null;
    if (!panel) continue;
    if (!panel._home) panel._home = panel.parentElement;
    const target = step === 3 && sideKind[side] === "ai" ? $("wiz-adv-" + side) : panel._home;
    if (target && panel.parentElement !== target) target.appendChild(panel);
  }
}
function renderWorkWizard() {
  const wiz = $("new-match-wizard"); if (!wiz) return;
  const onPage = currentWorkPage === "new-match";
  mountWorkPlayers(onPage ? "wizard" : "ai-players");
  const step = Math.min(6, Math.max(1, Number(workWizard.step) || 1));
  workWizard.step = step;
  const lbl = $("wizard-step-label"); if (lbl) lbl.textContent = `Step ${step} of 6`;
  document.querySelectorAll("[data-wizard-indicator]").forEach((li) => {
    const n = Number(li.dataset.wizardIndicator);
    li.classList.toggle("current", n === step); li.classList.toggle("done", n < step);
  });
  document.querySelectorAll("[data-wizard-panel]").forEach((p) => { p.hidden = Number(p.dataset.wizardPanel) !== step; });
  const isHumanW = sideKind.white === "human", isHumanB = sideKind.black === "human";
  const mode = isHumanW ? "human_white" : (isHumanB ? "human_black" : "ai_vs_ai");
  document.querySelectorAll('input[name="wizard-match-type"]').forEach((r) => { r.checked = r.value === mode; });
  document.querySelectorAll('[data-wizard-panel="1"] .mode-card').forEach((c) => c.classList.toggle("selected", !!c.querySelector("input:checked")));
  const sides = workWizardAiSides();
  for (const side of ["white", "black"]) {
    const isAi = sideKind[side] === "ai";
    const card = els[side] && els[side].panel;
    if (card) card.hidden = onPage ? !isAi : false;
    const vc = $("wiz-verify-" + side), vs = $("wiz-skip-" + side);
    const rc = $("wiz-reasoning-" + side), rs = $("wiz-reasoning-skip-" + side);
    if (vc) {
      if (!isAi) { vc.hidden = true; vc.innerHTML = ""; if (vs) vs.hidden = false; }
      else {
        if (vs) vs.hidden = true; vc.hidden = false;
        const chk = workWizardCheck(side), e = els[side];
        const verified = workWizardVerified(side), model = (e.model.value || "").trim();
        const statusCls = verified ? "success" : chk.inference === "fail" ? "danger" : "warning";
        const statusTxt = verified ? "Verified" : chk.inference === "fail" ? "Verification failed" : chk.error ? "Connection issue" : "Not verified";
        const models = chk.discoveredModels || [];
        let html = `<h3>${cap(side)} AI <span class="badge ${statusCls}">${statusTxt}</span></h3><div class="wiz-chips">`;
        html += workWizChip("Endpoint reachable", chk.endpoint === "ok" ? "ok" : chk.endpoint === "fail" ? "fail" : null);
        html += workWizChip("Authentication successful", chk.auth === "ok" ? "ok" : chk.auth === "fail" ? "fail" : null);
        html += workWizChip("Models discovered", chk.models ? "ok" : chk.models === 0 ? "fail" : null, chk.models ? String(chk.models) : "");
        html += workWizChip("Model selected", model ? "ok" : "fail", model || "none");
        html += workWizChip("Inference verified", chk.inference === "ok" ? "ok" : chk.inference === "fail" ? "fail" : null);
        html += workWizChip("Streaming verified", chk.streaming === "ok" ? "ok" : chk.streaming === "warn" ? "warn" : chk.streaming === "fail" ? "fail" : null);
        html += `</div><div class="links"><button type="button" class="btn btn-primary btn-sm" data-wiz-connect="${side}">Connect &amp; discover models</button></div>`;
        if (models.length) {
          html += `<label class="field" style="margin-top:8px"><span>Discovered models</span><select data-wiz-model="${side}">`;
          let found = false;
          for (const m of models) { const id = typeof m === "string" ? m : (m.id || m.name || ""); if (!id) continue; if (id === model) found = true; html += `<option value="${escapeHtmlText(id)}"${id === model ? " selected" : ""}>${escapeHtmlText(id)}</option>`; }
          if (model && !found) html += `<option value="${escapeHtmlText(model)}" selected>${escapeHtmlText(model)}</option>`;
          html += `</select></label>`;
        }
        if (chk.error) html += `<div class="health-note" style="color:var(--danger-text);margin-top:6px">${escapeHtmlText(chk.error)}</div>`;
        if (!verified) html += `<label class="feat" style="margin-top:8px"><input type="checkbox" data-wiz-ack="${side}"${workWizard.ack[side] ? " checked" : ""}><span>I understand inference is not verified this session — continue anyway (not recommended).</span></label>`;
        vc.innerHTML = html;
      }
    }
    if (rc) {
      if (!isAi) { rc.hidden = true; rc.innerHTML = ""; if (rs) rs.hidden = false; }
      else {
        if (rs) rs.hidden = true; rc.hidden = false;
        const e = els[side];
        const opts = [...e.effort.options].map((o) => ({ v: o.value, t: o.textContent }));
        let html = `<h3>${cap(side)} AI <span class="badge accent">${escapeHtmlText(provMeta.get(e.provider.value)?.label || e.provider.value)} · ${escapeHtmlText(e.model.value || "no model")}</span></h3>`;
        html += `<label class="field"><span>Reasoning effort</span><select data-wiz-effort="${side}">`;
        for (const o of opts) html += `<option value="${escapeHtmlText(o.v)}"${e.effort.value === o.v ? " selected" : ""}>${escapeHtmlText(o.t)}</option>`;
        html += `</select></label><div class="hint small" style="margin:6px 0">${escapeHtmlText(e.capNote.textContent || "Detected reasoning capabilities appear after Connect & discover models; advanced overrides are below.")}</div><div id="wiz-adv-${side}"></div>`;
        rc.innerHTML = html;
      }
    }
  }
  const grid = $("wizard-verify-grid"); if (grid) grid.style.gridTemplateColumns = sides.length === 1 ? "1fr" : "";
  const badge = $("wizard-config-state");
  if (badge) {
    const err = workWizardStepError(6);
    const allV = sides.length > 0 && sides.every((s) => workWizardVerified(s));
    if (allV && !err) { badge.textContent = "Verified configuration"; badge.className = "badge success"; }
    else if (workWizardRestored) { badge.textContent = "Saved configuration loaded"; badge.className = "badge warning"; }
    else if (err) { badge.textContent = "Incomplete configuration"; badge.className = "badge warning"; }
    else { badge.textContent = "New configuration"; badge.className = "badge"; }
  }
  const sb = $("wizard-saved-box"); if (sb) sb.hidden = !(workWizardRestored && ((els.white && els.white.model.value) || (els.black && els.black.model.value)));
  if (onPage) {
    mountWorkExtras();
    // review
    const labelsMode = { ai_vs_ai: "AI vs AI", human_white: "Human vs AI — you play White", human_black: "Human vs AI — you play Black" };
    const labelsClock = { 1: "Unlimited", 2: "Move clock", 3: "Match clock", 4: "Full timer" };
    const clock = setupClock ? setupClock.update() : { mode: 1, total_limit: null, move_limit: null };
    for (const side of ["white", "black"]) {
      const card = $("wiz-review-" + side); if (!card) continue;
      const isAi = sideKind[side] === "ai", e = els[side], chk = workWizard.checks[side] || {};
      let html = `<h3>${cap(side)} player <button type="button" class="btn btn-ghost btn-sm" data-wizard-edit="2">Edit</button></h3><dl class="wiz-kv">`;
      html += `<dt>Player type</dt><dd>${isAi ? "AI model" : "Human"}</dd>`;
      if (isAi) {
        const meta = provMeta.get(e.provider.value) || {};
        html += `<dt>Provider</dt><dd>${escapeHtmlText(meta.label || e.provider.value)}</dd><dt>Model</dt><dd>${escapeHtmlText(e.model.value || "—")}</dd>`;
        html += `<dt>Endpoint</dt><dd>${escapeHtmlText(e.base.value || meta.default_base_url || "—")}</dd>`;
        html += `<dt>Connection</dt><dd>${chk.endpoint === "ok" && chk.auth === "ok" ? "Reachable &amp; authenticated" : chk.error ? "Error: " + escapeHtmlText(chk.error) : "Not tested"}</dd>`;
        html += `<dt>Inference</dt><dd>${workWizardVerified(side) ? "Verified" : workWizard.ack[side] ? "Unverified — acknowledged" : "Not verified"}</dd>`;
        html += `<dt>Reasoning</dt><dd>${escapeHtmlText(levelLabel(e.effort.value || "auto"))}</dd>`;
      } else html += `<dt>Board</dt><dd>You play ${cap(side)} directly on the board.</dd>`;
      html += `</dl>`;
      card.innerHTML = html;
    }
    const match = $("wiz-review-match");
    if (match) {
      const err = workWizardStepError(6);
      const opts = readOptionsFrom("setup");
      const enabled = OPTION_DEFS.filter((d) => d.type === "bool" && opts[d.key]).map((d) => d.label);
      let html = `<div class="panel-title" style="margin-bottom:8px">Match summary <span class="links" style="margin:0"><button type="button" class="btn btn-ghost btn-sm" data-wizard-edit="1">Edit mode</button><button type="button" class="btn btn-ghost btn-sm" data-wizard-edit="4">Edit clocks</button><button type="button" class="btn btn-ghost btn-sm" data-wizard-edit="5">Edit features</button></span></div><dl class="wiz-kv">`;
      html += `<dt>Mode</dt><dd>${escapeHtmlText(labelsMode[mode])}</dd>`;
      html += `<dt>Time control</dt><dd>${escapeHtmlText(labelsClock[clock.mode] || "Unlimited")} · Total ${clock.total_limit === null ? "∞" : escapeHtmlText(fmtDuration(clock.total_limit))} · Move ${clock.move_limit === null ? "∞" : escapeHtmlText(fmtDuration(clock.move_limit))}</dd>`;
      html += `<dt>Features</dt><dd>${escapeHtmlText(enabled.join(" · ") || "All optional features disabled")}</dd>`;
      html += `<dt>Memory</dt><dd>${escapeHtmlText(String(opts.memory_scope || "shared"))} · budget ${escapeHtmlText(String(opts.memory_budget_chars))} chars</dd></dl>`;
      if (err) html += `<div class="warn-list" style="margin-top:8px"><div class="warn-item">${escapeHtmlText(err)}</div></div>`;
      match.innerHTML = html;
    }
  } else mountWorkExtras();
  const bothAi = sideKind.white === "ai" && sideKind.black === "ai";
  const cw = $("wiz-copy-white"), cb = $("wiz-copy-black");
  if (cw) cw.hidden = !bothAi; if (cb) cb.hidden = !bothAi;
  const back = $("wizard-back"), next = $("wizard-next"), start = $("btn-start");
  if (back) back.disabled = step === 1;
  if (next) next.hidden = step === 6;
  if (start) { start.hidden = step !== 6; const e = workWizardStepError(6); start.disabled = !!e; start.title = e || ""; }
  const errEl = $("wizard-error"); if (errEl && step !== 6) errEl.textContent = "";
}
function workWizardGoStep(n) {
  workWizard.step = Math.min(6, Math.max(1, Number(n) || 1));
  saveWorkDraft();
  const err = $("wizard-error"); if (err) err.textContent = "";
  renderWorkWizard();
  const top = $("wizard-card"); if (top && top.scrollIntoView) top.scrollIntoView({ behavior: "smooth", block: "start" });
}
function saveWorkDraft() {
  try {
    const data = { step: workWizard.step, white: null, black: null };
    for (const side of ["white", "black"]) {
      const e = els[side]; if (!e) continue;
      data[side] = {
        kind: sideKind[side], provider: e.provider.value, base: e.base.value, model: e.model.value, effort: e.effort.value,
        temp: e.temp.value, maxtok: e.maxtok.value, manual: e.manual.value, manualParam: e.manualParam.value,
        stream: e.stream ? e.stream.checked : true, genTimeout: e.genTimeout ? e.genTimeout.value : "",
        connectTimeout: e.connectTimeout ? e.connectTimeout.value : "", headerTimeout: e.headerTimeout ? e.headerTimeout.value : "",
        firstTokenTimeout: e.firstTokenTimeout ? e.firstTokenTimeout.value : "", idleTimeout: e.idleTimeout ? e.idleTimeout.value : "",
      };
    }
    if (setupClock) { const raw = setupClock.readRaw(); data.clock = raw; }
    data.options = readOptionsFrom("setup");
    localStorage.setItem(WORK_WIZARD_KEY, JSON.stringify(data));
  } catch {}
}
function loadWorkDraft() {
  try {
    const raw = localStorage.getItem(WORK_WIZARD_KEY); if (!raw) return;
    const data = JSON.parse(raw); if (!data || typeof data !== "object") return;
    for (const side of ["white", "black"]) {
      const d = data[side]; if (!d || !els[side]) continue;
      const e = els[side];
      if (d.provider && [...e.provider.options].some((o) => o.value === d.provider)) { e.provider.value = d.provider; applyProvider(side); }
      if (typeof d.base === "string") { e.base.value = d.base; }
      if (typeof d.model === "string") e.model.value = d.model;
      if (typeof d.temp === "string") e.temp.value = d.temp;
      if (typeof d.maxtok === "string") e.maxtok.value = d.maxtok;
      if (typeof d.manual === "string") e.manual.value = d.manual;
      if (typeof d.manualParam === "string") e.manualParam.value = d.manualParam;
      if (e.stream && typeof d.stream === "boolean") e.stream.checked = d.stream;
      for (const k of ["genTimeout", "connectTimeout", "headerTimeout", "firstTokenTimeout", "idleTimeout"]) if (e[k] && typeof d[k] === "string") e[k].value = d[k];
      if (d.kind === "human" || d.kind === "ai") setKind(side, d.kind);
      if (typeof d.effort === "string" && e.effort) {
        if (![...e.effort.options].some((o) => o.value === d.effort)) { const o = document.createElement("option"); o.value = d.effort; o.textContent = levelLabel(d.effort); e.effort.appendChild(o); }
        e.effort.value = d.effort;
      }
    }
    if (data.clock && setupClock) {
      const r = document.querySelector(`input[name="clock-mode"][value="${Number(data.clock.mode) || 1}"]`); if (r) r.checked = true;
      if (document.getElementById("total-value")) { document.getElementById("total-value").value = data.clock.totalValue; document.getElementById("total-unit").value = String(data.clock.totalUnit); document.getElementById("move-value").value = data.clock.moveValue; document.getElementById("move-unit").value = String(data.clock.moveUnit); }
      setupClock.update();
    }
    if (data.options && typeof data.options === "object") writeOptionsTo("setup", { ...readOptionsFrom("setup"), ...data.options });
    if (Number.isInteger(Number(data.step))) workWizard.step = Math.min(6, Math.max(1, Number(data.step)));
    workWizardRestored = true;
    syncWorkGameMode();
    writeOptionsTo("settings", readOptionsFrom("setup"));
  } catch {}
}
function copyWorkConfig(from, to) {
  if (sideKind[from] !== "ai" || sideKind[to] !== "ai") return;
  const a = els[from], b = els[to], sameProvider = a.provider.value === b.provider.value;
  b.provider.value = a.provider.value; applyProvider(to);
  b.base.value = a.base.value; b.model.value = a.model.value; b.effort.value = a.effort.value;
  b.temp.value = a.temp.value; b.maxtok.value = a.maxtok.value; b.manual.value = a.manual.value; b.manualParam.value = a.manualParam.value;
  if (b.stream) b.stream.checked = a.stream.checked;
  for (const k of ["genTimeout", "connectTimeout", "headerTimeout", "firstTokenTimeout", "idleTimeout"]) if (a[k] && b[k]) b[k].value = a[k].value;
  b.key.value = sameProvider ? a.key.value : "";
  invalidateWorkCheck(to, false);
  if (sameProvider) workWizardCheck(to).discoveredModels = (workWizard.checks[from] && workWizard.checks[from].discoveredModels) || [];
  saveWorkDraft(); renderWorkWizard();
  toast(`${cap(from)} configuration copied to ${cap(to)} (API key ${sameProvider ? "copied in memory only" : "cleared — different provider"}).`, "ok");
}
function bindWorkWizardUI() {
  document.querySelectorAll('input[name="wizard-match-type"]').forEach((r) => r.addEventListener("change", () => {
    if (!r.checked) return;
    if (r.value === "ai_vs_ai") { setKind("white", "ai"); setKind("black", "ai"); }
    else if (r.value === "human_white") { setKind("white", "human"); setKind("black", "ai"); }
    else if (r.value === "human_black") { setKind("white", "ai"); setKind("black", "human"); }
    syncWorkGameMode(); saveWorkDraft(); renderWorkWizard();
  }));
  const back = $("wizard-back"), next = $("wizard-next");
  if (back) back.addEventListener("click", () => { if (workWizard.step > 1) workWizardGoStep(workWizard.step - 1); });
  if (next) next.addEventListener("click", () => {
    const err = workWizardStepError(workWizard.step);
    const el = $("wizard-error"); if (err) { if (el) el.textContent = err; return; }
    workWizardGoStep(workWizard.step + 1);
  });
  const reset = $("wizard-reset");
  if (reset) reset.addEventListener("click", () => {
    if (!window.confirm("Reset wizard selections? Saved match memory is kept.")) return;
    try { localStorage.removeItem(WORK_WIZARD_KEY); } catch {}
    workWizard = { step: 1, ack: { white: false, black: false }, checks: { white: null, black: null } };
    workWizardRestored = false;
    const def = defaultOptions(); writeOptionsTo("setup", def); writeOptionsTo("settings", def);
    setKind("white", "ai"); setKind("black", "ai");
    syncWorkGameMode(); renderWorkWizard();
  });
  const resume = $("wizard-resume-saved");
  if (resume) resume.addEventListener("click", () => {
    const err = workWizardStepError(6);
    if (err) { toast("Saved setup still needs attention: " + err, "error", 5000); workWizardGoStep(2); }
    else workWizardGoStep(6);
  });
  const vg = $("wizard-verify-grid");
  if (vg) {
    vg.addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-wiz-connect]"); if (!btn || btn.disabled) return;
      const side = btn.dataset.wizConnect; btn.disabled = true; btn.textContent = "Connecting…";
      testConnection(side, { verifyInference: true });
    });
    vg.addEventListener("change", (ev) => {
      const ack = ev.target.closest("[data-wiz-ack]");
      if (ack) { workWizard.ack[ack.dataset.wizAck] = ack.checked; renderWorkWizard(); return; }
      const sel = ev.target.closest("[data-wiz-model]");
      if (sel) { const side = sel.dataset.wizModel; els[side].model.value = sel.value; invalidateWorkCheck(side, true); soundPlay("model"); saveWorkDraft(); renderWorkWizard(); }
    });
  }
  const cw = $("wiz-copy-white"), cb = $("wiz-copy-black");
  if (cw) cw.addEventListener("click", () => copyWorkConfig("white", "black"));
  if (cb) cb.addEventListener("click", () => copyWorkConfig("black", "white"));
  const reas = document.querySelector('[data-wizard-panel="3"]');
  if (reas) reas.addEventListener("change", (ev) => {
    const sel = ev.target.closest("[data-wiz-effort]"); if (!sel) return;
    const side = sel.dataset.wizEffort; els[side].effort.value = sel.value; soundPlay("reasoning"); saveWorkDraft(); renderWorkWizard();
  });
  const review = $("wizard-review-grid"), reviewMatch = $("wiz-review-match");
  [review, reviewMatch].forEach((el) => { if (el) el.addEventListener("click", (ev) => { const b = ev.target.closest("[data-wizard-edit]"); if (b) workWizardGoStep(Number(b.dataset.wizardEdit)); }); });
  const start = $("btn-start");
  if (start) start.addEventListener("click", () => { const err = workWizardStepError(6); if (err) { const el = $("wizard-error"); if (el) el.textContent = err; } }, true);
}

function renderStatusPanel() {
  const pill = $("turn-pill");
  if (state.state === "finished") pill.textContent = "Game over";
  else if (state.state === "paused") pill.textContent = "Paused";
  else if (state.state === "ready") pill.textContent = "Ready";
  else if (state.thinking) pill.textContent = `${cap(state.active_side)} thinking…`;
  else pill.textContent = `${cap(state.active_side)} to move`;

  $("mode-pill").textContent =
    state.mode === "human_vs_ai" ? `Human vs AI · you play ${cap(state.human_side || "")}` : "AI vs AI";
  $("status-text").textContent = state.status_text || "";
  updateThinkingBox();

  const warnList = $("warning-list");
  warnList.innerHTML = "";
  for (const w of state.warnings || []) {
    const item = document.createElement("div");
    item.className = "warning-item";
    item.textContent = w;
    warnList.appendChild(item);
  }

  const errBanner = $("error-banner");
  errBanner.hidden = !state.error_state;
  if (state.error_state) {
    $("error-text").textContent = state.error_state;
    $("btn-error-retry").hidden = !state.can_retry_ai;
  }

  const resBanner = $("result-banner");
  resBanner.hidden = !state.result;
  if (state.result) resBanner.textContent = `${state.result.result_text} · ${timeoutSummaryText(state)}`;
}

function renderControls() {
  const undoBtn = $("btn-undo");
  undoBtn.hidden = !state.can_undo;
  undoBtn.disabled = !state.can_undo;
  undoBtn.textContent = state.undo_count ? `↶ Undo (${state.undo_count})` : "↶ Undo";

  const pauseBtn = $("btn-pause");
  const canPause = state.state === "running" || state.state === "paused";
  pauseBtn.disabled = !canPause;
  pauseBtn.textContent = state.state === "paused" ? "Resume" : "Pause";
  pauseBtn.hidden = state.state === "finished" || state.state === "ready";

  const resignBtn = $("btn-resign");
  resignBtn.hidden = !(state.mode === "human_vs_ai" && (state.state === "running" || state.state === "paused"));

  const retryBtn = $("btn-retry");
  retryBtn.hidden = !state.can_retry_ai;

  const swapBtn = $("btn-swap");
  const anyAi = Boolean(state.players && ((state.players.white && state.players.white.kind === "ai") || (state.players.black && state.players.black.kind === "ai")));
  swapBtn.hidden = !(anyAi && (state.state === "running" || state.state === "paused"));
  const effortRow = $("effort-live-row");
  if (effortRow) {
    const showEffort = anyAi && (state.state === "running" || state.state === "paused");
    effortRow.hidden = !showEffort;
    if (showEffort) refreshLiveEffortControls();
  }
}

function renderHistory() {
  const container = $("move-table");
  container.innerHTML = "";
  const history = state.history || [];
  if (!history.length) {
    const empty = document.createElement("div");
    empty.className = "move-table-empty";
    empty.textContent = "No moves yet.";
    container.appendChild(empty);
  } else {
    const header = document.createElement("div");
    header.className = "move-row header";
    header.innerHTML = '<div></div><div>White</div><div>Black</div>';
    container.appendChild(header);
    // Group by actual move_number + side so timeout-skipped half-moves leave
    // the correct column empty instead of shifting later moves into it.
    const rowsMap = new Map();
    history.forEach((rec, idx) => {
      const mn = rec.move_number || (Math.floor(idx / 2) + 1);
      if (!rowsMap.has(mn)) rowsMap.set(mn, { num: mn, white: null, black: null });
      const rowData = rowsMap.get(mn);
      const side = (rec.side || rec.color) === "white" ? "white" : "black";
      if (!rowData[side]) rowData[side] = rec;
      else {
        let n = mn + 1;
        while (rowsMap.has(n) && rowsMap.get(n)[side]) n++;
        if (!rowsMap.has(n)) rowsMap.set(n, { num: n, white: null, black: null });
        rowsMap.get(n)[side] = rec;
      }
    });
    const rowsData = [...rowsMap.values()].sort((a, b) => a.num - b.num);
    for (const rowData of rowsData) {
      const row = document.createElement("div");
      row.className = "move-row";
      const num = document.createElement("div");
      num.className = "move-num";
      num.textContent = String(rowData.num);
      row.appendChild(num);
      for (const key of ["white", "black"]) {
        const rec = rowData[key];
        const cell = document.createElement("div");
        if (!rec) {
          cell.className = "move-cell empty";
        } else {
          cell.className = "move-cell" + (rec === history[history.length - 1] ? " last" : "");
          const san = document.createElement("span");
          san.textContent = rec.san;
          cell.appendChild(san);
          const meta = document.createElement("span");
          meta.className = "move-meta";
          if (rec.actor === "ai" && rec.latency_ms !== null && rec.latency_ms !== undefined) {
            meta.textContent = fmtMs(rec.latency_ms);
          } else if (rec.actor === "human") {
            meta.textContent = "human";
          }
          cell.appendChild(meta);
          if (rec.comment) cell.title = rec.comment;
        }
        row.appendChild(cell);
      }
      container.appendChild(row);
    }
  }

  const commentBox = $("last-comment");
  let lastWithComment = null;
  for (let i = history.length - 1; i >= 0; i--) {
    if (history[i].comment) {
      lastWithComment = history[i];
      break;
    }
  }
  if (!lastWithComment) {
    commentBox.hidden = true;
    return;
  }
  commentBox.hidden = false;
  commentBox.innerHTML = "";
  const head = document.createElement("div");
  head.className = "lc-head";
  const strong = document.createElement("strong");
  strong.textContent = `${cap(lastWithComment.color)} · ${lastWithComment.san}`;
  head.appendChild(strong);
  if (lastWithComment.reasoning_effort) {
    const tag = document.createElement("span");
    tag.className = "lc-tag";
    tag.textContent = `effort: ${lastWithComment.reasoning_effort}`;
    head.appendChild(tag);
  }
  if (lastWithComment.latency_ms !== null && lastWithComment.latency_ms !== undefined) {
    const tag = document.createElement("span");
    tag.className = "lc-tag";
    tag.textContent = fmtMs(lastWithComment.latency_ms);
    head.appendChild(tag);
  }
  if (lastWithComment.actor === "human") {
    const tag = document.createElement("span");
    tag.className = "lc-tag";
    tag.textContent = "human";
    head.appendChild(tag);
  }
  commentBox.appendChild(head);
  const text = document.createElement("div");
  text.className = "lc-text";
  text.textContent = lastWithComment.comment;
  commentBox.appendChild(text);
}

function describeEvent(ev) {
  const d = ev.data || {};
  switch (ev.type) {
    case "move_accepted": {
      const mv = d.move || {};
      let detail = mv.uci || "";
      if (mv.captured) detail += " · capture";
      if (mv.latency_ms !== null && mv.latency_ms !== undefined) detail += ` · ${fmtMs(mv.latency_ms)}`;
      if (mv.reasoning_effort) detail += ` · effort ${mv.reasoning_effort}`;
      if (mv.comment) detail += ` — ${mv.comment}`;
      return { cls: "type-move", title: `${cap(d.side)} played ${mv.san || ""}`, detail };
    }
    case "move_rejected":
      return {
        cls: "type-rejected",
        title: `Rejected ${d.side || ""} attempt`,
        detail: `${d.error || "invalid move"}${d.proposed ? ` · proposed: ${d.proposed}` : ""}`,
      };
    case "time_warning":
      return { cls: "type-warning", title: `Time warning · ${cap(d.side || "")}`, detail: d.message || "" };
    case "stall_warning":
      return { cls: "type-warning", title: "Stall warning", detail: d.message || "" };
    case "clock_changed":
      return { cls: "type-clock", title: "Rules & clocks updated", detail: d.message || "" };
    case "undo":
      return {
        cls: "type-undo",
        title: `Human undo · ${d.removed_plies} ply(s) reverted`,
        detail: (d.removed_moves || []).map((m) => m.san).join(", "),
      };
    case "game_started":
      return { cls: "type-clock", title: "Game started", detail: `${d.white || "White"} vs ${d.black || "Black"}` };
    case "game_configured":
      return { cls: "type-clock", title: "Game configured", detail: d.mode || "" };
    case "game_over":
      return { cls: "type-game_over", title: "Game over", detail: (d.result && d.result.result_text) || "" };
    case "provider_error":
      return {
        cls: "type-error",
        title: `Provider error · ${cap(d.side || "")}`,
        detail: `${(d.error && d.error.category) || ""}: ${(d.error && d.error.message) || ""}`,
      };
    case "ai_error":
      return { cls: "type-error", title: `AI failure · ${cap(d.side || "")}`, detail: d.message || "" };
    case "timeout":
      return {
        cls: d.channel === "total" ? "type-error" : "type-warning",
        title: d.channel === "total" ? "Total match time expired" : "Move time expired — turn skipped",
        detail: d.message || ((d.side ? cap(d.side) + " ran out of move time — turn skipped." : "")),
      };
    case "MOVE_TIMEOUT":
    case "MOVE_TIMEOUT_SKIP":
      return {
        cls: "type-warning",
        title: `Timeout — turn skipped · ${cap(d.player || d.side || "")}`,
        detail: `${d.message || ""} · move ${d.move_number ?? "?"} · limit ${d.move_time_limit_seconds ?? "?"}s · elapsed ${d.elapsed_seconds ?? "?"}s · count ${d.timeout_count_for_player ?? 0} · next ${cap(d.next_player || "")}`,
      };
    case "CHEAT_ATTEMPT":
      return { cls: "type-error", title: `Anti-cheat rejection · ${d.actor || d.side || ""}`, detail: `${d.reason || "unauthorized action"}${d.route ? " · " + d.route : ""}` };
    case "ILLEGAL_MOVE":
      return { cls: "type-error", title: `Illegal move rejected · ${cap(d.player || d.side || "")}`, detail: d.error || "" };
    case "REASONING_CHANGE":
      return { cls: "type-clock", title: `Reasoning effort changed · ${cap(d.side || "")}`, detail: `${d.old ?? d.old_level ?? "?"} → ${d.new ?? d.new_level ?? "?"}` };
    case "resign":
      return { cls: "type-warning", title: "Resignation", detail: `${cap(d.side || "")} resigned` };
    case "game_paused":
      return { cls: "type-clock", title: "Game paused", detail: "Clocks frozen" };
    case "game_resumed":
      return { cls: "type-clock", title: "Game resumed", detail: "" };
    case "ai_retry_requested":
      return { cls: "type-clock", title: `Retry requested · ${cap(d.side || "")}`, detail: "" };
    case "player_changed":
      return { cls: "type-clock", title: `Model / provider swapped · ${cap(d.side || "")}`, detail: d.message || "" };
    case "reasoning_changed":
      return { cls: "type-clock", title: `Reasoning effort changed · ${cap(d.side || "")}`, detail: d.message || "" };
    case "chat":
      return { cls: "type-undo", title: `${d.author || "Player"}: ${d.text || ""}`, detail: "table talk" };
    case "review":
      return { cls: "type-undo", title: `Final review · ${d.author || ""} (${d.model || "AI"})`, detail: d.text || d.error || "" };
    case "stale_response_ignored":
      return { cls: "type-clock", title: "Stale response ignored", detail: d.request_id || "" };
    case "internal_error":
      return { cls: "type-error", title: "Internal error", detail: d.message || "" };
    default:
      return null;
  }
}

function renderFeed() {
  const container = $("event-feed");
  container.innerHTML = "";
  const events = (state.events || []).slice().reverse();
  let count = 0;
  for (const ev of events) {
    if (ev.type === "MOVE_TIMEOUT_SKIP") continue;
    if (ev.type === "timeout" && ev.data && ev.data.channel === "move") continue;
    const desc = describeEvent(ev);
    if (!desc) continue;
    const item = document.createElement("div");
    item.className = `feed-item ${desc.cls}`;
    const time = document.createElement("span");
    time.className = "feed-time";
    time.textContent = timeStr(ev.ts);
    const body = document.createElement("div");
    body.className = "feed-body";
    const title = document.createElement("div");
    title.className = "feed-title";
    title.textContent = desc.title;
    body.appendChild(title);
    if (desc.detail) {
      const detail = document.createElement("div");
      detail.className = "feed-detail";
      detail.textContent = desc.detail;
      body.appendChild(detail);
    }
    item.appendChild(time);
    item.appendChild(body);
    container.appendChild(item);
    count++;
    if (count >= 60) break;
  }
  if (count === 0) {
    const empty = document.createElement("div");
    empty.className = "move-table-empty";
    empty.textContent = "No events yet.";
    container.appendChild(empty);
  }
}

function renderChat() {
  const el = $("chat-messages");
  if (!el) return;
  el.innerHTML = "";
  const messages = (state && state.chat) || [];
  if (!messages.length) {
    const empty = document.createElement("div");
    empty.className = "chat-empty";
    empty.textContent = "No comments yet — players may drop a short message (optional, max 10 words).";
    el.appendChild(empty);
    return;
  }
  let newest = lastChatSeq;
  for (const m of messages.slice(-60)) {
    const item = document.createElement("div");
    item.className = "chat-msg from-" + m.side + ((m.seq || 0) > lastChatSeq ? " new" : "");
    const author = document.createElement("div");
    author.className = "cm-author";
    author.textContent = m.side === "white" ? `White · ${playerName("white")}` : m.side === "black" ? `Black · ${playerName("black")}` : "Human · You";
    const text = document.createElement("div");
    text.className = "cm-text";
    text.textContent = m.text;
    item.appendChild(author);
    item.appendChild(text);
    el.appendChild(item);
    newest = Math.max(newest, m.seq || 0);
  }
  lastChatSeq = newest;
  if (el.scrollTo) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  else el.scrollTop = el.scrollHeight;
}

function renderReviews() {
  const panel = $("review-panel");
  const el = $("review-messages");
  if (!panel || !el || !state) return;
  const reviews = state.reviews || [];
  const show = state.state === "finished" || reviews.length > 0;
  panel.hidden = !show;
  if (!show) return;
  el.innerHTML = "";
  if (!reviews.length) {
    const empty = document.createElement("div");
    empty.className = "review-empty";
    const players = state.players || {};
    const hasAi = (players.white && players.white.kind === "ai") || (players.black && players.black.kind === "ai");
    empty.textContent = hasAi ? "Waiting for the AI final review…" : "No AI players to review this game.";
    el.appendChild(empty);
    return;
  }
  for (const r of reviews) {
    const item = document.createElement("div");
    item.className = "review-item from-" + r.side;
    const author = document.createElement("div");
    author.className = "rv-author";
    author.textContent = `${cap(r.side)} · ${r.model || "AI"} — final review`;
    const text = document.createElement("div");
    text.className = "rv-text";
    text.textContent = r.text || `Review unavailable: ${r.error || "provider error"}`;
    item.appendChild(author);
    item.appendChild(text);
    el.appendChild(item);
  }
  el.scrollTop = el.scrollHeight;
}

function countWords(text) {
  const raw = String(text || "").trim();
  return raw ? raw.split(/\s+/).filter(Boolean).length : 0;
}

function updateChatCounter() {
  const input = $("chat-input");
  const el = $("chat-count");
  if (!input || !el) return;
  const n = countWords(input.value);
  el.textContent = `${n} / 10 words`;
  el.classList.toggle("over", n > 10);
}

function soundIsOn() {
  const opts = (state && state.options) || localOptions || {};
  return Boolean(opts.sound);
}



async function sendHumanChat() {
  if (!state) return;
  const input = $("chat-input");
  const errEl = $("chat-error");
  errEl.textContent = "";
  const raw = input.value.trim();
  if (!raw) return;
  const words = raw.split(/\s+/).filter(Boolean);
  if (words.length > 10) {
    errEl.textContent = `Max 10 words allowed (${words.length} used).`;
    updateChatCounter();
    return;
  }
  try {
    const data = await api("/api/game/chat", { method: "POST", body: { text: raw } });
    input.value = "";
    updateChatCounter();
    if (data.state) setState(data.state);
  } catch (err) {
    errEl.textContent = err.message;
  }
}

// ------------------------------------------------------------ match memory UI
function fmtDate(ts) {
  if (!ts) return "—";
  try {
    return new Date(Number(ts) * 1000).toLocaleString();
  } catch {
    return String(ts);
  }
}

function memEl(tag, cls, text) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (text !== undefined && text !== null) el.textContent = String(text);
  return el;
}

async function openMemoryModal() {
  navigateWork("ai-memory");
  const modal = $("memory-modal");
  if (modal) modal.hidden = false;
  $("memory-status").textContent = "Loading match history…";
  await refreshMemoryList();
}

async function refreshMemoryList() {
  const status = $("memory-status");
  const q = ($("memory-search").value || "").trim();
  const side = $("memory-side").value;
  const result = $("memory-result").value;
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (side) params.set("side", side);
  if (result) params.set("result", result);
  params.set("limit", "300");
  try {
    const data = await api(`/api/memory/search?${params.toString()}`);
    memoryMatches = data.matches || [];
    const total = data.total ?? memoryMatches.length;
    status.textContent = `${memoryMatches.length} shown of ${total} saved match record(s)` + (q ? ` · search “${q}”` : "");
    renderMemoryList();
  } catch (err) {
    status.textContent = "Could not load match history: " + err.message;
  }
}

function renderMemoryList() {
  const list = $("memory-list");
  list.innerHTML = "";
  if (!memoryMatches.length) {
    list.appendChild(memEl("div", "memory-empty", "No saved matches match your filters yet."));
    return;
  }
  for (const rec of memoryMatches) {
    const id = String(rec.id || rec.match_id || "");
    const item = document.createElement("button");
    item.type = "button";
    item.className = "memory-item" + (memorySelected && (memorySelected.id === id || memorySelected.match_id === id) ? " active" : "");
    item.dataset.matchId = id;
    const res = rec.result || {};
    const top = memEl("div", "memory-item-top");
    top.appendChild(memEl("strong", "memory-result", res.text || res.result_text || "—"));
    top.appendChild(memEl("span", "memory-date", fmtDate(rec.finished_at || rec.saved_at || rec.started_at)));
    item.appendChild(top);
    const players = `${(rec.white && (rec.white.name || rec.white.model || rec.white.kind)) || "White"} vs ${(rec.black && (rec.black.name || rec.black.model || rec.black.kind)) || "Black"}`;
    item.appendChild(memEl("div", "memory-players", players));
    const moves = Array.isArray(rec.moves) ? rec.moves.length : (rec.move_count || 0);
    const tags = [];
    if (moves) tags.push(`${moves} half-move(s)`);
    if (res.reason) tags.push(String(res.reason).replace(/_/g, " "));
    if (rec.reviews && rec.reviews.length) tags.push(`${rec.reviews.length} review(s)`);
    item.appendChild(memEl("div", "memory-meta", tags.join(" · ") || id));
    item.addEventListener("click", () => loadMemoryDetail(id));
    list.appendChild(item);
  }
}

async function loadMemoryDetail(id) {
  const detail = $("memory-detail");
  detail.innerHTML = "";
  detail.appendChild(memEl("div", "memory-empty", "Loading record…"));
  try {
    const data = await api(`/api/memory/${encodeURIComponent(id)}`);
    memorySelected = data.match || null;
    renderMemoryList();
    renderMemoryDetail();
  } catch (err) {
    detail.innerHTML = "";
    detail.appendChild(memEl("div", "memory-empty", "Could not load record: " + err.message));
  }
}

function renderMemoryDetail() {
  const detail = $("memory-detail");
  detail.innerHTML = "";
  const rec = memorySelected;
  if (!rec) {
    detail.appendChild(memEl("div", "memory-empty", "Select a match to inspect its full record, reviews, mistakes and PGN."));
    return;
  }
  const id = String(rec.id || rec.match_id || "");
  const head = memEl("div", "memory-detail-head");
  const titleWrap = memEl("div");
  const res = rec.result || {};
  titleWrap.appendChild(memEl("h4", "memory-detail-title", res.text || res.result_text || "Match record"));
  titleWrap.appendChild(memEl("div", "memory-detail-id", `ID ${id} · ${fmtDate(rec.finished_at || rec.saved_at || rec.started_at)}`));
  head.appendChild(titleWrap);
  const delBtn = document.createElement("button");
  delBtn.type = "button";
  delBtn.className = "btn btn-danger-ghost btn-sm";
  delBtn.textContent = "Delete match";
  delBtn.addEventListener("click", () => deleteMemoryMatch(id));
  head.appendChild(delBtn);
  detail.appendChild(head);

  const grid = memEl("div", "memory-detail-grid");
  for (const side of ["white", "black"]) {
    const pl = rec[side] || {};
    const card = memEl("div", "memory-card");
    card.appendChild(memEl("div", "mc-label", cap(side) + " player"));
    card.appendChild(memEl("div", "mc-value", pl.name || pl.model || pl.kind || "—"));
    const metaBits = [];
    if (pl.kind) metaBits.push(pl.kind);
    if (pl.provider) metaBits.push(pl.provider);
    if (pl.model && pl.model !== pl.name) metaBits.push(pl.model);
    if (pl.identity_key) metaBits.push(pl.identity_key);
    card.appendChild(memEl("div", "mc-meta", metaBits.join(" · ")));
    grid.appendChild(card);
  }
  detail.appendChild(grid);

  const facts = [];
  if (res.reason) facts.push(`Reason: ${String(res.reason).replace(/_/g, " ")}`);
  if (res.duration_s !== undefined && res.duration_s !== null) facts.push(`Duration: ${fmtDuration(res.duration_s)}`);
  if (rec.undo_count) facts.push(`Human undos: ${rec.undo_count}`);
  if (rec.time_control) facts.push(`Time control: ${typeof rec.time_control === "string" ? rec.time_control : JSON.stringify(rec.time_control)}`);
  if (rec.moves_detail && rec.moves_detail.length) facts.push(`${rec.moves_detail.length} moves recorded`);
  detail.appendChild(memEl("div", "memory-facts", facts.join(" · ")));

  const moves = Array.isArray(rec.moves) ? rec.moves : [];
  if (moves.length) {
    detail.appendChild(memEl("div", "memory-section-title", "Moves"));
    detail.appendChild(memEl("pre", "memory-moves", moves.join(" ")));
  }

  const comments = rec.comments || [];
  if (comments.length) {
    detail.appendChild(memEl("div", "memory-section-title", "Table talk"));
    const list = memEl("div", "memory-comments");
    for (const c of comments) {
      list.appendChild(memEl("div", "memory-comment", `${c.author || c.side || "Player"}: ${c.text || ""}`));
    }
    detail.appendChild(list);
  }

  const mistakes = rec.key_mistakes || [];
  if (mistakes.length) {
    detail.appendChild(memEl("div", "memory-section-title", "Recorded mistakes / incidents"));
    const ul = document.createElement("ul");
    ul.className = "memory-list-plain";
    for (const m of mistakes) {
      const li = document.createElement("li");
      li.textContent = `${m.player || ""} · ${m.kind || "event"}: ${m.note || ""}`;
      ul.appendChild(li);
    }
    detail.appendChild(ul);
  }

  const turning = rec.turning_points || [];
  if (turning.length) {
    detail.appendChild(memEl("div", "memory-section-title", "Turning points"));
    const ul = document.createElement("ul");
    ul.className = "memory-list-plain";
    for (const t of turning) {
      const li = document.createElement("li");
      li.textContent = typeof t === "string" ? t : `${t.move || t.san || ""} ${t.note || t.kind || ""}`.trim();
      ul.appendChild(li);
    }
    detail.appendChild(ul);
  }

  const reviews = rec.reviews || [];
  detail.appendChild(memEl("div", "memory-section-title", "Final reviews"));
  if (!reviews.length) {
    detail.appendChild(memEl("div", "memory-empty small", "No final reviews saved for this match."));
  } else {
    for (const r of reviews) {
      const box = memEl("div", "memory-review");
      box.appendChild(memEl("div", "mr-author", `${cap(r.side || r.author || "")} · ${r.model || "AI"} — final review`));
      box.appendChild(memEl("div", "mr-text", r.text || `Review unavailable: ${r.error || "provider error"}`));
      detail.appendChild(box);
    }
  }

  if (rec.pgn) {
    detail.appendChild(memEl("div", "memory-section-title", "PGN"));
    detail.appendChild(memEl("pre", "memory-pgn", rec.pgn));
    const pgnBtn = document.createElement("button");
    pgnBtn.type = "button";
    pgnBtn.className = "btn btn-ghost btn-sm";
    pgnBtn.textContent = "Download PGN";
    pgnBtn.addEventListener("click", () => {
      const blob = new Blob([rec.pgn || ""], { type: "application/x-chess-pgn" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `chess_arena_${id || "match"}.pgn`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
    detail.appendChild(pgnBtn);
  }
}

let memoryDeleteBusy = false;
async function deleteMemoryMatch(id) {
  if (memoryDeleteBusy) return;
  if (!window.confirm("Delete this match record, its saved reviews and comments? This cannot be undone.")) return;
  memoryDeleteBusy = true;
  try {
    await api(`/api/memory/${encodeURIComponent(id)}`, { method: "DELETE" });
    memorySelected = null;
    renderMemoryDetail();
    if (state) {
      try {
        const st = await api("/api/game/state");
        if (st && st.state) setState(st.state);
      } catch {
        /* state refresh is best-effort */
      }
    }
    await refreshMemoryList();
    toast("Match record deleted.", "ok");
  } catch (err) {
    $("memory-status").textContent = "Delete failed: " + err.message;
  } finally {
    memoryDeleteBusy = false;
  }
}

async function clearAllMemory() {
  if (!window.confirm("Clear ALL saved match records, reviews and comments? This cannot be undone.")) return;
  try {
    const data = await api("/api/memory", { method: "DELETE", body: {} });
    memorySelected = null;
    renderMemoryDetail();
    await refreshMemoryList();
    if (data && data.state) setState(data.state);
    toast(`Cleared ${data.cleared ?? 0} match record(s).`, "ok");
  } catch (err) {
    $("memory-status").textContent = "Clear failed: " + err.message;
  }
}

function downloadMemoryExport() {
  const a = document.createElement("a");
  a.href = "/api/memory/export";
  a.download = "chess_arena_memory_export.json";
  document.body.appendChild(a);
  a.click();
  a.remove();
}

function renderStats() {
  const panel = $("stats-panel");
  panel.innerHTML = "";
  const stats = state.stats;
  if (!stats) {
    const empty = document.createElement("div");
    empty.className = "stats-empty";
    empty.textContent = "Statistics will appear when the game starts.";
    panel.appendChild(empty);
    return;
  }
  if (state.result) {
    const box = document.createElement("div");
    box.className = "stats-result";
    const strong = document.createElement("strong");
    strong.textContent = state.result.result_text;
    box.appendChild(strong);
    const meta = document.createElement("div");
    meta.textContent = `Duration ${fmtDuration(state.result.duration_s)} · Captured — White ${state.result.captured.white_count}, Black ${state.result.captured.black_count} · ${timeoutSummaryText(state)}`;
    box.appendChild(meta);
    panel.appendChild(box);
  } else {
    const box = document.createElement("div");
    box.className = "stats-result";
    box.textContent = state.state === "ready" ? "Game is configured and ready to start." : "Game in progress — evaluation statistics update live.";
    panel.appendChild(box);
  }

  const w = stats.white || {};
  const b = stats.black || {};
  const rows = [
    ["Model", (r) => r.model || "—"],
    ["Provider", (r) => r.provider || "—"],
    ["Reasoning effort", (r) => r.reasoning_effort || "—"],
    ["Accepted moves", (r) => r.accepted_moves ?? 0],
    ["Illegal attempts", (r) => r.illegal_attempts ?? 0],
    ["Parsing failures", (r) => r.parsing_failures ?? 0],
    ["Retries", (r) => r.retries ?? 0],
    ["Avg response time", (r) => fmtMs(r.avg_response_ms)],
    ["Total thinking time", (r) => fmtMs(r.total_thinking_ms)],
    ["Provider errors", (r) => r.provider_errors ?? 0],
    ["Timeouts", (r) => r.timeouts ?? 0],
    ["Captures", (r) => r.captures ?? 0],
    ["Prompt tokens", (r) => (r.prompt_tokens ? r.prompt_tokens.toLocaleString() : "—")],
    ["Completion tokens", (r) => (r.completion_tokens ? r.completion_tokens.toLocaleString() : "—")],
  ];
  const table = document.createElement("table");
  table.className = "stats-table";
  const thead = document.createElement("thead");
  const hr = document.createElement("tr");
  for (const h of ["Metric", "White", "Black"]) {
    const th = document.createElement("th");
    th.textContent = h;
    if (h !== "Metric") th.className = "num";
    hr.appendChild(th);
  }
  thead.appendChild(hr);
  table.appendChild(thead);
  const tbody = document.createElement("tbody");
  for (const [label, fn] of rows) {
    const tr = document.createElement("tr");
    const tdLabel = document.createElement("td");
    tdLabel.className = "label";
    tdLabel.textContent = label;
    tr.appendChild(tdLabel);
    for (const side of [w, b]) {
      const td = document.createElement("td");
      td.className = "num";
      let val;
      try {
        val = fn(side);
      } catch {
        val = "—";
      }
      td.textContent = String(val ?? "—");
      tr.appendChild(td);
    }
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  panel.appendChild(table);
}

function renderTabs() {
  for (const btn of document.querySelectorAll(".tab-btn")) {
    btn.classList.toggle("active", btn.dataset.tab === activeTab);
  }
  $("tab-history").hidden = activeTab !== "history";
  $("tab-feed").hidden = activeTab !== "feed";
  $("tab-stats").hidden = activeTab !== "stats";
}

function updateClockBaseFromState() {
  if (!state) return;
  clockBase = {
    clock: state.clock,
    at: performance.now(),
    state: state.state,
    activeSide: state.active_side,
    thinking: state.thinking,
    thinkingSide: state.thinking_side,
    thinkingElapsed: state.thinking_elapsed_s,
  };
}

function renderGamePanels() {
  if (!state) return;
  renderStrips();
  renderStatusPanel();
  renderClocksInterpolated();
  renderControls();
  renderHistory();
  renderFeed();
  renderStats();
  renderChat();
  renderReviews();
  renderActivity();
  renderContextInspector();
  updateChatCounter();
  renderTabs();
  updateNavStatus();
}

function setState(newState) {
  const prev = state;
  state = newState;
  if (!state || state.state === "idle") {
    showSetup();
    return;
  }
  if (prev && prev.match_id === state.match_id) {
    const ph = (prev.history || []).length, sh = (state.history || []).length;
    if (sh === ph + 1) {
      const rec = state.history[sh - 1] || {};
      const key = state.match_id + ":" + sh;
      if (key !== lastMoveSoundKey) {
        lastMoveSoundKey = key;
        const san = rec.san || "";
        if (state.state === "finished") soundPlay("game_end");
        else if (state.in_check) soundPlay("check");
        else if (san.includes("=")) soundPlay("promotion");
        else if (san.startsWith("O-O")) soundPlay("castle");
        else soundPlay(rec.captured ? "capture" : "move");
      }
    }
    if (state.state === "finished" && state.result) {
      const ek = state.match_id + ":end";
      if (ek !== lastEndSoundKey) { lastEndSoundKey = ek; soundPlay("game_end"); }
    }
  }
  const matchChanged = !prev || prev.match_id !== state.match_id;
  if (state.options) applyLocalOptions(state.options);
  if (matchChanged) {
    resultShownFor = null;
    currentActivity = state.activity || null;
    closeModal("result-modal");
    if (board) board.setOrientation(state.human_side === "black" ? "black" : "white");
    const players = state.players || {};
    const aiSide = players.white && players.white.kind === "ai" ? "white" : (players.black && players.black.kind === "ai" ? "black" : "white");
    const sideSel = $("effort-live-side");
    if (sideSel) sideSel.value = aiSide;
  } else if (state.activity && (!currentActivity || (state.activity.updated_at || 0) >= (currentActivity.updated_at || 0))) {
    currentActivity = state.activity;
  }
  if (currentWorkPage === null) showWorkPage("arena");
  else if (currentWorkPage === "arena") {
    const mon = $("arena-monitor");
    if (mon && mon.hidden) showWorkPage("arena");
    const ae = $("arena-empty");
    if (ae) ae.hidden = true;
  }
  updateClockBaseFromState();
  if (board) board.setState(state);
  renderGamePanels();
}

// --------------------------------------------------------------- board moves
function handleBoardMove(from, to) {
  if (!state) return;
  const prefix = from + to;
  const candidates = (state.legal_moves || []).filter((m) => m.startsWith(prefix));
  if (!candidates.length) return;
  if (candidates.some((m) => m.length === 5)) {
    pendingPromotion = { from, to };
    openPromotionModal();
    return;
  }
  sendHumanMove(prefix);
}

async function sendHumanMove(uci) {
  try {
    const data = await api("/api/game/move", { method: "POST", body: { move: uci } });
    if (data.state) setState(data.state);
  } catch (err) {
    toast(err.message, "error", 5000);
    if (state && board) board.setState(state);
  }
}

function openPromotionModal() {
  const whiteTurn = state && state.turn === "white";
  for (const btn of document.querySelectorAll(".promo-btn")) {
    const piece = btn.dataset.promo;
    const holder = btn.querySelector(".promo-piece");
    holder.innerHTML = "";
    holder.className = "promo-piece " + (whiteTurn ? "side-white" : "side-black");
    const symbol = whiteTurn ? piece.toUpperCase() : piece;
    holder.appendChild(createPieceSvg(symbol));
  }
  openModal("promotion-modal");
}

function choosePromotion(piece) {
  if (!pendingPromotion) return;
  const { from, to } = pendingPromotion;
  pendingPromotion = null;
  closeModal("promotion-modal");
  sendHumanMove(`${from}${to}${piece}`);
}

// ------------------------------------------------------------------ modals
function openSettingsModal() {
  navigateWork("settings");
}

async function applyClockSettings() {
  const v = settingsClock.update();
  const errEl = $("settings-error");
  if (!v.valid) {
    errEl.textContent = v.message;
    return;
  }
  errEl.textContent = "";
  const btn = $("btn-apply-clock");
  btn.disabled = true;
  try {
    const data = await api("/api/game/clock", {
      method: "POST",
      body: { total_limit: v.total_limit, move_limit: v.move_limit },
    });
    let finalState = data.state;
    const options = readOptionsFrom("settings");
    try {
      const optData = await api("/api/game/options", { method: "POST", body: options });
      if (optData.state) finalState = optData.state;
      saveOptions(options);
      applyLocalOptions(options);
    } catch (optErr) {
      if (finalState) setState(finalState);
      throw optErr;
    }
    if (finalState) setState(finalState);
    closeModal("settings-modal");
    toast("Clock and arena options updated — both players were notified.", "ok");
  } catch (err) {
    errEl.textContent = err.message;
  } finally {
    btn.disabled = false;
  }
}

function showResultModal(result) {
  const body = $("result-modal-body");
  body.innerHTML = "";
  const humanSide = state && state.human_side;
  let endKind = "draw";
  if (result.winner) {
    endKind = humanSide ? (result.winner === humanSide ? "win" : "loss") : "win";
  }
  body.className = "result-modal-body " + endKind;
  const emblem = document.createElement("div");
  emblem.className = "result-emblem";
  emblem.textContent = endKind === "win" ? "♛" : endKind === "loss" ? "♚" : "½";
  body.appendChild(emblem);
  const title = document.createElement("div");
  title.className = "result-title";
  title.textContent = result.result_text;
  body.appendChild(title);
  if (result.detail) {
    const sub = document.createElement("div");
    sub.className = "result-sub";
    sub.textContent = result.detail;
    body.appendChild(sub);
  }
  const grid = document.createElement("div");
  grid.className = "result-grid";
  const cards = [
    ["Winner", result.winner ? `${cap(result.winner)} — ${result.winner_name || ""}` : "Draw"],
    ["Reason", String(result.reason || "").replace(/_/g, " ")],
    ["Duration", fmtDuration(result.duration_s)],
    ["Captured pieces", `White ${result.captured.white_count} · Black ${result.captured.black_count}`],
    ["White player", `${playerName("white")}`],
    ["Black player", `${playerName("black")}`],
  ];
  for (const [label, value] of cards) {
    const card = document.createElement("div");
    card.className = "result-card";
    const l = document.createElement("div");
    l.className = "rc-label";
    l.textContent = label;
    const v = document.createElement("div");
    v.className = "rc-value";
    v.textContent = value;
    card.appendChild(l);
    card.appendChild(v);
    grid.appendChild(card);
  }
  body.appendChild(grid);
  const note = document.createElement("div");
  note.className = "result-note";
  note.textContent =
    "Full evaluation statistics and PGN export are available in the sidebar and Moves/Stats tabs. " +
    "Undo is available only in Human vs AI games.";
  body.appendChild(note);
  openModal("result-modal");
}

function downloadPgn() {
  const a = document.createElement("a");
  a.href = "/api/game/pgn";
  a.download = "chess_arena_match.pgn";
  document.body.appendChild(a);
  a.click();
  a.remove();
}

// -------------------------------------------------------------- ws + events
function setConn(cls, text) {
  const el = $("conn-status");
  el.className = "conn-pill " + cls;
  el.querySelector(".conn-text").textContent = text;
}

function startPolling() {
  if (pollTimer) return;
  pollTimer = setInterval(async () => {
    try {
      const data = await api("/api/game/state");
      if (data && data.state) setState(data.state);
    } catch {
      /* keep trying */
    }
  }, 2000);
}
function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

function handleEvent(ev) {
  const d = ev.data || {};
  switch (ev.type) {
    case "time_warning":
      if (d.warnings_enabled === false || (localOptions && localOptions.time_warnings === false)) break;
      toast(d.message || "Time warning", "warn", 5000);
      break;
    case "move_rejected":
      toast(`Rejected ${cap(d.side || "")} attempt: ${d.error || "invalid move"}`, "error", 5500);
      playTone(180, 0.16, "sawtooth", 0.04);
      break;
    case "provider_error":
      toast(`${cap(d.side || "")} provider error: ${(d.error && d.error.message) || "unknown"}`, "error", 6000);
      break;
    case "ai_error":
      toast(`${cap(d.side || "")} AI error: ${d.message || ""}`, "error", 6500);
      break;
    case "stall_warning":
      toast(d.message || "Model is taking unusually long.", "warn", 6500);
      break;
    case "clock_changed":
      toast(d.message || "Clock settings updated.", "ok");
      break;
    case "undo":
      toast(
        `Undid ${d.removed_plies} ply(s): ${(d.removed_moves || []).map((m) => m.san).join(", ")}`,
        "ok"
      );
      break;
    case "game_over": {
      const r = d.result;
      if (r) {
        toast(r.result_text || "Game over", "ok", 6000);
        if (state) {
          const key = `${state.match_id}:${r.finished_at}`;
          if (resultShownFor !== key) {
            resultShownFor = key;
            showResultModal(r);
            playTone(440, 0.18, "triangle");
            setTimeout(() => playTone(660, 0.22, "triangle"), 140);
          }
        }
      }
      break;
    }
    case "resign":
      toast(`${cap(d.side || "")} resigned.`, "warn");
      break;
    case "timeout":
      if (d.channel === "total") toast(d.message || "Total match time expired.", "error", 6000);
      else toast(d.message || `${cap(d.side || "")} ran out of move time — turn skipped.`, "", 5000);
      break;
    case "MOVE_TIMEOUT":
      if (d.human_message && state && state.mode === "human_vs_ai" && d.player === state.human_side) {
        // Human-specific neutral notice; AI turn skips already toasted via "timeout".
        toast("You ran out of time — your turn was skipped.", "", 5000);
      }
      break;
    case "CHEAT_ATTEMPT":
      toast(d.reason || "Unauthorized action rejected and audited.", "error", 5500);
      break;
    case "chat":
      toast(`${d.author || "Player"}: ${d.text || ""}`, "ok", 4000);
      playTone(520, 0.07, "triangle");
      break;
    case "move_accepted":
      break;
    default:
      break;
  }
}

function handleMessage(msg) {
  if (!msg || !msg.type) return;
  if (msg.type === "state") {
    setState(msg.state);
  } else if (msg.type === "event") {
    if (msg.state) setState(msg.state);
    handleEvent(msg.event);
  } else if (msg.type === "activity") {
    if (!state || msg.match_id === state.match_id) {
      currentActivity = msg.activity || null;
      if (state) state.activity = currentActivity;
      renderActivity();
    }
  } else if (msg.type === "clock") {
    if (!state) return;
    clockBase = {
      clock: msg.clock,
      at: performance.now(),
      state: msg.state,
      activeSide: msg.active_side,
      thinking: msg.thinking,
      thinkingSide: msg.thinking_side,
      thinkingElapsed: msg.thinking_elapsed_s,
    };
    state.clock = msg.clock;
    state.state = msg.state;
    state.active_side = msg.active_side;
    state.thinking = msg.thinking;
    state.thinking_side = msg.thinking_side;
    state.thinking_elapsed_s = msg.thinking_elapsed_s;
    state.status_text = msg.status_text;
    state.warnings = msg.warnings || [];
    state.error_state = msg.error_state;
    if (currentWorkPage === "arena") {
      $("status-text").textContent = state.status_text || "";
      updateThinkingBox();
      renderClocksInterpolated();
      const warnList = $("warning-list");
      warnList.innerHTML = "";
      for (const w of state.warnings) {
        const item = document.createElement("div");
        item.className = "warning-item";
        item.textContent = w;
        warnList.appendChild(item);
      }
    }
  }
}

function connectWS() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  try {
    ws = new WebSocket(`${proto}//${location.host}/ws`);
  } catch {
    scheduleReconnect();
    return;
  }
  ws.onopen = () => {
    wsRetry = 0;
    setConn("live", "Live");
    stopPolling();
  };
  ws.onmessage = (ev) => {
    try {
      handleMessage(JSON.parse(ev.data));
    } catch {
      /* ignore malformed frame */
    }
  };
  ws.onclose = () => {
    setConn("down", "Reconnecting…");
    startPolling();
    scheduleReconnect();
  };
  ws.onerror = () => {
    try {
      ws.close();
    } catch {
      /* ignore */
    }
  };
}

function scheduleReconnect() {
  if (reconnectTimer) return;
  const delay = Math.min(8000, 600 * Math.pow(1.6, wsRetry));
  wsRetry += 1;
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connectWS();
  }, delay);
}

// ------------------------------------------------------------------ binding
function bindGameButtons() {
  $("btn-start").addEventListener("click", startGame);

  $("btn-new-match").addEventListener("click", async () => {
    if (state && (state.state === "running" || state.state === "paused")) {
      if (!window.confirm("Start a new match? The current game will be paused and abandoned.")) return;
      try {
        await api("/api/game/pause", { method: "POST", body: {} });
      } catch {
        /* ignore */
      }
    }
    showSetup();
  });

  $("btn-settings").addEventListener("click", openSettingsModal);
  $("btn-apply-clock").addEventListener("click", applyClockSettings);
  $("btn-activity-toggle").addEventListener("click", () => {
    activityOpen = !activityOpen;
    renderActivity();
  });
  const ctxToggle = $("btn-context-toggle");
  if (ctxToggle) ctxToggle.addEventListener("click", () => {
    contextOpen = !contextOpen;
    renderContextInspector();
  });
  document.querySelectorAll("[data-ctx-side]").forEach((btn) => btn.addEventListener("click", () => {
    contextSide = btn.dataset.ctxSide === "black" ? "black" : "white";
    document.querySelectorAll("[data-ctx-side]").forEach((b) => b.classList.toggle("active", b.dataset.ctxSide === contextSide));
    renderContextInspector();
  }));

  $("btn-undo").addEventListener("click", async () => {
    try {
      const data = await api("/api/game/undo", { method: "POST", body: {} });
      if (data.state) setState(data.state);
      toast(`Undid ${data.undone_plies} ply(s).`, "ok");
    } catch (err) {
      toast(err.message, "error", 5000);
    }
  });

  $("btn-pause").addEventListener("click", async () => {
    if (!state) return;
    const action = state.state === "paused" ? "resume" : "pause";
    try {
      const data = await api(`/api/game/${action}`, { method: "POST", body: {} });
      if (data.state) setState(data.state);
    } catch (err) {
      toast(err.message, "error", 5000);
    }
  });

  $("btn-resign").addEventListener("click", async () => {
    if (!state) return;
    if (!window.confirm("Resign the game? This ends the match immediately.")) return;
    try {
      const data = await api("/api/game/resign", { method: "POST", body: { side: state.human_side } });
      if (data.state) setState(data.state);
    } catch (err) {
      toast(err.message, "error", 5000);
    }
  });

  const retryHandler = async () => {
    try {
      const data = await api("/api/game/retry", { method: "POST", body: {} });
      if (data.state) setState(data.state);
      toast("Retrying AI move…", "ok");
    } catch (err) {
      toast(err.message, "error", 5000);
    }
  };
  $("btn-retry").addEventListener("click", retryHandler);
  $("btn-error-retry").addEventListener("click", retryHandler);

  $("btn-swap").addEventListener("click", openSwapModal);
  $("swap-side").addEventListener("change", () => swapLoadSide($("swap-side").value));
  $("swap-provider").addEventListener("change", swapApplyProviderMeta);
  $("swap-refresh").addEventListener("click", swapRefreshModels);
  $("swap-test").addEventListener("click", swapTest);
  $("swap-apply").addEventListener("click", applySwap);
  $("chat-send").addEventListener("click", sendHumanChat);
  $("chat-input").addEventListener("input", updateChatCounter);
  $("chat-input").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      sendHumanChat();
    }
  });
  $("btn-memory").addEventListener("click", openMemoryModal);
  $("memory-search-btn").addEventListener("click", refreshMemoryList);
  $("memory-search").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      refreshMemoryList();
    }
  });
  $("memory-side").addEventListener("change", refreshMemoryList);
  $("memory-result").addEventListener("change", refreshMemoryList);
  $("memory-export").addEventListener("click", downloadMemoryExport);
  $("memory-clear").addEventListener("click", clearAllMemory);
  $("effort-live-side").addEventListener("change", refreshLiveEffortControls);
  $("effort-live-apply").addEventListener("click", applyLiveEffort);

  $("btn-flip").addEventListener("click", () => {
    if (board) board.flip();
  });
  $("btn-pgn").addEventListener("click", downloadPgn);
  $("btn-result-pgn").addEventListener("click", downloadPgn);
  $("btn-result-new").addEventListener("click", () => {
    closeModal("result-modal");
    showSetup();
  });

  document.querySelectorAll(".tab-btn").forEach((btn) =>
    btn.addEventListener("click", () => {
      activeTab = btn.dataset.tab;
      renderTabs();
    })
  );

  document.querySelectorAll("[data-close]").forEach((btn) =>
    btn.addEventListener("click", () => {
      closeModal(btn.dataset.close);
      if (btn.dataset.close === "promotion-modal") pendingPromotion = null;
    })
  );

  for (const id of ["settings-modal", "promotion-modal", "result-modal", "memory-modal"]) {
    const backdrop = $(id);
    backdrop.addEventListener("click", (ev) => {
      if (ev.target === backdrop) {
        closeModal(id);
        if (id === "promotion-modal") pendingPromotion = null;
      }
    });
  }

  document.querySelectorAll(".promo-btn").forEach((btn) =>
    btn.addEventListener("click", () => choosePromotion(btn.dataset.promo))
  );

  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      for (const id of ["settings-modal", "promotion-modal", "result-modal", "swap-modal", "memory-modal"]) {
        if (!$(id).hidden) {
          closeModal(id);
          if (id === "promotion-modal") pendingPromotion = null;
        }
      }
    }
  });
}

// --------------------------------------------------------------------- init
async function init() {
  board = new Board($("board"), { onMove: handleBoardMove });
  bindGameButtons();
  bindWorkShell();
  settingsClock = makeClockControls({
    container: $("settings-clock-modes"),
    radioName: "s-clock-mode",
    totalField: "s-total-field",
    totalValue: "s-total-value",
    totalUnit: "s-total-unit",
    moveField: "s-move-field",
    moveValue: "s-move-value",
    moveUnit: "s-move-unit",
    hint: "settings-clock-hint",
  });
  try {
    await loadProviders();
  } catch (err) {
    toast("Could not load provider list: " + err.message, "error", 6000);
  }
  initSetup();
  initSwapModal();
  loadWorkDraft();
  bindWorkWizardUI();
  bindWorkSoundUI();
  syncWorkGameMode();
  board.setState({ fen: WORK_START_FEN, legal_moves: [], turn: "white", history: [], mode: "offline_preview", state: "idle", human_side: null, in_check: false });
  localTimer = setInterval(renderClocksInterpolated, 100);
  connectWS();
  const rawHash = (location.hash || "").replace(/^#\/?/, "").trim();
  const hasHash = WORK_PAGE_NAMES.includes(rawHash);
  try {
    const data = await api("/api/game/state");
    if (data && data.state && data.state.state !== "idle") {
      setState(data.state);
    } else {
      state = null;
      clockBase = null;
    }
  } catch {
    state = null;
    clockBase = null;
  }
  if (hasHash) navigateWork(rawHash, { fromHash: true });
  else navigateWork("arena", { fromHash: true });
  renderWorkWizard();
  updateSidebarMatchCount();
}

window.addEventListener("DOMContentLoaded", init);
