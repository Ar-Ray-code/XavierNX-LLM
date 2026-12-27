(() => {
  "use strict";

  const state = {
    settings: null,
    llm: { state: "checking", model: "mistral-5-nano-iq2_xxs", busy: false, last_tok_s: null, live_tok_s: null },
    telemetry: { nodes: [], total_power_w: null },
    selectedNodeId: null,
    activeScreen: "home",
    generating: false,
    abortCtrl: null,
    currentAnswer: "",
    previewScale: "fit",
  };

  // DOM refs
  const $ = (id) => document.getElementById(id);
  const deviceFrame = $("deviceFrame");
  const previewBar = $("previewBar");
  const modelLabel = $("modelLabel");
  const settingsModelBadge = $("settingsModelBadge");

  const speedBox = $("speedBox");
  const speedValue = $("speedValue");
  const totalPowerValue = $("totalPowerValue");

  const screenHome = $("screenHome");
  const screenChat = $("screenChat");
  const presetList = $("presetList");
  const composerForm = $("composerForm");
  const composerInput = $("composerInput");

  const selectedQuestionText = $("selectedQuestionText");
  const typingIndicator = $("typingIndicator");
  const aiContent = $("aiContent");
  const aiBubbleScroll = $("aiBubbleScroll");
  const stopGenBtn = $("stopGenBtn");
  const backHomeBtn = $("backHomeBtn");

  const nodeGrid = $("nodeGrid");
  const nodeDetailBar = $("nodeDetailBar");

  const settingsModal = $("settingsModal");
  const systemPromptInput = $("systemPromptInput");
  const presetEditorList = $("presetEditorList");
  const addPresetBtn = $("addPresetBtn");
  const tempRange = $("tempRange");
  const tempValue = $("tempValue");
  const maxTokensRange = $("maxTokensRange");
  const maxTokensValue = $("maxTokensValue");
  const showComposerToggle = $("showComposerToggle");
  const saveSettingsBtn = $("saveSettingsBtn");
  const resetSettingsBtn = $("resetSettingsBtn");

  // --- Preview Scaling (600x1024 portrait fit on desktop screens) ---
  function initPreviewMode() {
    const params = new URLSearchParams(window.location.search);
    if (params.get("kiosk") === "1") {
      document.body.classList.add("kiosk-mode");
      return;
    }
    const applyScale = () => {
      if (window.innerWidth <= 640) {
        deviceFrame.style.transform = "";
        return;
      }
      if (state.previewScale === "fill") {
        document.body.classList.add("fill-mode");
        deviceFrame.style.transform = "";
        return;
      }
      document.body.classList.remove("fill-mode");
      if (state.previewScale === "1:1") {
        deviceFrame.style.transform = "scale(1)";
        return;
      }
      const availW = window.innerWidth - 28;
      const availH = window.innerHeight - 64;
      const scale = Math.min(1, availW / 600, availH / 1024);
      deviceFrame.style.transform = `scale(${scale.toFixed(4)})`;
    };

    previewBar.querySelectorAll(".preview-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.previewScale = btn.dataset.scale;
        previewBar.querySelectorAll(".preview-btn").forEach((b) =>
          b.classList.toggle("active", b === btn)
        );
        applyScale();
      });
    });

    window.addEventListener("resize", applyScale);
    applyScale();
  }

  // --- Minimal Safe Markdown Renderer (zero external dependencies) ---
  function escapeHtml(str) {
    return str
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function renderMarkdown(raw) {
    if (!raw) return "";
    const parts = raw.split(/(```[\s\S]*?```)/g);
    return parts
      .map((part) => {
        if (part.startsWith("```") && part.endsWith("```")) {
          const inner = part.slice(3, -3).replace(/^[a-zA-Z0-9_+-]*\n/, "");
          return `<pre><code>${escapeHtml(inner)}</code></pre>`;
        }
        const escaped = escapeHtml(part);
        const lines = escaped.split("\n");
        let html = "";
        let inList = false;

        const inlineFmt = (txt) =>
          txt
            .replace(/`([^`]+)`/g, "<code>$1</code>")
            .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");

        for (const line of lines) {
          const trimmed = line.trim();
          if (/^[-*•]\s+/.test(trimmed)) {
            if (!inList) {
              html += "<ul>";
              inList = true;
            }
            html += `<li>${inlineFmt(trimmed.replace(/^[-*•]\s+/, ""))}</li>`;
          } else {
            if (inList) {
              html += "</ul>";
              inList = false;
            }
            if (/^#{1,3}\s+/.test(trimmed)) {
              html += `<h3>${inlineFmt(trimmed.replace(/^#{1,3}\s+/, ""))}</h3>`;
            } else if (trimmed === "") {
              html += "<p></p>";
            } else {
              html += `<p>${inlineFmt(line)}</p>`;
            }
          }
        }
        if (inList) html += "</ul>";
        return html;
      })
      .join("");
  }

  // --- Screen Navigation ---
  function showScreen(name) {
    state.activeScreen = name;
    screenHome.classList.toggle("active", name === "home");
    screenChat.classList.toggle("active", name === "chat");
  }

  // --- Speed Display Helper (always visible in metrics strip) ---
  function formatTokS(val) {
    if (val == null || Number.isNaN(Number(val))) return "--.-";
    return Number(val).toFixed(1);
  }

  function updateSpeedDisplay(tokS, isLive, isOffline = false) {
    speedValue.textContent = formatTokS(tokS);
    speedBox.classList.toggle("is-live", Boolean(isLive));
    speedBox.classList.toggle("is-offline", Boolean(isOffline) && !isLive);
  }

  function renderModelTitle() {
    const modelName =
      (state.settings && (state.settings.model_display || state.settings.model)) ||
      (state.llm && (state.llm.model_display || state.llm.model)) ||
      "Mistral 5 Nano";
    const sizeGb = state.llm && state.llm.model_size_gb;
    const titleText =
      sizeGb != null && !Number.isNaN(Number(sizeGb))
        ? `Model : ${modelName} (${Number(sizeGb).toFixed(1)}GB)`
        : `Model : ${modelName}`;
    modelLabel.textContent = titleText;
    if (settingsModelBadge) {
      settingsModelBadge.textContent =
        sizeGb != null && !Number.isNaN(Number(sizeGb))
          ? `${modelName} (${Number(sizeGb).toFixed(1)}GB)`
          : modelName;
    }
  }

  // --- Render Preset Prompt Cards (Screen 1) ---
  function renderPresets() {
    if (!state.settings) return;
    const presets = state.settings.presets || [];
    presetList.innerHTML = "";
    presets.forEach((p, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "preset-card";
      btn.setAttribute("role", "listitem");

      const body = document.createElement("div");
      body.className = "preset-card-body";

      const title = document.createElement("div");
      title.className = "preset-card-title";
      title.textContent = p.title || `質問${idx + 1}`;

      const sub = document.createElement("div");
      sub.className = "preset-card-sub";
      sub.textContent = p.prompt;

      body.appendChild(title);
      if (p.prompt && p.prompt !== p.title) {
        body.appendChild(sub);
      }

      const arrow = document.createElement("div");
      arrow.className = "preset-card-arrow";
      arrow.innerHTML =
        '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 18 15 12 9 6"></polyline></svg>';

      btn.appendChild(body);
      btn.appendChild(arrow);
      btn.addEventListener("click", () => askQuestion(p.prompt, p.title));
      presetList.appendChild(btn);
    });

    composerForm.classList.toggle("hidden", state.settings.show_composer === false);
    renderModelTitle();
  }

  // --- Chat Streaming (No Thinking, No Tool Calls) ---
  async function stopGeneration() {
    if (state.abortCtrl) {
      state.abortCtrl.abort();
      state.abortCtrl = null;
    }
    if (state.generating) {
      state.generating = false;
      try {
        await fetch("/api/chat/abort", { method: "POST" });
      } catch (_) {}
    }
    typingIndicator.classList.add("hidden");
    aiContent.classList.remove("streaming");
    stopGenBtn.classList.add("hidden");
    speedBox.classList.remove("is-live");
  }

  async function askQuestion(prompt, displayTitle) {
    const cleanPrompt = (prompt || "").trim();
    if (!cleanPrompt) return;

    await stopGeneration();

    selectedQuestionText.textContent = displayTitle && displayTitle !== cleanPrompt
      ? displayTitle
      : cleanPrompt;

    state.currentAnswer = "";
    aiContent.innerHTML = "";
    aiContent.classList.add("streaming");
    typingIndicator.classList.remove("hidden");
    stopGenBtn.classList.remove("hidden");
    speedBox.classList.add("is-live");
    showScreen("chat");

    const ctrl = new AbortController();
    state.abortCtrl = ctrl;
    state.generating = true;

    try {
      const resp = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt: cleanPrompt }),
        signal: ctrl.signal,
      });
      if (!resp.ok || !resp.body) {
        throw new Error(`HTTP ${resp.status}`);
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });

        let sep;
        while ((sep = buf.indexOf("\n\n")) !== -1) {
          const block = buf.slice(0, sep);
          buf = buf.slice(sep + 2);
          handleChatSseBlock(block);
        }
      }
    } catch (err) {
      if (err && err.name === "AbortError") {
        // User stopped generation
      } else {
        typingIndicator.classList.add("hidden");
        aiContent.innerHTML = `<p class="ai-error-title">エラー: ${escapeHtml(
          String(err && err.message ? err.message : err)
        )}</p><p class="ai-error-sub">LLMサーバーが起動中か確認してください。</p>`;
      }
    } finally {
      state.generating = false;
      state.abortCtrl = null;
      typingIndicator.classList.add("hidden");
      aiContent.classList.remove("streaming");
      stopGenBtn.classList.add("hidden");
      speedBox.classList.remove("is-live");
    }
  }

  function handleChatSseBlock(block) {
    let eventName = "message";
    const dataLines = [];
    for (const line of block.split("\n")) {
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (!dataLines.length) return;
    let data;
    try {
      data = JSON.parse(dataLines.join("\n"));
    } catch (_) {
      return;
    }

    if (eventName === "delta") {
      typingIndicator.classList.add("hidden");
      state.currentAnswer += data.content || "";
      aiContent.innerHTML = renderMarkdown(state.currentAnswer);
      aiBubbleScroll.scrollTop = aiBubbleScroll.scrollHeight;
      if (data.tok_s != null) {
        updateSpeedDisplay(data.tok_s, true);
      }
    } else if (eventName === "done") {
      state.generating = false;
      typingIndicator.classList.add("hidden");
      aiContent.classList.remove("streaming");
      stopGenBtn.classList.add("hidden");
      if (data.tok_s != null) {
        state.llm.last_tok_s = data.tok_s;
        updateSpeedDisplay(data.tok_s, false);
      } else {
        speedBox.classList.remove("is-live");
      }
    } else if (eventName === "error") {
      state.generating = false;
      typingIndicator.classList.add("hidden");
      aiContent.classList.remove("streaming");
      stopGenBtn.classList.add("hidden");
      speedBox.classList.remove("is-live");
      aiContent.innerHTML = `<p class="ai-error-title">推論エラー: ${escapeHtml(
        data.error || "unknown error"
      )}</p>`;
    }
  }

  // --- LLM Status & Telemetry Rendering ---
  function renderLlmStatus(llm) {
    if (!llm) return;
    state.llm = llm;
    renderModelTitle();

    const isOffline = llm.state === "offline";
    if (state.generating) {
      // Local chat stream drives speedValue directly during generation
      return;
    }
    if (llm.busy) {
      const tps = llm.live_tok_s != null ? llm.live_tok_s : llm.last_tok_s;
      updateSpeedDisplay(tps, true, false);
    } else {
      updateSpeedDisplay(llm.last_tok_s, false, isOffline);
    }
  }

  function heatClass(node) {
    if (!node.online) return "heat-offline";
    const h = node.heat || 0;
    if (h >= 78) return "heat-hot";
    if (h >= 55) return "heat-high";
    if (h >= 25) return "heat-med";
    if (h >= 8) return "heat-low";
    return "heat-idle";
  }

  function renderTelemetry(telemetry) {
    if (!telemetry || !Array.isArray(telemetry.nodes)) return;
    state.telemetry = telemetry;

    if (telemetry.total_power_w != null) {
      totalPowerValue.textContent = telemetry.total_power_w.toFixed(1);
    } else {
      totalPowerValue.textContent = "--.-";
    }

    // Build cards once, then update in-place for smooth CSS transitions
    if (nodeGrid.children.length !== telemetry.nodes.length) {
      nodeGrid.innerHTML = "";
      telemetry.nodes.forEach((n) => {
        const card = document.createElement("button");
        card.type = "button";
        card.className = "node-card heat-idle";
        card.dataset.nodeId = n.id;
        card.innerHTML = `
          <div class="node-heat-fill"></div>
          <div class="node-head">
            <span class="node-name"></span>
            <span class="node-role"></span>
          </div>
          <div class="node-gpu-wrap">
            <div class="node-gpu-val">--</div>
            <div class="node-gpu-lbl">GPU</div>
          </div>
          <div class="node-ram-track"><div class="node-ram-fill"></div></div>
          <div class="node-foot">
            <span class="node-temp">--</span>
            <span class="node-pwr">--</span>
          </div>
        `;
        card.addEventListener("click", () => {
          state.selectedNodeId = state.selectedNodeId === n.id ? null : n.id;
          renderNodeDetail();
        });
        nodeGrid.appendChild(card);
      });
    }

    telemetry.nodes.forEach((n, idx) => {
      const card = nodeGrid.children[idx];
      if (!card) return;
      card.className = `node-card ${heatClass(n)}${state.selectedNodeId === n.id ? " selected" : ""}`;
      card.querySelector(".node-heat-fill").style.height = `${n.online ? Math.min(100, n.heat || 0) : 0}%`;
      card.querySelector(".node-name").textContent = n.label;
      const roleEl = card.querySelector(".node-role");
      roleEl.textContent = n.role || "";
      roleEl.style.display = n.role ? "" : "none";

      card.querySelector(".node-gpu-val").textContent = n.online ? `${n.gpu_pct}%` : "OFF";
      card.querySelector(".node-ram-fill").style.width = `${n.online ? Math.min(100, n.ram_pct || 0) : 0}%`;
      card.querySelector(".node-temp").textContent = n.online && n.temp_c != null ? `${Math.round(n.temp_c)}°` : "--";
      card.querySelector(".node-pwr").textContent = n.online && n.power_w != null ? `${n.power_w.toFixed(1)}W` : "--";
    });

    renderNodeDetail();
  }

  function renderNodeDetail() {
    if (!state.selectedNodeId) {
      nodeDetailBar.classList.add("hidden");
      return;
    }
    const n = (state.telemetry.nodes || []).find((x) => x.id === state.selectedNodeId);
    if (!n) {
      nodeDetailBar.classList.add("hidden");
      return;
    }
    nodeDetailBar.classList.remove("hidden");
    if (!n.online) {
      nodeDetailBar.textContent = `${n.label} (${n.role || "NODE"}): OFFLINE`;
      return;
    }
    nodeDetailBar.innerHTML =
      `<span><strong>${escapeHtml(n.label)}</strong> ${n.role ? `[${escapeHtml(n.role)}]` : ""} · GPU ${n.gpu_pct}% · EMC ${n.emc_pct}% · CPU ${Math.round(n.cpu_pct)}%</span>` +
      `<span>RAM ${n.ram_used_mb}/${n.ram_total_mb}MB · ${n.temp_c ?? "--"}°C · ${n.power_w ?? "--"}W</span>`;
  }

  // --- Settings Modal ---
  function openSettings() {
    if (!state.settings) return;
    systemPromptInput.value = state.settings.system_prompt || "";
    tempRange.value = String(state.settings.temperature ?? 0.4);
    tempValue.textContent = tempRange.value;
    maxTokensRange.value = String(state.settings.max_tokens ?? 512);
    maxTokensValue.textContent = maxTokensRange.value;
    showComposerToggle.checked = state.settings.show_composer !== false;

    renderPresetEditors(state.settings.presets || []);
    settingsModal.classList.remove("hidden");
  }

  function renderPresetEditors(presets) {
    presetEditorList.innerHTML = "";
    presets.forEach((p, idx) => {
      addPresetEditorRow(p.title || "", p.prompt || "", idx);
    });
  }

  function addPresetEditorRow(title = "", prompt = "", idx = 0) {
    const wrap = document.createElement("div");
    wrap.className = "preset-editor-item";
    wrap.innerHTML = `
      <div class="preset-editor-top">
        <input type="text" class="field-input preset-title-in" placeholder="ボタン見出し (例: 質問${idx + 1})" />
        <button type="button" class="preset-del-btn">削除</button>
      </div>
      <textarea class="field-textarea preset-prompt-in" rows="2" placeholder="送信するプロンプト本文..."></textarea>
    `;
    wrap.querySelector(".preset-title-in").value = title;
    wrap.querySelector(".preset-prompt-in").value = prompt;
    wrap.querySelector(".preset-del-btn").addEventListener("click", () => {
      if (presetEditorList.children.length > 1) {
        wrap.remove();
      }
    });
    presetEditorList.appendChild(wrap);
  }

  async function saveSettings() {
    const presets = [];
    presetEditorList.querySelectorAll(".preset-editor-item").forEach((el, i) => {
      const title = el.querySelector(".preset-title-in").value.trim();
      const prompt = el.querySelector(".preset-prompt-in").value.trim();
      if (title || prompt) {
        presets.push({ id: `q${i + 1}`, title: title || prompt.slice(0, 24), prompt: prompt || title });
      }
    });

    const payload = {
      system_prompt: systemPromptInput.value,
      presets,
      temperature: parseFloat(tempRange.value),
      max_tokens: parseInt(maxTokensRange.value, 10),
      show_composer: showComposerToggle.checked,
    };

    const resp = await fetch("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (resp.ok) {
      state.settings = await resp.json();
      renderPresets();
      settingsModal.classList.add("hidden");
    }
  }

  // --- SSE Telemetry Stream ---
  function connectStream() {
    const es = new EventSource("/api/stream");
    es.addEventListener("init", (e) => {
      const d = JSON.parse(e.data);
      renderLlmStatus(d.llm);
      renderTelemetry(d.telemetry);
    });
    es.addEventListener("telemetry", (e) => {
      const d = JSON.parse(e.data);
      renderLlmStatus(d.llm);
      renderTelemetry(d.telemetry);
    });
    es.onerror = () => {
      es.close();
      setTimeout(connectStream, 2500);
    };
  }

  // --- Event Wiring ---
  function bindEvents() {
    composerForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const val = composerInput.value.trim();
      if (!val) return;
      composerInput.value = "";
      askQuestion(val);
    });

    stopGenBtn.addEventListener("click", () => stopGeneration());

    backHomeBtn.addEventListener("click", async () => {
      await stopGeneration();
      showScreen("home");
    });

    $("openSettingsBtn").addEventListener("click", openSettings);
    $("closeSettingsBtn").addEventListener("click", () => settingsModal.classList.add("hidden"));
    settingsModal.addEventListener("click", (e) => {
      if (e.target === settingsModal) settingsModal.classList.add("hidden");
    });

    addPresetBtn.addEventListener("click", () => {
      addPresetEditorRow("", "", presetEditorList.children.length);
    });

    tempRange.addEventListener("input", () => {
      tempValue.textContent = tempRange.value;
    });
    maxTokensRange.addEventListener("input", () => {
      maxTokensValue.textContent = maxTokensRange.value;
    });

    saveSettingsBtn.addEventListener("click", saveSettings);
    resetSettingsBtn.addEventListener("click", async () => {
      const resp = await fetch("/api/settings/reset", { method: "POST" });
      if (resp.ok) {
        state.settings = await resp.json();
        renderPresets();
        openSettings();
      }
    });
  }

  async function boot() {
    initPreviewMode();
    bindEvents();
    try {
      const resp = await fetch("/api/state");
      if (resp.ok) {
        const d = await resp.json();
        state.settings = d.settings;
        renderPresets();
        renderLlmStatus(d.llm);
        renderTelemetry(d.telemetry);
      }
    } catch (_) {}
    connectStream();
  }

  boot();
})();
