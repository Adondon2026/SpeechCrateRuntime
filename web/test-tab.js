/* Tab 1: Minimalist Voice Echo / LLM Agent Chat + Segmented ASR/TTS Diagnostics */
import {
  ASR_RATE,
  LiveMicRecorder,
  apiJson,
  createSoundCard,
  decodeAudioFile,
  decodeBuffer,
  downmix,
  encodeWav,
  fmtBytes,
  fmtMs,
  fmtTime,
  pauseOtherCards,
  setupAudioSlot,
  stamp,
  toast,
  wavSpec,
} from "./audio.js";

const SAMPLE_TEXT = "这里是重庆港。航向083度，航速3.5节。AIS system ready.";
const PREP_SAMPLE_TEXT = "好的🚢\n我们明天上午10:30出发！！！\n\n### 注意事项：\n- 第一点：检查 **C++** 和 Python 日志（详情见 [海事通告](https://example.com/notice)）😂\n- 第二点：保持航向083°，航速3.5 kn，水深3.14米？？？";
const TTS_LIMIT = 400;

function trimForTts(text) {
  const chars = Array.from(String(text || "").trim());
  if (chars.length <= TTS_LIMIT) return { text: chars.join(""), truncated: false };
  return { text: chars.slice(0, TTS_LIMIT - 1).join("") + "。", truncated: true };
}

function setBtnBusy(btn, on, label) {
  const spin = btn.querySelector(".spin");
  const txt = btn.querySelector('[data-role="label"]');
  btn.disabled = on;
  btn.dataset.busy = on ? "1" : "";
  if (spin) spin.hidden = !on;
  if (txt && label) txt.textContent = label;
}

export function createTestTab({ getState, savePrefs, openLlmSettings }) {
  const engineSelect = document.getElementById("engineSelect");
  const clearChatBtn = document.getElementById("clearChatBtn");
  const prefVoice = document.getElementById("prefVoice");
  const prefSpeed = document.getElementById("prefSpeed");
  const prefNorm = document.getElementById("prefNorm");
  const prefPreprocess = document.getElementById("prefPreprocess");
  const prefHotwords = document.getElementById("prefHotwords");
  const prefAutoplay = document.getElementById("prefAutoplay");
  const prefAutoStop = document.getElementById("prefAutoStop");
  const echoTplWrap = document.getElementById("echoTplWrap");
  const echoTplInput = document.getElementById("echoTplInput");

  const pipelineStrip = document.getElementById("pipelineStrip");
  const chatFeed = document.getElementById("chatFeed");
  const chatEmpty = document.getElementById("chatEmpty");
  const chatMessages = document.getElementById("chatMessages");
  const chatRecLive = document.getElementById("chatRecLive");
  const chatWaveCanvas = document.getElementById("chatWaveCanvas");
  const chatRecClock = document.getElementById("chatRecClock");
  const chatRecTip = document.getElementById("chatRecTip");
  const chatMicBtn = document.getElementById("chatMicBtn");
  const chatInput = document.getElementById("chatInput");
  const chatUploadBtn = document.getElementById("chatUploadBtn");
  const chatAudioFile = document.getElementById("chatAudioFile");
  const chatSendBtn = document.getElementById("chatSendBtn");

  // Segmented ASR diagnostics
  const asrDiagMode = document.getElementById("asrDiagMode");
  const runAsrBtn = document.getElementById("runAsrBtn");
  const asrDiagMeta = document.getElementById("asrDiagMeta");
  const asrResultEmpty = document.getElementById("asrResultEmpty");
  const hostAsrResult = document.getElementById("hostAsrResult");

  // Segmented TTS diagnostics
  const ttsDiagText = document.getElementById("ttsDiagText");
  const ttsCharCount = document.getElementById("ttsCharCount");
  const ttsTargetHint = document.getElementById("ttsTargetHint");
  const ttsDiagPreprocess = document.getElementById("ttsDiagPreprocess");
  const ttsDiagNorm = document.getElementById("ttsDiagNorm");
  const ttsDiagSpeed = document.getElementById("ttsDiagSpeed");
  const ttsDiagVoice = document.getElementById("ttsDiagVoice");
  const ttsPrepPreview = document.getElementById("ttsPrepPreview");
  const ttsPrepMeta = document.getElementById("ttsPrepMeta");
  const ttsPrepSegments = document.getElementById("ttsPrepSegments");
  const ttsPrepChanges = document.getElementById("ttsPrepChanges");
  const runTtsBtn = document.getElementById("runTtsBtn");
  const ttsDiagMeta = document.getElementById("ttsDiagMeta");
  const ttsResultEmpty = document.getElementById("ttsResultEmpty");
  const hostTtsResult = document.getElementById("hostTtsResult");

  let history = [];
  let chatBusy = false;
  let diagAsrAudio = null;
  let diagAsrModeVal = "default";
  let ttsResultCard = null;

  /* ---- Pipeline Indicator ---- */
  function setPipeStep(step, state, val) {
    const li = document.querySelector(`#pipeSteps li[data-step="${step}"]`);
    if (!li) return;
    li.dataset.s = state;
    if (val !== undefined) li.querySelector("[data-val]").textContent = val;
  }
  function resetPipe() {
    pipelineStrip.hidden = false;
    ["rec", "asr", "reply", "tts", "play"].forEach((s) => setPipeStep(s, "idle", "—"));
  }

  /* ---- Sync UI from shared state ---- */
  function syncFromState() {
    const { config, services, voices } = getState();
    if (!config) return;

    // Engine select
    engineSelect.innerHTML = "";
    const echoOpt = document.createElement("option");
    echoOpt.value = "echo::";
    echoOpt.textContent = "回声测试（收到 + 原话）";
    engineSelect.appendChild(echoOpt);

    (config.providers || []).forEach((p) => {
      if (!p.models?.length) return;
      const grp = document.createElement("optgroup");
      grp.label = `${p.displayName}${p.usable ? "" : "（需密钥）"}`;
      p.models.forEach((m) => {
        const opt = document.createElement("option");
        opt.value = `llm::${p.id}::${m.id}`;
        opt.textContent = `${p.displayName} / ${m.name || m.id}`;
        grp.appendChild(opt);
      });
      engineSelect.appendChild(grp);
    });

    const desiredEngine = config.mode === "llm" && config.activeProvider && config.activeModel
      ? `llm::${config.activeProvider}::${config.activeModel}`
      : "echo::";
    engineSelect.value = Array.from(engineSelect.options).some((o) => o.value === desiredEngine)
      ? desiredEngine
      : "echo::";
    echoTplWrap.hidden = !engineSelect.value.startsWith("echo::");
    echoTplInput.value = config.echoTemplate || "收到，{text}";

    // Voice selects (both top bar and TTS diag)
    const sp = config.speech || {};
    const voiceRunning = Boolean(services?.voice?.running);
    const fillVoiceSelect = (sel) => {
      sel.innerHTML = "";
      const raw = document.createElement("option");
      raw.value = "";
      raw.textContent = "Matcha 原声";
      sel.appendChild(raw);
      if (voiceRunning) {
        (voices || []).forEach((v) => {
          const opt = document.createElement("option");
          opt.value = v;
          opt.textContent = `换色：${v}`;
          sel.appendChild(opt);
        });
      } else if (sp.voice) {
        const opt = document.createElement("option");
        opt.value = sp.voice;
        opt.textContent = `换色：${sp.voice}（服务未启动）`;
        sel.appendChild(opt);
      }
      sel.value = Array.from(sel.options).some((o) => o.value === (sp.voice || "")) ? (sp.voice || "") : "";
    };
    fillVoiceSelect(prefVoice);
    fillVoiceSelect(ttsDiagVoice);

    prefSpeed.value = String(sp.speed ?? 1);
    ttsDiagSpeed.value = String(sp.speed ?? 1);
    prefNorm.value = sp.normalization || "maritime";
    ttsDiagNorm.value = sp.normalization || "maritime";
    prefPreprocess.value = sp.preprocess || "full";
    ttsDiagPreprocess.value = sp.preprocess || "full";
    prefHotwords.checked = sp.asrHotwords !== false;
    prefAutoplay.checked = sp.autoplay !== false;
    prefAutoStop.checked = sp.autoStop !== false;

    const targetVoice = sp.voice
      ? (voiceRunning ? `Matcha + 换色 (${sp.voice})` : `Matcha 原声（换色 ${sp.voice} 需先启动音色服务）`)
      : "Matcha 原声";
    ttsTargetHint.textContent = `当前目标：${targetVoice}`;

    const coreReady = Boolean(services?.core?.running);
    if (!runAsrBtn.dataset.busy) runAsrBtn.disabled = !coreReady || !diagAsrAudio;
    updateTtsButton();
    schedulePreprocessPreview();
  }

  let prepTimer = 0;
  let lastPrepResult = null;
  function schedulePreprocessPreview() {
    clearTimeout(prepTimer);
    prepTimer = setTimeout(refreshPreprocessPreview, 120);
  }

  async function refreshPreprocessPreview() {
    const raw = ttsDiagText.value;
    if (!raw.trim()) {
      ttsPrepPreview.hidden = true;
      lastPrepResult = null;
      updateTtsButton();
      return;
    }
    try {
      const res = await apiJson("/api/tts/preprocess", {
        method: "POST",
        body: {
          text: raw,
          preprocess: ttsDiagPreprocess.value || "full",
          normalization: ttsDiagNorm.value || "default",
        },
      });
      lastPrepResult = res;
      ttsPrepPreview.hidden = false;
      const segs = res.segments || [];
      const pauseInfo = res.paragraph_pause_ms ? ` · 段间静音 ${res.paragraph_pause_ms} ms` : "";
      ttsPrepMeta.textContent = `${segs.length} 段${pauseInfo} · 预处理 ${res.preprocess_ms} ms`;

      ttsPrepSegments.innerHTML = "";
      if (res.skipped || !segs.length) {
        const div = document.createElement("div");
        div.className = "prep-seg is-empty";
        div.textContent = "预处理后无剩余可朗读文字（例如纯表情或纯符号）";
        ttsPrepSegments.appendChild(div);
      } else {
        segs.forEach((seg, idx) => {
          const div = document.createElement("div");
          div.className = "prep-seg";
          div.textContent = segs.length > 1 ? `【第 ${idx + 1} 段】${seg}` : seg;
          ttsPrepSegments.appendChild(div);
        });
      }

      ttsPrepChanges.innerHTML = "";
      const list = res.changes?.length ? res.changes : ["文本无改动"];
      list.forEach((tag) => {
        const el = document.createElement("span");
        el.className = "metric" + (res.changes?.length ? " is-accent" : "");
        el.textContent = tag;
        ttsPrepChanges.appendChild(el);
      });
      updateTtsButton();
    } catch {
      ttsPrepPreview.hidden = true;
    }
  }

  function updateTtsButton() {
    const { services } = getState();
    const rawLen = Array.from(ttsDiagText.value.trim()).length;
    const effLen = lastPrepResult ? Array.from((lastPrepResult.text || "").trim()).length : rawLen;
    ttsCharCount.textContent = lastPrepResult && effLen !== rawLen
      ? `原始 ${rawLen} 字 → 朗读 ${effLen} / ${TTS_LIMIT} 字`
      : `${effLen} / ${TTS_LIMIT} 字`;
    const invalid = rawLen === 0 || effLen === 0 || effLen > TTS_LIMIT || Boolean(lastPrepResult?.skipped);
    ttsCharCount.classList.toggle("over", effLen > TTS_LIMIT || Boolean(lastPrepResult?.skipped && rawLen > 0));
    if (!runTtsBtn.dataset.busy) {
      runTtsBtn.disabled = !services?.core?.running || invalid;
    }
  }

  /* ---- Chat Helpers ---- */
  function scrollFeed() {
    requestAnimationFrame(() => { chatFeed.scrollTop = chatFeed.scrollHeight; });
  }

  function appendMessage({ role, text, meta = [], audioOpt = null }) {
    chatEmpty.hidden = true;
    const item = document.createElement("div");
    item.className = `msg ${role}`;

    const bubble = document.createElement("div");
    bubble.className = "msg-bubble";
    bubble.textContent = text;
    item.appendChild(bubble);

    let soundCard = null;
    if (audioOpt) {
      soundCard = createSoundCard();
      soundCard.root.classList.add("msg-audio");
      bubble.appendChild(soundCard.root);
      soundCard.load(audioOpt);
    }

    if (meta.length) {
      const metaEl = document.createElement("div");
      metaEl.className = "msg-meta";
      meta.forEach((m) => {
        const span = document.createElement("span");
        span.textContent = m;
        metaEl.appendChild(span);
      });
      item.appendChild(metaEl);
    }

    chatMessages.appendChild(item);
    scrollFeed();
    return { item, soundCard };
  }

  function formatEcho(text) {
    const tpl = (echoTplInput.value || "").trim() || "收到，{text}";
    if (!text) return "收到，我没有听清，请再说一遍。";
    return tpl.includes("{text}") ? tpl.split("{text}").join(text) : tpl + text;
  }

  function activeVoiceForTts() {
    const { config, services } = getState();
    const v = config?.speech?.voice || "";
    if (!v) return "";
    if (!services?.voice?.running) {
      toast("音色服务未启动，本次自动回退为 Matcha 原声", "info");
      return "";
    }
    return v;
  }

  async function synthesizeBlob(text, voiceOverride = null) {
    const { config } = getState();
    const sp = config?.speech || {};
    const voice = voiceOverride !== null ? voiceOverride : activeVoiceForTts();
    const preprocess = sp.preprocess || "full";
    const safe = preprocess === "off" ? trimForTts(text) : { text: String(text || "").trim().slice(0, 1200), truncated: false };
    const url = voice ? `/proxy/tts?voice=${encodeURIComponent(voice)}` : "/proxy/tts";
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        text: safe.text,
        speed: Number(sp.speed || 1),
        normalization: sp.normalization || "default",
        preprocess,
      }),
    });
    if (!res.ok) {
      let msg = `语音合成失败（HTTP ${res.status}）`;
      try { const j = await res.json(); if (j.error) msg = j.error; } catch {}
      throw new Error(msg);
    }
    const blob = await res.blob();
    const buf = await blob.arrayBuffer();
    const spec = wavSpec(buf) || {};
    const decoded = await decodeBuffer(buf);
    return {
      blob,
      mono: downmix(decoded),
      rate: spec.rate || Math.round(decoded.sampleRate),
      channels: spec.channels || decoded.numberOfChannels,
      duration: decoded.duration,
      ttsMs: res.headers.get("X-TTS-Ms"),
      voiceMs: res.headers.get("X-Voice-Ms"),
      prepMs: res.headers.get("X-Preprocess-Ms"),
      prepSegments: res.headers.get("X-Preprocess-Segments"),
      truncated: safe.truncated,
      voice,
    };
  }

  async function processTurn({ textInput = "", audioPrep = null, recSec = 0 }) {
    const { config, services } = getState();
    if (!services?.core?.running) {
      toast("核心语音服务未连接，无法执行测试", "err");
      return;
    }
    if (chatBusy) return;
    chatBusy = true;
    chatMicBtn.disabled = true;
    chatSendBtn.disabled = true;
    chatUploadBtn.disabled = true;
    resetPipe();

    const t0 = performance.now();
    let stage = "asr";
    try {
      let userText = textInput.trim();
      const userMeta = [];

      if (audioPrep) {
        setPipeStep("rec", "done", recSec ? `${recSec.toFixed(1)}s` : `${audioPrep.duration.toFixed(1)}s`);
        setPipeStep("asr", "run", "识别中");
        const hwMode = config?.speech?.asrHotwords === false ? "?hotwords=off" : "";
        const asr = await apiJson(`/proxy/asr${hwMode}`, {
          method: "POST",
          headers: { "Content-Type": "audio/wav" },
          body: audioPrep.wav,
        });
        userText = (asr.text || "").trim();
        setPipeStep("asr", "done", fmtMs(asr.inference_ms));
        userMeta.push(`ASR ${fmtMs(asr.inference_ms)}`);
        if (asr.hotwords?.applied) userMeta.push(`热词 ${asr.hotwords.count} 条生效`);
        appendMessage({
          role: "user",
          text: userText || "（未识别到文字）",
          meta: userMeta,
          audioOpt: {
            wav: audioPrep.wav,
            mono: audioPrep.mono,
            name: audioPrep.name || "语音输入.wav",
            rate: audioPrep.rate,
            channels: 1,
            duration: audioPrep.duration,
          },
        });
      } else {
        setPipeStep("rec", "done", "文本");
        setPipeStep("asr", "done", "跳过");
        appendMessage({ role: "user", text: userText, meta: ["文本输入"] });
      }

      // Reply stage (Echo vs LLM)
      stage = "reply";
      const isLlm = engineSelect.value.startsWith("llm::");
      let replyText = "";
      const replyMeta = [];

      if (isLlm && userText) {
        const [, pid, mid] = engineSelect.value.split("::");
        setPipeStep("reply", "run", "思考中");
        const nextHistory = [...history.slice(-10), { role: "user", content: userText }];
        const llmRes = await apiJson("/api/llm/chat", {
          method: "POST",
          body: { messages: nextHistory, provider: pid, model: mid },
        });
        replyText = llmRes.text;
        history = [...nextHistory, { role: "assistant", content: replyText }].slice(-12);
        setPipeStep("reply", "done", fmtMs(llmRes.inference_ms));
        replyMeta.push(`${llmRes.providerName} / ${llmRes.model}`);
        replyMeta.push(`LLM ${fmtMs(llmRes.inference_ms)}`);
      } else {
        replyText = formatEcho(userText);
        setPipeStep("reply", "done", "回声");
        replyMeta.push("回声模式");
      }

      // TTS stage
      stage = "tts";
      setPipeStep("tts", "run", "合成中");
      const synth = await synthesizeBlob(replyText);
      const totalSynthMs = (Number(synth.ttsMs) || 0) + (Number(synth.voiceMs) || 0);
      setPipeStep("tts", "done", fmtMs(totalSynthMs));
      replyMeta.push(`TTS ${fmtMs(synth.ttsMs)}`);
      if (synth.voiceMs) replyMeta.push(`换色 ${fmtMs(synth.voiceMs)}`);
      if (synth.truncated) replyMeta.push("超 400 字已截断朗读");

      const { soundCard } = appendMessage({
        role: "assistant",
        text: replyText,
        meta: replyMeta,
        audioOpt: {
          wav: synth.blob,
          mono: synth.mono,
          name: `reply-${synth.voice || "matcha"}-${stamp()}.wav`,
          downloadName: `reply-${synth.voice || "matcha"}-${stamp()}.wav`,
          rate: synth.rate,
          channels: synth.channels,
          duration: synth.duration,
        },
      });

      stage = "play";
      const totalSec = ((performance.now() - t0) / 1000).toFixed(2);
      if (prefAutoplay.checked && soundCard) {
        try {
          pauseOtherCards(soundCard);
          await soundCard.audio.play();
          setPipeStep("play", "done", `总 ${totalSec}s`);
        } catch {
          setPipeStep("play", "err", "手动播放");
          toast("浏览器拦截了自动播放，可点击消息内播放按钮试听", "info");
        }
      } else {
        setPipeStep("play", "done", `总 ${totalSec}s`);
      }
    } catch (err) {
      setPipeStep(stage, "err", "失败");
      toast("处理失败", "err", err.message);
    } finally {
      chatBusy = false;
      chatMicBtn.disabled = false;
      chatSendBtn.disabled = false;
      chatUploadBtn.disabled = false;
    }
  }

  /* ---- Live Mic Recorder ---- */
  const micRec = new LiveMicRecorder({
    canvas: chatWaveCanvas,
    maxSeconds: 0,
    onTick: (sec) => { chatRecClock.textContent = fmtTime(sec); },
    onFinish: async (blob, recSec) => {
      chatRecLive.hidden = true;
      chatMicBtn.dataset.state = "idle";
      chatMicBtn.setAttribute("aria-label", "点击开始录音");
      if (!blob || !blob.size) {
        toast("未录到有效声音", "err");
        return;
      }
      try {
        const file = new File([blob], `语音录音.${blob.type.includes("ogg") ? "ogg" : "webm"}`, { type: blob.type });
        const decoded = await decodeAudioFile(file, ASR_RATE);
        const wav = encodeWav(decoded.mono, ASR_RATE);
        await processTurn({
          audioPrep: { mono: decoded.mono, rate: ASR_RATE, duration: decoded.duration, wav, name: "麦克风语音.wav" },
          recSec,
        });
      } catch (err) {
        toast("录音解码失败", "err", err.message);
      }
    },
  });

  chatMicBtn.addEventListener("click", async () => {
    if (chatBusy) return;
    if (micRec.running) {
      micRec.stop();
      return;
    }
    if (!getState().services?.core?.running) {
      toast("请先确认核心语音服务（8766）已启动", "err");
      return;
    }
    pauseOtherCards(null);
    const ok = await micRec.start(prefAutoStop.checked);
    if (ok) {
      chatRecLive.hidden = false;
      chatRecClock.textContent = "00:00.0";
      chatRecTip.textContent = prefAutoStop.checked ? "正在录音，说完停顿自动发送（也可再点话筒停止）" : "正在录音，点击话筒停止并发送";
      chatMicBtn.dataset.state = "rec";
      chatMicBtn.setAttribute("aria-label", "点击停止录音");
    }
  });

  async function sendTextFromInput() {
    const text = chatInput.value.trim();
    if (!text || chatBusy) return;
    chatInput.value = "";
    chatInput.style.height = "";
    await processTurn({ textInput: text });
  }

  chatSendBtn.addEventListener("click", sendTextFromInput);
  chatInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendTextFromInput();
    }
  });
  chatInput.addEventListener("input", () => {
    chatInput.style.height = "auto";
    chatInput.style.height = `${Math.min(132, chatInput.scrollHeight)}px`;
  });

  chatUploadBtn.addEventListener("click", () => chatAudioFile.click());
  chatAudioFile.addEventListener("change", async () => {
    const file = chatAudioFile.files?.[0];
    chatAudioFile.value = "";
    if (!file) return;
    try {
      const decoded = await decodeAudioFile(file, ASR_RATE);
      await processTurn({
        audioPrep: { mono: decoded.mono, rate: ASR_RATE, duration: decoded.duration, wav: encodeWav(decoded.mono, ASR_RATE), name: file.name },
      });
    } catch (err) {
      toast("音频载入失败", "err", err.message);
    }
  });

  document.getElementById("quickPrompts").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-prompt]");
    if (!btn) return;
    processTurn({ textInput: btn.dataset.prompt });
  });

  clearChatBtn.addEventListener("click", () => {
    history = [];
    chatMessages.innerHTML = "";
    chatEmpty.hidden = false;
    pipelineStrip.hidden = true;
    toast("对话记录已清空", "info");
  });

  document.getElementById("openLlmSettings").addEventListener("click", openLlmSettings);

  /* ---- Preference Persistence ---- */
  engineSelect.addEventListener("change", () => {
    const val = engineSelect.value;
    if (val === "echo::") {
      savePrefs({ mode: "echo" });
    } else {
      const [, pid, mid] = val.split("::");
      savePrefs({ mode: "llm", activeProvider: pid, activeModel: mid });
    }
  });
  echoTplInput.addEventListener("change", () => {
    const tpl = echoTplInput.value.trim() || "收到，{text}";
    echoTplInput.value = tpl;
    savePrefs({ echoTemplate: tpl });
  });

  const bindSpeechPref = (el, key, parse = (v) => v) => {
    el.addEventListener("change", () => {
      const value = el.type === "checkbox" ? el.checked : parse(el.value);
      savePrefs({ speech: { [key]: value } });
    });
  };
  bindSpeechPref(prefVoice, "voice");
  bindSpeechPref(ttsDiagVoice, "voice");
  bindSpeechPref(prefSpeed, "speed", Number);
  bindSpeechPref(ttsDiagSpeed, "speed", Number);
  bindSpeechPref(prefNorm, "normalization");
  bindSpeechPref(ttsDiagNorm, "normalization");
  bindSpeechPref(prefPreprocess, "preprocess");
  bindSpeechPref(ttsDiagPreprocess, "preprocess");
  bindSpeechPref(prefHotwords, "asrHotwords");
  bindSpeechPref(prefAutoplay, "autoplay");
  bindSpeechPref(prefAutoStop, "autoStop");

  /* ---- Segmented Diagnostics: ASR ---- */
  setupAudioSlot({
    dropId: "dropAsr",
    hostId: "hostAsrInput",
    rate: ASR_RATE,
    onLoaded: (prep) => {
      diagAsrAudio = prep;
      syncFromState();
      runDiagAsr();
    },
    onClear: () => {
      diagAsrAudio = null;
      hostAsrResult.hidden = true;
      hostAsrResult.innerHTML = "";
      asrResultEmpty.hidden = false;
      asrDiagMeta.textContent = "载入音频后自动执行一次识别";
      syncFromState();
    },
  });

  asrDiagMode.addEventListener("click", (e) => {
    const btn = e.target.closest(".seg-btn");
    if (!btn) return;
    diagAsrModeVal = btn.dataset.mode;
    asrDiagMode.querySelectorAll(".seg-btn").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
    if (diagAsrAudio) runDiagAsr();
  });

  async function runDiagAsr() {
    if (!diagAsrAudio) return;
    setBtnBusy(runAsrBtn, true, "识别中…");
    try {
      const qs = diagAsrModeVal === "default" ? "" : `?hotwords=${diagAsrModeVal}`;
      const data = await apiJson(`/proxy/asr${qs}`, {
        method: "POST",
        headers: { "Content-Type": "audio/wav" },
        body: diagAsrAudio.wav,
      });
      renderDiagAsr(data);
      asrDiagMeta.textContent = `推理 ${fmtMs(data.inference_ms)} / 音频 ${fmtMs(data.audio_ms)}`;
    } catch (err) {
      toast("ASR 分段识别失败", "err", err.message);
    } finally {
      setBtnBusy(runAsrBtn, false, "开始识别");
      syncFromState();
    }
  }

  function renderDiagAsr(data) {
    asrResultEmpty.hidden = true;
    hostAsrResult.hidden = false;
    hostAsrResult.innerHTML = "";

    const box = document.createElement("div");
    box.className = "asr-result-box";

    const top = document.createElement("div");
    top.className = "asr-result-top";
    top.innerHTML = `
      <span class="meta-text">识别输出</span>
      <div class="action-row">
        <button class="link-btn" type="button" data-act="copy">复制文本</button>
        <button class="link-btn" type="button" data-act="to-tts">送到右侧合成</button>
      </div>
    `;
    box.appendChild(top);

    const mainText = (data.text || "").trim();
    if (diagAsrModeVal === "compare" && "baseline_text" in data) {
      const grid = document.createElement("div");
      grid.className = "compare-grid";
      grid.innerHTML = `
        <div class="compare-pane">
          <span class="compare-label">原始识别（${fmtMs(data.baseline_ms)}）</span>
          <p class="compare-text"></p>
        </div>
        <div class="compare-pane is-boosted">
          <span class="compare-label">热词识别（${data.hotwords?.count || 0} 条词）</span>
          <p class="compare-text"></p>
        </div>
      `;
      grid.querySelectorAll(".compare-text")[0].textContent = data.baseline_text || "（无识别文本）";
      grid.querySelectorAll(".compare-text")[1].textContent = data.hotword_text || "（无可用热词或未触发偏置）";
      box.appendChild(grid);
    } else {
      const p = document.createElement("p");
      p.className = "asr-result-text";
      p.textContent = mainText || "（没有识别到文字）";
      box.appendChild(p);
    }

    const metrics = document.createElement("div");
    metrics.className = "metric-row";
    const addMetric = (label, val, accent = false) => {
      const el = document.createElement("span");
      el.className = "metric" + (accent ? " is-accent" : "");
      el.innerHTML = `<span>${label}</span><b></b>`;
      el.querySelector("b").textContent = val;
      metrics.appendChild(el);
    };
    addMetric("模型", data.model || "—");
    addMetric("音频", fmtMs(data.audio_ms));
    addMetric("推理", fmtMs(data.inference_ms), true);
    addMetric("热词", data.hotwords?.applied ? `已生效 (${data.hotwords.count})` : (diagAsrModeVal === "off" ? "强制关闭" : "未触发"));
    box.appendChild(metrics);

    top.querySelector('[data-act="copy"]').addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(mainText);
        toast("已复制识别文本", "ok");
      } catch {
        toast("请手动选中文本复制", "info");
      }
    });
    top.querySelector('[data-act="to-tts"]').addEventListener("click", () => {
      if (!mainText) return;
      ttsDiagText.value = mainText.slice(0, TTS_LIMIT);
      updateTtsButton();
      ttsDiagText.focus();
      toast("已填入右侧语音合成输入框", "info");
    });

    hostAsrResult.appendChild(box);
  }

  runAsrBtn.addEventListener("click", runDiagAsr);

  /* ---- Segmented Diagnostics: TTS ---- */
  ttsDiagText.value = SAMPLE_TEXT;
  ttsDiagText.addEventListener("input", () => {
    updateTtsButton();
    schedulePreprocessPreview();
  });
  document.getElementById("fillTtsSampleBtn").addEventListener("click", () => {
    ttsDiagText.value = SAMPLE_TEXT;
    updateTtsButton();
    refreshPreprocessPreview();
  });
  document.getElementById("fillPrepSampleBtn").addEventListener("click", () => {
    ttsDiagText.value = PREP_SAMPLE_TEXT;
    updateTtsButton();
    refreshPreprocessPreview();
  });

  runTtsBtn.addEventListener("click", async () => {
    const text = ttsDiagText.value.trim();
    if (!text) return;
    setBtnBusy(runTtsBtn, true, "合成中…");
    try {
      const synth = await synthesizeBlob(text);
      if (!ttsResultCard) {
        ttsResultCard = createSoundCard();
        hostTtsResult.appendChild(ttsResultCard.root);
      }
      ttsResultEmpty.hidden = true;
      ttsResultCard.load({
        wav: synth.blob,
        mono: synth.mono,
        name: `tts-${synth.voice || "matcha"}-${stamp()}.wav`,
        downloadName: `tts-${synth.voice || "matcha"}-${stamp()}.wav`,
        rate: synth.rate,
        channels: synth.channels,
        duration: synth.duration,
        metrics: [
          synth.prepMs ? { label: "预处理", value: `${synth.prepMs} ms` } : null,
          { label: "Matcha", value: fmtMs(synth.ttsMs), accent: !synth.voiceMs },
          synth.voiceMs ? { label: "OpenVoice", value: fmtMs(synth.voiceMs), accent: true } : null,
          synth.prepSegments && Number(synth.prepSegments) > 1 ? { label: "分段", value: `${synth.prepSegments} 段` } : null,
          { label: "大小", value: fmtBytes(synth.blob.size) },
        ].filter(Boolean),
      });
      ttsDiagMeta.textContent = `合成完成（${synth.duration.toFixed(2)}s）`;
    } catch (err) {
      toast("语音合成失败", "err", err.message);
    } finally {
      setBtnBusy(runTtsBtn, false, "生成语音");
      syncFromState();
    }
  });

  updateTtsButton();
  refreshPreprocessPreview();
  return { syncFromState };
}
