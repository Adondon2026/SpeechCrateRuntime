/* Tab 3: Service-gated Hotwords Workbench (Port 8769) */
import {
  ASR_RATE,
  apiJson,
  fmtMs,
  setupAudioSlot,
  toast,
} from "./audio.js";

function setBtnBusy(btn, on, label) {
  const spin = btn.querySelector(".spin");
  const txt = btn.querySelector('[data-role="label"]');
  btn.disabled = on;
  btn.dataset.busy = on ? "1" : "";
  if (spin) spin.hidden = !on;
  if (txt && label) txt.textContent = label;
}

export function createHotwordsTab({ getState, startService, stopService }) {
  const gate = document.getElementById("hotwordsGate");
  const gateErr = document.getElementById("hotwordsGateError");
  const startBtn = document.getElementById("startHotwordsServiceBtn");
  const workbench = document.getElementById("hotwordsWorkbench");
  const summary = document.getElementById("hotwordsServiceSummary");
  const defaultEnabled = document.getElementById("hwDefaultEnabled");
  const stopBtn = document.getElementById("stopHotwordsServiceBtn");

  const wordCount = document.getElementById("hwWordCount");
  const addForm = document.getElementById("hwAddForm");
  const newTermInput = document.getElementById("hwNewTerm");
  const termsEmpty = document.getElementById("hwTermsEmpty");
  const tableWrap = document.getElementById("hwTableWrap");
  const termsBody = document.getElementById("hwTermsBody");

  const retestBtn = document.getElementById("hwRetestBtn");
  const testMeta = document.getElementById("hwTestMeta");
  const compareBox = document.getElementById("hwCompareBox");
  const baselineText = document.getElementById("hwBaselineText");
  const boostedText = document.getElementById("hwBoostedText");
  const correctionForm = document.getElementById("hwCorrectionForm");
  const correctedInput = document.getElementById("hwCorrectedInput");
  const termOverride = document.getElementById("hwTermOverride");
  const saveCorrectionBtn = document.getElementById("hwSaveCorrectionBtn");
  const historyEmpty = document.getElementById("hwHistoryEmpty");
  const historyList = document.getElementById("hwHistoryList");

  let wasRunning = false;
  let currentAudio = null;
  let currentTicket = null;
  let busyTest = false;

  async function refreshState() {
    try {
      const st = await apiJson("/proxy/hotwords/api/state");
      defaultEnabled.checked = Boolean(st.enabled);
      defaultEnabled.disabled = false;
      const activeCount = st.terms.filter((t) => t.active).length;
      wordCount.textContent = `已启用 ${activeCount} / 32，共 ${st.terms.length} 条`;
      termsEmpty.hidden = st.terms.length > 0;
      tableWrap.hidden = st.terms.length === 0;
      renderTerms(st.terms);
      renderHistory(st.corrections || []);
    } catch (err) {
      toast("读取热词库失败", "err", err.message);
    }
  }

  function renderTerms(terms) {
    termsBody.innerHTML = "";
    terms.forEach((item) => {
      const tr = document.createElement("tr");

      const tdTerm = document.createElement("td");
      tdTerm.textContent = item.term;

      const tdState = document.createElement("td");
      tdState.textContent = item.active
        ? "已启用"
        : (!item.tokens ? "词表不支持" : (item.source === "correction" ? "待启用" : "已停用"));

      const tdScore = document.createElement("td");
      const sel = document.createElement("select");
      sel.className = "select select-sm";
      sel.setAttribute("aria-label", `${item.term} 权重`);
      [0.5, 0.8, 1.2].forEach((v) => {
        const opt = document.createElement("option");
        opt.value = String(v);
        opt.textContent = String(v);
        sel.appendChild(opt);
      });
      sel.value = String(item.score);
      sel.disabled = !item.tokens;
      sel.addEventListener("change", () => updateTerm(item.term, Boolean(item.active), Number(sel.value), "已更新热词权重"));
      tdScore.appendChild(sel);

      const tdAct = document.createElement("td");
      const acts = document.createElement("div");
      acts.className = "table-actions";
      const toggle = document.createElement("button");
      toggle.type = "button";
      toggle.className = "btn btn-secondary btn-sm";
      toggle.textContent = item.active ? "停用" : "启用";
      toggle.disabled = !item.tokens;
      toggle.addEventListener("click", () => updateTerm(item.term, !item.active, Number(sel.value), item.active ? "已停用热词" : "已启用热词"));

      const del = document.createElement("button");
      del.type = "button";
      del.className = "btn btn-danger-ghost btn-sm";
      del.textContent = "删除";
      del.addEventListener("click", async () => {
        if (!confirm(`确定删除热词「${item.term}」吗？`)) return;
        try {
          await apiJson("/proxy/hotwords/api/remove", { method: "POST", body: { term: item.term } });
          await refreshState();
          toast(`已删除热词「${item.term}」`, "ok");
        } catch (err) {
          toast("删除热词失败", "err", err.message);
        }
      });

      acts.append(toggle, del);
      tdAct.appendChild(acts);
      tr.append(tdTerm, tdState, tdScore, tdAct);
      termsBody.appendChild(tr);
    });
  }

  function renderHistory(corrections) {
    historyEmpty.hidden = corrections.length > 0;
    historyList.innerHTML = "";
    corrections.forEach((item) => {
      const div = document.createElement("div");
      div.className = "history-item";
      const p1 = document.createElement("p");
      p1.textContent = `原识别：${item.original || "（空）"}`;
      const p2 = document.createElement("p");
      p2.innerHTML = "<strong>修正为：</strong>";
      p2.append(document.createTextNode(item.corrected || ""));
      const meta = document.createElement("div");
      meta.className = "hist-meta";
      meta.textContent = item.term ? `关联候选热词：${item.term}` : "仅记录文本修正";
      div.append(p1, p2, meta);
      historyList.appendChild(div);
    });
  }

  async function updateTerm(term, active, score, msg) {
    try {
      await apiJson("/proxy/hotwords/api/term", { method: "POST", body: { term, active, score } });
      await refreshState();
      toast(msg, "ok");
    } catch (err) {
      toast("更新热词失败", "err", err.message);
    }
  }

  async function runCompare() {
    if (!currentAudio || busyTest) return;
    busyTest = true;
    retestBtn.disabled = true;
    currentTicket = null;
    compareBox.hidden = true;
    testMeta.textContent = "正在执行原始识别与热词偏置对照…";
    try {
      const res = await apiJson("/proxy/hotwords/api/test", {
        method: "POST",
        headers: { "Content-Type": "audio/wav" },
        body: currentAudio.wav,
      });
      currentTicket = res.ticket;
      baselineText.textContent = res.baseline_text || "（空）";
      boostedText.textContent = res.hotword_text || (res.hotwords?.fallback ? "热词路径不可用，已回退" : "当前无可用热词或未触发偏置");
      correctedInput.value = res.baseline_text || "";
      termOverride.value = "";
      compareBox.hidden = false;
      testMeta.textContent = `原始 ${fmtMs(res.baseline_ms)} / 热词 ${res.hotwords?.count || 0} 条`
        + (res.hotwords?.inference_ms !== undefined ? ` (${fmtMs(res.hotwords.inference_ms)})` : "");
    } catch (err) {
      testMeta.textContent = err.message;
      toast("对照识别失败", "err", err.message);
    } finally {
      busyTest = false;
      retestBtn.disabled = !currentAudio;
      saveCorrectionBtn.disabled = !currentTicket;
    }
  }

  function syncFromState() {
    const svc = getState().services?.hotwords;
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
      summary.textContent = `热词管理服务（端口 ${svc.port}）`;
      stopBtn.disabled = !svc.managed;
      stopBtn.title = svc.managed ? "停止热词管理进程（已保存热词继续在核心服务生效）" : "该端口由外部进程启动";
      if (!wasRunning) {
        refreshState();
      }
    }
    wasRunning = running;
  }

  startBtn.addEventListener("click", async () => {
    gateErr.hidden = true;
    setBtnBusy(startBtn, true, "正在启动热词服务…");
    try {
      await startService("hotwords");
      toast("热词管理服务已启动（端口 8769）", "ok");
      await refreshState();
    } catch (err) {
      gateErr.hidden = false;
      gateErr.textContent = err.message;
      toast("热词管理服务启动失败", "err", err.message);
    } finally {
      setBtnBusy(startBtn, false, "启动热词管理服务");
    }
  });

  stopBtn.addEventListener("click", async () => {
    try {
      await stopService("hotwords");
      toast("热词管理服务已停止（已保存热词在核心服务中继续生效）", "info");
    } catch (err) {
      toast("停止失败", "err", err.message);
    }
  });

  defaultEnabled.addEventListener("change", async () => {
    const enabled = defaultEnabled.checked;
    defaultEnabled.checked = !enabled;
    try {
      await apiJson("/proxy/hotwords/api/enable", { method: "POST", body: { enabled } });
      await refreshState();
      toast(enabled ? "核心服务默认热词已开启" : "核心服务已切回原始识别", "ok");
    } catch (err) {
      toast("切换失败", "err", err.message);
    }
  });

  addForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const term = newTermInput.value.trim();
    if (!term) return;
    try {
      await apiJson("/proxy/hotwords/api/term", { method: "POST", body: { term, active: true, score: 0.8 } });
      newTermInput.value = "";
      await refreshState();
      toast(`已添加热词「${term}」`, "ok");
    } catch (err) {
      toast("添加热词失败", "err", err.message);
    }
  });

  setupAudioSlot({
    dropId: "dropHwTest",
    hostId: "hostHwAudio",
    rate: ASR_RATE,
    onLoaded: (prep) => {
      currentAudio = prep;
      retestBtn.disabled = false;
      runCompare();
    },
    onClear: () => {
      currentAudio = null;
      currentTicket = null;
      retestBtn.disabled = true;
      compareBox.hidden = true;
      testMeta.textContent = "识别完成后可并排对比原始识别与热词偏置效果。";
    },
  });

  retestBtn.addEventListener("click", runCompare);

  correctionForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!currentTicket) return;
    saveCorrectionBtn.disabled = true;
    try {
      const res = await apiJson("/proxy/hotwords/api/correction", {
        method: "POST",
        body: {
          ticket: currentTicket,
          text: correctedInput.value,
          term: termOverride.value.trim(),
        },
      });
      currentTicket = null;
      await refreshState();
      const msg = res.inserted
        ? `已保存修正并提取候选热词「${res.term}」${res.encodable ? "（待手动启用）" : "（当前词表无法编码）"}`
        : "已保存人工修正记录";
      toast(msg, "ok");
    } catch (err) {
      toast("保存修正失败", "err", err.message);
    } finally {
      saveCorrectionBtn.disabled = !currentTicket;
    }
  });

  return { syncFromState };
}
