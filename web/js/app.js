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

const els = { white: null, black: null };
const sideKind = { white: "ai", black: "ai" };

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

function toast(message, kind = "", ttl = 4500) {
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
    if (!silent) {
      e.capNote.textContent = `Found ${models.length} model(s)${e.provider.value === "colab" ? " on the tunnel" : ""}.`;
      e.capNote.className = "cap-note detected";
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

async function testConnection(side) {
  const e = els[side];
  e.test.disabled = true;
  e.test.textContent = "Testing…";
  e.testResult.hidden = false;
  e.testResult.className = "test-result";
  e.testResult.textContent = "Contacting provider…";
  try {
    const data = await api("/api/providers/test", { method: "POST", body: providerPayload(side) });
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
    e.testResult.className = "test-result " + (data.ok ? "ok" : "fail");
    e.testResult.innerHTML = "";
    const msg = document.createElement("div");
    msg.textContent = (data.ok ? "✓ " : "✕ ") + (data.message || data.error || "No response");
    e.testResult.appendChild(msg);
    if (data.verified_layers && data.verified_layers.length) {
      const layers = document.createElement("div");
      layers.className = "layers";
      for (const l of data.verified_layers) {
        const s = document.createElement("span");
        s.className = "layer";
        s.textContent = l;
        layers.appendChild(s);
      }
      e.testResult.appendChild(layers);
    }
    if (data.latency_ms !== null && data.latency_ms !== undefined) {
      const lat = document.createElement("div");
      lat.className = "hint small";
      lat.style.marginTop = "5px";
      lat.textContent = `Latency ${Math.round(data.latency_ms)} ms` + (data.models ? ` · ${data.models.length} model(s)` : "");
      e.testResult.appendChild(lat);
    }
  } catch (err) {
    e.testResult.className = "test-result fail";
    e.testResult.textContent = "✕ " + err.message;
  } finally {
    e.test.disabled = false;
    e.test.textContent = "Test connection";
  }
}

function setKind(side, kind) {
  sideKind[side] = kind;
  const e = els[side];
  for (const b of e.segBtns) b.classList.toggle("active", b.dataset.kind === kind);
  e.aiFields.hidden = kind !== "ai";
  e.humanFields.hidden = kind !== "human";
}

function collectPlayer(side) {
  const e = els[side];
  if (sideKind[side] === "human") {
    return { kind: "human", display_name: "Human" };
  }
  const p = providerPayload(side);
  p.kind = "ai";
  p.reasoning_effort = e.effort.value || "auto";
  if (e.temp.value.trim() !== "") p.temperature = Number(e.temp.value);
  if (e.maxtok.value.trim() !== "") p.max_tokens = Number(e.maxtok.value);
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
  $("setup-view").hidden = false;
  $("game-view").hidden = true;
  $("btn-settings").hidden = true;
  $("btn-new-match").hidden = true;
  closeModal("result-modal");
  state = null;
  clockBase = null;
}

function showGameView() {
  $("setup-view").hidden = true;
  $("game-view").hidden = false;
  $("btn-settings").hidden = false;
  $("btn-new-match").hidden = false;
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
}

async function startGame() {
  const errEl = $("setup-error");
  errEl.textContent = "";
  if (sideKind.white === "human" && sideKind.black === "human") {
    errEl.textContent = "Choose at least one AI player (AI vs AI or Human vs AI).";
    return;
  }
  const clock = setupClock.update();
  if (!clock.valid) {
    errEl.textContent = clock.message;
    return;
  }
  const white = collectPlayer("white");
  const black = collectPlayer("black");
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
  }
  const btn = $("btn-start");
  btn.disabled = true;
  btn.textContent = "Starting…";
  try {
    await api("/api/game/new", {
      method: "POST",
      body: { white, black, clock: { total_limit: clock.total_limit, move_limit: clock.move_limit } },
    });
    const started = await api("/api/game/start", { method: "POST", body: {} });
    setState(started.state);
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
    provider: $("swap-provider").value,
    base_url: $("swap-base").value.trim(),
    api_key: $("swap-key").value.trim(),
    model: $("swap-model").value.trim(),
    reasoning_effort: $("swap-effort").value || "auto",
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
  if (clockBase.thinking) {
    const elapsed = (clockBase.thinkingElapsed || 0) + delta;
    $("thinking-elapsed").textContent = fmtDuration(elapsed);
  }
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
  if (state.result) resBanner.textContent = state.result.result_text;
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
    const rows = Math.ceil(history.length / 2);
    for (let i = 0; i < rows; i++) {
      const row = document.createElement("div");
      row.className = "move-row";
      const num = document.createElement("div");
      num.className = "move-num";
      num.textContent = String(i + 1);
      row.appendChild(num);
      for (let c = 0; c < 2; c++) {
        const rec = history[i * 2 + c];
        const cell = document.createElement("div");
        if (!rec) {
          cell.className = "move-cell empty";
        } else {
          cell.className = "move-cell" + (i * 2 + c === history.length - 1 ? " last" : "");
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
      return { cls: "type-error", title: "Timeout", detail: d.message || "" };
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
    return;
  }
  try {
    const data = await api("/api/game/chat", { method: "POST", body: { text: raw } });
    input.value = "";
    if (data.state) setState(data.state);
  } catch (err) {
    errEl.textContent = err.message;
  }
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
    meta.textContent = `Duration ${fmtDuration(state.result.duration_s)} · Captured — White ${state.result.captured.white_count}, Black ${state.result.captured.black_count}`;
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
  renderTabs();
}

function setState(newState) {
  const prev = state;
  state = newState;
  if (!state || state.state === "idle") {
    showSetup();
    return;
  }
  const matchChanged = !prev || prev.match_id !== state.match_id;
  if (matchChanged) {
    resultShownFor = null;
    closeModal("result-modal");
    if (board) board.setOrientation(state.human_side === "black" ? "black" : "white");
    const players = state.players || {};
    const aiSide = players.white && players.white.kind === "ai" ? "white" : (players.black && players.black.kind === "ai" ? "black" : "white");
    const sideSel = $("effort-live-side");
    if (sideSel) sideSel.value = aiSide;
  }
  showGameView();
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
  if (!state) return;
  const c = state.clock || {};
  settingsClock.setFromLimits(c.total_limit, c.move_limit, c.mode || 1);
  $("settings-error").textContent = "";
  openModal("settings-modal");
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
    if (data.state) setState(data.state);
    closeModal("settings-modal");
    toast("Clock settings updated — both players were notified.", "ok");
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
      toast(d.message || "Time warning", "warn", 5000);
      break;
    case "move_rejected":
      toast(`Rejected ${cap(d.side || "")} attempt: ${d.error || "invalid move"}`, "error", 5500);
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
          }
        }
      }
      break;
    }
    case "resign":
      toast(`${cap(d.side || "")} resigned.`, "warn");
      break;
    case "timeout":
      toast(d.message || "Timeout", "error", 6000);
      break;
    case "chat":
      toast(`${d.author || "Player"}: ${d.text || ""}`, "ok", 4000);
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
    if (!$("game-view").hidden) {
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
  $("chat-input").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      sendHumanChat();
    }
  });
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

  for (const id of ["settings-modal", "promotion-modal", "result-modal"]) {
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
      for (const id of ["settings-modal", "promotion-modal", "result-modal", "swap-modal"]) {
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
  localTimer = setInterval(renderClocksInterpolated, 100);
  connectWS();
  try {
    const data = await api("/api/game/state");
    if (data && data.state && data.state.state !== "idle") {
      setState(data.state);
    } else {
      showSetup();
    }
  } catch {
    showSetup();
  }
}

window.addEventListener("DOMContentLoaded", init);
