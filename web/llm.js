/* Ship-Agent style LLM Provider & Model Configuration Modal */
import { apiJson, toast } from "./audio.js";

const ROUTE_RE = /^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/;

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

export function createLlmController({ onConfigUpdated }) {
  const modal = document.getElementById("llmModal");
  const providerList = document.getElementById("providerList");
  const providerEmpty = document.getElementById("providerEmptyHint");
  const editorBox = document.getElementById("providerEditorBox");
  const sysPromptInput = document.getElementById("systemPromptInput");

  let config = null;
  let editorState = null; // { mode: 'edit'|'add', addKind: 'catalog'|'custom', draft: ... }

  function open() {
    if (!config) return;
    modal.hidden = false;
    editorState = null;
    editorBox.hidden = true;
    render();
  }

  function close() {
    modal.hidden = true;
    editorState = null;
    editorBox.hidden = true;
  }

  function setConfig(next) {
    config = next;
    if (sysPromptInput) sysPromptInput.value = config.systemPrompt || "";
    if (!modal.hidden) render();
  }

  function render() {
    if (!config) return;
    const rows = config.providers || [];
    providerEmpty.hidden = rows.length > 0;
    providerList.innerHTML = "";
    rows.forEach((p) => {
      const row = document.createElement("div");
      row.className = "provider-row";

      const credLabel = p.credential.configured
        ? (p.credential.source === "file"
            ? `已保存密钥 (${p.credential.masked})`
            : p.credential.source === "env"
              ? `环境认证 (${p.credential.envHint})`
              : "免密钥本机服务")
        : "未配置 API 密钥";

      row.innerHTML = `
        <div class="provider-row-main">
          <span class="status-dot ${p.usable ? "on" : ""}" title="${p.usable ? "可用" : "缺少配置"}"></span>
          <div>
            <div class="provider-row-title">${esc(p.displayName)} ${p.declared ? '<span class="count-pill">自定义</span>' : ""}</div>
            <div class="provider-row-meta">${esc(p.id)} · ${esc(p.protocolLabel)} · ${p.models.length} 个模型 · ${esc(credLabel)}</div>
          </div>
        </div>
        <div class="provider-row-actions">
          <button class="btn btn-secondary btn-sm" type="button" data-act="edit">编辑</button>
          <button class="btn btn-danger-ghost btn-sm" type="button" data-act="delete">删除</button>
        </div>
      `;
      row.querySelector('[data-act="edit"]').addEventListener("click", () => startEdit(p));
      row.querySelector('[data-act="delete"]').addEventListener("click", () => deleteProvider(p));
      providerList.appendChild(row);
    });

    renderEditor();
  }

  function startEdit(p) {
    editorState = {
      mode: "edit",
      addKind: p.declared ? "custom" : "catalog",
      id: p.id,
      displayName: p.displayName,
      protocol: p.protocol,
      baseURL: p.baseURL,
      declared: p.declared,
      keyOptional: p.keyOptional,
      credential: p.credential,
      apiKey: "",
      clearKey: false,
      revealKey: false,
      models: (p.models || []).map((m) => ({ id: m.id, name: m.name || m.id })),
      probed: null,
      probeFilter: "",
      error: "",
      busy: false,
      probing: false,
    };
    renderEditor();
  }

  function startAdd() {
    const unadded = (config.catalog || []).filter((c) => !c.added);
    const first = unadded[0] || null;
    editorState = {
      mode: "add",
      addKind: first ? "catalog" : "custom",
      selectedCatalogId: first ? first.id : "",
      id: first ? first.id : "",
      displayName: first ? first.displayName : "",
      protocol: first ? first.protocol : "openai-completions",
      baseURL: first ? first.defaultBaseURL : "",
      declared: !first,
      keyOptional: first ? first.keyOptional : false,
      credential: { configured: false, source: first?.envDetected ? "env" : "none", masked: "", envHint: first?.envHint || "", hasSavedFile: false },
      apiKey: "",
      clearKey: false,
      revealKey: false,
      models: first ? first.models.map((m) => ({ ...m })) : [{ id: "", name: "" }],
      probed: null,
      probeFilter: "",
      error: "",
      busy: false,
      probing: false,
    };
    renderEditor();
  }

  function applyCatalogChoice(cid) {
    const entry = (config.catalog || []).find((c) => c.id === cid);
    if (!entry) return;
    editorState.selectedCatalogId = entry.id;
    editorState.id = entry.id;
    editorState.displayName = entry.displayName;
    editorState.protocol = entry.protocol;
    editorState.baseURL = entry.defaultBaseURL;
    editorState.declared = false;
    editorState.keyOptional = entry.keyOptional;
    editorState.credential = {
      configured: entry.keyOptional || entry.envDetected,
      source: entry.envDetected ? "env" : "none",
      masked: "",
      envHint: entry.envHint || "",
      hasSavedFile: false,
    };
    editorState.models = entry.models.map((m) => ({ ...m }));
    editorState.probed = null;
    editorState.error = "";
  }

  function renderEditor() {
    if (!editorState) {
      editorBox.hidden = true;
      editorBox.innerHTML = "";
      return;
    }
    const st = editorState;
    editorBox.hidden = false;
    const unadded = (config.catalog || []).filter((c) => !c.added);
    const protocols = config.protocols || [];
    const isCustom = st.mode === "add" ? st.addKind === "custom" : st.declared;

    const addSwitchHtml = st.mode === "add" ? `
      <div class="card-head">
        <h3>添加模型提供商</h3>
        <div class="seg" role="group" aria-label="添加方式">
          <button class="seg-btn" type="button" data-kind="catalog" aria-pressed="${st.addKind === "catalog"}" ${unadded.length ? "" : "disabled"}>第三方模型提供商</button>
          <button class="seg-btn" type="button" data-kind="custom" aria-pressed="${st.addKind === "custom"}">自定义模型 API</button>
        </div>
      </div>
    ` : `
      <div class="card-head">
        <h3>编辑 ${esc(st.displayName)}（${esc(st.id)}）</h3>
      </div>
    `;

    const catalogPickerHtml = st.mode === "add" && st.addKind === "catalog" ? `
      <div class="form-row">
        <label for="edCatalogSel">选择内置提供商</label>
        <select class="select" id="edCatalogSel">
          ${unadded.map((c) => `<option value="${esc(c.id)}" ${c.id === st.selectedCatalogId ? "selected" : ""}>${esc(c.displayName)} (${esc(c.id)})</option>`).join("")}
        </select>
      </div>
    ` : "";

    const customIdHtml = st.mode === "add" && st.addKind === "custom" ? `
      <div class="editor-grid">
        <div class="form-row">
          <label for="edRouteId">提供商 ID（小写字母开头，可含数字与连字符）</label>
          <input class="input" id="edRouteId" value="${esc(st.id)}" placeholder="例如 my-gateway" autocomplete="off" spellcheck="false">
        </div>
        <div class="form-row">
          <label for="edDisplayName">显示名称</label>
          <input class="input" id="edDisplayName" value="${esc(st.displayName)}" placeholder="例如 实验室中转站">
        </div>
      </div>
    ` : "";

    const keyHint = st.clearKey
      ? "将在保存后清除已存储的 API 密钥。"
      : st.credential?.hasSavedFile
        ? `已在本机加密保存密钥（${st.credential.masked}）；留空保持不变，输入新值将覆盖。`
        : st.credential?.source === "env"
          ? `已检测到环境变量 ${st.credential.envHint}，留空将直接使用环境变量认证。`
          : st.keyOptional
            ? "该本机服务通常无需密钥，留空即可。"
            : (st.credential?.envHint ? `填写 API 密钥，或配置环境变量 ${st.credential.envHint}。` : "填写该接口的 API 密钥（本机加密记忆）。");

    const modelsHtml = st.models.map((m, idx) => `
      <div class="model-row" data-idx="${idx}">
        <input class="input input-sm" data-field="id" value="${esc(m.id)}" placeholder="模型 ID，例如 deepseek-chat" spellcheck="false">
        <input class="input input-sm" data-field="name" value="${esc(m.name)}" placeholder="显示名（可选）">
        <button class="btn btn-danger-ghost btn-sm" type="button" data-act="rm-model">删除</button>
      </div>
    `).join("");

    const probeBoxHtml = st.probed ? `
      <div class="form-row">
        <div class="action-row">
          <input class="input input-sm" id="edProbeFilter" value="${esc(st.probeFilter)}" placeholder="筛选拉取到的模型（共 ${st.probed.length} 个）" style="flex:1">
          <button class="btn btn-primary btn-sm" type="button" id="edApplyProbed">导入所选模型</button>
          <button class="btn btn-ghost btn-sm" type="button" id="edCloseProbed">收起</button>
        </div>
        <div class="probe-list" id="edProbeList">
          ${st.probed
            .filter((m) => !st.probeFilter || m.id.toLowerCase().includes(st.probeFilter.toLowerCase()))
            .slice(0, 120)
            .map((m) => {
              const checked = st.models.some((x) => x.id === m.id);
              return `<label class="probe-item"><input type="checkbox" value="${esc(m.id)}" data-name="${esc(m.name)}" ${checked ? "checked" : ""}><span>${esc(m.id)}</span></label>`;
            }).join("") || '<span class="meta-text">没有匹配的模型</span>'}
        </div>
      </div>
    ` : "";

    editorBox.innerHTML = `
      ${addSwitchHtml}
      ${catalogPickerHtml}
      ${customIdHtml}

      <div class="form-row">
        <label for="edApiKey">API 密钥</label>
        <div class="key-row">
          <input class="input" id="edApiKey" type="${st.revealKey ? "text" : "password"}" value="${esc(st.apiKey)}"
            placeholder="${st.credential?.hasSavedFile && !st.clearKey ? "留空沿用已保存密钥" : "输入 API 密钥"}" autocomplete="off" spellcheck="false">
          <button class="btn btn-secondary btn-sm" type="button" id="edToggleReveal">${st.revealKey ? "隐藏" : "显示"}</button>
          ${st.credential?.hasSavedFile && !st.clearKey ? '<button class="btn btn-danger-ghost btn-sm" type="button" id="edClearKey">清除密钥</button>' : ""}
        </div>
        <p class="meta-text">${esc(keyHint)}</p>
      </div>

      <details class="details-box" ${isCustom ? "open" : ""}>
        <summary>自定义设置（API 地址、协议与模型列表）</summary>
        <div class="details-body">
          ${st.mode === "edit" && st.declared ? `
            <div class="form-row">
              <label for="edDisplayName">显示名称</label>
              <input class="input" id="edDisplayName" value="${esc(st.displayName)}">
            </div>
          ` : ""}
          <div class="editor-grid">
            <div class="form-row">
              <label for="edBaseUrl">API 地址（Base URL）</label>
              <input class="input" id="edBaseUrl" value="${esc(st.baseURL)}" placeholder="https://api.example.com/v1" spellcheck="false">
            </div>
            <div class="form-row">
              <label for="edProtocol">API 协议</label>
              <select class="select" id="edProtocol" ${!isCustom ? "disabled" : ""}>
                ${protocols.map((pr) => `<option value="${esc(pr.id)}" ${pr.id === st.protocol ? "selected" : ""}>${esc(pr.label)}</option>`).join("")}
              </select>
            </div>
          </div>

          <div class="form-row">
            <div class="action-row" style="justify-content:space-between">
              <label>模型列表</label>
              <div class="action-row">
                <button class="btn btn-secondary btn-sm" type="button" id="edProbeBtn" ${st.probing ? "disabled" : ""}>
                  ${st.probing ? "拉取中…" : "拉取可用模型"}
                </button>
                <button class="btn btn-secondary btn-sm" type="button" id="edAddModelBtn">手动添加模型</button>
              </div>
            </div>
            ${probeBoxHtml}
            <div class="model-rows" id="edModelRows">${modelsHtml}</div>
          </div>
        </div>
      </details>

      ${st.error ? `<p class="field-err">${esc(st.error)}</p>` : ""}

      <div class="editor-footer">
        <button class="btn btn-ghost" type="button" id="edCancelBtn">取消</button>
        <button class="btn btn-primary" type="button" id="edSaveBtn" ${st.busy ? "disabled" : ""}>
          ${st.busy ? "保存中…" : (st.mode === "add" ? "保存并启用" : "保存更改")}
        </button>
      </div>
    `;

    // Wire events
    editorBox.querySelectorAll("[data-kind]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const kind = btn.dataset.kind;
        if (st.addKind === kind) return;
        st.addKind = kind;
        st.error = "";
        st.probed = null;
        if (kind === "catalog" && unadded.length) {
          applyCatalogChoice(unadded[0].id);
        } else {
          st.id = "";
          st.displayName = "";
          st.protocol = "openai-completions";
          st.baseURL = "";
          st.declared = true;
          st.keyOptional = true;
          st.credential = { configured: false, source: "none", masked: "", envHint: "", hasSavedFile: false };
          st.models = [{ id: "", name: "" }];
        }
        renderEditor();
      });
    });

    const catSel = editorBox.querySelector("#edCatalogSel");
    if (catSel) {
      catSel.addEventListener("change", () => {
        applyCatalogChoice(catSel.value);
        renderEditor();
      });
    }

    const bindInput = (sel, key) => {
      const el = editorBox.querySelector(sel);
      if (el) el.addEventListener("input", () => { st[key] = el.value; st.error = ""; });
    };
    bindInput("#edRouteId", "id");
    bindInput("#edDisplayName", "displayName");
    bindInput("#edApiKey", "apiKey");
    bindInput("#edBaseUrl", "baseURL");
    const protoEl = editorBox.querySelector("#edProtocol");
    if (protoEl) protoEl.addEventListener("change", () => { st.protocol = protoEl.value; });

    editorBox.querySelector("#edToggleReveal")?.addEventListener("click", () => {
      st.revealKey = !st.revealKey;
      renderEditor();
    });
    editorBox.querySelector("#edClearKey")?.addEventListener("click", () => {
      st.clearKey = true;
      st.apiKey = "";
      renderEditor();
    });

    editorBox.querySelectorAll("#edModelRows .model-row").forEach((rowEl) => {
      const idx = Number(rowEl.dataset.idx);
      rowEl.querySelector('[data-field="id"]').addEventListener("input", (e) => { st.models[idx].id = e.target.value; });
      rowEl.querySelector('[data-field="name"]').addEventListener("input", (e) => { st.models[idx].name = e.target.value; });
      rowEl.querySelector('[data-act="rm-model"]').addEventListener("click", () => {
        st.models.splice(idx, 1);
        if (!st.models.length) st.models.push({ id: "", name: "" });
        renderEditor();
      });
    });

    editorBox.querySelector("#edAddModelBtn")?.addEventListener("click", () => {
      st.models.push({ id: "", name: "" });
      renderEditor();
    });

    editorBox.querySelector("#edProbeBtn")?.addEventListener("click", async () => {
      if (!st.baseURL.trim()) {
        st.error = "请先填写 API 地址，再拉取可用模型。";
        renderEditor();
        return;
      }
      st.probing = true;
      st.error = "";
      renderEditor();
      try {
        const res = await apiJson("/api/llm/providers/probe", {
          method: "POST",
          body: { id: st.id.trim(), protocol: st.protocol, baseURL: st.baseURL.trim(), apiKey: st.apiKey.trim() },
        });
        st.probed = res.models || [];
        if (!st.probed.length) toast("接口未返回可用模型列表，请手动填写模型 ID", "info");
      } catch (err) {
        st.error = err.message;
      } finally {
        st.probing = false;
        renderEditor();
      }
    });

    editorBox.querySelector("#edProbeFilter")?.addEventListener("input", (e) => {
      st.probeFilter = e.target.value;
      renderEditor();
      const input = editorBox.querySelector("#edProbeFilter");
      if (input) { input.focus(); input.setSelectionRange(input.value.length, input.value.length); }
    });
    editorBox.querySelector("#edCloseProbed")?.addEventListener("click", () => { st.probed = null; renderEditor(); });
    editorBox.querySelector("#edApplyProbed")?.addEventListener("click", () => {
      const checked = Array.from(editorBox.querySelectorAll('#edProbeList input[type="checkbox"]:checked'));
      if (!checked.length) {
        toast("请至少勾选一个模型", "info");
        return;
      }
      st.models = checked.map((cb) => ({ id: cb.value, name: cb.dataset.name || cb.value }));
      st.probed = null;
      renderEditor();
    });

    editorBox.querySelector("#edCancelBtn")?.addEventListener("click", () => {
      editorState = null;
      renderEditor();
    });
    editorBox.querySelector("#edSaveBtn")?.addEventListener("click", () => saveEditor());
  }

  async function saveEditor() {
    const st = editorState;
    if (!st) return;
    const id = st.id.trim().toLowerCase();
    if (!ROUTE_RE.test(id)) {
      st.error = "提供商 ID 须以小写字母开头，仅含小写字母、数字和连字符。";
      renderEditor();
      return;
    }
    const cleanModels = st.models
      .map((m) => ({ id: m.id.trim(), name: (m.name || "").trim() || m.id.trim() }))
      .filter((m) => m.id);
    if (!cleanModels.length) {
      st.error = "请至少填写或导入一个模型 ID。";
      renderEditor();
      return;
    }
    st.busy = true;
    st.error = "";
    renderEditor();
    try {
      const next = await apiJson("/api/llm/providers", {
        method: "POST",
        body: {
          id,
          displayName: st.displayName.trim() || id,
          protocol: st.protocol,
          baseURL: st.baseURL.trim(),
          apiKey: st.apiKey.trim() || undefined,
          clearKey: st.clearKey,
          models: cleanModels,
          activate: st.mode === "add",
        },
      });
      editorState = null;
      config = next;
      onConfigUpdated(next);
      render();
      toast(`已保存模型提供商：${st.displayName.trim() || id}`, "ok");
    } catch (err) {
      st.error = err.message;
      st.busy = false;
      renderEditor();
    }
  }

  async function deleteProvider(p) {
    if (!confirm(`确定删除提供商「${p.displayName}」及其本机保存的密钥吗？`)) return;
    try {
      const next = await apiJson(`/api/llm/providers/${encodeURIComponent(p.id)}`, { method: "DELETE" });
      if (editorState && editorState.id === p.id) editorState = null;
      config = next;
      onConfigUpdated(next);
      render();
      toast(`已删除 ${p.displayName}`, "ok");
    } catch (err) {
      toast("删除失败", "err", err.message);
    }
  }

  document.getElementById("closeLlmModal").addEventListener("click", close);
  modal.addEventListener("click", (e) => { if (e.target === modal) close(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !modal.hidden) close(); });
  document.getElementById("openAddProviderBtn").addEventListener("click", startAdd);
  document.getElementById("importShipAgentBtn")?.addEventListener("click", async () => {
    const btn = document.getElementById("importShipAgentBtn");
    btn.disabled = true;
    try {
      const res = await apiJson("/api/llm/import-ship-agent", { method: "POST", body: {} });
      config = res.snapshot;
      onConfigUpdated(config);
      render();
      toast(res.imported ? `已从 Ship Agent 同步 ${res.imported} 个模型提供商` : "未在 ~/.ship-agent 中检测到可导入的模型配置", res.imported ? "ok" : "info");
    } catch (err) {
      toast("同步 Ship Agent 配置失败", "err", err.message);
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("saveSysPromptBtn").addEventListener("click", async () => {
    try {
      const next = await apiJson("/api/llm/preferences", {
        method: "POST",
        body: { systemPrompt: sysPromptInput.value.trim() },
      });
      config = next;
      onConfigUpdated(next);
      toast("系统提示词已记忆到本机", "ok");
    } catch (err) {
      toast("保存提示词失败", "err", err.message);
    }
  });

  document.getElementById("resetSysPromptBtn").addEventListener("click", async () => {
    if (!config) return;
    sysPromptInput.value = config.defaultSystemPrompt || "";
    try {
      const next = await apiJson("/api/llm/preferences", {
        method: "POST",
        body: { systemPrompt: sysPromptInput.value },
      });
      config = next;
      onConfigUpdated(next);
      toast("已恢复默认提示词", "ok");
    } catch (err) {
      toast("恢复失败", "err", err.message);
    }
  });

  return { open, close, setConfig };
}
