/* SpeechCrate Unified Single-Page Workbench Orchestrator */
import { apiJson, toast } from "./audio.js";
import { createLlmController } from "./llm.js";
import { createTestTab } from "./test-tab.js";
import { createVoiceTab } from "./voice-tab.js";
import { createHotwordsTab } from "./hotwords-tab.js";

const state = {
  tab: "test",
  services: {
    core: { running: false, port: 8766 },
    voice: { running: false, port: 8768 },
    hotwords: { running: false, port: 8769 },
  },
  config: null,
  voices: [],
};

const pillCore = document.getElementById("pillCore");
const pillVoice = document.getElementById("pillVoice");
const pillHotwords = document.getElementById("pillHotwords");
const coreOfflineBanner = document.getElementById("coreOfflineBanner");

let llmCtrl;
let testTab;
let voiceTab;
let hotwordsTab;

function getState() {
  return state;
}

function updatePills() {
  const setPill = (el, svc, label) => {
    const port = svc?.port || "";
    el.dataset.state = svc?.running ? "ok" : (svc?.starting ? "wait" : (label === "核心" ? "err" : "off"));
    el.querySelector("span").textContent = `${label} ${port}`;
  };
  setPill(pillCore, state.services.core, "核心");
  setPill(pillVoice, state.services.voice, "音色");
  setPill(pillHotwords, state.services.hotwords, "热词");
  coreOfflineBanner.hidden = Boolean(state.services.core?.running);
}

function syncAll() {
  updatePills();
  testTab.syncFromState();
  voiceTab.syncFromState();
  hotwordsTab.syncFromState();
}

async function refreshServices() {
  try {
    const res = await apiJson("/api/services");
    state.services = res.services || state.services;
    syncAll();
  } catch {
    state.services.core = { ...state.services.core, running: false };
    syncAll();
  }
}

async function loadConfig() {
  try {
    state.config = await apiJson("/api/llm/config");
    llmCtrl.setConfig(state.config);
    syncAll();
  } catch (err) {
    toast("加载本机配置失败", "err", err.message);
  }
}

async function savePrefs(patch) {
  try {
    state.config = await apiJson("/api/llm/preferences", { method: "POST", body: patch });
    llmCtrl.setConfig(state.config);
    syncAll();
  } catch (err) {
    toast("保存配置失败", "err", err.message);
  }
}

async function startService(name) {
  const res = await apiJson(`/api/services/${encodeURIComponent(name)}/start`, { method: "POST" });
  state.services = res.services || state.services;
  syncAll();
  return res.service;
}

async function stopService(name) {
  const res = await apiJson(`/api/services/${encodeURIComponent(name)}/stop`, { method: "POST" });
  state.services = res.services || state.services;
  syncAll();
  return res.service;
}

function switchTab(name) {
  const valid = ["test", "voice", "hotwords"];
  const target = valid.includes(name) ? name : "test";
  state.tab = target;
  document.querySelectorAll(".tab").forEach((t) => {
    const on = t.dataset.tab === target;
    t.classList.toggle("active", on);
    t.setAttribute("aria-selected", String(on));
  });
  document.querySelectorAll(".panel").forEach((p) => {
    p.hidden = p.dataset.tab !== target;
  });
  const url = new URL(location.href);
  if (url.searchParams.get("tab") !== target) {
    url.searchParams.set("tab", target);
    history.replaceState(null, "", url);
  }
}

function boot() {
  llmCtrl = createLlmController({
    onConfigUpdated: (next) => {
      state.config = next;
      syncAll();
    },
  });

  testTab = createTestTab({
    getState,
    savePrefs,
    openLlmSettings: () => llmCtrl.open(),
  });

  voiceTab = createVoiceTab({
    getState,
    startService,
    stopService,
    onVoicesChanged: (list) => {
      state.voices = list;
      testTab.syncFromState();
    },
  });

  hotwordsTab = createHotwordsTab({
    getState,
    startService,
    stopService,
  });

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  document.querySelectorAll("[data-jump]").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.jump));
  });
  pillCore.addEventListener("click", refreshServices);
  document.getElementById("retryCoreBtn").addEventListener("click", refreshServices);

  const initTab = new URLSearchParams(location.search).get("tab");
  switchTab(initTab || "test");

  Promise.all([loadConfig(), refreshServices()]);
  setInterval(refreshServices, 12000);
}

boot();
