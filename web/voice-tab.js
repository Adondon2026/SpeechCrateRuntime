/* Tab 2: Service-gated Voice Conversion Workbench (Port 8768) */
import {
  VOICE_RATE,
  apiJson,
  createSoundCard,
  decodeBuffer,
  downmix,
  fmtBytes,
  fmtMs,
  pauseOtherCards,
  setupAudioSlot,
  stamp,
  toast,
  wavSpec,
} from "./audio.js";

const VOICE_ID_RE = /^[a-z0-9][a-z0-9_-]{0,39}$/;
const KNOWN_LABELS = {
  "demo-huihui": "慧慧 · 中文女声",
  "demo-kangkang": "康康 · 中文男声",
  "demo-zira": "Zira · 英文女声",
};

function setBtnBusy(btn, on, label) {
  const spin = btn.querySelector(".spin");
  const txt = btn.querySelector('[data-role="label"]');
  btn.disabled = on;
  btn.dataset.busy = on ? "1" : "";
  if (spin) spin.hidden = !on;
  if (txt && label) txt.textContent = label;
}

export function createVoiceTab({ getState, startService, stopService, onVoicesChanged }) {
  const gate = document.getElementById("voiceGate");
  const gateErr = document.getElementById("voiceGateError");
  const startBtn = document.getElementById("startVoiceServiceBtn");
  const workbench = document.getElementById("voiceWorkbench");
  const summary = document.getElementById("voiceServiceSummary");
  const refreshBtn = document.getElementById("refreshVoicesBtn");
  const stopBtn = document.getElementById("stopVoiceServiceBtn");

  const voiceCount = document.getElementById("voiceCount");
  const voiceList = document.getElementById("voiceList");
  const voiceEmptyHint = document.getElementById("voiceEmptyHint");
  const convertSelectedLabel = document.getElementById("convertSelectedLabel");
  const runConvertBtn = document.getElementById("runConvertBtn");
  const convertMeta = document.getElementById("convertMeta");
  const hostConvertResult = document.getElementById("hostConvertResult");

  const newVoiceId = document.getElementById("newVoiceId");
  const newVoiceIdHint = document.getElementById("newVoiceIdHint");
  const runExtractBtn = document.getElementById("runExtractBtn");
  const extractMeta = document.getElementById("extractMeta");
  const hostExtractResult = document.getElementById("hostExtractResult");

  let voices = [];
  let selectedVoice = null;
  let srcAudio = null;
  let refAudio = null;
  let convertCard = null;
  let wasRunning = false;

  // Voice preview playback & local blob cache
  const previewAudio = new Audio();
  const previewCache = new Map(); // key: "" (raw) or voiceId -> objectURL
  let previewPlayingKey = null;
  let previewLoadingKey = null;

  function stopPreview() {
    previewAudio.pause();
    previewAudio.currentTime = 0;
    previewPlayingKey = null;
    renderVoices();
  }

  function clearPreviewCache(key = null) {
    if (key !== null) {
      const url = previewCache.get(key);
      if (url) URL.revokeObjectURL(url);
      previewCache.delete(key);
      if (previewPlayingKey === key) stopPreview();
      return;
    }
    stopPreview();
    previewCache.forEach((url) => URL.revokeObjectURL(url));
    previewCache.clear();
  }

  previewAudio.addEventListener("ended", () => {
    previewPlayingKey = null;
    renderVoices();
  });
  previewAudio.addEventListener("pause", () => {
    if (previewPlayingKey !== null) {
      previewPlayingKey = null;
      renderVoices();
    }
  });

  async function togglePreview(key) {
    if (previewPlayingKey === key) {
      stopPreview();
      return;
    }
    if (previewLoadingKey) return;
    stopPreview();
    pauseOtherCards(null);

    let url = previewCache.get(key);
    if (!url) {
      previewLoadingKey = key;
      renderVoices();
      try {
        const qs = key ? `?voice=${encodeURIComponent(key)}` : "";
        const res = await fetch(`/proxy/voice/v1/voices/preview${qs}`, { cache: "no-store" });
        if (!res.ok) {
          let msg = `试听生成失败（HTTP ${res.status}）`;
          try { const j = await res.json(); if (j.error) msg = j.error; } catch {}
          throw new Error(msg);
        }
        const blob = await res.blob();
        url = URL.createObjectURL(blob);
        previewCache.set(key, url);
      } catch (err) {
        toast("试听音色失败", "err", err.message);
        previewLoadingKey = null;
        renderVoices();
        return;
      } finally {
        previewLoadingKey = null;
      }
    }

    previewAudio.src = url;
    previewPlayingKey = key;
    renderVoices();
    try {
      await previewAudio.play();
    } catch {
      previewPlayingKey = null;
      renderVoices();
      toast("播放被浏览器拦截，请再次点击试听", "info");
    }
  }

  async function loadVoices() {
    try {
      const data = await apiJson("/proxy/voice/v1/voices");
      voices = Array.isArray(data.voices) ? data.voices : [];
      if (selectedVoice && !voices.includes(selectedVoice)) selectedVoice = null;
      if (!selectedVoice && voices.length) selectedVoice = voices[0];
      renderVoices();
      onVoicesChanged(voices);
    } catch (err) {
      toast("读取音色库失败", "err", err.message);
    }
  }

  function buildVoiceRow({ key, title, sub, selectable, deletable }) {
    const isPlaying = previewPlayingKey === key;
    const isLoading = previewLoadingKey === key;
    const li = document.createElement("li");
    li.className = "voice-item" + (isPlaying ? " is-playing" : "") + (selectable ? "" : " is-ref");
    li.setAttribute("role", "option");
    li.setAttribute("aria-selected", String(selectable && key === selectedVoice));
    li.innerHTML = `
      <div class="voice-item-main">
        <span class="voice-item-name"></span>
        <span class="voice-item-sub"></span>
      </div>
      <div class="voice-item-actions">
        <button class="btn ${isPlaying ? "btn-primary" : "btn-secondary"} btn-sm" type="button" data-act="preview" ${isLoading ? "disabled" : ""}>
          ${isLoading ? "生成中…" : (isPlaying ? "停止" : "试听")}
        </button>
        ${deletable ? '<button class="btn btn-ghost btn-sm" type="button" data-act="del" title="删除音色">删除</button>' : ""}
      </div>
    `;
    li.querySelector(".voice-item-name").textContent = title;
    li.querySelector(".voice-item-sub").textContent = sub;

    if (selectable) {
      li.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        selectedVoice = key;
        renderVoices();
      });
    }
    li.querySelector('[data-act="preview"]').addEventListener("click", (e) => {
      e.stopPropagation();
      togglePreview(key);
    });
    if (deletable) {
      li.querySelector('[data-act="del"]').addEventListener("click", async (e) => {
        e.stopPropagation();
        if (!confirm(`确定删除音色包「${key}」（voices/${key}.npy）吗？`)) return;
        try {
          await apiJson(`/proxy/voice/v1/voices?voice=${encodeURIComponent(key)}`, { method: "DELETE" });
          clearPreviewCache(key);
          toast(`已删除音色 ${key}`, "ok");
          await loadVoices();
        } catch (err) {
          toast("删除音色失败", "err", err.message);
        }
      });
    }
    return li;
  }

  function renderVoices() {
    voiceCount.textContent = String(voices.length);
    voiceEmptyHint.hidden = voices.length > 0;
    voiceList.innerHTML = "";

    // Fixed reference row so user can A/B compare Matcha raw voice with converted voice packs
    voiceList.appendChild(buildVoiceRow({
      key: "",
      title: "Matcha 原声（参考）",
      sub: "默认合成音色，不经换色",
      selectable: false,
      deletable: false,
    }));

    voices.forEach((id) => {
      voiceList.appendChild(buildVoiceRow({
        key: id,
        title: id,
        sub: KNOWN_LABELS[id] || "自定义音色包",
        selectable: true,
        deletable: true,
      }));
    });
    convertSelectedLabel.textContent = selectedVoice ? `当前音色：${selectedVoice}` : "当前音色：未选择";
    updateButtons();
  }

  function updateButtons() {
    if (!runConvertBtn.dataset.busy) runConvertBtn.disabled = !(srcAudio && selectedVoice);
    if (!runExtractBtn.dataset.busy) runExtractBtn.disabled = !refAudio;
  }

  function syncFromState() {
    const svc = getState().services?.voice;
    const running = Boolean(svc?.running);
    gate.hidden = running;
    workbench.hidden = !running;
    if (svc?.error && !running) {
      gateErr.hidden = false;
      gateErr.textContent = svc.error;
    } else {
      gateErr.hidden = true;
    }
    if (running) {
      const h = svc.health || {};
      summary.textContent = `音色转换服务（端口 ${svc.port} · ${h.model || "OpenVoice V2"} · 加载 ${fmtMs(h.load_ms)}）`;
      stopBtn.disabled = !svc.managed;
      stopBtn.title = svc.managed ? "停止独立音色转换进程以释放内存" : "该端口由外部进程启动";
      if (!wasRunning) {
        loadVoices();
      }
    } else if (wasRunning) {
      clearPreviewCache();
      voices = [];
      selectedVoice = null;
      onVoicesChanged([]);
    }
    wasRunning = running;
  }

  startBtn.addEventListener("click", async () => {
    gateErr.hidden = true;
    setBtnBusy(startBtn, true, "正在加载 OpenVoice 模型…");
    try {
      await startService("voice");
      toast("音色转换服务已启动（端口 8768）", "ok");
      await loadVoices();
    } catch (err) {
      gateErr.hidden = false;
      gateErr.textContent = err.message;
      toast("音色转换服务启动失败", "err", err.message);
    } finally {
      setBtnBusy(startBtn, false, "启动音色转换服务");
    }
  });

  stopBtn.addEventListener("click", async () => {
    try {
      clearPreviewCache();
      await stopService("voice");
      toast("音色转换服务已停止", "info");
    } catch (err) {
      toast("停止失败", "err", err.message);
    }
  });

  refreshBtn.addEventListener("click", loadVoices);

  setupAudioSlot({
    dropId: "dropConvertSrc",
    hostId: "hostConvertSrc",
    rate: VOICE_RATE,
    onLoaded: (prep) => { srcAudio = prep; updateButtons(); },
    onClear: () => { srcAudio = null; updateButtons(); },
  });

  setupAudioSlot({
    dropId: "dropExtractRef",
    hostId: "hostExtractRef",
    rate: VOICE_RATE,
    onLoaded: (prep) => { refAudio = prep; updateButtons(); },
    onClear: () => { refAudio = null; updateButtons(); },
  });

  runConvertBtn.addEventListener("click", async () => {
    if (!srcAudio || !selectedVoice) return;
    setBtnBusy(runConvertBtn, true, "换色中…");
    try {
      const res = await fetch(`/proxy/voice/v1/convert?voice=${encodeURIComponent(selectedVoice)}`, {
        method: "POST",
        headers: { "Content-Type": "audio/wav" },
        body: srcAudio.wav,
      });
      if (!res.ok) {
        let msg = `换色失败（HTTP ${res.status}）`;
        try { const j = await res.json(); if (j.error) msg = j.error; } catch {}
        throw new Error(msg);
      }
      const blob = await res.blob();
      const buf = await blob.arrayBuffer();
      const spec = wavSpec(buf) || {};
      const decoded = await decodeBuffer(buf);
      const ms = res.headers.get("X-Voice-Ms");
      if (!convertCard) {
        convertCard = createSoundCard();
        hostConvertResult.appendChild(convertCard.root);
      }
      convertCard.load({
        wav: blob,
        mono: downmix(decoded),
        name: `converted-${selectedVoice}-${stamp()}.wav`,
        downloadName: `converted-${selectedVoice}-${stamp()}.wav`,
        rate: spec.rate || Math.round(decoded.sampleRate),
        channels: spec.channels || decoded.numberOfChannels,
        duration: decoded.duration,
        metrics: [
          { label: "换色耗时", value: fmtMs(ms), accent: true },
          { label: "大小", value: fmtBytes(blob.size) },
        ],
      });
      convertMeta.textContent = `已完成换色（${selectedVoice}，耗时 ${fmtMs(ms)}）`;
      toast("音频换色完成", "ok");
    } catch (err) {
      toast("音频换色失败", "err", err.message);
    } finally {
      setBtnBusy(runConvertBtn, false, "开始换色");
      updateButtons();
    }
  });

  newVoiceId.addEventListener("input", () => {
    const id = newVoiceId.value.trim();
    if (!id) {
      newVoiceId.classList.remove("is-bad");
      newVoiceIdHint.textContent = "1–40 位，以小写字母或数字开头，创建后不可同名覆盖";
      return;
    }
    if (!VOICE_ID_RE.test(id)) {
      newVoiceId.classList.add("is-bad");
      newVoiceIdHint.textContent = "仅支持小写字母、数字、连字符或下划线，且须以字母或数字开头";
    } else if (voices.includes(id)) {
      newVoiceId.classList.add("is-bad");
      newVoiceIdHint.textContent = "该音色 ID 已存在，请更换名称";
    } else {
      newVoiceId.classList.remove("is-bad");
      newVoiceIdHint.textContent = `将保存为 voices/${id}.npy`;
    }
  });

  runExtractBtn.addEventListener("click", async () => {
    const id = newVoiceId.value.trim();
    if (!refAudio) return;
    if (!VOICE_ID_RE.test(id)) {
      newVoiceId.focus();
      toast("请先填写合法的音色 ID", "err");
      return;
    }
    setBtnBusy(runExtractBtn, true, "提取中…");
    try {
      const data = await apiJson(`/proxy/voice/v1/voices?voice=${encodeURIComponent(id)}`, {
        method: "POST",
        headers: { "Content-Type": "audio/wav" },
        body: refAudio.wav,
      });
      hostExtractResult.innerHTML = "";
      const card = document.createElement("div");
      card.className = "asr-result-box";
      card.innerHTML = `
        <strong>已保存音色包：${id}.npy</strong>
        <div class="metric-row">
          <span class="metric is-accent"><span>音色 ID</span><b>${data.voice || id}</b></span>
          <span class="metric"><span>体积</span><b>${fmtBytes(data.bytes || 1152)}</b></span>
          <span class="metric"><span>提取耗时</span><b>${fmtMs(data.inference_ms)}</b></span>
        </div>
      `;
      hostExtractResult.appendChild(card);
      newVoiceId.value = "";
      extractMeta.textContent = `已提取 ${id} 并设为当前音色`;
      selectedVoice = id;
      clearPreviewCache(id);
      await loadVoices();
      toast(`音色 ${id} 提取完成`, "ok");
    } catch (err) {
      toast("音色提取失败", "err", err.message);
    } finally {
      setBtnBusy(runExtractBtn, false, "提取并保存音色");
      updateButtons();
    }
  });

  return { syncFromState, loadVoices };
}
