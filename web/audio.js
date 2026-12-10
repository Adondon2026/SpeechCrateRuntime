/* Shared audio decoding, resampling, waveform card, trim tool, and live recorder */

export const ASR_RATE = 16000;
export const VOICE_RATE = 22050;
const MIN_SECONDS = 0.05;
const ACCENT = "#0E7469";
const IDLE_BAR = "rgba(19, 32, 44, 0.18)";

export class UserError extends Error {}

export function fmtTime(sec) {
  if (!Number.isFinite(sec) || sec < 0) sec = 0;
  const m = Math.floor(sec / 60);
  const s = sec - m * 60;
  return String(m).padStart(2, "0") + ":" + s.toFixed(1).padStart(4, "0");
}

export function fmtRate(rate) {
  return rate % 1000 === 0 ? `${rate / 1000} kHz` : `${(rate / 1000).toFixed(2)} kHz`;
}

export function fmtBytes(n) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB`;
  return `${(n / 1048576).toFixed(2)} MB`;
}

export function fmtMs(v) {
  const n = Number(v);
  if (!Number.isFinite(n) || n <= 0) return "—";
  return n < 1000 ? `${n.toFixed(0)} ms` : `${(n / 1000).toFixed(2)} s`;
}

export function stamp() {
  const d = new Date();
  return `${String(d.getHours()).padStart(2, "0")}-${String(d.getMinutes()).padStart(2, "0")}-${String(d.getSeconds()).padStart(2, "0")}`;
}

export function toast(title, kind = "info", detail = "") {
  const box = document.getElementById("toasts");
  if (!box) return;
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  const t = document.createElement("div");
  t.className = "toast-title";
  t.textContent = title;
  el.appendChild(t);
  if (detail) {
    const d = document.createElement("div");
    d.className = "toast-detail";
    d.textContent = String(detail);
    el.appendChild(d);
  }
  box.appendChild(el);
  setTimeout(() => {
    el.style.transition = "opacity 0.25s, transform 0.25s";
    el.style.opacity = "0";
    el.style.transform = "translateY(6px)";
    setTimeout(() => el.remove(), 260);
  }, kind === "err" ? 5600 : 3400);
}

export async function apiJson(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  let body = options.body;
  if (body !== undefined && !(body instanceof Blob) && !(body instanceof ArrayBuffer) && typeof body !== "string") {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  const res = await fetch(path, { ...options, headers, body, cache: "no-store" });
  let parsed = null;
  try {
    parsed = await res.json();
  } catch {
    parsed = null;
  }
  if (!res.ok) {
    const msg = parsed && (typeof parsed.error === "string" ? parsed.error : parsed.error?.message);
    const err = new Error(msg || `请求失败（HTTP ${res.status}）`);
    err.status = res.status;
    throw err;
  }
  return parsed;
}

let audioCtx = null;
export function getAudioContext() {
  if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  return audioCtx;
}

export function decodeBuffer(arrayBuffer) {
  return new Promise((resolve, reject) => {
    getAudioContext().decodeAudioData(arrayBuffer.slice(0), resolve, reject);
  });
}

export function downmix(buffer) {
  const ch = buffer.numberOfChannels;
  if (ch === 1) return Float32Array.from(buffer.getChannelData(0));
  const out = new Float32Array(buffer.length);
  for (let c = 0; c < ch; c++) {
    const d = buffer.getChannelData(c);
    for (let i = 0; i < d.length; i++) out[i] += d[i] / ch;
  }
  return out;
}

export async function resampleMono(decoded, targetRate) {
  if (decoded.numberOfChannels === 1 && Math.round(decoded.sampleRate) === targetRate) {
    return Float32Array.from(decoded.getChannelData(0));
  }
  const frames = Math.max(1, Math.ceil(decoded.duration * targetRate));
  const Offline = window.OfflineAudioContext || window.webkitOfflineAudioContext;
  const off = new Offline(1, frames, targetRate);
  const src = off.createBufferSource();
  src.buffer = decoded;
  src.connect(off.destination);
  src.start(0);
  const rendered = await off.startRendering();
  return rendered.getChannelData(0);
}

export function wavSpec(buffer) {
  try {
    const dv = new DataView(buffer);
    if (dv.byteLength < 44 || dv.getUint32(0, true) !== 0x52494646) return null;
    let p = 12;
    while (p + 8 <= dv.byteLength) {
      const id = String.fromCharCode(dv.getUint8(p), dv.getUint8(p + 1), dv.getUint8(p + 2), dv.getUint8(p + 3));
      const size = dv.getUint32(p + 4, true);
      if (id === "fmt ") {
        return { channels: dv.getUint16(p + 10, true), rate: dv.getUint32(p + 12, true) };
      }
      p += 8 + size + (size % 2);
    }
  } catch {
    return null;
  }
  return null;
}

export function encodeWav(mono, rate) {
  const len = mono.length;
  const buf = new ArrayBuffer(44 + len * 2);
  const dv = new DataView(buf);
  const writeStr = (off, s) => { for (let i = 0; i < s.length; i++) dv.setUint8(off + i, s.charCodeAt(i)); };
  writeStr(0, "RIFF");
  dv.setUint32(4, 36 + len * 2, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  dv.setUint32(16, 16, true);
  dv.setUint16(20, 1, true);
  dv.setUint16(22, 1, true);
  dv.setUint32(24, rate, true);
  dv.setUint32(28, rate * 2, true);
  dv.setUint16(32, 2, true);
  dv.setUint16(34, 16, true);
  writeStr(36, "data");
  dv.setUint32(40, len * 2, true);
  let o = 44;
  for (let i = 0; i < len; i++) {
    let s = mono[i];
    if (s > 1) s = 1;
    else if (s < -1) s = -1;
    dv.setInt16(o, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    o += 2;
  }
  return new Blob([buf], { type: "audio/wav" });
}

export async function decodeAudioFile(file, targetRate = ASR_RATE) {
  let decoded;
  try {
    decoded = await decodeBuffer(await file.arrayBuffer());
  } catch {
    throw new UserError("浏览器无法解码该音频，请尝试标准 WAV / MP3 / M4A。");
  }
  if (decoded.duration < MIN_SECONDS) throw new UserError("音频内容为空或过短，无法处理。");
  const mono = await resampleMono(decoded, targetRate);
  return { mono, duration: decoded.duration, rate: targetRate };
}

export function peaksOf(mono, buckets) {
  const n = mono.length;
  const step = Math.max(1, Math.floor(n / buckets));
  const out = new Float32Array(buckets);
  let max = 0.02;
  for (let b = 0; b < buckets; b++) {
    let peak = 0;
    const start = b * step;
    const end = Math.min(n, start + step);
    for (let i = start; i < end; i++) {
      const v = Math.abs(mono[i]);
      if (v > peak) peak = v;
    }
    out[b] = peak;
    if (peak > max) max = peak;
  }
  for (let i = 0; i < out.length; i++) out[i] /= max;
  return out;
}

const CARDS = new Set();
export function pauseOtherCards(except = null) {
  CARDS.forEach((c) => { if (c !== except) c.pause(); });
}

export class SoundCard {
  constructor(root) {
    this.root = root;
    this.canvas = root.querySelector(".wave");
    this.timeEl = root.querySelector(".ac-time");
    this.nameEl = root.querySelector(".ac-name");
    this.specEl = root.querySelector(".ac-spec");
    this.playBtn = root.querySelector(".play-btn");
    this.icoPlay = root.querySelector(".ico-play");
    this.icoPause = root.querySelector(".ico-pause");
    this.metricsEl = root.querySelector(".ac-metrics");
    this.dlEl = root.querySelector(".ac-dl");
    this.clearEl = root.querySelector(".ac-clear");
    this.audio = new Audio();
    this.audio.preload = "metadata";
    this.peaks = null;
    this.duration = 0;
    this.url = null;
    this.progress = 0;
    this._bind();
    CARDS.add(this);
  }

  _bind() {
    this.playBtn.addEventListener("click", () => this.toggle());
    this.audio.addEventListener("timeupdate", () => {
      const p = this.duration ? this.audio.currentTime / this.duration : 0;
      this.setProgress(p);
      this.timeEl.textContent = `${fmtTime(this.audio.currentTime)} / ${fmtTime(this.duration)}`;
    });
    this.audio.addEventListener("play", () => {
      this.icoPlay.hidden = true;
      this.icoPause.hidden = false;
      this.playBtn.setAttribute("aria-label", "暂停");
      pauseOtherCards(this);
    });
    this.audio.addEventListener("pause", () => {
      this.icoPlay.hidden = false;
      this.icoPause.hidden = true;
      this.playBtn.setAttribute("aria-label", "播放");
    });
    this.audio.addEventListener("ended", () => {
      this.setProgress(0);
      this.timeEl.textContent = `00:00.0 / ${fmtTime(this.duration)}`;
    });
    this.canvas.addEventListener("click", (e) => {
      if (!this.audio.src || !this.duration) return;
      const box = this.canvas.getBoundingClientRect();
      const ratio = Math.min(1, Math.max(0, (e.clientX - box.left) / box.width));
      this.audio.currentTime = ratio * this.duration;
      this.setProgress(ratio);
      this.timeEl.textContent = `${fmtTime(this.audio.currentTime)} / ${fmtTime(this.duration)}`;
    });
    if (typeof ResizeObserver !== "undefined") {
      new ResizeObserver(() => this.paint()).observe(this.canvas);
    }
  }

  async toggle() {
    if (!this.audio.src) return;
    if (this.audio.paused) {
      pauseOtherCards(this);
      try {
        await this.audio.play();
      } catch {
        toast("浏览器拦截了播放，请再次点击播放按钮", "info");
      }
    } else {
      this.audio.pause();
    }
  }

  pause() {
    if (!this.audio.paused) this.audio.pause();
  }

  setProgress(p) {
    this.progress = p;
    this.paint();
  }

  paint() {
    const canvas = this.canvas;
    const w = canvas.clientWidth;
    const h = canvas.clientHeight;
    if (!w || !h) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const pw = Math.round(w * dpr);
    const ph = Math.round(h * dpr);
    if (canvas.width !== pw || canvas.height !== ph) {
      canvas.width = pw;
      canvas.height = ph;
    }
    const c = canvas.getContext("2d");
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    c.clearRect(0, 0, w, h);
    if (!this.peaks) return;
    const bars = Math.min(this.peaks.length, Math.max(24, Math.floor(w / 4)));
    const gap = 2;
    const bw = Math.max(1, (w - gap * (bars - 1)) / bars);
    const mid = h / 2;
    for (let i = 0; i < bars; i++) {
      const p = this.peaks[Math.floor((i * this.peaks.length) / bars)];
      const bh = Math.max(1.5, (p * h * 0.88) / 2);
      const x = i * (bw + gap);
      c.fillStyle = this.progress > 0 && i / bars <= this.progress ? ACCENT : IDLE_BAR;
      c.fillRect(x, mid - bh, bw, bh * 2);
    }
  }

  load(opt) {
    this.pause();
    if (this.url) URL.revokeObjectURL(this.url);
    this.url = URL.createObjectURL(opt.wav);
    this.audio.src = this.url;
    this.peaks = peaksOf(opt.mono, 640);
    this.duration = opt.duration;
    this.nameEl.textContent = opt.name || "audio.wav";
    this.specEl.textContent = `${fmtRate(opt.rate)} / ${opt.channels > 1 ? "双声道" : "单声道"} / ${opt.duration.toFixed(2)}s`;
    this.timeEl.textContent = `00:00.0 / ${fmtTime(opt.duration)}`;
    if (opt.downloadName) {
      this.dlEl.hidden = false;
      this.dlEl.href = this.url;
      this.dlEl.download = opt.downloadName;
    } else {
      this.dlEl.hidden = true;
    }
    this.clearEl.hidden = !opt.clearable;
    if (opt.metrics && opt.metrics.length) {
      this.metricsEl.hidden = false;
      this.metricsEl.innerHTML = "";
      opt.metrics.forEach((m) => {
        const el = document.createElement("span");
        el.className = "metric" + (m.accent ? " is-accent" : "");
        if (m.label) {
          const l = document.createElement("span");
          l.textContent = m.label;
          el.appendChild(l);
        }
        const b = document.createElement("b");
        b.textContent = m.value;
        el.appendChild(b);
        this.metricsEl.appendChild(el);
      });
    } else {
      this.metricsEl.hidden = true;
    }
    this.progress = 0;
    this.root.hidden = false;
    requestAnimationFrame(() => this.paint());
  }

  clear() {
    this.pause();
    this.audio.removeAttribute("src");
    try { this.audio.load(); } catch {}
    if (this.url) URL.revokeObjectURL(this.url);
    this.url = null;
    this.peaks = null;
    this.duration = 0;
    this.progress = 0;
    this.root.hidden = true;
  }
}

export function createSoundCard() {
  const tpl = document.getElementById("tplAudioCard");
  return new SoundCard(tpl.content.firstElementChild.cloneNode(true));
}

export function setupAudioSlot(cfg) {
  const targetRate = cfg.rate || ASR_RATE;
  const maxSeconds = cfg.maxSeconds || 0;
  const drop = document.getElementById(cfg.dropId);
  const host = document.getElementById(cfg.hostId);
  const card = createSoundCard();
  host.appendChild(card.root);
  card.root.hidden = true;

  const input = drop.querySelector("input[type=file]");
  const main = drop.querySelector(".drop-main");
  const recBox = drop.querySelector(".drop-rec");
  const recTimer = drop.querySelector('[data-role="timer"]');
  let recorder = null;
  let stream = null;
  let chunks = [];
  let tick = 0;
  let startedAt = 0;

  card.clearEl.addEventListener("click", () => {
    card.clear();
    drop.hidden = false;
    cfg.onClear && cfg.onClear();
  });

  // Trim card
  const trim = document.getElementById("tplTrimCard").content.firstElementChild.cloneNode(true);
  host.appendChild(trim);
  trim.hidden = true;
  const trimWave = trim.querySelector(".trim-wave");
  const trimCanvas = trim.querySelector(".trim-canvas");
  const trimWin = trim.querySelector(".trim-window");
  const trimRange = trim.querySelector(".trim-range");
  const trimSub = trim.querySelector(".trim-sub");
  const trimTitle = trim.querySelector(".trim-title");
  const trimPreview = trim.querySelector(".trim-preview");
  const trimAudio = new Audio();
  let pending = null;
  let previewUrl = null;
  let dragging = false;
  let dragOffset = 0;

  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const segLen = (dur) => Math.min(maxSeconds, dur);

  function secAt(clientX) {
    const box = trimCanvas.getBoundingClientRect();
    return box.width ? clamp((clientX - box.left) / box.width, 0, 1) * pending.duration : 0;
  }
  function sliceMono(start, seconds) {
    const from = Math.floor(start * targetRate);
    const frames = Math.min(Math.floor(seconds * targetRate), pending.mono.length - from);
    return pending.mono.subarray(from, from + Math.max(1, frames));
  }
  function layoutTrim() {
    if (!pending) return;
    const w = trimCanvas.getBoundingClientRect().width;
    if (!w) return;
    const seg = segLen(pending.duration);
    trimWin.style.left = `${(pending.start / pending.duration) * w}px`;
    trimWin.style.width = `${Math.max(12, (seg / pending.duration) * w)}px`;
    trimRange.textContent = `${fmtTime(pending.start)} - ${fmtTime(Math.min(pending.duration, pending.start + seg))} (${seg.toFixed(1)}s)`;
  }
  function paintTrim() {
    if (!pending) return;
    const w = trimCanvas.clientWidth;
    const h = trimCanvas.clientHeight;
    if (!w || !h) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    trimCanvas.width = Math.round(w * dpr);
    trimCanvas.height = Math.round(h * dpr);
    const c = trimCanvas.getContext("2d");
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    c.clearRect(0, 0, w, h);
    const bars = Math.min(pending.peaks.length, Math.max(32, Math.floor(w / 3)));
    const gap = 1;
    const bw = Math.max(1, (w - gap * (bars - 1)) / bars);
    const mid = h / 2;
    c.fillStyle = IDLE_BAR;
    for (let i = 0; i < bars; i++) {
      const p = pending.peaks[Math.floor((i * pending.peaks.length) / bars)];
      const bh = Math.max(1.5, (p * h * 0.85) / 2);
      c.fillRect(i * (bw + gap), mid - bh, bw, bh * 2);
    }
  }
  function refreshPreview() {
    if (!pending) return;
    trimAudio.pause();
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = URL.createObjectURL(encodeWav(sliceMono(pending.start, segLen(pending.duration)), targetRate));
    trimAudio.src = previewUrl;
    trimPreview.textContent = "试听选区";
  }
  function showTrim(mono, duration, name) {
    pending = { mono, duration, name, start: 0, peaks: peaksOf(mono, 1600) };
    trimTitle.textContent = `截取 ${maxSeconds} 秒片段`;
    trimSub.textContent = `原音频 ${fmtTime(duration)}，拖动选框截取可用片段`;
    const axis = trim.querySelectorAll(".trim-axis span");
    axis[0].textContent = "00:00.0";
    axis[1].textContent = fmtTime(duration);
    card.clear();
    drop.hidden = true;
    trim.hidden = false;
    requestAnimationFrame(() => { paintTrim(); layoutTrim(); });
    refreshPreview();
  }
  function closeTrim() {
    pending = null;
    trim.hidden = true;
    trimAudio.pause();
    trimAudio.removeAttribute("src");
    if (previewUrl) { URL.revokeObjectURL(previewUrl); previewUrl = null; }
  }
  function commitAudio(mono, duration, name) {
    const wav = encodeWav(mono, targetRate);
    const prep = { mono, rate: targetRate, channels: 1, duration, wav, name };
    card.load({ wav, mono, name, rate: targetRate, channels: 1, duration, clearable: true });
    drop.hidden = true;
    cfg.onLoaded && cfg.onLoaded(prep);
  }

  trimWave.addEventListener("pointerdown", (e) => {
    if (!pending) return;
    e.preventDefault();
    const sec = secAt(e.clientX);
    if (trimWin.contains(e.target)) {
      dragOffset = clamp(sec - pending.start, 0, segLen(pending.duration));
    } else {
      dragOffset = 0;
      pending.start = clamp(sec, 0, Math.max(0, pending.duration - segLen(pending.duration)));
    }
    dragging = true;
    trimWin.classList.add("dragging");
    try { trimWave.setPointerCapture(e.pointerId); } catch {}
    layoutTrim();
  });
  trimWave.addEventListener("pointermove", (e) => {
    if (!dragging || !pending) return;
    const max = Math.max(0, pending.duration - segLen(pending.duration));
    pending.start = clamp(secAt(e.clientX) - dragOffset, 0, max);
    layoutTrim();
  });
  const endDrag = (e) => {
    if (!dragging) return;
    dragging = false;
    trimWin.classList.remove("dragging");
    try { trimWave.releasePointerCapture(e.pointerId); } catch {}
    refreshPreview();
  };
  trimWave.addEventListener("pointerup", endDrag);
  trimWave.addEventListener("pointercancel", endDrag);
  trim.querySelector(".trim-cancel").addEventListener("click", () => {
    closeTrim();
    drop.hidden = false;
  });
  trim.querySelector(".trim-use").addEventListener("click", () => {
    if (!pending) return;
    const seg = segLen(pending.duration);
    const slice = sliceMono(pending.start, seg).slice();
    const name = pending.name;
    closeTrim();
    commitAudio(slice, seg, name);
  });
  trimPreview.addEventListener("click", async () => {
    if (!trimAudio.src) return;
    if (trimAudio.paused) {
      pauseOtherCards(null);
      try { await trimAudio.play(); trimPreview.textContent = "暂停试听"; } catch {}
    } else {
      trimAudio.pause();
    }
  });
  trimAudio.addEventListener("pause", () => { trimPreview.textContent = "试听选区"; });
  trimAudio.addEventListener("ended", () => { trimPreview.textContent = "试听选区"; });

  input.addEventListener("click", (e) => e.stopPropagation());
  drop.addEventListener("click", (e) => {
    if (e.target === input) return;
    if (recorder && recorder.state === "recording") { stopRec(); return; }
    if (e.target.closest('[data-act="rec"]')) { toggleRec(); return; }
    if (drop.classList.contains("busy")) return;
    input.click();
  });
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("dragover"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("dragover"));
  drop.addEventListener("drop", (e) => {
    e.preventDefault();
    drop.classList.remove("dragover");
    const file = e.dataTransfer.files?.[0];
    if (file) ingest(file);
  });
  input.addEventListener("change", () => {
    const file = input.files?.[0];
    if (file) ingest(file);
    input.value = "";
  });

  function setBusy(on) {
    drop.classList.toggle("busy", on);
    if (on) {
      main.hidden = true;
      recBox.hidden = false;
      recBox.querySelector("span:last-child").textContent = "正在解码…";
    } else if (!recorder) {
      main.hidden = false;
      recBox.hidden = true;
    }
  }

  async function ingest(file, nameOverride) {
    try {
      setBusy(true);
      const decoded = await decodeAudioFile(file, targetRate);
      const name = nameOverride || file.name || "录音.wav";
      if (maxSeconds > 0 && decoded.duration > maxSeconds + 0.05) {
        showTrim(decoded.mono, decoded.duration, name);
      } else {
        commitAudio(decoded.mono, decoded.duration, name);
      }
    } catch (err) {
      toast(err instanceof UserError ? err.message : "读取音频失败", "err");
    } finally {
      setBusy(false);
    }
  }

  async function toggleRec() {
    if (recorder && recorder.state === "recording") { stopRec(); return; }
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      toast("当前浏览器不支持麦克风录音，请直接上传音频文件", "err");
      return;
    }
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
    } catch (e) {
      toast("无法获取麦克风权限", "err", e?.name || "");
      return;
    }
    const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"]
      .find((t) => { try { return MediaRecorder.isTypeSupported(t); } catch { return false; } });
    recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
    chunks = [];
    recorder.ondataavailable = (e) => { if (e.data?.size) chunks.push(e.data); };
    recorder.onstop = () => {
      const type = recorder?.mimeType || "audio/webm";
      stream?.getTracks().forEach((t) => t.stop());
      stream = null;
      clearInterval(tick);
      const blob = new Blob(chunks, { type });
      recorder = null;
      main.hidden = false;
      recBox.hidden = true;
      if (!blob.size) { toast("未录到有效声音", "err"); return; }
      const file = new File([blob], `麦克风录音.${type.includes("ogg") ? "ogg" : "webm"}`, { type });
      ingest(file);
    };
    recorder.start();
    startedAt = performance.now();
    main.hidden = true;
    recBox.hidden = false;
    recBox.querySelector("span:last-child").textContent = "点击停止并载入";
    tick = setInterval(() => {
      const sec = (performance.now() - startedAt) / 1000;
      recTimer.textContent = fmtTime(sec);
    }, 100);
  }

  function stopRec() {
    if (recorder && recorder.state === "recording") {
      recorder.stop();
      clearInterval(tick);
    }
  }

  return { card, drop, ingest };
}

export class LiveMicRecorder {
  constructor({ canvas, onTick, onFinish, maxSeconds = 0 }) {
    this.canvas = canvas;
    this.onTick = onTick;
    this.onFinish = onFinish;
    this.maxSeconds = maxSeconds;
    this.mr = null;
    this.stream = null;
    this.src = null;
    this.analyser = null;
    this.timeBuf = null;
    this.chunks = [];
    this.levels = [];
    this.raf = 0;
    this.running = false;
    this.t0 = 0;
    this.lastT = 0;
    this.quiet = 0;
    this.spoke = false;
    this.autoStop = true;
  }

  async start(autoStop = true) {
    if (this.running) return false;
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      toast("当前浏览器不支持录音，请使用 Chrome/Edge 或直接上传音频", "err");
      return false;
    }
    this.autoStop = autoStop;
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
    } catch (e) {
      toast("无法获取麦克风权限", "err", e?.name || "");
      return false;
    }
    const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"]
      .find((t) => { try { return MediaRecorder.isTypeSupported(t); } catch { return false; } });
    this.mr = new MediaRecorder(this.stream, mime ? { mimeType: mime } : undefined);
    this.chunks = [];
    this.mr.ondataavailable = (e) => { if (e.data?.size) this.chunks.push(e.data); };
    this.mr.onstop = () => {
      const type = this.mr?.mimeType || "audio/webm";
      const blob = new Blob(this.chunks, { type });
      const recSec = Math.max(0.1, (performance.now() - this.t0) / 1000);
      this._cleanup();
      this.onFinish && this.onFinish(blob, recSec);
    };
    this.mr.start();
    this.running = true;
    this.levels = [];
    this.t0 = performance.now();
    this.lastT = this.t0;
    this.quiet = 0;
    this.spoke = false;
    try {
      const ac = getAudioContext();
      if (ac.state === "suspended") await ac.resume();
      this.src = ac.createMediaStreamSource(this.stream);
      this.analyser = ac.createAnalyser();
      this.analyser.fftSize = 1024;
      this.timeBuf = new Uint8Array(this.analyser.fftSize);
      this.src.connect(this.analyser);
    } catch {
      this.analyser = null;
      this.timeBuf = null;
    }
    this.raf = requestAnimationFrame(() => this._frame());
    return true;
  }

  stop() {
    if (!this.running || !this.mr || this.mr.state !== "recording") return;
    this.running = false;
    cancelAnimationFrame(this.raf);
    this.mr.stop();
  }

  _cleanup() {
    this.running = false;
    cancelAnimationFrame(this.raf);
    try { this.src?.disconnect(); } catch {}
    this.src = null;
    this.analyser = null;
    this.timeBuf = null;
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
    this.mr = null;
    this.chunks = [];
  }

  _readRms() {
    if (!this.analyser || !this.timeBuf) return 0;
    this.analyser.getByteTimeDomainData(this.timeBuf);
    let sum = 0;
    for (let i = 0; i < this.timeBuf.length; i++) {
      const d = (this.timeBuf[i] - 128) / 128;
      sum += d * d;
    }
    return Math.sqrt(sum / this.timeBuf.length);
  }

  _paint() {
    const c = this.canvas;
    if (!c) return;
    const w = c.clientWidth;
    const h = c.clientHeight;
    if (!w || !h) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    c.width = Math.round(w * dpr);
    c.height = Math.round(h * dpr);
    const g = c.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    const bars = Math.max(20, Math.min(72, Math.floor(w / 5)));
    const gap = 2;
    const bw = Math.max(1.5, (w - gap * (bars - 1)) / bars);
    const mid = h / 2;
    for (let i = 0; i < bars; i++) {
      const v = this.levels[this.levels.length - bars + i] || 0;
      const bh = Math.max(2, Math.min(h, v * h * 0.92));
      g.fillStyle = v > 0.35 ? "#C4591D" : "rgba(196, 89, 29, 0.38)";
      g.fillRect(i * (bw + gap), mid - bh / 2, bw, bh);
    }
  }

  _frame() {
    if (!this.running) return;
    const now = performance.now();
    const dt = Math.max(0, (now - this.lastT) / 1000);
    this.lastT = now;
    const sec = (now - this.t0) / 1000;
    const rms = this._readRms();
    this.levels.push(Math.min(1, rms * 4.5));
    if (this.levels.length > 240) this.levels.shift();
    this._paint();
    this.onTick && this.onTick(sec);
    if (rms > 0.028) {
      this.spoke = true;
      this.quiet = 0;
    } else if (this.spoke) {
      this.quiet += dt;
    }
    if (this.autoStop && this.analyser && this.spoke && this.quiet > 1.25 && sec > 0.9) {
      this.stop();
      return;
    }
    if (this.maxSeconds > 0 && sec >= this.maxSeconds) {
      this.stop();
      return;
    }
    this.raf = requestAnimationFrame(() => this._frame());
  }
}
