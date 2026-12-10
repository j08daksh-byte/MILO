(() => {
  "use strict";

  const VIEW_ORDER = ["chat", "agents", "day", "business", "activity", "system"];
  const VIEW_LABELS = {
    chat: "Chat",
    agents: "Agents",
    day: "Tasks",
    business: "Business",
    activity: "Activity",
    system: "Settings",
  };

  const OP_THEMES = {
    gear5_luffy: { label: "Theme: Gear 5", bw: "/static/themes/one_piece/gear5_luffy_bw.jpg", color: "/static/themes/one_piece/gear5_luffy_color.jpg" },
    zoro_enma: { label: "Theme: Zoro Enma", bw: "/static/themes/one_piece/zoro_enma_bw.jpg", color: "/static/themes/one_piece/zoro_enma_color.jpg" },
    zoro_moon: { label: "Theme: Zoro Moon", bw: "/static/themes/one_piece/zoro_moon_bw.jpg", color: "/static/themes/one_piece/zoro_moon_color.jpg" },
    crimson_luffy: { label: "Theme: Crimson Luffy", bw: "/static/themes/one_piece/crimson_luffy_bw.jpg", color: "/static/themes/one_piece/crimson_luffy_color.jpg" },
  };
  const OP_THEME_KEYS = Object.keys(OP_THEMES);

  function applyOnePieceTheme(themeKey, reverseReveal = null) {
    const key = OP_THEMES[themeKey] ? themeKey : "gear5_luffy";
    state.activeOpTheme = key;
    if (reverseReveal !== null) {
      state.reverseReveal = Boolean(reverseReveal);
    }
    const isRev = Boolean(state.reverseReveal);
    const t = OP_THEMES[key];
    document.documentElement.setAttribute("data-op-theme", key);
    document.body.classList.toggle("op-light-glass", isRev);

    const baseEl = document.getElementById("op-svg-base");
    const revEl = document.getElementById("op-svg-reveal");
    const baseHref = isRev ? t.color : t.bw;
    const revHref = isRev ? t.bw : t.color;
    if (baseEl) {
      baseEl.setAttribute("href", baseHref);
      baseEl.setAttributeNS("http://www.w3.org/1999/xlink", "href", baseHref);
    }
    if (revEl) {
      revEl.setAttribute("href", revHref);
      revEl.setAttributeNS("http://www.w3.org/1999/xlink", "href", revHref);
    }
    const btn = document.getElementById("btn-theme-cycle");
    if (btn) btn.textContent = t.label;
    const revBtn = document.getElementById("btn-reveal-mode");
    if (revBtn) revBtn.textContent = isRev ? "Reveal: Color → B&W" : "Reveal: B&W → Color";
    try {
      localStorage.setItem("milo_op_theme", key);
      localStorage.setItem("milo_op_reverse", isRev ? "1" : "0");
    } catch {}
    return key;
  }

  const state = {
    activeView: "chat",
    csrfToken: "",
    sidebarCollapsed: true,
    focusMode: false,
    allowAi: true,
    aiRequestInFlight: false,
    composerListening: false,
    composerDraft: "",
    pendingAttachments: [],
    dictationReviewReady: false,
    reasoningMode: (() => {
      try {
        const m = localStorage.getItem("milo_reasoning_mode");
        return m === "instant" || m === "deep" || m === "auto" ? m : "auto";
      } catch {
        return "auto";
      }
    })(),
    streamingAssistantText: "",
    streamingPhaseLabel: "",
    autoSpeak: false,
    isSpeaking: false,
    micListening: false,
    recognition: null,
    cloudSttOptIn: false,
    voiceCaps: null,
    lastSpokenMessageId: null,
    completedPulseUntil: 0,
    prevCompletedCount: null,
    activeThreadId: null,
    threads: [],
    archiveThreads: [],
    archiveMessages: [],
    selectedArchiveThreadId: null,
    chatMessages: [],
    overview: null,
    agentsData: null,
    activeAgentChatName: null,
    agentChatData: null,
    agentChatInFlight: false,
    dayData: null,
    businessData: null,
    missions: null,
    approvals: null,
    notifications: null,
    notifFilter: "all",
    system: null,
    credentials: null,
    goalCatalog: null,
    missionGroup: "all",
    missionSearch: "",
    paletteOpen: false,
    paletteIndex: 0,
    paletteItems: [],
    pollTimer: null,
  };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clearNode(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function greetingForHour() {
    const h = new Date().getHours();
    if (h < 12) return "Good morning, Daksh";
    if (h < 17) return "Good afternoon, Daksh";
    return "Good evening, Daksh";
  }

  function formatTime(iso) {
    if (!iso) return "";
    try {
      const d = new Date(iso);
      if (Number.isNaN(d.getTime())) return String(iso);
      return d.toLocaleString(undefined, {
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch {
      return String(iso);
    }
  }

  function cleanDisplayTitle(ms) {
    if (ms && ms.display_title) return ms.display_title;
    const t = String((ms && ms.title) || "");
    const m = t.match(/^(.+?)\s*\(([^)]+)\)$/);
    if (m && m[1].trim().replace(/\.$/, "").toLowerCase() === m[2].trim().replace(/\.$/, "").toLowerCase()) {
      return m[1].trim();
    }
    return t;
  }

  function tagClassForState(val) {
    const u = String(val || "").toUpperCase();
    if (["COMPLETED", "IDLE", "OK", "ONLINE", "APPROVED", "RESOLVED", "READY"].includes(u)) return "tag tag-ok";
    if (["AWAITING_APPROVAL", "PAUSED", "WAITING_FOR_WORKER", "WORKING", "RUNNING", "SUBSCRIPTION_ALLOWED"].includes(u)) {
      return "tag tag-warn";
    }
    if (["FAILED", "BLOCKED", "STOPPED", "REJECTED", "ERROR"].includes(u)) return "tag tag-danger";
    return "tag";
  }

  function formatFriendlyState(val) {
    const map = {
      AWAITING_APPROVAL: "Needs approval",
      WAITING_FOR_WORKER: "Waiting for worker",
      SUBSCRIPTION_ALLOWED: "Subscription ready",
      COMPLETED: "Completed",
      RUNNING: "In progress",
      WORKING: "Working",
      PAUSED: "Paused",
      IDLE: "Ready",
      APPROVED: "Approved",
      REJECTED: "Declined",
      BLOCKED: "Blocked",
      FAILED: "Needs attention",
      STOPPED: "Stopped",
    };
    const u = String(val || "").toUpperCase();
    return map[u] || String(val || "");
  }

  function showToast(msg, isError = false) {
    const banner = document.getElementById("toast-banner");
    clearNode(banner);
    banner.appendChild(el("span", "", msg));
    if (isError) {
      const fixBtn = el("button", "btn btn-subtle btn-xs", "Ask MILO to Fix");
      fixBtn.type = "button";
      fixBtn.style.marginLeft = "10px";
      fixBtn.addEventListener("click", () => {
        banner.classList.add("hidden");
        sendChatMessage(`fix error: ${msg}`, false);
      });
      banner.appendChild(fixBtn);
    }
    banner.className = isError ? "toast-banner error" : "toast-banner";
    setTimeout(() => {
      if (banner.textContent && banner.textContent.includes(msg)) banner.classList.add("hidden");
    }, 6500);
  }

  async function apiFetch(url, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (state.csrfToken) headers["X-MILO-Token"] = state.csrfToken;
    if (options.body && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    const resp = await fetch(url, { credentials: "same-origin", ...options, headers });
    if (resp.status === 401 && url !== "/api/auth/unlock") {
      document.getElementById("unlock-overlay").classList.remove("hidden");
      throw new Error("Session authentication required.");
    }
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      let msg = "";
      if (Array.isArray(data.detail)) {
        msg = data.detail.map((d) => (d && d.msg ? d.msg : JSON.stringify(d))).join("; ");
      } else if (data.detail && typeof data.detail === "object") {
        msg = data.detail.message || JSON.stringify(data.detail);
      } else {
        msg = data.detail || "";
      }
      throw new Error(msg || `Request failed (${resp.status})`);
    }
    return data;
  }

  function openConfirmModal({ title, message, requireNotes = false, submitLabel = "Confirm", danger = false }) {
    return new Promise((resolve) => {
      const overlay = document.getElementById("confirm-overlay");
      const titleEl = document.getElementById("confirm-title");
      const msgEl = document.getElementById("confirm-message");
      const notesWrap = document.getElementById("confirm-notes-wrap");
      const notesInput = document.getElementById("confirm-notes-input");
      const cancelBtn = document.getElementById("confirm-cancel-btn");
      const submitBtn = document.getElementById("confirm-submit-btn");

      titleEl.textContent = title;
      msgEl.textContent = message;
      notesInput.value = "";
      notesWrap.classList.toggle("hidden", !requireNotes);
      submitBtn.textContent = submitLabel;
      submitBtn.className = danger ? "btn btn-danger" : "btn btn-accent";
      overlay.classList.remove("hidden");

      const cleanup = (result) => {
        overlay.classList.add("hidden");
        cancelBtn.removeEventListener("click", onCancel);
        submitBtn.removeEventListener("click", onSubmit);
        resolve(result);
      };
      const onCancel = () => cleanup(null);
      const onSubmit = () => cleanup({ confirmed: true, notes: notesInput.value.trim() });

      cancelBtn.addEventListener("click", onCancel);
      submitBtn.addEventListener("click", onSubmit);
    });
  }

  /* VOICE & SECURITY CONTROLS (SERVER SECRET CHECK FIRST, LOCAL SAPI5 PREFERRED, OPT-IN CLOUD STT, REVIEW BEFORE SEND) */
  function refreshVoiceUiState() {
    document.querySelectorAll(".voice-stop-btn").forEach((btn) => {
      btn.style.display = state.isSpeaking ? "inline-flex" : "none";
    });
    document.querySelectorAll(".voice-mic-btn").forEach((btn) => {
      const listening = Boolean(state.micListening);
      btn.classList.toggle("active", listening);
      btn.title = listening ? "Listening... click to stop" : "Voice input";
      btn.setAttribute("aria-label", listening ? "Listening" : "Voice input");
      if (!btn.querySelector("svg")) {
        btn.innerHTML = "<svg viewBox='0 0 20 20' width='16' height='16' fill='none'><rect x='7.5' y='3' width='5' height='8.5' rx='2.5' stroke='currentColor' stroke-width='1.5'/><path d='M5 10.5a5 5 0 0 0 10 0M10 15.5V18' stroke='currentColor' stroke-width='1.5' stroke-linecap='round'/></svg>";
      }
    });
  }

  async function stopSpeaking(notifyBackend = true) {
    try {
      if (window.speechSynthesis && typeof window.speechSynthesis.cancel === "function") {
        window.speechSynthesis.cancel();
      }
    } catch {
      /* ignore browser speechSynthesis cancel errors */
    }
    state.isSpeaking = false;
    refreshVoiceUiState();
    if (notifyBackend) {
      try {
        await apiFetch("/api/voice/stop", { method: "POST" });
      } catch {
        /* non-blocking */
      }
    }
  }

  async function speakText(rawText) {
    const cleanRaw = String(rawText || "").trim();
    if (!cleanRaw) return;
    await stopSpeaking(true);
    state.isSpeaking = true;
    refreshVoiceUiState();

    try {
      // ALWAYS validate & prefer verified local SAPI5 speech on the backend first (never bypass backend secret checks)
      const res = await apiFetch("/api/voice/speak", {
        method: "POST",
        body: JSON.stringify({ text: cleanRaw.slice(0, 1000), rate: 1 }),
      });
      if (
        res.status === "LOCAL_UNAVAILABLE_USE_BROWSER" &&
        res.secret_checked === true &&
        res.browser_fallback_allowed === true &&
        res.spoken_text &&
        window.speechSynthesis &&
        typeof window.SpeechSynthesisUtterance === "function"
      ) {
        const utt = new window.SpeechSynthesisUtterance(res.spoken_text);
        utt.rate = 1.02;
        utt.onend = () => {
          state.isSpeaking = false;
          refreshVoiceUiState();
        };
        utt.onerror = () => {
          state.isSpeaking = false;
          refreshVoiceUiState();
        };
        window.speechSynthesis.speak(utt);
        return;
      }
      if (res.status === "SPEAKING") {
        // Local SAPI5 subprocess running asynchronously; provide Stop button briefly
        setTimeout(() => {
          state.isSpeaking = false;
          refreshVoiceUiState();
        }, 6500);
        return;
      }
      state.isSpeaking = false;
      refreshVoiceUiState();
    } catch (err) {
      state.isSpeaking = false;
      refreshVoiceUiState();
      showToast(err.message || "Voice playback blocked or unavailable.", true);
    }
  }

  async function ensureCloudSttOptIn() {
    if (state.cloudSttOptIn) return true;
    const ok = await openConfirmModal({
      title: "Browser Speech Recognition Consent",
      message:
        "Browser dictation uses your browser vendor's cloud speech service (Chrome/Edge send microphone audio to external servers). Dictated text stays editable for your review before sending. Enable browser voice dictation?",
      requireNotes: false,
      submitLabel: "Enable Voice Dictation",
      danger: false,
    });
    if (!ok) {
      showToast("Voice dictation kept off. You can type offline anytime.");
      return false;
    }
    try {
      const updated = await apiFetch("/api/voice/preferences", {
        method: "POST",
        body: JSON.stringify({ cloud_stt_opt_in: true }),
      });
      state.cloudSttOptIn = Boolean(updated.cloud_stt_opt_in);
      if (state.activeView === "system") renderSystem();
      return state.cloudSttOptIn;
    } catch (err) {
      showToast(err.message, true);
      return false;
    }
  }

  async function startMicInput(ta) {
    await stopSpeaking(true);
    if (state.micListening && state.recognition) {
      try {
        state.recognition.stop();
      } catch {
        /* ignore */
      }
      state.micListening = false;
      refreshVoiceUiState();
      return;
    }

    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      showToast("Voice dictation isn't supported in this browser window — you can type here anytime.");
      return;
    }

    const consented = await ensureCloudSttOptIn();
    if (!consented) return;

    try {
      const rec = new SpeechRec();
      rec.continuous = false;
      rec.interimResults = true;
      rec.lang = "en-IN";
      state.recognition = rec;
      state.micListening = true;
      state.dictationReviewReady = false;
      refreshVoiceUiState();

      let finalTranscript = "";
      rec.onresult = (event) => {
        let interim = "";
        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          const piece = event.results[i][0] ? event.results[i][0].transcript : "";
          if (event.results[i].isFinal) finalTranscript += piece;
          else interim += piece;
        }
        const combined = (finalTranscript || interim).trim();
        if (combined) {
          ta.value = combined;
          state.composerDraft = combined;
          ta.dispatchEvent(new Event("input", { bubbles: true }));
          ta.focus();
        }
      };
      rec.onerror = (ev) => {
        state.micListening = false;
        refreshVoiceUiState();
        const reason = ev && ev.error ? ev.error : "unavailable";
        if (reason !== "aborted") {
          showToast(`Microphone input unavailable (${reason}). Typing remains ready.`);
        }
      };
      rec.onend = () => {
        state.micListening = false;
        refreshVoiceUiState();
        // NEVER auto-submit dictated text: let founder review & edit before sending
        if (ta.value.trim()) {
          state.composerDraft = ta.value;
          state.dictationReviewReady = true;
          const hint = document.querySelector(".composer-hint");
          if (hint) {
            hint.textContent = "Dictated text ready to review — edit if needed, then press Enter or Send.";
            hint.classList.remove("hidden");
          }
          ta.focus();
        }
      };
      rec.start();
    } catch {
      state.micListening = false;
      refreshVoiceUiState();
      showToast("Could not start microphone input. Typing remains ready.");
    }
  }

  /* SAFE DOM RICH PROSE FORMATTER (NO innerHTML) */
  function appendFormattedInline(parent, text) {
    const tokens = String(text || "").split(/(\*\*[^*]+\*\*|\*[^*\n]+\*|`[^`]+`|\[[^\]]+\]\(https?:\/\/[^)]+\))/g);
    for (const part of tokens) {
      if (!part) continue;
      if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
        parent.appendChild(el("strong", "", part.slice(2, -2)));
      } else if (part.startsWith("*") && part.endsWith("*") && part.length > 2) {
        parent.appendChild(el("em", "", part.slice(1, -1)));
      } else if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
        parent.appendChild(el("code", "", part.slice(1, -1)));
      } else {
        const lm = part.match(/^\[([^\]]+)\]\((https?:\/\/[^)]+)\)$/);
        if (lm) {
          const a = el("a", "markdown-link", lm[1]);
          a.href = lm[2];
          a.target = "_blank";
          a.rel = "noopener noreferrer";
          parent.appendChild(a);
        } else {
          parent.appendChild(document.createTextNode(part));
        }
      }
    }
  }

  function unwrapJsonChatReply(rawText) {
    let txt = String(rawText || "").trim();
    if (!txt) return "";
    if (!txt.includes('"response_type"') || !txt.includes('"reply"')) return String(rawText || "");
    try {
      let cand = txt;
      const fence = txt.match(/```(?:json)?\s*(\{[\s\S]*\})\s*```/);
      if (fence) cand = fence[1];
      const parsed = JSON.parse(cand);
      if (parsed && typeof parsed.reply === "string" && parsed.reply.trim()) {
        return parsed.reply.trim();
      }
    } catch {
      // Fallback for truncated JSON strings cut off by upstream max_tokens
      const m = txt.match(/"reply"\s*:\s*"([\s\S]*)$/);
      if (m) {
        let ex = m[1].replace(/(?<!\\)"\s*(?:,\s*"[A-Za-z0-9_]+"\s*:[\s\S]*|\})?\s*$/, "");
        if (ex.endsWith("\\") && !ex.endsWith("\\\\")) ex = ex.slice(0, -1);
        ex = ex
          .replace(/\\r\\n/g, "\n")
          .replace(/\\n/g, "\n")
          .replace(/\\t/g, "\t")
          .replace(/\\"/g, '"')
          .replace(/\\\//g, "/")
          .replace(/\\\\/g, "\\")
          .trim();
        if (ex) return ex;
      }
    }
    return String(rawText || "");
  }

  function renderRichText(container, text) {
    const cleanText = unwrapJsonChatReply(text);
    const lines = String(cleanText || "").split("\n");
    let ul = null;
    let ol = null;
    let codeBuf = null;
    let tableRows = null;
    const flushList = () => {
      if (ul) {
        container.appendChild(ul);
        ul = null;
      }
      if (ol) {
        container.appendChild(ol);
        ol = null;
      }
    };
    const flushCode = () => {
      if (codeBuf !== null) {
        const pre = el("pre", "markdown-code-block");
        pre.appendChild(el("code", "", codeBuf.join("\n")));
        container.appendChild(pre);
        codeBuf = null;
      }
    };
    const flushTable = () => {
      if (!tableRows || !tableRows.length) {
        tableRows = null;
        return;
      }
      const parseCells = (ln) => ln.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
      const tbl = el("table", "markdown-table");
      const hasSep = tableRows.length >= 2 && /^[\s|:-]+$/.test(tableRows[1].replace(/[^|\s:-]/g, "X")) === false && /^[\|\s:-]+$/.test(tableRows[1].trim());
      if (hasSep) {
        const thead = document.createElement("thead");
        const tr = document.createElement("tr");
        for (const hCell of parseCells(tableRows[0])) {
          const th = document.createElement("th");
          appendFormattedInline(th, hCell);
          tr.appendChild(th);
        }
        thead.appendChild(tr);
        tbl.appendChild(thead);
        const tbody = document.createElement("tbody");
        for (const rowLn of tableRows.slice(2)) {
          const btr = document.createElement("tr");
          for (const cell of parseCells(rowLn)) {
            const td = document.createElement("td");
            appendFormattedInline(td, cell);
            btr.appendChild(td);
          }
          tbody.appendChild(btr);
        }
        tbl.appendChild(tbody);
      } else {
        const tbody = document.createElement("tbody");
        for (const rowLn of tableRows) {
          const btr = document.createElement("tr");
          for (const cell of parseCells(rowLn)) {
            const td = document.createElement("td");
            appendFormattedInline(td, cell);
            btr.appendChild(td);
          }
          tbody.appendChild(btr);
        }
        tbl.appendChild(tbody);
      }
      container.appendChild(tbl);
      tableRows = null;
    };
    for (let li = 0; li < lines.length; li += 1) {
      const raw = lines[li];
      const trimmed = raw.trim();
      if (trimmed.startsWith("```")) {
        flushList();
        flushTable();
        if (codeBuf === null) codeBuf = [];
        else flushCode();
        continue;
      }
      if (codeBuf !== null) {
        codeBuf.push(raw);
        continue;
      }
      if (trimmed.startsWith("|") && trimmed.includes("|", 1)) {
        flushList();
        if (!tableRows) tableRows = [];
        tableRows.push(trimmed);
        continue;
      }
      if (!trimmed && tableRows) {
        const nextLine = (lines[li + 1] || "").trim();
        if (nextLine.startsWith("|") && nextLine.includes("|", 1)) {
          continue;
        }
      }
      flushTable();
      if (!trimmed) {
        flushList();
        continue;
      }
      if (/^[-*_]{3,}$/.test(trimmed)) {
        flushList();
        container.appendChild(el("hr", "markdown-hr"));
        continue;
      }
      const hm = trimmed.match(/^#{1,4}\s+(.+)$/);
      const om = trimmed.match(/^\d+[.)]\s+(.+)$/);
      if (hm) {
        flushList();
        const h = el("h4", "markdown-h");
        appendFormattedInline(h, hm[1]);
        container.appendChild(h);
      } else if (trimmed.startsWith("- ") || trimmed.startsWith("• ") || trimmed.startsWith("* ")) {
        if (ol) { container.appendChild(ol); ol = null; }
        if (!ul) ul = document.createElement("ul");
        const li = document.createElement("li");
        appendFormattedInline(li, trimmed.slice(2));
        ul.appendChild(li);
      } else if (om) {
        if (ul) { container.appendChild(ul); ul = null; }
        if (!ol) ol = document.createElement("ol");
        const li = document.createElement("li");
        appendFormattedInline(li, om[1]);
        ol.appendChild(li);
      } else {
        flushList();
        const p = document.createElement("p");
        appendFormattedInline(p, raw);
        container.appendChild(p);
      }
    }
    flushCode();
    flushTable();
    flushList();
  }

  function renderDiffViewer(diffText) {
    const box = el("div", "diff-box");
    const lines = String(diffText || "").split("\n");
    for (const ln of lines) {
      let cls = "diff-line";
      if (ln.startsWith("=== ") || ln.startsWith("--- ") || ln.startsWith("+++ ")) cls += " diff-file";
      else if (ln.startsWith("@@")) cls += " diff-hunk";
      else if (ln.startsWith("+")) cls += " diff-add";
      else if (ln.startsWith("-")) cls += " diff-del";
      box.appendChild(el("span", cls, ln || " "));
    }
    return box;
  }

  /* SIGNATURE GEOMETRIC MILO PRESENCE MARK */
  function computeEffectivePresence() {
    if (state.aiRequestInFlight) return "thinking";
    if (Date.now() < state.completedPulseUntil) return "completed";
    if (state.composerListening) return "listening";
    return (state.overview?.presence || {}).state || "idle";
  }

  function syncLivePresenceMarks() {
    const effective = computeEffectivePresence();
    document.body.classList.toggle("milo-processing", Boolean(state.aiRequestInFlight));
    for (const node of document.querySelectorAll(".milo-mark-wrap")) {
      node.classList.remove(
        "presence--idle",
        "presence--listening",
        "presence--thinking",
        "presence--working",
        "presence--waiting",
        "presence--approval",
        "presence--completed",
        "presence--error"
      );
      node.classList.add(`presence--${effective}`);
    }
  }

  function triggerCompletionPulse() {
    state.completedPulseUntil = Date.now() + 2600;
    syncLivePresenceMarks();
    setTimeout(() => {
      syncLivePresenceMarks();
    }, 2700);
  }

  function createPresenceMark(presenceState, compact = false) {
    const wrap = el("div", `milo-mark-wrap${compact ? " compact" : ""} presence--${presenceState}`);
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 80 80");
    svg.setAttribute("class", "milo-mark-svg");
    svg.setAttribute("aria-hidden", "true");

    const halo = document.createElementNS(ns, "circle");
    halo.setAttribute("cx", "40");
    halo.setAttribute("cy", "40");
    halo.setAttribute("r", "36");
    halo.setAttribute("class", "mark-halo");

    const prism = document.createElementNS(ns, "polygon");
    prism.setAttribute("points", "40,6 68,22 68,58 40,74 12,58 12,22");
    prism.setAttribute("class", "mark-prism");

    const ticks = document.createElementNS(ns, "g");
    ticks.setAttribute("class", "mark-ticks");
    for (const [x1, y1, x2, y2] of [
      [40, 12, 40, 16],
      [40, 64, 40, 68],
      [16, 40, 20, 40],
      [60, 40, 64, 40],
    ]) {
      const ln = document.createElementNS(ns, "line");
      ln.setAttribute("x1", String(x1));
      ln.setAttribute("y1", String(y1));
      ln.setAttribute("x2", String(x2));
      ln.setAttribute("y2", String(y2));
      ticks.appendChild(ln);
    }

    const orbit = document.createElementNS(ns, "circle");
    orbit.setAttribute("cx", "40");
    orbit.setAttribute("cy", "40");
    orbit.setAttribute("r", "21");
    orbit.setAttribute("stroke-dasharray", "42 90");
    orbit.setAttribute("class", "mark-orbit");

    const orbitCounter = document.createElementNS(ns, "circle");
    orbitCounter.setAttribute("cx", "40");
    orbitCounter.setAttribute("cy", "40");
    orbitCounter.setAttribute("r", "15");
    orbitCounter.setAttribute("stroke-dasharray", "28 66");
    orbitCounter.setAttribute("class", "mark-orbit-counter");

    const core = document.createElementNS(ns, "polygon");
    core.setAttribute("points", "40,32.5 46.5,40 40,47.5 33.5,40");
    core.setAttribute("class", "mark-core");

    svg.appendChild(halo);
    svg.appendChild(prism);
    svg.appendChild(ticks);
    svg.appendChild(orbit);
    svg.appendChild(orbitCounter);
    svg.appendChild(core);
    wrap.appendChild(svg);
    return wrap;
  }

  function updateHeaderAndBadges(ov) {
    if (!ov) return;
    const status = ov.status || {};
    const ctrl = status.runner_control || {};
    const counts = ov.counts || {};
    const pres = ov.presence || { state: "idle", label: "Ready" };

    if (state.prevCompletedCount !== null && (counts.completed || 0) > state.prevCompletedCount) {
      triggerCompletionPulse();
    }
    state.prevCompletedCount = counts.completed || 0;

    const bAct = document.getElementById("badge-activity");
    const actionablePend =
      (counts.actionable_pending_proposals ?? counts.pending_proposals ?? 0) + (counts.pending_subtask_gates || 0);
    const totalAct = actionablePend + (counts.unread_notifications || 0);
    if (bAct) {
      bAct.textContent = String(totalAct);
      bAct.classList.toggle("hidden", totalAct === 0);
    }

    const bDay = document.getElementById("badge-day");
    if (bDay && state.dayData) {
      const dc = (state.dayData.counts?.tasks || 0) + (state.dayData.counts?.reminders || 0);
      bDay.textContent = String(dc);
      bDay.classList.toggle("hidden", dc === 0);
    }

    const bAgents = document.getElementById("badge-agents");
    if (bAgents && state.agentsData) {
      const ac = (state.agentsData.agents || []).length;
      bAgents.textContent = String(ac);
      bAgents.classList.toggle("hidden", ac === 0);
    }

    // Plain-English top-bar live status & AI capacity pill
    const pill = document.getElementById("header-status-pill");
    const pDot = document.getElementById("header-status-dot");
    const pTxt = document.getElementById("header-status-text");
    if (pill && pDot && pTxt) {
      const econ = ov.economy || {};
      const cons = econ.rolling_5h_consumption || {};
      const usedTok = cons.tokens ?? 0;
      const rawLabel = String((ov.presence || {}).label || "Ready").toUpperCase();
      const quotaResting = (counts.quota_recovery_active || 0) > 0 || rawLabel === "PAUSED_QUOTA";
      const aiTag = quotaResting ? "AI Resting" : "AI Ready";
      let stateTag = "Idle";
      let dotCls = "status-dot ok";
      const pendingList = Array.isArray(ov.pending_titles) ? ov.pending_titles : [];
      if (actionablePend > 0) {
        stateTag = `Needs You (${actionablePend})`;
        dotCls = "status-dot warn";
      } else if ((counts.active || 0) > 0 || rawLabel === "RUNNING") {
        stateTag = `Working (${counts.active || 1})`;
        dotCls = "status-dot ok";
      } else if (ctrl.stopped_by_founder || ctrl.paused) {
        stateTag = "Paused";
        dotCls = "status-dot warn";
      }
      pDot.className = dotCls;
      pTxt.textContent = `${stateTag} · ${aiTag}`;
      const detailTip = actionablePend > 0 && pendingList.length
        ? `Waiting on you: ${pendingList[0]} (click to review)`
        : ((counts.active || 0) > 0 && ov.presence?.headline)
        ? `Background task running: ${ov.presence.headline}`
        : `${stateTag} · ${aiTag} · ${usedTok} tokens used (5h free window, $0.00)`;
      pill.title = detailTip;
      pill.dataset.targetView = actionablePend > 0 ? "activity" : "system";
    }

    syncLivePresenceMarks();
  }

  function renderSidebarThreads() {
    const wrap = document.getElementById("sidebar-threads");
    if (!wrap) return;
    clearNode(wrap);

    const searchIn = document.createElement("input");
    searchIn.type = "search";
    searchIn.className = "sidebar-search-input";
    searchIn.placeholder = "Filter chats...";
    searchIn.value = state.threadSearch || "";
    searchIn.addEventListener("input", () => {
      state.threadSearch = searchIn.value;
      renderSidebarThreads();
      const elAgain = document.querySelector(".sidebar-search-input");
      if (elAgain) {
        elAgain.focus();
        elAgain.setSelectionRange(elAgain.value.length, elAgain.value.length);
      }
    });
    wrap.appendChild(searchIn);

    const projs = state.projects || [];
    if (projs.length) {
      const pBar = el("div", "project-pills");
      const allBtn = el("button", `project-pill${!state.activeProjectId ? " active" : ""}`, "All");
      allBtn.type = "button";
      allBtn.addEventListener("click", () => {
        state.activeProjectId = null;
        renderSidebarThreads();
      });
      pBar.appendChild(allBtn);
      for (const p of projs) {
        const pb = el("button", `project-pill${state.activeProjectId === p.project_id ? " active" : ""}`, p.name);
        pb.type = "button";
        pb.title = "Filter project (click) or manage";
        pb.addEventListener("click", () => {
          state.activeProjectId = state.activeProjectId === p.project_id ? null : p.project_id;
          renderSidebarThreads();
        });
        pBar.appendChild(pb);
        if (state.activeProjectId === p.project_id) {
          const renP = el("button", "btn btn-subtle btn-xs", "✎");
          renP.type = "button";
          renP.title = `Rename "${p.name}"`;
          renP.addEventListener("click", async () => {
            const r = await openConfirmModal({ title: "Rename Project", message: `New name for "${p.name}":`, requireNotes: true, submitLabel: "Rename" });
            if (!r || !r.notes) return;
            try {
              await apiFetch(`/api/chat/projects/${encodeURIComponent(p.project_id)}`, { method: "PATCH", body: JSON.stringify({ name: r.notes }) });
              await loadChat();
              showToast("Project renamed.");
            } catch (err) { showToast(err.message, true); }
          });
          const delP = el("button", "btn btn-danger btn-xs", "×");
          delP.type = "button";
          delP.title = `Delete project "${p.name}"`;
          delP.addEventListener("click", async () => {
            const r = await openConfirmModal({ title: "Delete Project", message: `Remove folder "${p.name}" (chats remain)?`, submitLabel: "Delete", danger: true });
            if (!r || !r.confirmed) return;
            try {
              await apiFetch(`/api/chat/projects/${encodeURIComponent(p.project_id)}`, { method: "DELETE" });
              state.activeProjectId = null;
              await loadChat();
              showToast("Project removed.");
            } catch (err) { showToast(err.message, true); }
          });
          pBar.appendChild(renP);
          pBar.appendChild(delP);
        }
      }
      wrap.appendChild(pBar);
    }

    let personalThreads = (state.threads || []).filter((t) => t.lane === "personal");
    if (state.activeProjectId) {
      personalThreads = personalThreads.filter((t) => t.project_id === state.activeProjectId);
    }
    const tq = String(state.threadSearch || "").trim().toLowerCase();
    if (tq) {
      personalThreads = personalThreads.filter((t) => String(t.title || "").toLowerCase().includes(tq));
    }
    if (!personalThreads.length) {
      wrap.appendChild(el("div", "subtle-id", state.activeProjectId || tq ? "No matching chats" : "No saved chats yet"));
      return;
    }

    const renderGroup = (label, items) => {
      if (!items.length) return;
      if (label) wrap.appendChild(el("div", "sidebar-group-tag", label));
      for (const t of items) {
        const row = el("div", `thread-nav-row${t.thread_id === state.activeThreadId ? " active" : ""}`);
        const btn = el("button", "thread-nav-btn", t.title || "Conversation");
        btn.type = "button";
        btn.title = t.title || "Conversation";
        btn.addEventListener("click", async () => {
          state.activeThreadId = t.thread_id;
          await switchView("chat");
        });
        row.appendChild(btn);

        const renBtn = el("button", "thread-action-btn", "✎");
        renBtn.type = "button";
        renBtn.title = "Rename or move chat";
        renBtn.addEventListener("click", async (ev) => {
          ev.stopPropagation();
          const r = await openConfirmModal({ title: "Rename Chat", message: `Rename "${t.title || "Conversation"}":`, requireNotes: true, submitLabel: "Save" });
          if (!r || !r.notes) return;
          try {
            await apiFetch(`/api/chat/threads/${encodeURIComponent(t.thread_id)}`, { method: "PATCH", body: JSON.stringify({ title: r.notes }) });
            await loadChat();
            showToast("Chat renamed.");
          } catch (err) { showToast(err.message, true); }
        });
        row.appendChild(renBtn);

        const pinBtn = el("button", `thread-pin-btn${t.pinned ? " pinned" : ""}`, t.pinned ? "★" : "☆");
        pinBtn.type = "button";
        pinBtn.title = t.pinned ? "Unpin chat" : "Pin chat";
        pinBtn.addEventListener("click", async (ev) => {
          ev.stopPropagation();
          try {
            await apiFetch(`/api/chat/threads/${encodeURIComponent(t.thread_id)}/pin`, {
              method: "POST",
              body: JSON.stringify({ pinned: !t.pinned }),
            });
            await loadChat();
          } catch (err) {
            showToast(err.message, true);
          }
        });
        row.appendChild(pinBtn);

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "thread-del-btn";
        delBtn.title = "Delete chat & clear from memory";
        delBtn.setAttribute("aria-label", "Delete chat");
        delBtn.innerHTML = "<svg viewBox='0 0 20 20' width='13' height='13' fill='none'><path d='M5.5 6.5h9M8 6.5V5a1 1 0 0 1 1-1h2a1 1 0 0 1 1 1v1.5M7 6.5l.6 8.5a1 1 0 0 0 1 .9h2.8a1 1 0 0 0 1-.9l.6-8.5' stroke='currentColor' stroke-width='1.5' stroke-linecap='round' stroke-linejoin='round'/></svg>";
        delBtn.addEventListener("click", async (ev) => {
          ev.stopPropagation();
          const res = await openConfirmModal({
            title: "Delete Chat",
            message: `Delete "${t.title || "Conversation"}" and remove it from MILO's memory?`,
            submitLabel: "Delete",
            danger: true,
          });
          if (!res || !res.confirmed) return;
          try {
            const out = await apiFetch(`/api/chat/threads/${encodeURIComponent(t.thread_id)}`, {
              method: "DELETE",
            });
            state.activeThreadId = out.active_thread_id || null;
            await loadChat();
            if (state.activeView === "chat") renderChat();
            showToast("Chat deleted and cleared from memory.");
          } catch (err) {
            showToast(err.message, true);
          }
        });
        row.appendChild(delBtn);
        wrap.appendChild(row);
      }
    };

    const pinned = personalThreads.filter((t) => t.pinned);
    const unpinned = personalThreads.filter((t) => !t.pinned);
    const limit = state.showAllThreads ? unpinned.length : 14;
    const others = unpinned.slice(0, limit);
    renderGroup(pinned.length ? "Pinned" : "", pinned);
    renderGroup(pinned.length ? "Recent" : "", others);
    if (unpinned.length > 14) {
      const moreBtn = el("button", "btn btn-subtle btn-xs", state.showAllThreads ? "Show fewer chats" : `Show all (${unpinned.length})`);
      moreBtn.type = "button";
      moreBtn.style.marginTop = "6px";
      moreBtn.addEventListener("click", () => {
        state.showAllThreads = !state.showAllThreads;
        renderSidebarThreads();
      });
      wrap.appendChild(moreBtn);
    }
  }

  /* CLEAN CONVERSATION STREAM (HIDE TIMING & INTERMEDIATE DETAILS BY DEFAULT) */
  function buildConversationNodes(messages) {
    const frag = document.createDocumentFragment();
    for (const m of messages || []) {
      const turn = el("div", `turn ${m.role === "founder" ? "turn-founder" : "turn-milo"}`);
      const meta = el("div", "turn-meta");
      meta.appendChild(el("span", "turn-sender", m.role === "founder" ? "Daksh" : "MILO"));
      const rightMeta = el("div", "row-gap turn-actions");
      if (m.role !== "founder") {
        const md = m.metadata || {};
        const needsYou = Boolean(
          md.requires_confirmation ||
          md.draft_id ||
          md.feature_id ||
          md.onboarding_required ||
          md.milo_status === "needs_approval"
        );
        const isWorkingBg = Boolean(md.submitted || md.milo_status === "working");
        const isDoneAction = Boolean(
          md.milo_status === "done" ||
          md.agent_id ||
          md.prospects ||
          (m.mode && (m.mode.startsWith("deterministic_agent") || m.mode.startsWith("deterministic_outreach") || m.mode.startsWith("deterministic_operator")))
        );
        if (needsYou) {
          rightMeta.appendChild(el("span", "turn-status-pill needs-you", "Waiting on You"));
        } else if (isWorkingBg) {
          rightMeta.appendChild(el("span", "turn-status-pill working", "Working in Background"));
        } else if (isDoneAction) {
          rightMeta.appendChild(el("span", "turn-status-pill done", "Done"));
        }
      }
      const timeTag = el("span", "subtle-id turn-detail-only", formatTime(m.created_at));
      rightMeta.appendChild(timeTag);
      if (m.mode && m.role !== "founder") {
        rightMeta.appendChild(el("span", "subtle-id turn-detail-only", m.mode.replace(/^deterministic_/, "")));
      }
      if (m.role !== "founder" && m.content) {
        const cleanCopy = unwrapJsonChatReply(m.content);
        const copyBtn = el("button", "btn btn-subtle btn-xs copy-msg-btn", "Copy");
        copyBtn.type = "button";
        copyBtn.title = "Copy reply";
        copyBtn.addEventListener("click", async () => {
          try {
            await navigator.clipboard.writeText(cleanCopy);
            copyBtn.textContent = "Copied";
            setTimeout(() => { copyBtn.textContent = "Copy"; }, 1400);
          } catch {
            showToast("Clipboard unavailable.", true);
          }
        });
        rightMeta.appendChild(copyBtn);

        const spkBtn = el("button", "btn btn-subtle btn-xs voice-btn turn-hover-speak", "Speak");
        spkBtn.type = "button";
        spkBtn.title = "Listen to MILO (screened via local voice security)";
        spkBtn.addEventListener("click", () => speakText(cleanCopy));
        turn.appendChild(spkBtn);
      }
      meta.appendChild(rightMeta);
      turn.appendChild(meta);

      const bodyNode = el("div", "turn-body");
      renderRichText(bodyNode, m.content);
      turn.appendChild(bodyNode);

      if (m.metadata && m.metadata.deliverable_preview) {
        const dp = m.metadata.deliverable_preview;
        const pCard = el("div", "deliverable-preview-card");
        const pHead = el("div", "row-between");
        pHead.appendChild(el("strong", "", dp.title || "Deliverable Preview"));
        pHead.appendChild(el("span", `tag ${dp.verified ? "tag-ok" : "tag-warn"}`, dp.verified ? "Verified" : "Draft"));
        pCard.appendChild(pHead);
        const filesList = dp.files || [];
        if (filesList.length) {
          pCard.appendChild(el("div", "subtle-id", filesList.map((f) => f.path).filter(Boolean).join(" · ")));
        }
        if (dp.preview_text) {
          pCard.appendChild(el("pre", "preview-excerpt", dp.preview_text));
        }
        turn.appendChild(pCard);
      }

      if (m.metadata && m.metadata.agent_id && m.metadata.name) {
        const agCard = el("div", "confirm-action-card");
        agCard.appendChild(el("strong", "", `Agent Saved: ${m.metadata.name}`));
        const openAgBtn = el("button", "btn btn-accent btn-sm", "Open Agents & Run");
        openAgBtn.type = "button";
        openAgBtn.addEventListener("click", () => {
          state.activeAgentChatName = m.metadata.name;
          switchView("agents");
          openAgentChat(m.metadata.name);
        });
        agCard.appendChild(openAgBtn);
        turn.appendChild(agCard);
      }

      const inlineDraftId = m.metadata && (m.metadata.draft_id || (m.metadata.reply_draft && m.metadata.reply_draft.draft_id));
      if (inlineDraftId) {
        const dBox = el("div", "confirm-action-card");
        dBox.appendChild(el("strong", "", `Outreach Draft Ready (${inlineDraftId})`));
        const sendDraftBtn = el("button", "btn btn-accent btn-sm", "Approve & Send Draft");
        sendDraftBtn.type = "button";
        sendDraftBtn.addEventListener("click", async () => {
          const cf = await openConfirmModal({ title: "Approve & Send Email", message: `Send email draft ${inlineDraftId} now?`, submitLabel: "Approve & Send" });
          if (!cf || !cf.confirmed) return;
          try {
            const out = await apiFetch(`/api/outreach/drafts/${encodeURIComponent(inlineDraftId)}/approve-send`, { method: "POST", body: JSON.stringify({ confirm: true }) });
            showToast(out.sent ? "Email sent cleanly." : `Draft approved (${out.status}).`);
          } catch (err) { showToast(err.message, true); }
        });
        dBox.appendChild(sendDraftBtn);
        turn.appendChild(dBox);
      }

      if (m.metadata && m.metadata.feature_id) {
        const fid = m.metadata.feature_id;
        const fBox = el("div", "confirm-action-card");
        fBox.appendChild(el("strong", "", `Feature Staged (${fid})`));
        const appF = el("button", "btn btn-accent btn-sm", "Approve Feature Build");
        appF.type = "button";
        appF.addEventListener("click", async () => {
          try {
            await apiFetch(`/api/features/${encodeURIComponent(fid)}/approve`, { method: "POST", body: JSON.stringify({ confirm: true }) });
            showToast(`Feature ${fid} approved.`);
          } catch (err) { showToast(err.message, true); }
        });
        fBox.appendChild(appF);
        turn.appendChild(fBox);
      }

      if (m.metadata && m.metadata.requires_confirmation && m.metadata.suggested_goal) {
        const sg = m.metadata.suggested_goal;
        const box = el("div", "confirm-action-card");
        box.appendChild(el("strong", "", `Confirm action: ${sg.title}`));
        box.appendChild(el("div", "subtle-id", `Scope: ${(sg.allowed_target_files || []).join(", ") || "local workspace"}`));
        const actRow = el("div", "row-gap");
        const cBtn = document.createElement("button");
        cBtn.type = "button";
        cBtn.className = "btn btn-accent btn-sm";
        cBtn.textContent = sg.action_label || "Confirm & Run";
        cBtn.addEventListener("click", () => sendChatMessage(sg.goal_text, true));
        actRow.appendChild(cBtn);
        box.appendChild(actRow);
        turn.appendChild(box);
      }

      if (m.role !== "founder" && m.metadata && Array.isArray(m.metadata.suggested_actions) && m.metadata.suggested_actions.length) {
        const chipRow = el("div", "chat-followup-chips");
        for (const act of m.metadata.suggested_actions.slice(0, 3)) {
          if (!act || !act.label) continue;
          const chip = el("button", "chat-followup-chip", act.label);
          chip.type = "button";
          chip.addEventListener("click", () => {
            if (act.view && VIEW_LABELS[act.view]) {
              switchView(act.view);
            } else if (act.prompt) {
              sendChatMessage(act.prompt, false);
            }
          });
          chipRow.appendChild(chip);
        }
        turn.appendChild(chipRow);
      }

      frag.appendChild(turn);
    }
    return frag;
  }

  function autoGrowTextarea(ta) {
    if (!ta) return;
    ta.style.height = "auto";
    const nextH = Math.min(Math.max(ta.scrollHeight, 36), 168);
    ta.style.height = `${nextH}px`;
  }

  function buildComposerCard(placeholderText) {
    const surface = el("form", "composer-surface chatgpt-composer");

    const attachBar = el("div", `composer-attachments${state.pendingAttachments.length ? "" : " hidden"}`);
    function renderAttachBar() {
      clearNode(attachBar);
      if (!state.pendingAttachments.length) {
        attachBar.classList.add("hidden");
        return;
      }
      attachBar.classList.remove("hidden");
      state.pendingAttachments.forEach((att, idx) => {
        const chip = el("span", "composer-attach-chip");
        chip.appendChild(el("span", "", att.name));
        const rm = el("button", "composer-attach-remove", "×");
        rm.type = "button";
        rm.title = "Remove attachment";
        rm.addEventListener("click", () => {
          state.pendingAttachments.splice(idx, 1);
          renderAttachBar();
          syncSendReady();
        });
        chip.appendChild(rm);
        attachBar.appendChild(chip);
      });
    }
    surface.appendChild(attachBar);

    const mainRow = el("div", "composer-main-row");

    const fileInput = document.createElement("input");
    fileInput.type = "file";
    fileInput.multiple = true;
    fileInput.className = "hidden";
    surface.appendChild(fileInput);

    const plusBtn = document.createElement("button");
    plusBtn.type = "button";
    plusBtn.className = "icon-btn composer-circle-btn composer-plus-btn";
    plusBtn.title = "Attach file";
    plusBtn.setAttribute("aria-label", "Attach file");
    plusBtn.innerHTML = "<svg viewBox='0 0 20 20' width='16' height='16' fill='none'><path d='M10 4.2v11.6M4.2 10h11.6' stroke='currentColor' stroke-width='1.75' stroke-linecap='round'/></svg>";
    plusBtn.addEventListener("click", () => fileInput.click());
    mainRow.appendChild(plusBtn);

    const ta = document.createElement("textarea");
    ta.className = "composer-textarea";
    ta.placeholder = placeholderText || "Ask anything";
    ta.rows = 1;
    ta.value = state.composerDraft || "";

    const sendBtn = document.createElement("button");
    function syncSendReady() {
      const hasContent = Boolean(ta.value.trim() || state.pendingAttachments.length);
      sendBtn.classList.toggle("is-ready", hasContent && !state.aiRequestInFlight);
    }

    fileInput.addEventListener("change", async () => {
      const files = Array.from(fileInput.files || []).slice(0, 3);
      for (const f of files) {
        if (state.pendingAttachments.length >= 3) break;
        if (f.size > 256 * 1024) {
          showToast(`Skipped ${f.name}: larger than 256 KB limit.`, true);
          continue;
        }
        let excerpt = "";
        try {
          if (!f.type || f.type.startsWith("text/") || /\.(txt|md|py|js|ts|json|csv|yaml|yml|log|html|css)$/i.test(f.name)) {
            const txt = await f.text();
            excerpt = txt.slice(0, 3200);
          }
        } catch {
          excerpt = "";
        }
        state.pendingAttachments.push({ name: f.name, size: f.size, excerpt });
      }
      fileInput.value = "";
      renderAttachBar();
      syncSendReady();
      ta.focus();
    });

    ta.addEventListener("pointerdown", () => {
      stopSpeaking(true);
      state.composerListening = true;
      syncLivePresenceMarks();
    });
    ta.addEventListener("focus", () => {
      stopSpeaking(true);
      state.composerListening = true;
      syncLivePresenceMarks();
    });
    ta.addEventListener("blur", () => {
      if (!ta.value.trim()) {
        state.composerListening = false;
        syncLivePresenceMarks();
      }
    });
    ta.addEventListener("input", () => {
      state.composerDraft = ta.value;
      state.composerListening = true;
      autoGrowTextarea(ta);
      syncSendReady();
      syncLivePresenceMarks();
    });
    ta.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        surface.requestSubmit();
      }
    });
    mainRow.appendChild(ta);

    const sendRow = el("div", "composer-actions-inline");
    const depthMeta = {
      auto: { label: "Auto", title: "Response depth: Auto (fast for quick chat, deeper for planning/strategy) — click to switch" },
      instant: { label: "Fast", title: "Response depth: Fast (instant lightweight answers) — click to switch" },
      deep: { label: "Deep", title: "Response depth: Deep Think (thorough reasoning) — click to switch" },
    };
    const depthOrder = ["auto", "instant", "deep"];
    const curDepth = depthMeta[state.reasoningMode] || depthMeta.auto;
    const depthBtn = el("button", `btn btn-subtle btn-xs composer-depth-btn${state.reasoningMode === "deep" ? " is-deep" : ""}`, curDepth.label);
    depthBtn.type = "button";
    depthBtn.title = curDepth.title;
    depthBtn.addEventListener("click", () => {
      const idx = (depthOrder.indexOf(state.reasoningMode) + 1) % depthOrder.length;
      state.reasoningMode = depthOrder[idx];
      try { localStorage.setItem("milo_reasoning_mode", state.reasoningMode); } catch {}
      const info = depthMeta[state.reasoningMode];
      depthBtn.textContent = info.label;
      depthBtn.title = info.title;
      depthBtn.classList.toggle("is-deep", state.reasoningMode === "deep");
    });
    sendRow.appendChild(depthBtn);

    const stopVoiceBtn = el("button", "btn btn-subtle btn-xs voice-stop-btn", "Stop");
    stopVoiceBtn.type = "button";
    stopVoiceBtn.style.display = state.isSpeaking ? "inline-flex" : "none";
    stopVoiceBtn.addEventListener("click", () => stopSpeaking(true));
    sendRow.appendChild(stopVoiceBtn);

    const micBtn = document.createElement("button");
    micBtn.type = "button";
    micBtn.className = `icon-btn composer-circle-btn voice-mic-btn${state.micListening ? " active" : ""}`;
    micBtn.title = "Voice input";
    micBtn.setAttribute("aria-label", "Voice input");
    micBtn.innerHTML = "<svg viewBox='0 0 20 20' width='16' height='16' fill='none'><rect x='7.5' y='3' width='5' height='8.5' rx='2.5' stroke='currentColor' stroke-width='1.5'/><path d='M5 10.5a5 5 0 0 0 10 0M10 15.5V18' stroke='currentColor' stroke-width='1.5' stroke-linecap='round'/></svg>";
    micBtn.addEventListener("click", () => startMicInput(ta));
    sendRow.appendChild(micBtn);

    if (state.aiRequestInFlight) {
      sendBtn.type = "button";
      sendBtn.className = "composer-send-circle is-ready";
      sendBtn.disabled = false;
      sendBtn.title = "Cancel request";
      sendBtn.setAttribute("aria-label", "Cancel request");
      sendBtn.innerHTML = "<svg viewBox='0 0 20 20' width='14' height='14' fill='currentColor'><rect x='5' y='5' width='10' height='10' rx='2'/></svg>";
      sendBtn.addEventListener("click", () => {
        if (state.chatAbortController) state.chatAbortController.abort();
      });
    } else {
      sendBtn.type = "submit";
      sendBtn.className = "composer-send-circle";
      sendBtn.disabled = false;
      sendBtn.title = "Send";
      sendBtn.setAttribute("aria-label", "Send");
      sendBtn.innerHTML = "<svg viewBox='0 0 20 20' width='16' height='16' fill='none'><path d='M10 15V5M10 5l-4.2 4.2M10 5l4.2 4.2' stroke='currentColor' stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round'/></svg>";
    }
    sendRow.appendChild(sendBtn);
    mainRow.appendChild(sendRow);
    surface.appendChild(mainRow);

    const hint = el(
      "div",
      `composer-hint${state.dictationReviewReady ? "" : " hidden"}`,
      "Dictated text ready — press Enter to send."
    );
    surface.appendChild(hint);

    renderAttachBar();
    requestAnimationFrame(() => {
      autoGrowTextarea(ta);
      syncSendReady();
    });

    surface.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (state.aiRequestInFlight) return;
      let val = ta.value.trim();
      if (!val && state.pendingAttachments.length) {
        val = `Please inspect attached file(s): ${state.pendingAttachments.map((a) => a.name).join(", ")}`;
      }
      if (!val) return;
      if (state.pendingAttachments.length) {
        const blocks = state.pendingAttachments.map((a) =>
          a.excerpt ? `[Attached file: ${a.name}]\n${a.excerpt}` : `[Attached file: ${a.name} (${a.size} bytes)]`
        );
        const combined = `${val}\n\n${blocks.join("\n\n")}`;
        if (combined.length > 15500) {
          showToast("Combined message + attachments exceeds 15,500 chars; trim text or remove a file.", true);
          return;
        }
        val = combined;
      }
      ta.value = "";
      ta.style.height = "auto";
      state.composerDraft = "";
      state.pendingAttachments = [];
      state.dictationReviewReady = false;
      state.composerListening = false;
      await sendChatMessage(val, false);
    });
    return surface;
  }

  /* 1. CHAT (PURE CHATGPT CLEAN HERO — NO BOTTOM NOISE) */
  function renderChat() {
    const pane = document.getElementById("view-chat");
    clearNode(pane);

    const activeThread = (state.threads || []).find((t) => t.thread_id === state.activeThreadId);
    if (state.activeView === "chat") {
      document.getElementById("header-crumb").textContent =
        (activeThread && activeThread.title) || "New conversation";
    }

    if (activeThread && (state.projects || []).length) {
      const pRow = el("div", "row-between");
      pRow.style.marginBottom = "8px";
      const pSel = document.createElement("select");
      pSel.className = "select";
      pSel.title = "Assign chat to project";
      const optNone = document.createElement("option");
      optNone.value = "";
      optNone.textContent = "Project: None";
      pSel.appendChild(optNone);
      for (const p of state.projects) {
        const opt = document.createElement("option");
        opt.value = p.project_id;
        opt.textContent = `Project: ${p.name}`;
        if (activeThread.project_id === p.project_id) opt.selected = true;
        pSel.appendChild(opt);
      }
      pSel.addEventListener("change", async () => {
        try {
          await apiFetch(`/api/chat/threads/${encodeURIComponent(activeThread.thread_id)}/project`, {
            method: "POST",
            body: JSON.stringify({ project_id: pSel.value || null }),
          });
          await loadChat();
          showToast("Chat project updated.");
        } catch (err) { showToast(err.message, true); }
      });
      pRow.appendChild(el("span", "subtle-id", ""));
      pRow.appendChild(pSel);
      pane.appendChild(pRow);
    }

    const msgs = state.chatMessages || [];
    if (!msgs.length) {
      const welcome = el("div", "chat-welcome minimal-hero centered-chatgpt");
      welcome.appendChild(el("h1", "hero-greeting", greetingForHour()));
      welcome.appendChild(buildComposerCard("Ask anything"));
      pane.appendChild(welcome);
      return;
    }

    const stream = el("div", "thread-list full-height");
    stream.appendChild(buildConversationNodes(msgs));
    if (state.aiRequestInFlight) {
      if (state.streamingAssistantText) {
        const stTurn = el("div", "turn turn-milo turn-streaming");
        const stMeta = el("div", "turn-meta");
        stMeta.appendChild(el("span", "turn-sender", "MILO"));
        stMeta.appendChild(el("span", "turn-status-pill working", state.streamingPhaseLabel || "Responding..."));
        stTurn.appendChild(stMeta);
        const stBody = el("div", "turn-body");
        renderRichText(stBody, state.streamingAssistantText);
        stBody.appendChild(el("span", "chat-streaming-cursor", ""));
        stTurn.appendChild(stBody);
        stream.appendChild(stTurn);
      } else {
        const banner = el("div", "milo-thinking-banner");
        banner.setAttribute("role", "status");
        banner.appendChild(el("span", "milo-thinking-orb"));
        const msgLabel = state.streamingPhaseLabel
          || (state.processingKind === "generating"
            ? "Creating..."
            : state.processingKind === "working"
            ? "Working on it..."
            : state.reasoningMode === "deep"
            ? "Thinking deeply..."
            : "Understanding your request...");
        banner.appendChild(el("span", "", msgLabel));
        const dots = el("span", "milo-thinking-dots");
        dots.appendChild(document.createElement("span"));
        dots.appendChild(document.createElement("span"));
        dots.appendChild(document.createElement("span"));
        banner.appendChild(dots);
        stream.appendChild(banner);
      }
    }
    pane.appendChild(stream);

    const dock = el("div", "composer-dock");
    dock.appendChild(buildComposerCard("Reply to MILO..."));
    pane.appendChild(dock);

    const stage = document.getElementById("stage-scroll");
    if (stage) {
      const nearBottom = stage.scrollHeight - stage.scrollTop - stage.clientHeight < 140;
      if (state.forceScrollBottom || nearBottom) {
        state.forceScrollBottom = false;
        requestAnimationFrame(() => {
          if (window.innerWidth <= 820) {
            dock.scrollIntoView({ behavior: "smooth", block: "end" });
          } else {
            stage.scrollTop = stage.scrollHeight;
          }
        });
      }
    }
  }

  async function startNewConversation() {
    try {
      const emptyExisting = (state.threads || []).find(
        (t) =>
          t.lane === "personal" &&
          Number(t.message_count || 0) === 0 &&
          /^New conversation$/i.test(String(t.title || "").trim())
      );
      if ((state.chatMessages || []).length === 0 && state.activeThreadId) {
        await switchView("chat");
        document.querySelector("textarea.composer-textarea")?.focus();
        return;
      }
      if (emptyExisting) {
        state.activeThreadId = emptyExisting.thread_id;
        state.chatMessages = [];
        state.composerDraft = "";
        state.dictationReviewReady = false;
        await loadChat();
        await switchView("chat");
        document.querySelector("textarea.composer-textarea")?.focus();
        return;
      }
      const created = await apiFetch("/api/chat/threads", {
        method: "POST",
        body: JSON.stringify({ title: "New conversation", lane: "personal", project_id: state.activeProjectId || null }),
      });
      state.activeThreadId = created.active_thread_id || created.thread?.thread_id;
      state.chatMessages = [];
      state.composerDraft = "";
      state.dictationReviewReady = false;
      await loadChat();
      await switchView("chat");
      document.querySelector("textarea.composer-textarea")?.focus();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function sendChatMessage(text, confirmGoalSubmit) {
    if (state.aiRequestInFlight) return;
    await stopSpeaking(true);
    const aiRequested = Boolean(state.allowAi);
    const lowText = String(text || "").toLowerCase();
    state.processingKind = /\b(assemble|short|poster|image|pdf|screenshot|build|site)\b/.test(lowText)
      ? "generating"
      : /\b(audit|backtest|heartbeat|find|outreach|trading|agent|laptop)\b/.test(lowText)
      ? "working"
      : "thinking";
    document.body.classList.remove("milo-state-thinking", "milo-state-generating", "milo-state-working");
    document.body.classList.add(`milo-state-${state.processingKind}`);
    state.aiRequestInFlight = true;
    state.streamingAssistantText = "";
    state.streamingPhaseLabel = state.reasoningMode === "deep" ? "Thinking deeply..." : "";
    state.forceScrollBottom = true;
    state.chatAbortController = new AbortController();
    // Show user message immediately for responsive Astra-like chat flow
    state.chatMessages = [...(state.chatMessages || []), {
      message_id: `optimistic-${Date.now()}`,
      role: "founder",
      content: text,
      created_at: new Date().toISOString(),
      mode: "user_input",
      metadata: {},
    }];
    syncLivePresenceMarks();
    if (state.activeView === "chat") renderChat();
    try {
      const headers = { "Content-Type": "application/json" };
      if (state.csrfToken) headers["X-MILO-Token"] = state.csrfToken;
      const resp = await fetch("/api/chat/stream", {
        method: "POST",
        credentials: "same-origin",
        signal: state.chatAbortController.signal,
        headers,
        body: JSON.stringify({
          text,
          confirm_goal_submit: confirmGoalSubmit,
          allow_ai: aiRequested,
          thread_id: state.activeThreadId,
          lane: "personal",
          reasoning_mode: state.reasoningMode || "auto",
        }),
      });
      if (resp.status === 401) {
        document.getElementById("unlock-overlay").classList.remove("hidden");
        throw new Error("Session authentication required.");
      }
      if (!resp.ok) {
        const errData = await resp.json().catch(() => ({}));
        throw new Error(errData.detail || `Chat error (${resp.status})`);
      }

      let res = null;
      if (resp.body && typeof resp.body.getReader === "function") {
        const reader = resp.body.getReader();
        const dec = new TextDecoder();
        let buf = "";
        let lastRenderAt = 0;
        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          buf += dec.decode(value, { stream: true });
          const frames = buf.split("\n\n");
          buf = frames.pop() || "";
          for (const frame of frames) {
            if (!frame.trim()) continue;
            let evName = "message";
            const dataLines = [];
            for (const ln of frame.split("\n")) {
              if (ln.startsWith("event:")) evName = ln.slice(6).trim();
              else if (ln.startsWith("data:")) dataLines.push(ln.slice(5).trim());
            }
            if (!dataLines.length) continue;
            let payload = {};
            try { payload = JSON.parse(dataLines.join("\n")); } catch { continue; }
            if (evName === "status") {
              if (payload.label) state.streamingPhaseLabel = payload.label;
              if (state.activeView === "chat") renderChat();
            } else if (evName === "token") {
              state.streamingAssistantText += String(payload.delta || "");
              const now = performance.now();
              if (now - lastRenderAt > 60) {
                lastRenderAt = now;
                state.forceScrollBottom = true;
                if (state.activeView === "chat") renderChat();
              }
            } else if (evName === "error") {
              throw new Error(payload.detail || "Chat error");
            } else if (evName === "done") {
              res = payload;
            }
          }
        }
      } else {
        res = await resp.json();
      }
      if (!res) res = {};
      if (res.thread_id) state.activeThreadId = res.thread_id;
      if (res.assistant_message && res.assistant_message.metadata && res.assistant_message.metadata.ui_theme) {
        applyOnePieceTheme(res.assistant_message.metadata.ui_theme);
      }
      state.streamingAssistantText = "";
      state.streamingPhaseLabel = "";
      state.forceScrollBottom = true;
      await loadChat();
      if (confirmGoalSubmit) {
        triggerCompletionPulse();
        showToast("Action confirmed.");
        await refreshActiveAndOverview();
      }
      if (state.autoSpeak && Array.isArray(state.chatMessages) && state.chatMessages.length) {
        const last = state.chatMessages[state.chatMessages.length - 1];
        if (last && last.role !== "founder" && last.message_id !== state.lastSpokenMessageId) {
          state.lastSpokenMessageId = last.message_id;
          speakText(last.content);
        }
      }
    } catch (err) {
      state.streamingAssistantText = "";
      state.streamingPhaseLabel = "";
      if (err && err.name === "AbortError") {
        showToast("Request cancelled.");
      } else {
        if (!state.composerDraft) state.composerDraft = text;
        showToast(err.message, true);
      }
    } finally {
      state.chatAbortController = null;
      state.aiRequestInFlight = false;
      state.streamingAssistantText = "";
      state.streamingPhaseLabel = "";
      state.processingKind = "idle";
      document.body.classList.remove("milo-state-thinking", "milo-state-generating", "milo-state-working");
      syncLivePresenceMarks();
      if (state.activeView === "chat") renderChat();
    }
  }

  /* 2. MY DAY (TASKS, REMINDERS, DAILY SCHEDULE & MEMORY) */
  function renderDay() {
    const pane = document.getElementById("view-day");
    clearNode(pane);
    const d = state.dayData;
    if (!d) {
      pane.appendChild(el("div", "surface", "Loading My Day..."));
      return;
    }

    const head = el("div", "surface-head");
    head.appendChild(el("h1", "section-heading", "My Day"));
    head.appendChild(
      el("span", "tag tag-accent", `${d.counts?.tasks || 0} tasks · ${d.counts?.reminders || 0} reminders`)
    );
    pane.appendChild(head);

    // Quick Add Task / Reminder
    const addSurf = el("div", "surface");
    addSurf.appendChild(el("h2", "surface-title", "Quick Add"));
    const form = el("form", "day-quick-add");
    const kindSel = document.createElement("select");
    kindSel.className = "select";
    for (const [val, lbl] of [
      ["task", "Task"],
      ["reminder", "Reminder"],
    ]) {
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = lbl;
      kindSel.appendChild(opt);
    }
    const titleIn = document.createElement("input");
    titleIn.className = "input";
    titleIn.type = "text";
    titleIn.placeholder = "e.g. Call supplier tomorrow at 11am";
    titleIn.required = true;
    const addBtn = el("button", "btn btn-accent btn-sm", "Save");
    addBtn.type = "submit";
    form.appendChild(kindSel);
    form.appendChild(titleIn);
    form.appendChild(addBtn);
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const val = titleIn.value.trim();
      if (!val) return;
      titleIn.value = "";
      try {
        const endpoint = kindSel.value === "reminder" ? "/api/companion/reminders" : "/api/companion/tasks";
        const res = await apiFetch(endpoint, {
          method: "POST",
          body: JSON.stringify({ title: val }),
        });
        state.dayData = res.day;
        showToast(kindSel.value === "reminder" ? "Reminder saved." : "Task added.");
        renderDay();
        updateHeaderAndBadges(state.overview);
      } catch (err) {
        showToast(err.message, true);
      }
    });
    addSurf.appendChild(form);
    pane.appendChild(addSurf);

    const grid = el("div", "two-col-grid");

    const tasksCard = el("div", "surface");
    tasksCard.appendChild(el("h2", "surface-title", "Personal Tasks"));
    const tasks = d.tasks || [];
    if (!tasks.length) {
      tasksCard.appendChild(el("p", "muted-copy", "No active personal tasks saved right now."));
    } else {
      for (const t of tasks) {
        const row = el("div", "row-item");
        const top = el("div", "row-between nowrap");
        const info = el("div", "stack-gap");
        info.appendChild(el("strong", "", t.title));
        info.appendChild(el("div", "subtle-id", `Due ${t.due_label}`));
        top.appendChild(info);
        const doneBtn = el("button", "btn btn-subtle btn-sm", "Done");
        doneBtn.type = "button";
        doneBtn.addEventListener("click", async () => {
          try {
            const res = await apiFetch(`/api/companion/tasks/${encodeURIComponent(t.id)}/complete`, { method: "POST" });
            state.dayData = res.day;
            showToast("Task marked done.");
            renderDay();
            updateHeaderAndBadges(state.overview);
          } catch (err) {
            showToast(err.message, true);
          }
        });
        const editBtn = el("button", "btn btn-subtle btn-xs", "Edit");
        editBtn.type = "button";
        editBtn.addEventListener("click", async () => {
          const r = await openConfirmModal({ title: "Edit Task", message: `New title for "${t.title}":`, requireNotes: true, submitLabel: "Save" });
          if (!r || !r.notes) return;
          try {
            const res = await apiFetch(`/api/companion/tasks/${encodeURIComponent(t.id)}`, {
              method: "PATCH",
              body: JSON.stringify({ title: r.notes }),
            });
            state.dayData = res.day;
            showToast("Task updated.");
            renderDay();
          } catch (err) { showToast(err.message, true); }
        });
        const delBtn = el("button", "btn btn-danger btn-xs", "×");
        delBtn.type = "button";
        delBtn.title = "Delete task";
        delBtn.addEventListener("click", async () => {
          const r = await openConfirmModal({ title: "Delete Task", message: `Delete "${t.title}"?`, submitLabel: "Delete", danger: true });
          if (!r || !r.confirmed) return;
          try {
            const res = await apiFetch(`/api/companion/tasks/${encodeURIComponent(t.id)}`, { method: "DELETE" });
            state.dayData = res.day;
            showToast("Task deleted.");
            renderDay();
            updateHeaderAndBadges(state.overview);
          } catch (err) { showToast(err.message, true); }
        });
        const actGroup = el("div", "row-gap");
        actGroup.appendChild(editBtn);
        actGroup.appendChild(doneBtn);
        actGroup.appendChild(delBtn);
        top.appendChild(actGroup);
        row.appendChild(top);
        tasksCard.appendChild(row);
      }
    }
    grid.appendChild(tasksCard);

    const remCard = el("div", "surface");
    remCard.appendChild(el("h2", "surface-title", "Reminders"));
    const rems = d.reminders || [];
    if (!rems.length) {
      remCard.appendChild(el("p", "muted-copy", "No active reminders set."));
    } else {
      for (const r of rems) {
        const row = el("div", "row-item");
        const rTop = el("div", "row-between nowrap");
        const rInfo = el("div", "stack-gap");
        rInfo.appendChild(el("strong", "", r.title));
        rInfo.appendChild(el("div", "subtle-id", `Due ${r.due_label}`));
        rTop.appendChild(rInfo);
        const rActs = el("div", "row-gap");
        const rDone = el("button", "btn btn-subtle btn-xs", "Done");
        rDone.type = "button";
        rDone.addEventListener("click", async () => {
          try {
            const out = await apiFetch(`/api/companion/reminders/${encodeURIComponent(r.id)}/complete`, { method: "POST" });
            state.dayData = out.day;
            showToast("Reminder completed.");
            renderDay();
            updateHeaderAndBadges(state.overview);
          } catch (err) { showToast(err.message, true); }
        });
        const rDel = el("button", "btn btn-danger btn-xs", "×");
        rDel.type = "button";
        rDel.title = "Delete reminder";
        rDel.addEventListener("click", async () => {
          try {
            const out = await apiFetch(`/api/companion/reminders/${encodeURIComponent(r.id)}`, { method: "DELETE" });
            state.dayData = out.day;
            showToast("Reminder removed.");
            renderDay();
            updateHeaderAndBadges(state.overview);
          } catch (err) { showToast(err.message, true); }
        });
        rActs.appendChild(rDone);
        rActs.appendChild(rDel);
        rTop.appendChild(rActs);
        row.appendChild(rTop);
        remCard.appendChild(row);
      }
    }
    grid.appendChild(remCard);
    pane.appendChild(grid);

    const schedCard = el("div", "surface");
    schedCard.appendChild(el("h2", "surface-title", "Suggested Daily Blocks"));
    const blocks = d.schedule_blocks || [];
    if (!blocks.length) {
      schedCard.appendChild(el("p", "muted-copy", "Your day is open right now — add tasks or reminders above to organize blocks."));
    } else {
      for (const b of blocks) {
        const row = el("div", "row-item");
        const top = el("div", "row-between nowrap");
        top.appendChild(el("strong", "", b.title || b.task_id));
        if (b.category) top.appendChild(el("span", "tag", String(b.category).replace(/_/g, " ").toLowerCase()));
        row.appendChild(top);
        row.appendChild(el("div", "subtle-id", b.time_range || `${b.start_time || ""} – ${b.end_time || ""}`));
        schedCard.appendChild(row);
      }
    }
    pane.appendChild(schedCard);

    const memCard = el("div", "surface");
    memCard.appendChild(el("h2", "surface-title", "Remembered Preferences"));
    const prefs = d.preferences || [];
    if (!prefs.length) {
      memCard.appendChild(el("p", "muted-copy", "Tell MILO in chat (e.g. \"my preference is ...\") to personalize replies."));
    } else {
      for (const p of prefs) {
        memCard.appendChild(el("div", "row-item", p));
      }
    }
    pane.appendChild(memCard);
  }

  /* 3. BUSINESS (EXECUTIVE SNAPSHOT & DELIVERABLE PREVIEWS) */
  function renderBusiness() {
    const pane = document.getElementById("view-business");
    clearNode(pane);
    const biz = state.businessData;
    if (!biz) {
      pane.appendChild(el("div", "surface", "Loading Business overview..."));
      return;
    }

    const head = el("div", "surface-head");
    head.appendChild(el("h1", "section-heading", "Business"));
    const headBtns = el("div", "row-gap");
    const genBriefBtn = el("button", "btn btn-subtle btn-sm", "New Briefing");
    genBriefBtn.type = "button";
    genBriefBtn.addEventListener("click", async () => {
      try {
        await apiFetch("/api/briefings/generate", { method: "POST" });
        await loadBusiness();
        showToast("Fresh business briefing generated.");
      } catch (err) { showToast(err.message, true); }
    });
    const askBtn = el("button", "btn btn-subtle btn-sm", "Discuss in Chat");
    askBtn.type = "button";
    askBtn.addEventListener("click", async () => {
      await switchView("chat");
      sendChatMessage("Show my business snapshot", false);
    });
    headBtns.appendChild(genBriefBtn);
    headBtns.appendChild(askBtn);
    head.appendChild(headBtns);
    pane.appendChild(head);

    const snapSurf = el("div", "surface");
    snapSurf.appendChild(el("h2", "surface-title", "Executive Summary"));
    const nar = el("div", "turn-body");
    renderRichText(nar, biz.narrative || "No local business records stored yet.");
    snapSurf.appendChild(nar);
    pane.appendChild(snapSurf);

    // Client Outreach & Leads Workspace
    const outCard = el("div", "surface stack-gap");
    const outHead = el("div", "surface-head");
    const outData = state.outreachData || biz.outreach || {};
    outHead.appendChild(el("h2", "surface-title", "Client Outreach & Leads"));
    outHead.appendChild(
      el("span", "pill", `${outData.leads_count || 0} leads · ${outData.pending_drafts_count || 0} drafts · ${outData.shortlisted_count || 0} warm`)
    );
    outCard.appendChild(outHead);

    const discForm = el("form", "quick-add-row");
    const nicheIn = document.createElement("input");
    nicheIn.className = "input";
    nicheIn.placeholder = "Niche (e.g. dental clinic, ecommerce)";
    nicheIn.required = true;
    const regIn = document.createElement("input");
    regIn.className = "input";
    regIn.placeholder = "Region (e.g. Jaipur, global)";
    const discBtn = el("button", "btn btn-accent btn-sm", "Find Clients");
    discBtn.type = "submit";
    const pollInboxBtn = el("button", "btn btn-subtle btn-sm", "Poll Inbox");
    pollInboxBtn.type = "button";
    pollInboxBtn.addEventListener("click", async () => {
      try {
        const res = await apiFetch("/api/outreach/poll-inbox", { method: "POST" });
        await loadBusiness();
        showToast(res.status === "AWAITING_IMAP_CONFIG" ? "Set MILO_IMAP_HOST/USER/PASS to poll live email." : `Polled ${res.unseen_count || 0} emails.`);
      } catch (err) { showToast(err.message, true); }
    });
    discForm.appendChild(nicheIn);
    discForm.appendChild(regIn);
    discForm.appendChild(discBtn);
    discForm.appendChild(pollInboxBtn);
    discForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      discBtn.disabled = true;
      discBtn.textContent = "Searching...";
      try {
        const out = await apiFetch("/api/outreach/discover", {
          method: "POST",
          body: JSON.stringify({ niche: nicheIn.value.trim(), region: regIn.value.trim() || "local", scope: "local", limit: 5 }),
        });
        nicheIn.value = "";
        await loadBusiness();
        showToast(`Found ${out.discovered_count || 0} prospects (${out.emails_found_count || 0} emails).`);
      } catch (err) {
        showToast(err.message, true);
      } finally {
        discBtn.disabled = false;
        discBtn.textContent = "Find Clients";
      }
    });
    outCard.appendChild(discForm);

    const mailCfg = outData.mail_config || {};
    const mailForm = el("form", "quick-add-row");
    const mailStatus = el(
      "span",
      `tag ${mailCfg.configured ? "tag-ok" : "tag-warn"}`,
      mailCfg.configured ? `Gmail Ready (${mailCfg.email})` : "Gmail Auto-Send Setup"
    );
    const gmUserIn = document.createElement("input");
    gmUserIn.className = "input";
    gmUserIn.type = "email";
    gmUserIn.placeholder = mailCfg.email || "Your Gmail (e.g. you@gmail.com)";
    if (mailCfg.email) gmUserIn.value = mailCfg.email;
    const gmPassIn = document.createElement("input");
    gmPassIn.className = "input";
    gmPassIn.type = "password";
    gmPassIn.placeholder = mailCfg.configured ? "Update App Password (DPAPI)" : "16-char Gmail App Password";
    gmPassIn.required = true;
    const gmSaveBtn = el("button", "btn btn-subtle btn-sm", "Save Gmail");
    gmSaveBtn.type = "submit";
    mailForm.appendChild(mailStatus);
    mailForm.appendChild(gmUserIn);
    mailForm.appendChild(gmPassIn);
    mailForm.appendChild(gmSaveBtn);
    mailForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await apiFetch("/api/outreach/mail-config", {
          method: "POST",
          body: JSON.stringify({ email_address: gmUserIn.value.trim(), app_password: gmPassIn.value.trim() }),
        });
        gmPassIn.value = "";
        await loadBusiness();
        showToast(`Gmail connected (${res.email}) — stored encrypted via Windows DPAPI.`);
      } catch (err) {
        showToast(err.message, true);
      }
    });
    outCard.appendChild(mailForm);

    const drafts = (outData.pending_drafts || []).slice(0, 6);
    for (const dr of drafts) {
      const drRow = el("div", "row-item");
      const drTop = el("div", "row-between");
      const drLeft = el("div", "stack-gap");
      drLeft.appendChild(el("strong", "", `${dr.subject || dr.draft_id}`));
      drLeft.appendChild(el("div", "subtle-id", `To: ${dr.to_email} · ${dr.status}`));
      drTop.appendChild(drLeft);
      const approveSendBtn = el("button", "btn btn-accent btn-xs", "Approve & Send");
      approveSendBtn.type = "button";
      approveSendBtn.addEventListener("click", async () => {
        const cf = await openConfirmModal({ title: "Approve & Send Email", message: `Send to ${dr.to_email}: "${dr.subject}"?`, submitLabel: "Approve & Send" });
        if (!cf || !cf.confirmed) return;
        try {
          const res = await apiFetch(`/api/outreach/drafts/${encodeURIComponent(dr.draft_id)}/approve-send`, { method: "POST", body: JSON.stringify({ confirm: true }) });
          await loadBusiness();
          showToast(res.sent ? "Email sent!" : `Saved: ${res.status}`);
        } catch (err) { showToast(err.message, true); }
      });
      drTop.appendChild(approveSendBtn);
      drRow.appendChild(drTop);
      outCard.appendChild(drRow);
    }
    pane.appendChild(outCard);

    // Feature Requests Queue
    const featList = (biz.features && biz.features.features) || [];
    if (featList.length) {
      const fCard = el("div", "surface stack-gap");
      fCard.appendChild(el("h2", "surface-title", `Feature Proposals (${featList.filter((f) => !f.founder_approved).length} pending)`));
      for (const ft of featList.slice(-5).reverse()) {
        const fRow = el("div", "row-item");
        const fTop = el("div", "row-between");
        const fInfo = el("div", "stack-gap");
        fInfo.appendChild(el("strong", "", ft.title || ft.feature_id));
        fInfo.appendChild(el("div", "subtle-id", `${ft.status} · requested by ${ft.requested_by || "founder"}`));
        fTop.appendChild(fInfo);
        if (!ft.founder_approved) {
          const apF = el("button", "btn btn-accent btn-xs", "Approve");
          apF.type = "button";
          apF.addEventListener("click", async () => {
            try {
              await apiFetch(`/api/features/${encodeURIComponent(ft.feature_id)}/approve`, { method: "POST", body: JSON.stringify({ confirm: true }) });
              await loadBusiness();
              showToast(`Approved feature ${ft.feature_id}.`);
            } catch (err) { showToast(err.message, true); }
          });
          fTop.appendChild(apF);
        }
        fRow.appendChild(fTop);
        fCard.appendChild(fRow);
      }
      pane.appendChild(fCard);
    }

    const sites = biz.sites || [];
    if (sites.length) {
      const idx = Math.min(state.selectedSiteIndex || 0, sites.length - 1);
      const ls = sites[idx];
      const previewSurf = el("div", "surface stack-gap");
      const sh = el("div", "surface-head");
      sh.appendChild(el("h2", "surface-title", `Deliverable Preview · ${ls.brand_name}`));
      const sBtns = el("div", "row-gap");
      const prevSrvBtn = el("button", "btn btn-subtle btn-sm", "Start Preview Server");
      prevSrvBtn.type = "button";
      prevSrvBtn.addEventListener("click", async () => {
        try {
          const res = await apiFetch(`/api/sites/${encodeURIComponent(ls.site_id)}/preview`, { method: "POST" });
          await loadBusiness();
          showToast(`Preview active at ${res.preview_url}`);
        } catch (err) { showToast(err.message, true); }
      });
      sBtns.appendChild(prevSrvBtn);
      if (ls.preview_url) {
        const a = el("a", "btn btn-accent btn-sm", "Open Local Preview");
        a.href = ls.preview_url;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        sBtns.appendChild(a);
      }
      sh.appendChild(sBtns);
      previewSurf.appendChild(sh);

      if (sites.length > 1) {
        const siteTabs = el("div", "row-gap");
        sites.forEach((sObj, sIdx) => {
          const sb = el("button", `btn btn-xs ${sIdx === idx ? "btn-accent" : "btn-subtle"}`, sObj.brand_name || sObj.site_id);
          sb.type = "button";
          sb.addEventListener("click", () => {
            state.selectedSiteIndex = sIdx;
            renderBusiness();
          });
          siteTabs.appendChild(sb);
        });
        previewSurf.appendChild(siteTabs);
      }

      const viewports = [
        { id: "desktop", label: "Desktop" },
        { id: "tablet", label: "Tablet" },
        { id: "mobile", label: "Mobile" },
      ];
      const shotWrap = el("div", "screenshot-preview-box");
      const shotNav = el("div", "screenshot-nav-bar");
      const tabGroup = el("div", "screenshot-tab-group");
      const shotImg = document.createElement("img");
      shotImg.className = "screenshot-display-img";
      shotImg.alt = `${ls.brand_name} preview`;
      function selectVp(vpId) {
        tabGroup.querySelectorAll(".screenshot-tab-btn").forEach((b) => b.classList.remove("active"));
        const btn = tabGroup.querySelector(`[data-vp="${vpId}"]`);
        if (btn) btn.classList.add("active");
        shotImg.src = `/api/sites/${ls.site_id}/screenshots/screenshot_${vpId}.png`;
      }
      viewports.forEach((vp, i) => {
        const btn = el("button", `screenshot-tab-btn${i === 0 ? " active" : ""}`, vp.label);
        btn.type = "button";
        btn.setAttribute("data-vp", vp.id);
        btn.addEventListener("click", () => selectVp(vp.id));
        tabGroup.appendChild(btn);
      });
      shotNav.appendChild(tabGroup);
      shotWrap.appendChild(shotNav);
      const area = el("div", "screenshot-display-area");
      area.appendChild(shotImg);
      shotWrap.appendChild(area);
      previewSurf.appendChild(shotWrap);
      selectVp("desktop");
      pane.appendChild(previewSurf);
    }

    const briefings = biz.briefings || [];
    if (briefings.length) {
      const bCard = el("div", "surface");
      bCard.appendChild(el("h2", "surface-title", "Recent Briefings"));
      for (const b of briefings.slice(0, 3)) {
        const row = el("div", "row-item");
        row.appendChild(el("strong", "", b.title || b.briefing_id || "Briefing"));
        row.appendChild(el("div", "muted-copy", (b.narrative || "").slice(0, 220)));
        bCard.appendChild(row);
      }
      pane.appendChild(bCard);
    }
  }

  /* 4. ACTIVITY & FOUNDER APPROVALS */
  function buildProposalCard(p) {
    const card = el("div", "surface");
    const top = el("div", "row-between nowrap");
    const left = el("div", "stack-gap");
    left.appendChild(el("strong", "", p.title || p.proposal_id));
    left.appendChild(
      el("div", "muted-copy", `Scope: ${(p.target_files || []).join(", ") || "read-only"} · ${formatTime(p.created_at)}`)
    );
    top.appendChild(left);
    top.appendChild(el("span", tagClassForState(p.status), formatFriendlyState(p.status)));
    card.appendChild(top);

    if (p.description) card.appendChild(el("p", "muted-copy", p.description));

    const act = el("div", "row-gap");
    const prevBtn = el("button", "btn btn-subtle btn-sm", "Inspect Details");
    prevBtn.type = "button";
    prevBtn.addEventListener("click", () => openProposalDrawer(p));
    act.appendChild(prevBtn);

    if (p.status === "AWAITING_APPROVAL") {
      const appB = el("button", "btn btn-accent btn-sm", "Approve");
      appB.type = "button";
      appB.addEventListener("click", () => handleProposalDecision(p, "approve"));
      const rejB = el("button", "btn btn-danger btn-sm", "Reject");
      rejB.type = "button";
      rejB.addEventListener("click", () => handleProposalDecision(p, "reject"));
      act.appendChild(appB);
      act.appendChild(rejB);
    }
    card.appendChild(act);
    return card;
  }

  function renderActivity() {
    const pane = document.getElementById("view-activity");
    clearNode(pane);

    const apData = state.approvals;
    const notifData = state.notifications;
    if (!apData && !notifData) {
      pane.appendChild(el("div", "surface", "Loading Activity..."));
      return;
    }

    pane.appendChild(el("h1", "section-heading", "Activity & Decisions"));

    // Actionable Founder Approvals first
    const gates = (apData?.subtask_gates || []).filter((g) => !g.is_historical_demo && g.state === "AWAITING_APPROVAL");
    const props = (apData?.proposals || []).filter((p) => !p.is_historical_demo && p.status === "AWAITING_APPROVAL");

    const decSec = el("div", "stack-gap");
    decSec.appendChild(el("h2", "editorial-label", "Needs Your Decision"));
    if (!gates.length && !props.length) {
      decSec.appendChild(el("div", "surface", "Everything is clear — no pending decisions right now."));
    } else {
      for (const g of gates) {
        const card = el("div", "surface");
        const top = el("div", "row-between nowrap");
        top.appendChild(el("strong", "", g.title));
        top.appendChild(el("span", tagClassForState(g.state), formatFriendlyState(g.state)));
        card.appendChild(top);
        const btns = el("div", "row-gap");
        const inspB = el("button", "btn btn-subtle btn-sm", "Inspect");
        inspB.type = "button";
        inspB.addEventListener("click", () => openSubtaskDrawer(g));
        const appB = el("button", "btn btn-accent btn-sm", "Approve");
        appB.type = "button";
        appB.addEventListener("click", () => handleSubtaskDecision(g, "approve"));
        const rejB = el("button", "btn btn-danger btn-sm", "Reject");
        rejB.type = "button";
        rejB.addEventListener("click", () => handleSubtaskDecision(g, "reject"));
        btns.appendChild(inspB);
        btns.appendChild(appB);
        btns.appendChild(rejB);
        card.appendChild(btns);
        decSec.appendChild(card);
      }
      for (const p of props) {
        decSec.appendChild(buildProposalCard(p));
      }
    }
    pane.appendChild(decSec);

    // Recent Activity Feed
    if (notifData) {
      const feed = el("div", "surface");
      const fh = el("div", "surface-head");
      fh.appendChild(el("h2", "surface-title", `Updates (${notifData.unread_count || 0} unread)`));
      const markAll = el("button", "btn btn-subtle btn-sm", "Mark all read");
      markAll.type = "button";
      markAll.addEventListener("click", async () => {
        const ids = (notifData.alerts || []).map((a) => a.id);
        if (!ids.length) return;
        await apiFetch("/api/notifications/read", {
          method: "POST",
          body: JSON.stringify({ ids, read: true }),
        });
        await Promise.all([loadActivity(), loadOverview(true)]);
      });
      fh.appendChild(markAll);
      feed.appendChild(fh);

      const alerts = (notifData.grouped_alerts || notifData.alerts || []).slice(0, 12);
      if (!alerts.length) {
        feed.appendChild(el("p", "muted-copy", "No recent alerts or background updates."));
      } else {
        for (const a of alerts) {
          const item = el("div", "row-item");
          const top = el("div", "row-between nowrap");
          top.appendChild(el("strong", "", a.title));
          const metaRight = el("div", "row-gap");
          metaRight.appendChild(el("span", "subtle-id", formatTime(a.created_at)));
          if (a.resolution_state !== "RESOLVED" && a.id) {
            const resBtn = el("button", "btn btn-subtle btn-xs", "Resolve");
            resBtn.type = "button";
            resBtn.addEventListener("click", async () => {
              try {
                await apiFetch(`/api/notifications/${encodeURIComponent(a.id)}/resolve`, {
                  method: "POST",
                  body: JSON.stringify({ state: "RESOLVED", note: "Resolved via Activity view" }),
                });
                await Promise.all([loadActivity(), loadOverview(true)]);
                showToast("Notification resolved.");
              } catch (err) { showToast(err.message, true); }
            });
            metaRight.appendChild(resBtn);
          }
          top.appendChild(metaRight);
          item.appendChild(top);
          if (a.body) item.appendChild(el("p", "muted-copy", a.body));
          feed.appendChild(item);
        }
      }
      pane.appendChild(feed);
    }
  }

  /* SLIDE-OVER APPROVAL REVIEW DRAWER */
  function closeDrawer() {
    document.getElementById("drawer-backdrop").classList.add("hidden");
  }

  function openSubtaskDrawer(gate) {
    const backdrop = document.getElementById("drawer-backdrop");
    const eyebrow = document.getElementById("drawer-eyebrow");
    const titleEl = document.getElementById("drawer-title");
    const body = document.getElementById("drawer-body");
    const footer = document.getElementById("drawer-footer");
    clearNode(body);
    clearNode(footer);

    eyebrow.textContent = `Subtask Gate · ${formatFriendlyState(gate.state)}`;
    titleEl.textContent = gate.title || gate.subtask_id;
    body.appendChild(el("div", "subtle-id", `Milestone: ${gate.milestone_id} · Subtask: ${gate.subtask_id}`));
    if (gate.description) body.appendChild(el("p", "muted-copy", gate.description));
    if (gate.evidence) body.appendChild(el("pre", "preview-excerpt", typeof gate.evidence === "string" ? gate.evidence : JSON.stringify(gate.evidence, null, 2)));

    const appBtn = el("button", "btn btn-accent", "Approve Gate");
    appBtn.type = "button";
    appBtn.addEventListener("click", async () => {
      await handleSubtaskDecision(gate, "approve");
      closeDrawer();
    });
    const rejBtn = el("button", "btn btn-danger", "Reject Gate");
    rejBtn.type = "button";
    rejBtn.addEventListener("click", async () => {
      await handleSubtaskDecision(gate, "reject");
      closeDrawer();
    });
    footer.appendChild(rejBtn);
    footer.appendChild(appBtn);
    backdrop.classList.remove("hidden");
  }

  function openProposalDrawer(proposal) {
    const backdrop = document.getElementById("drawer-backdrop");
    const eyebrow = document.getElementById("drawer-eyebrow");
    const titleEl = document.getElementById("drawer-title");
    const body = document.getElementById("drawer-body");
    const footer = document.getElementById("drawer-footer");
    clearNode(body);
    clearNode(footer);

    eyebrow.textContent = `${proposal.is_historical_demo ? "Archived" : "Decision"} · ${formatFriendlyState(proposal.status)}`;
    titleEl.textContent = proposal.title || proposal.proposal_id;

    const tagRow = el("div", "row-gap");
    tagRow.appendChild(el("span", tagClassForState(proposal.status), formatFriendlyState(proposal.status)));
    tagRow.appendChild(el("span", "tag", proposal.founder_approved ? "Approved" : "Unapplied until sign-off"));
    body.appendChild(tagRow);

    if (proposal.description) body.appendChild(el("p", "muted-copy", proposal.description));

    const prev = proposal.preview || {};
    const scopeBox = el("div", "row-item");
    scopeBox.appendChild(el("strong", "", "Target Scope"));
    scopeBox.appendChild(
      el("div", "subtle-id", (proposal.target_files || []).join(", ") || "Read-only proposal")
    );
    body.appendChild(scopeBox);

    if (prev.unified_diff) {
      const det = el("details", "disclosure");
      det.appendChild(el("summary", "", "Inspect technical diff"));
      det.appendChild(renderDiffViewer(prev.unified_diff));
      body.appendChild(det);
    }

    if (proposal.status === "AWAITING_APPROVAL") {
      const appBtn = el("button", "btn btn-accent", "Approve");
      appBtn.type = "button";
      appBtn.addEventListener("click", async () => {
        if (await handleProposalDecision(proposal, "approve")) closeDrawer();
      });
      const rejBtn = el("button", "btn btn-danger", "Reject");
      rejBtn.type = "button";
      rejBtn.addEventListener("click", async () => {
        if (await handleProposalDecision(proposal, "reject")) closeDrawer();
      });
      footer.appendChild(rejBtn);
      footer.appendChild(appBtn);
    } else {
      const closeBtn = el("button", "btn btn-subtle", "Close");
      closeBtn.type = "button";
      closeBtn.addEventListener("click", closeDrawer);
      footer.appendChild(closeBtn);
    }

    backdrop.classList.remove("hidden");
  }

  async function handleProposalDecision(proposal, decision) {
    const res = await openConfirmModal({
      title: `${decision === "approve" ? "Approve" : "Reject"} Decision`,
      message: `Confirm ${decision} for "${proposal.title || proposal.proposal_id}"? Changes remain unapplied until staged/applied.`,
      requireNotes: true,
      submitLabel: decision === "approve" ? "Confirm Approval" : "Confirm Rejection",
      danger: decision === "reject",
    });
    if (!res) return false;
    try {
      await apiFetch(`/api/approvals/proposals/${encodeURIComponent(proposal.proposal_id)}/decide`, {
        method: "POST",
        body: JSON.stringify({ decision, notes: res.notes || null, confirm: true }),
      });
      triggerCompletionPulse();
      showToast(`Decision ${decision}ed.`);
      await refreshActiveAndOverview();
      return true;
    } catch (err) {
      showToast(err.message, true);
      return false;
    }
  }

  async function handleSubtaskDecision(gate, decision) {
    const res = await openConfirmModal({
      title: `${decision === "approve" ? "Approve" : "Reject"} Gate`,
      message: `Confirm ${decision} for "${gate.title}"?`,
      requireNotes: true,
      submitLabel: decision === "approve" ? "Confirm Approve" : "Confirm Reject",
      danger: decision === "reject",
    });
    if (!res) return;
    try {
      await apiFetch(
        `/api/approvals/subtasks/${encodeURIComponent(gate.milestone_id)}/${encodeURIComponent(gate.subtask_id)}/decide`,
        {
          method: "POST",
          body: JSON.stringify({ decision, notes: res.notes || null, confirm: true }),
        }
      );
      triggerCompletionPulse();
      showToast(`Gate ${decision}ed.`);
      await refreshActiveAndOverview();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  /* 5. ADVANCED SETTINGS (ENGINEERING CONTROLS, DIAGNOSTICS, TOKENS, PROVIDERS, TEST PRESETS & ARCHIVES) */
  function renderSystem() {
    const pane = document.getElementById("view-system");
    clearNode(pane);
    const sys = state.system || {};
    const st = sys.status || {};
    const health = st.runner_health || {};
    const ctrl = st.runner_control || {};
    const sched = sys.scheduled_task || {};
    const econ = sys.economy || {};
    const cons = econ.rolling_5h_consumption || {};

    const head = el("div", "surface-head");
    head.appendChild(el("h1", "section-heading", "Settings"));
    const backBtn = el("button", "btn btn-subtle btn-sm", "Back to Chat");
    backBtn.type = "button";
    backBtn.addEventListener("click", () => switchView("chat"));
    head.appendChild(backBtn);
    pane.appendChild(head);

    // Plain-English Status & AI Capacity summary right at top
    const ov = state.overview || {};
    const ovCounts = ov.counts || {};
    const pendCount = (ovCounts.actionable_pending_proposals ?? ovCounts.pending_proposals ?? 0) + (ovCounts.pending_subtask_gates || 0);
    const quotaResting = (ovCounts.quota_recovery_active || 0) > 0;
    const statusCard = el("div", "surface");
    statusCard.appendChild(el("h2", "surface-title", "Status & AI Capacity"));
    const statusGrid = el("div", "stack-gap");
    statusGrid.appendChild(
      el(
        "div",
        "muted-copy",
        pendCount > 0
          ? `Current state: Waiting for you on ${pendCount} approval(s) in Activity.`
          : (ovCounts.active || 0) > 0
          ? `Current state: Working on ${ovCounts.active} background task(s).`
          : "Current state: Idle and ready for your requests."
      )
    );
    statusGrid.appendChild(
      el(
        "div",
        "muted-copy",
        `AI Capacity: ${quotaResting ? "Resting (cooldown)" : "Available"} · ${cons.tokens ?? 0} tokens used (5h free window) · $0.00 spent.`
      )
    );
    statusCard.appendChild(statusGrid);
    if (pendCount > 0) {
      const goAct = el("button", "btn btn-accent btn-sm", `Open Activity (${pendCount})`);
      goAct.type = "button";
      goAct.addEventListener("click", () => switchView("activity"));
      statusCard.appendChild(goAct);
    }
    pane.appendChild(statusCard);

    // 1. Clean General & Appearance Card (ChatGPT-style clean toggles)
    const appCard = el("div", "surface");
    const appHead = el("div", "surface-head");
    appHead.appendChild(el("h2", "surface-title", "Appearance & Theme"));
    const statusLabel = (state.overview?.presence?.label || "Ready").toUpperCase() === "IDLE" ? "Ready" : (state.overview?.presence?.label || "Ready");
    appHead.appendChild(el("span", tagClassForState(health.state), statusLabel));
    appCard.appendChild(appHead);

    const themeRow = el("div", "row-gap");
    for (const key of OP_THEME_KEYS) {
      const b = el("button", `btn btn-sm ${state.activeOpTheme === key ? "btn-accent" : "btn-subtle"}`, OP_THEMES[key].label.replace("Theme: ", ""));
      b.type = "button";
      b.addEventListener("click", () => {
        applyOnePieceTheme(key, state.reverseReveal);
        renderSystem();
      });
      themeRow.appendChild(b);
    }
    appCard.appendChild(themeRow);

    const makeToggle = (label, checked, onChange) => {
      const row = el("label", "toggle-row");
      row.appendChild(el("span", "", label));
      const inp = document.createElement("input");
      inp.type = "checkbox";
      inp.checked = Boolean(checked);
      inp.addEventListener("change", () => onChange(inp.checked, inp));
      row.appendChild(inp);
      return row;
    };

    appCard.appendChild(
      makeToggle("Color in front (Light Glass)", Boolean(state.reverseReveal), (val) => {
        applyOnePieceTheme(state.activeOpTheme || "gear5_luffy", val);
        renderSystem();
      })
    );
    appCard.appendChild(
      makeToggle("Liquid cursor & animations", !document.body.classList.contains("op-calm-mode"), (val) => {
        document.body.classList.toggle("op-calm-mode", !val);
        try { localStorage.setItem("milo_calm_mode", val ? "0" : "1"); } catch {}
        if (val && typeof window.__miloStartEmbers === "function") window.__miloStartEmbers();
        renderSystem();
      })
    );
    appCard.appendChild(
      makeToggle("Show message details & timings", document.body.classList.contains("show-turn-details"), (val) => {
        document.body.classList.toggle("show-turn-details", val);
        try { localStorage.setItem("milo_show_details", val ? "1" : "0"); } catch {}
        renderSystem();
      })
    );
    pane.appendChild(appCard);

    // 2. Clean Intelligence & Voice Card (Moved AI & Voice toggles here out of chat bar)
    const vCard = el("div", "surface");
    vCard.appendChild(el("h2", "surface-title", "Intelligence, Voice & Alerts"));
    vCard.appendChild(
      makeToggle("AI reasoning (automatically handles reminders & local tools)", Boolean(state.allowAi), (val) => {
        state.allowAi = val;
        try { localStorage.setItem("milo_allow_ai", val ? "1" : "0"); } catch {}
      })
    );
    vCard.appendChild(
      makeToggle("Auto-speak replies", Boolean(state.autoSpeak), (val) => {
        state.autoSpeak = val;
        try { localStorage.setItem("milo_auto_speak", val ? "1" : "0"); } catch {}
        if (!val) stopSpeaking(true);
      })
    );
    vCard.appendChild(
      makeToggle("Voice dictation (microphone)", Boolean(state.cloudSttOptIn), async (val, inp) => {
        try {
          const res = await apiFetch("/api/voice/preferences", {
            method: "POST",
            body: JSON.stringify({ cloud_stt_opt_in: val }),
          });
          state.cloudSttOptIn = Boolean(res.cloud_stt_opt_in);
          showToast(state.cloudSttOptIn ? "Voice dictation enabled." : "Voice dictation disabled.");
        } catch (err) {
          inp.checked = Boolean(state.cloudSttOptIn);
          showToast(err.message, true);
        }
      })
    );
    const beepRow = el("div", "row-gap");
    const testBeepBtn = el("button", "btn btn-subtle btn-sm", "Test 3-Beep Alert");
    testBeepBtn.type = "button";
    testBeepBtn.addEventListener("click", async () => {
      try {
        await apiFetch("/api/audio/test", { method: "POST" });
        showToast("3-Beep attention test triggered.");
      } catch (err) {
        showToast(err.message, true);
      }
    });
    beepRow.appendChild(testBeepBtn);
    vCard.appendChild(beepRow);
    pane.appendChild(vCard);

    // Memory & Knowledge Search Card
    const memSearchCard = el("div", "surface stack-gap");
    memSearchCard.appendChild(el("h2", "surface-title", "Search Remembered Knowledge"));
    const msForm = el("form", "quick-add-row");
    const msIn = document.createElement("input");
    msIn.className = "input";
    msIn.placeholder = "Search what MILO remembers (e.g. client, trading, preferences)...";
    const msBtn = el("button", "btn btn-accent btn-sm", "Search");
    msBtn.type = "submit";
    msForm.appendChild(msIn);
    msForm.appendChild(msBtn);
    const msOut = el("div", "stack-gap");
    msForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!msIn.value.trim()) return;
      clearNode(msOut);
      try {
        const res = await apiFetch(`/api/memory/search?q=${encodeURIComponent(msIn.value.trim())}`);
        const mems = res.memories || [];
        if (!mems.length) {
          msOut.appendChild(el("div", "subtle-id", "No matching saved memories found."));
        } else {
          for (const item of mems) {
            const r = el("div", "row-item");
            r.appendChild(el("div", "", item.text || JSON.stringify(item)));
            msOut.appendChild(r);
          }
        }
      } catch (err) { showToast(err.message, true); }
    });
    memSearchCard.appendChild(msForm);
    memSearchCard.appendChild(msOut);
    pane.appendChild(memSearchCard);

    // 3. Collapsed Developer & Engineering Controls Accordion (Preserve open state across refreshes)
    const devAcc = el("details", "surface disclosure");
    devAcc.open = Boolean(state.devDiagnosticsOpen);
    devAcc.addEventListener("toggle", () => {
      state.devDiagnosticsOpen = devAcc.open;
    });
    devAcc.appendChild(el("summary", "", "Developer & Advanced Diagnostics (API keys, Supervisor, Logs)"));
    const devInner = el("div", "stack-gap");
    devInner.style.marginTop = "12px";

    const refRow = el("div", "row-gap");
    const refreshBtn = el("button", "btn btn-subtle btn-sm", "Refresh Runtime Diagnostics");
    refreshBtn.type = "button";
    refreshBtn.addEventListener("click", () => loadSystem(true));
    refRow.appendChild(refreshBtn);
    devInner.appendChild(refRow);

    const cSurf = el("div", "surface");
    const ch = el("div", "surface-head");
    ch.appendChild(el("h2", "surface-title", "Background Supervisor & Lifecycle"));
    ch.appendChild(el("span", tagClassForState(health.state), health.state || "STOPPED"));
    cSurf.appendChild(ch);
    cSurf.appendChild(
      el(
        "div",
        "subtle-id",
        `PID ${health.pid || "-"} · Working Set: ${health.working_set_mb ?? "-"} MB · Cycles: ${health.cycles_run ?? "-"} · paused=${Boolean(ctrl.paused)} · stopped=${Boolean(ctrl.stopped_by_founder)}`
      )
    );
    const btns = el("div", "row-gap");
    const isStoppedOrPaused = Boolean(ctrl.stopped_by_founder || ctrl.paused);
    const pB = el("button", "btn btn-sm", "Pause");
    pB.type = "button";
    pB.disabled = isStoppedOrPaused;
    pB.addEventListener("click", () => runControlAction("pause", false));
    const rB = el("button", "btn btn-accent btn-sm", ctrl.stopped_by_founder ? "Clear Hold / Resume" : "Resume");
    rB.type = "button";
    rB.disabled = !isStoppedOrPaused;
    rB.addEventListener("click", () => runControlAction("resume", false));
    const sB = el("button", "btn btn-danger btn-sm", "Stop (Kill Switch)");
    sB.type = "button";
    sB.disabled = Boolean(ctrl.stopped_by_founder);
    sB.addEventListener("click", () => runControlAction("stop", true));
    btns.appendChild(pB);
    btns.appendChild(rB);
    btns.appendChild(sB);
    cSurf.appendChild(btns);
    devInner.appendChild(cSurf);

    const diagCard = el("div", "surface");
    diagCard.appendChild(el("h2", "surface-title", "Model Attribution, Tokens & Quota Telemetry"));
    diagCard.appendChild(
      el(
        "div",
        "mono",
        `Mode: ${econ.economy_mode || "-"} · 5h Tokens: ${cons.total_tokens_window ?? 0} · Calls: ${cons.total_calls_window ?? 0}`
      )
    );
    devInner.appendChild(diagCard);

    if (state.credentials) {
      const credCard = el("div", "surface");
      credCard.appendChild(el("h2", "surface-title", "API Keys & Provider Setup"));
      for (const p of Object.values(state.credentials.providers || {})) {
        const row = el("div", "row-item");
        const leftCol = el("div", "stack-gap");
        leftCol.appendChild(el("strong", "", `${p.display_name} (${p.default_model})`));
        leftCol.appendChild(el("div", "subtle-id", `${p.privacy_note}${p.block_reason ? " · Hold: " + p.block_reason : ""}`));
        row.appendChild(leftCol);
        row.appendChild(
          el("span", p.eligible ? "tag tag-ok" : (p.credential_present ? "tag tag-warn" : "tag"), p.eligible ? "Eligible" : (p.credential_present ? "Present / Held" : "Missing"))
        );
        credCard.appendChild(row);
      }
      const onbForm = el("form", "row-gap");
      const pSel = document.createElement("select");
      pSel.className = "select";
      for (const pid of ["gemini_api", "openrouter", "cerebras"]) {
        const o = document.createElement("option");
        o.value = pid;
        o.textContent = pid;
        pSel.appendChild(o);
      }
      const kIn = document.createElement("input");
      kIn.type = "password";
      kIn.className = "input";
      kIn.autocomplete = "off";
      kIn.placeholder = "Paste API key (encrypted locally)";
      const saveBtn = el("button", "btn btn-accent btn-sm", "Save Key");
      saveBtn.type = "submit";
      onbForm.appendChild(pSel);
      onbForm.appendChild(kIn);
      onbForm.appendChild(saveBtn);
      onbForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const val = kIn.value.trim();
        if (!val) return;
        kIn.value = "";
        try {
          await apiFetch("/api/credentials/onboard", {
            method: "POST",
            body: JSON.stringify({ provider_id: pSel.value, api_key: val }),
          });
          showToast(`Saved ${pSel.value} key locally.`);
          await loadSystem(false);
        } catch (err) {
          showToast(err.message, true);
        }
      });
      credCard.appendChild(onbForm);
      devInner.appendChild(credCard);
    }

    const logCard = el("div", "surface");
    logCard.appendChild(el("h2", "surface-title", `Server Logs & Scheduled Task (${sched.state || "-"})`));
    const logs = sys.server_logs || [];
    logCard.appendChild(el("pre", "log-pre", logs.length ? logs.join("\n") : "No server log entries recorded yet."));
    devInner.appendChild(logCard);

    devAcc.appendChild(devInner);
    pane.appendChild(devAcc);
  }

  async function runControlAction(action, requireConfirm) {
    let notes = "";
    if (requireConfirm) {
      const res = await openConfirmModal({
        title: "Stop Background Supervisor",
        message: "Stopping sets stopped_by_founder=true so the background loop exits cleanly.",
        requireNotes: true,
        submitLabel: "Stop Supervisor",
        danger: true,
      });
      if (!res) return;
      notes = res.notes;
    }
    try {
      await apiFetch(`/api/control/${action}`, {
        method: "POST",
        body: JSON.stringify({ confirm: requireConfirm, reason: notes || `Triggered ${action} from Advanced Settings` }),
      });
      showToast(`Supervisor ${action} recorded.`);
      await refreshActiveAndOverview();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  /* QUICK COMMAND PALETTE (Ctrl+K) */
  function buildPaletteItems(query) {
    const q = (query || "").trim().toLowerCase();
    const items = [
      { group: "Actions", label: "Start new personal conversation", shortcut: "Chat", run: () => startNewConversation() },
      { group: "Actions", label: state.focusMode ? "Exit Focus Mode" : "Enter Focus Mode", shortcut: "F", run: () => toggleFocusMode() },
      { group: "Actions", label: "Toggle navigation sidebar", shortcut: "[", run: () => toggleSidebar() },
    ];
    VIEW_ORDER.forEach((v, idx) => {
      items.push({
        group: "Navigation",
        label: `Go to ${VIEW_LABELS[v]}`,
        shortcut: String(idx + 1),
        run: () => switchView(v),
      });
    });
    return q ? items.filter((it) => `${it.group} ${it.label}`.toLowerCase().includes(q)) : items;
  }

  function renderPaletteResults() {
    const list = document.getElementById("palette-results");
    clearNode(list);
    if (!state.paletteItems.length) {
      list.appendChild(el("div", "muted-copy", "No matching commands."));
      return;
    }
    state.paletteItems.forEach((it, idx) => {
      const btn = el("button", idx === state.paletteIndex ? "palette-item selected" : "palette-item");
      btn.type = "button";
      btn.appendChild(el("span", "palette-item-left", it.label));
      btn.appendChild(el("kbd", "kbd", it.shortcut));
      btn.addEventListener("click", () => {
        closePalette();
        it.run();
      });
      list.appendChild(btn);
    });
  }

  function openPalette() {
    state.paletteOpen = true;
    state.paletteIndex = 0;
    const bd = document.getElementById("palette-backdrop");
    const inp = document.getElementById("palette-input");
    inp.value = "";
    state.paletteItems = buildPaletteItems("");
    renderPaletteResults();
    bd.classList.remove("hidden");
    inp.focus();
  }

  function closePalette() {
    state.paletteOpen = false;
    document.getElementById("palette-backdrop").classList.add("hidden");
  }

  function toggleSidebar() {
    state.sidebarCollapsed = !state.sidebarCollapsed;
    document.getElementById("app-shell").classList.toggle("sidebar-collapsed", state.sidebarCollapsed);
  }

  function toggleFocusMode() {
    state.focusMode = !state.focusMode;
    document.body.classList.toggle("focus-mode", state.focusMode);
    const fb = document.getElementById("focus-badge");
    if (fb) fb.classList.toggle("hidden", !state.focusMode);
    const fBtn = document.getElementById("btn-focus-mode");
    if (fBtn) {
      fBtn.classList.toggle("is-active", state.focusMode);
      fBtn.textContent = state.focusMode ? "Exit Focus" : "Focus";
    }
  }

  /* DATA LOADERS */
  async function loadOverview(compact = false) {
    state.overview = await apiFetch(compact ? "/api/overview?compact=true" : "/api/overview");
    updateHeaderAndBadges(state.overview);
  }

  async function loadVoiceCapabilities() {
    try {
      const vc = await apiFetch("/api/voice/capabilities");
      state.voiceCaps = vc;
      state.cloudSttOptIn = Boolean(vc.cloud_stt_opt_in);
    } catch {
      /* non-fatal */
    }
  }

  async function loadChat() {
    const qs = new URLSearchParams({ limit: "80", lane: "personal" });
    if (state.activeThreadId) qs.set("thread_id", state.activeThreadId);
    const res = await apiFetch(`/api/chat?${qs.toString()}`);
    state.activeThreadId = res.thread_id || res.active_thread_id || state.activeThreadId;
    state.threads = res.threads || [];
    state.projects = res.projects || [];
    state.chatMessages = res.messages || [];
    renderSidebarThreads();
    if (state.activeView === "chat") renderChat();
  }

  /* 2. AGENTS (SPECIALIST AI WORKERS — INTERACT & SEE WHAT THEY DID) */
  function renderAgents() {
    const pane = document.getElementById("view-agents");
    if (!pane) return;
    clearNode(pane);
    const data = state.agentsData || { agents: [] };
    const agents = data.agents || [];

    const head = el("div", "surface-head");
    head.appendChild(el("h1", "section-heading", "Agents"));
    const headRight = el("div", "row-gap");
    const hasOutreachAg = agents.some((a) => a.name === "client_outreach_agent");
    if (!hasOutreachAg) {
      const quickOutBtn = el("button", "btn btn-accent btn-sm", "+ Client Outreach Agent");
      quickOutBtn.type = "button";
      quickOutBtn.addEventListener("click", async () => {
        try {
          await apiFetch("/api/agents", {
            method: "POST",
            body: JSON.stringify({
              name: "client_outreach_agent",
              role: "Dedicated Client Outreach & Reply Manager",
              capabilities: ["prospect_discovery", "personalized_cold_email", "reply_triage", "shortlist_followup"],
            }),
          });
          await loadAgents();
          await openAgentChat("client_outreach_agent");
          showToast("Dedicated Client Outreach Agent ready.");
        } catch (err) { showToast(err.message, true); }
      });
      headRight.appendChild(quickOutBtn);
    }
    headRight.appendChild(el("span", "pill", `${agents.length} agent${agents.length === 1 ? "" : "s"}`));
    head.appendChild(headRight);
    pane.appendChild(head);

    // Create Agent Form
    const createCard = el("form", "surface");
    createCard.appendChild(el("h2", "surface-title", "Create a Specialist Agent"));
    const formRow = el("div", "quick-add-row");
    const nameIn = document.createElement("input");
    nameIn.className = "input";
    nameIn.placeholder = "Agent name (e.g. Gmail Outreach)";
    nameIn.required = true;
    const roleIn = document.createElement("input");
    roleIn.className = "input";
    roleIn.placeholder = "What should it do? (e.g. Find website clients & draft emails)";
    roleIn.required = true;
    const mkBtn = el("button", "btn btn-accent btn-sm", "Create Agent");
    mkBtn.type = "submit";
    formRow.appendChild(nameIn);
    formRow.appendChild(roleIn);
    formRow.appendChild(mkBtn);
    createCard.appendChild(formRow);
    createCard.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!nameIn.value.trim()) return;
      try {
        await apiFetch("/api/agents", {
          method: "POST",
          body: JSON.stringify({ name: nameIn.value.trim(), role: roleIn.value.trim() }),
        });
        nameIn.value = "";
        roleIn.value = "";
        await loadAgents();
        showToast("Agent created.");
      } catch (err) {
        showToast(err.message, true);
      }
    });
    pane.appendChild(createCard);

    if (!agents.length) {
      const empty = el("div", "surface");
      empty.appendChild(
        el("div", "muted-copy", "No specialist agents created yet. Create one above or tell MILO in Chat (e.g. \"create an agent for my gmail outreach\").")
      );
      pane.appendChild(empty);
      return;
    }

    const grid = el("div", "agents-grid");
    for (const a of agents) {
      const card = el("div", "surface agent-card");
      const top = el("div", "row-between");
      const titleWrap = el("div", "");
      titleWrap.appendChild(el("strong", "", a.name));
      titleWrap.appendChild(el("div", "muted-copy", a.role || "Specialist Agent"));
      top.appendChild(titleWrap);

      const rightTop = el("div", "row-gap");
      const chatAgBtn = el("button", "btn btn-accent btn-xs", "Open Chat");
      chatAgBtn.type = "button";
      chatAgBtn.addEventListener("click", () => openAgentChat(a.name));
      rightTop.appendChild(chatAgBtn);
      rightTop.appendChild(el("span", "pill", `${a.run_count || 0} run${(a.run_count || 0) === 1 ? "" : "s"}`));
      const delA = el("button", "btn btn-subtle btn-xs", "×");
      delA.type = "button";
      delA.title = "Remove agent";
      delA.addEventListener("click", async () => {
        const cf = await openConfirmModal({ title: "Remove Agent", message: `Remove specialist agent "${a.name}"?`, submitLabel: "Remove", danger: true });
        if (!cf || !cf.confirmed) return;
        try {
          await apiFetch(`/api/agents/${encodeURIComponent(a.name)}`, { method: "DELETE" });
          await loadAgents();
          showToast("Agent removed.");
        } catch (err) {
          showToast(err.message, true);
        }
      });
      rightTop.appendChild(delA);
      top.appendChild(rightTop);
      card.appendChild(top);

      const caps = a.capabilities || [];
      if (caps.length) {
        const cRow = el("div", "row-gap");
        for (const c of caps.slice(0, 4)) cRow.appendChild(el("span", "tag", c));
        card.appendChild(cRow);
      }

      // Activity / What it has done (expandable full history)
      const histWrap = el("div", "agent-history-list");
      const allHist = (a.history || []).slice().reverse();
      const showAllHist = Boolean(state.expandedAgents && state.expandedAgents[a.name]);
      const hist = showAllHist ? allHist : allHist.slice(0, 4);
      if (!hist.length && !a.last_task_note) {
        histWrap.appendChild(el("div", "subtle-id", "No tasks run yet."));
      } else if (hist.length) {
        for (const h of hist) {
          const item = el("div", "row-item");
          item.appendChild(el("strong", "", h.task || "Task"));
          if (h.result) item.appendChild(el("div", "muted-copy", h.result));
          histWrap.appendChild(item);
        }
        if (allHist.length > 4) {
          const expBtn = el("button", "btn btn-subtle btn-xs", showAllHist ? "Show recent" : `Show all ${allHist.length} runs`);
          expBtn.type = "button";
          expBtn.addEventListener("click", () => {
            state.expandedAgents = state.expandedAgents || {};
            state.expandedAgents[a.name] = !showAllHist;
            renderAgents();
          });
          histWrap.appendChild(expBtn);
        }
      } else {
        const item = el("div", "row-item");
        item.appendChild(el("strong", "", a.last_task_note));
        if (a.last_result) item.appendChild(el("div", "muted-copy", a.last_result));
        histWrap.appendChild(item);
      }
      card.appendChild(histWrap);

      // Only show inline Run bar when this agent's dedicated chat panel isn't already open
      if (state.activeAgentChatName !== a.name) {
        const runForm = el("form", "agent-run-row");
        const taskIn = document.createElement("input");
        taskIn.className = "input";
        taskIn.placeholder = `Tell ${a.name} what to do...`;
        const runBtn = el("button", "btn btn-accent btn-sm", "Run");
        runBtn.type = "submit";
        runForm.appendChild(taskIn);
        runForm.appendChild(runBtn);
        runForm.addEventListener("submit", async (e) => {
          e.preventDefault();
          const t = taskIn.value.trim();
          if (!t) return;
          runBtn.disabled = true;
          runBtn.textContent = "Running...";
          try {
            await apiFetch(`/api/agents/${encodeURIComponent(a.name)}/run`, {
              method: "POST",
              body: JSON.stringify({ task: t, allow_ai: Boolean(state.allowAi) }),
            });
            taskIn.value = "";
            await loadAgents();
            showToast(`${a.name} completed task.`);
          } catch (err) {
            showToast(err.message, true);
          } finally {
            runBtn.disabled = false;
            runBtn.textContent = "Run";
          }
        });
        card.appendChild(runForm);
      }
      grid.appendChild(card);
    }
    if (state.activeAgentChatName && state.agentChatData && state.agentChatData.agent?.name === state.activeAgentChatName) {
      const acd = state.agentChatData;
      const agObj = acd.agent || {};
      const mem = acd.memory || {};
      const ost = acd.outreach_status || {};
      const chatPanel = el("div", "surface agent-chat-panel stack-gap");
      const cpHead = el("div", "surface-head");
      const cpTitleWrap = el("div", "");
      cpTitleWrap.appendChild(el("h2", "surface-title", `Dedicated Chat · ${agObj.name}`));
      cpTitleWrap.appendChild(
        el(
          "div",
          "subtle-id",
          `Sender: ${mem.sender_name || "Daksh Jain"} · Region: ${mem.target_region || "Indore"} · ${ost.prospects_discovered_count || 0} prospects · ${ost.pending_drafts_count || 0} drafts · ${ost.shortlisted_count || 0} warm replies`
        )
      );
      cpHead.appendChild(cpTitleWrap);
      const cpBtns = el("div", "row-gap");
      const loopOn = Boolean(mem.auto_loop_enabled);
      const loopIv = Number(mem.auto_loop_interval_minutes || 15);
      const ivSel = document.createElement("select");
      ivSel.className = "select";
      ivSel.title = "Auto-check interval";
      for (const mins of [5, 15, 30, 60]) {
        const op = document.createElement("option");
        op.value = String(mins);
        op.textContent = `Every ${mins}m`;
        if (mins === loopIv) op.selected = true;
        ivSel.appendChild(op);
      }
      ivSel.addEventListener("change", async () => {
        try {
          await apiFetch(`/api/agents/${encodeURIComponent(agObj.name)}/auto-loop`, {
            method: "POST",
            body: JSON.stringify({ enabled: loopOn, interval_minutes: Number(ivSel.value), stop_when_client_found: true }),
          });
          await openAgentChat(agObj.name);
        } catch (err) { showToast(err.message, true); }
      });
      const loopBtn = el(
        "button",
        `btn btn-xs ${loopOn ? "btn-accent" : "btn-subtle"}`,
        loopOn ? `Auto-Loop ON (${loopIv}m) · Stop` : `Start Auto-Loop (${loopIv}m)`
      );
      loopBtn.type = "button";
      loopBtn.addEventListener("click", async () => {
        try {
          await apiFetch(`/api/agents/${encodeURIComponent(agObj.name)}/auto-loop`, {
            method: "POST",
            body: JSON.stringify({ enabled: !loopOn, interval_minutes: Number(ivSel.value), stop_when_client_found: true }),
          });
          await openAgentChat(agObj.name);
          showToast(!loopOn ? `Auto-Loop started (every ${ivSel.value}m until client found).` : "Auto-Loop stopped.");
        } catch (err) { showToast(err.message, true); }
      });
      cpBtns.appendChild(ivSel);
      cpBtns.appendChild(loopBtn);
      const closeCp = el("button", "btn btn-subtle btn-xs", "Close Chat");
      closeCp.type = "button";
      closeCp.addEventListener("click", () => {
        state.activeAgentChatName = null;
        state.agentChatData = null;
        renderAgents();
      });
      cpBtns.appendChild(closeCp);
      cpHead.appendChild(cpBtns);
      chatPanel.appendChild(cpHead);
      if (mem.last_auto_summary) {
        chatPanel.appendChild(el("div", "subtle-id", `Auto-Loop: ${mem.last_auto_summary}`));
      }

      // Live Final Warm Leads & Reply-Back Tracker (shows who replied + what agent replied to schedule call)
      const warmList = ost.shortlisted || [];
      const trackerBox = el("div", "surface stack-gap");
      const trkHead = el("div", "row-between");
      trkHead.appendChild(el("strong", "", `Final Warm Leads & Replies (${warmList.length})`));
      trkHead.appendChild(
        el("span", "pill", `${ost.sent_today || 0} sent today · ${ost.pending_drafts_count || 0} drafts queued`)
      );
      trackerBox.appendChild(trkHead);
      if (!warmList.length) {
        trackerBox.appendChild(
          el("div", "subtle-id", "No warm replies yet. Click Check Replies or Start Auto-Loop — shortlisted call-ready leads appear here with their reply & our scheduled-call response.")
        );
      } else {
        for (const wl of warmList) {
          const wItem = el("div", "row-item stack-gap");
          const wTop = el("div", "row-between");
          wTop.appendChild(el("strong", "", `${wl.company || wl.email} (${wl.email})`));
          wTop.appendChild(el("span", "tag tag-ok", wl.classification || "WARM_LEAD"));
          wItem.appendChild(wTop);
          wItem.appendChild(el("div", "muted-copy", `They replied: "${wl.last_message || ""}"`));
          if (wl.reply_draft_body) {
            wItem.appendChild(el("div", "subtle-id", `Agent call-booking reply (${wl.reply_draft_status || "READY"}): ${wl.reply_draft_body.slice(0, 180)}`));
          }
          if (wl.reply_draft_id && wl.reply_draft_status !== "SENT") {
            const sendCallBtn = el("button", "btn btn-accent btn-xs", "Approve & Send Call Reply");
            sendCallBtn.type = "button";
            sendCallBtn.addEventListener("click", async () => {
              try {
                const out = await apiFetch(`/api/outreach/drafts/${encodeURIComponent(wl.reply_draft_id)}/approve-send`, {
                  method: "POST",
                  body: JSON.stringify({ confirm: true }),
                });
                await openAgentChat(agObj.name);
                showToast(out.sent ? "Call-booking reply sent!" : `Status: ${out.status}`);
              } catch (err) { showToast(err.message, true); }
            });
            wItem.appendChild(sendCallBtn);
          }
          trackerBox.appendChild(wItem);
        }
      }
      chatPanel.appendChild(trackerBox);

      const qDrafts = ost.pending_drafts || [];
      if (qDrafts.length) {
        const qBox = el("div", "surface stack-gap");
        const qHead = el("div", "row-between");
        qHead.appendChild(el("strong", "", `Queued Cold Emails Ready to Send (${qDrafts.length})`));
        const sendAllBtn = el("button", "btn btn-accent btn-xs", `Approve & Send All (${qDrafts.length})`);
        sendAllBtn.type = "button";
        sendAllBtn.addEventListener("click", () => sendAgentChatMessage(agObj.name, "i APPROVE send them emails"));
        qHead.appendChild(sendAllBtn);
        qBox.appendChild(qHead);
        for (const qd of qDrafts.slice(0, 6)) {
          const qRow = el("div", "row-between");
          qRow.appendChild(el("div", "subtle-id", `${qd.to_email} · ${qd.subject || qd.draft_id}`));
          const rmDraftBtn = el("button", "btn btn-subtle btn-xs", "×");
          rmDraftBtn.type = "button";
          rmDraftBtn.title = "Remove draft from queue";
          rmDraftBtn.addEventListener("click", async () => {
            try {
              await apiFetch(`/api/outreach/drafts/${encodeURIComponent(qd.draft_id)}`, { method: "DELETE" });
              await openAgentChat(agObj.name);
              showToast(`Removed draft for ${qd.to_email}.`);
            } catch (err) { showToast(err.message, true); }
          });
          qRow.appendChild(rmDraftBtn);
          qBox.appendChild(qRow);
        }
        chatPanel.appendChild(qBox);
      }

      const quickStrip = el("div", "chat-followup-chips");
      for (const [qLbl, qMsg] of [
        ["Check Replies", "koi reply aaya? check replies"],
        ["Find Clothing & Namkeen", "find 20 clothing brand and namkeen prospects in Indore"],
        ["Approve & Send Drafts", "i APPROVE send them emails"],
      ]) {
        const qb = el("button", "chat-followup-chip", qLbl);
        qb.type = "button";
        qb.addEventListener("click", () => sendAgentChatMessage(agObj.name, qMsg));
        quickStrip.appendChild(qb);
      }
      chatPanel.appendChild(quickStrip);

      const msgStream = el("div", "agent-chat-stream");
      const msgs = acd.messages || [];
      if (!msgs.length) {
        msgStream.appendChild(
          el(
            "div",
            "muted-copy",
            "Tell this agent your exact pitch rules (sender name, target niches, WhatsApp/call CTA), ask it to find clients, send cold emails, or ask 'koi reply aaya?'."
          )
        );
      } else {
        for (const cm of msgs) {
          const bbl = el("div", `turn ${cm.role === "founder" ? "turn-founder" : "turn-milo"}`);
          const bMeta = el("div", "turn-meta");
          bMeta.appendChild(el("span", "turn-sender", cm.role === "founder" ? "Daksh" : agObj.name));
          bMeta.appendChild(el("span", "subtle-id", formatTime(cm.created_at)));
          bbl.appendChild(bMeta);
          const bBody = el("div", "turn-body");
          renderRichText(bBody, cm.content);
          bbl.appendChild(bBody);
          msgStream.appendChild(bbl);
        }
      }
      chatPanel.appendChild(msgStream);

      const acForm = el("form", "agent-run-row");
      const acIn = document.createElement("input");
      acIn.className = "input";
      acIn.placeholder = `Talk to ${agObj.name} (e.g. "Mera naam Daksh Jain rakho", "koi reply aaya?", "i APPROVE")...`;
      acIn.disabled = Boolean(state.agentChatInFlight);
      const acSend = el("button", "btn btn-accent btn-sm", state.agentChatInFlight ? "Working..." : "Send");
      acSend.type = "submit";
      acSend.disabled = Boolean(state.agentChatInFlight);
      acForm.appendChild(acIn);
      acForm.appendChild(acSend);
      acForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const val = acIn.value.trim();
        if (!val || state.agentChatInFlight) return;
        acIn.value = "";
        await sendAgentChatMessage(agObj.name, val);
      });
      chatPanel.appendChild(acForm);
      pane.appendChild(chatPanel);
      requestAnimationFrame(() => {
        msgStream.scrollTop = msgStream.scrollHeight;
      });
    }
    pane.appendChild(grid);
  }

  async function openAgentChat(agentName) {
    state.activeAgentChatName = agentName;
    try {
      state.agentChatData = await apiFetch(`/api/agents/${encodeURIComponent(agentName)}/chat`);
      if (state.activeView === "agents") renderAgents();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function sendAgentChatMessage(agentName, text) {
    if (state.agentChatInFlight) return;
    state.agentChatInFlight = true;
    if (state.activeView === "agents") renderAgents();
    try {
      await apiFetch(`/api/agents/${encodeURIComponent(agentName)}/chat`, {
        method: "POST",
        body: JSON.stringify({ message: text, allow_ai: Boolean(state.allowAi) }),
      });
      await Promise.all([openAgentChat(agentName), loadAgents()]);
    } catch (err) {
      showToast(err.message, true);
    } finally {
      state.agentChatInFlight = false;
      if (state.activeView === "agents") renderAgents();
    }
  }

  async function loadAgents() {
    try {
      state.agentsData = await apiFetch("/api/agents");
    } catch {
      state.agentsData = { agents: [] };
    }
    updateHeaderAndBadges(state.overview);
    if (state.activeView === "agents") renderAgents();
  }

  async function loadDay() {
    state.dayData = await apiFetch("/api/companion/day");
    updateHeaderAndBadges(state.overview);
    if (state.activeView === "day") renderDay();
  }

  async function loadBusiness() {
    const [biz, out] = await Promise.all([
      apiFetch("/api/companion/business"),
      apiFetch("/api/outreach/status").catch(() => null),
    ]);
    state.businessData = biz;
    if (out) state.outreachData = out;
    if (state.activeView === "business") renderBusiness();
  }

  async function loadActivity() {
    const [ap, nf] = await Promise.all([
      apiFetch("/api/approvals?include_all=true"),
      apiFetch("/api/notifications"),
    ]);
    state.approvals = ap;
    state.notifications = nf;
    if (state.activeView === "activity") renderActivity();
  }

  async function loadSystem(refreshScheduler = false) {
    renderSystem();
    const [sys, creds, missions, arch] = await Promise.all([
      apiFetch(`/api/system?refresh_scheduler=${refreshScheduler ? "true" : "false"}`),
      apiFetch(`/api/credentials/status?probe_runtime=${refreshScheduler ? "true" : "false"}`).catch(() => null),
      apiFetch("/api/missions").catch(() => null),
      apiFetch("/api/chat/threads?lane=dev_synthetic").catch(() => null),
    ]);
    state.system = sys;
    if (creds) state.credentials = creds;
    if (missions) state.missions = missions;
    if (arch) state.archiveThreads = arch.threads || [];
    await loadVoiceCapabilities();
    if (state.activeView === "system") renderSystem();
  }

  async function refreshActiveView() {
    const loaders = {
      chat: loadChat,
      agents: loadAgents,
      day: loadDay,
      business: loadBusiness,
      activity: loadActivity,
      system: () => loadSystem(false),
    };
    await (loaders[state.activeView] || loaders.chat)();
  }

  async function refreshActiveAndOverview() {
    await Promise.all([loadOverview(), refreshActiveView()]);
  }

  async function switchView(view) {
    if (!VIEW_LABELS[view]) view = "chat";
    state.activeView = view;
    if (window.location.hash !== `#${view}`) {
      history.replaceState(null, "", `#${view}`);
    }
    document.getElementById("header-crumb").textContent = VIEW_LABELS[view];
    for (const btn of document.querySelectorAll(".nav-item")) {
      btn.classList.toggle("active", btn.dataset.view === view);
    }
    for (const pane of document.querySelectorAll(".view-pane")) {
      pane.classList.toggle("active", pane.id === `view-${view}`);
    }
    try {
      await refreshActiveView();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function init() {
    for (const btn of document.querySelectorAll(".nav-item")) {
      btn.addEventListener("click", () => switchView(btn.dataset.view));
    }
    document.getElementById("btn-home-brand").addEventListener("click", () => switchView("chat"));
    const statusPill = document.getElementById("header-status-pill");
    if (statusPill) {
      statusPill.addEventListener("click", () => switchView(statusPill.dataset.targetView || "system"));
    }
    document.getElementById("btn-new-chat").addEventListener("click", startNewConversation);
    const newProjBtn = document.getElementById("btn-new-project");
    if (newProjBtn) {
      newProjBtn.addEventListener("click", async () => {
        const res = await openConfirmModal({
          title: "New Project Folder",
          message: "Organize chats cleanly into a Project (global memory still works across all projects).",
          requireNotes: true,
          submitLabel: "Create Project",
          danger: false,
        });
        if (!res || !res.notes || !res.notes.trim()) return;
        try {
          await apiFetch("/api/chat/projects", {
            method: "POST",
            body: JSON.stringify({ name: res.notes.trim() }),
          });
          await loadChat();
          showToast("Project created.");
        } catch (err) {
          showToast(err.message, true);
        }
      });
    }
    document.getElementById("btn-toggle-sidebar").addEventListener("click", toggleSidebar);
    const mobPalBtn = document.getElementById("btn-mobile-palette");
    if (mobPalBtn) mobPalBtn.addEventListener("click", openPalette);
    const savedTheme = (() => { try { return localStorage.getItem("milo_op_theme"); } catch { return null; } })();
    const savedRev = (() => { try { return localStorage.getItem("milo_op_reverse") === "1"; } catch { return false; } })();
    try {
      if (localStorage.getItem("milo_calm_mode") === "1") document.body.classList.add("op-calm-mode");
      if (localStorage.getItem("milo_show_details") === "1") document.body.classList.add("show-turn-details");
      if (localStorage.getItem("milo_allow_ai") === "0") state.allowAi = false;
      if (localStorage.getItem("milo_auto_speak") === "1") state.autoSpeak = true;
    } catch { /* ignore */ }
    applyOnePieceTheme(savedTheme || "gear5_luffy", savedRev);

    // Character-Specific Cursor FX + Ambient Canvas (Zoro green flames / Gear 5 white clouds + lightning / Crimson embers)
    const cursorParticles = [];
    function spawnCharacterParticles(cx, cy) {
      if (document.body.classList.contains("op-calm-mode")) return;
      const th = state.activeOpTheme || "gear5_luffy";
      const count = th.startsWith("zoro") ? 3 : 2;
      for (let i = 0; i < count; i += 1) {
        if (cursorParticles.length > 90) cursorParticles.shift();
        if (th.startsWith("zoro")) {
          // Green Enma dragon flames rising with flicker
          cursorParticles.push({
            kind: "flame",
            x: cx + (Math.random() - 0.5) * 14,
            y: cy + (Math.random() - 0.5) * 10,
            vx: (Math.random() - 0.5) * 1.1,
            vy: -(1.2 + Math.random() * 2.1),
            r: 3 + Math.random() * 5,
            life: 1.0,
            decay: 0.045 + Math.random() * 0.025,
            color: Math.random() > 0.35 ? "34, 197, 94" : "190, 242, 100",
          });
        } else if (th === "gear5_luffy") {
          // White Nika steam cloud puffs + violet/gold Haki spark
          const isSpark = Math.random() > 0.72;
          cursorParticles.push({
            kind: isSpark ? "spark" : "cloud",
            x: cx + (Math.random() - 0.5) * 16,
            y: cy + (Math.random() - 0.5) * 16,
            vx: (Math.random() - 0.5) * (isSpark ? 3.2 : 0.9),
            vy: (Math.random() - 0.5) * (isSpark ? 3.2 : 0.9) - 0.4,
            r: isSpark ? 2.2 : 5 + Math.random() * 7,
            life: 1.0,
            decay: isSpark ? 0.065 : 0.035,
            color: isSpark ? (Math.random() > 0.5 ? "192, 132, 252" : "245, 196, 81") : "248, 250, 252",
          });
        } else {
          // Crimson Red Hawk fire sparks
          cursorParticles.push({
            kind: "flame",
            x: cx + (Math.random() - 0.5) * 12,
            y: cy + (Math.random() - 0.5) * 12,
            vx: (Math.random() - 0.5) * 1.4,
            vy: -(1.0 + Math.random() * 1.8),
            r: 2.8 + Math.random() * 4.5,
            life: 1.0,
            decay: 0.048,
            color: Math.random() > 0.4 ? "239, 68, 68" : "251, 191, 36",
          });
        }
      }
    }

    const emberCanvas = document.getElementById("op-ember-canvas");
    if (emberCanvas && emberCanvas.getContext) {
      const ctx = emberCanvas.getContext("2d");
      const resizeCanvas = () => {
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        emberCanvas.width = Math.floor(window.innerWidth * dpr);
        emberCanvas.height = Math.floor(window.innerHeight * dpr);
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      };
      resizeCanvas();
      window.addEventListener("resize", resizeCanvas, { passive: true });
      const embers = Array.from({ length: 16 }, () => ({
        x: Math.random() * window.innerWidth,
        y: Math.random() * window.innerHeight,
        r: 1.1 + Math.random() * 2.0,
        vy: 0.25 + Math.random() * 0.5,
        vx: (Math.random() - 0.5) * 0.3,
        alpha: 0.16 + Math.random() * 0.32,
      }));
      let lastFrame = 0;
      let emberRaf = null;
      const drawEmbers = (ts) => {
        emberRaf = null;
        if (document.hidden || document.body.classList.contains("op-calm-mode")) {
          ctx.clearRect(0, 0, window.innerWidth, window.innerHeight);
          return;
        }
        emberRaf = requestAnimationFrame(drawEmbers);
        if (ts - lastFrame < 28) return;
        lastFrame = ts;
        ctx.clearRect(0, 0, window.innerWidth, window.innerHeight);

        const th = state.activeOpTheme || "gear5_luffy";
        const ambRgb = th.startsWith("zoro") ? "74, 222, 128" : th === "crimson_luffy" ? "248, 113, 113" : "248, 250, 252";
        for (const e of embers) {
          e.y -= e.vy;
          e.x += e.vx + Math.sin(ts * 0.001 + e.y * 0.01) * 0.18;
          if (e.y < -8) {
            e.y = window.innerHeight + 8;
            e.x = Math.random() * window.innerWidth;
          }
          ctx.beginPath();
          ctx.arc(e.x, e.y, e.r, 0, Math.PI * 2);
          ctx.fillStyle = `rgba(${ambRgb}, ${e.alpha})`;
          ctx.fill();
        }

        for (let i = cursorParticles.length - 1; i >= 0; i -= 1) {
          const p = cursorParticles[i];
          p.x += p.vx;
          p.y += p.vy;
          p.life -= p.decay;
          if (p.life <= 0) {
            cursorParticles.splice(i, 1);
            continue;
          }
          ctx.beginPath();
          const rad = Math.max(0.6, p.r * (p.kind === "cloud" ? (1.4 - p.life * 0.4) : p.life));
          ctx.arc(p.x, p.y, rad, 0, Math.PI * 2);
          ctx.fillStyle = `rgba(${p.color}, ${(p.life * 0.65).toFixed(3)})`;
          ctx.fill();
        }
      };
      window.__miloStartEmbers = () => {
        if (!emberRaf && !document.hidden && !document.body.classList.contains("op-calm-mode")) {
          emberRaf = requestAnimationFrame(drawEmbers);
        }
      };
      document.addEventListener("visibilitychange", () => {
        if (!document.hidden) window.__miloStartEmbers();
      });
      window.__miloStartEmbers();
    }
    const detailsBtn = document.getElementById("btn-details-toggle");
    if (detailsBtn) {
      detailsBtn.addEventListener("click", () => {
        const on = document.body.classList.toggle("show-turn-details");
        detailsBtn.classList.toggle("active", on);
      });
    }
    const focusBtn = document.getElementById("btn-focus-mode");
    if (focusBtn) focusBtn.addEventListener("click", toggleFocusMode);
    const headerMenuBtn = document.getElementById("btn-header-menu");
    if (headerMenuBtn) headerMenuBtn.addEventListener("click", toggleSidebar);
    const quickSettingsBtn = document.getElementById("btn-quick-settings");
    if (quickSettingsBtn) quickSettingsBtn.addEventListener("click", () => switchView("system"));

    document.addEventListener("pointerdown", (ev) => {
      const ripple = document.createElement("span");
      ripple.className = "haki-click-ripple";
      ripple.style.left = `${ev.clientX}px`;
      ripple.style.top = `${ev.clientY}px`;
      document.body.appendChild(ripple);
      setTimeout(() => ripple.remove(), 550);
    }, { passive: true });

    const fluidBlobs = Array.from(document.querySelectorAll(".op-fluid-blob")).map((elNode, idx) => ({
      el: elNode,
      x: window.innerWidth * 0.55,
      y: window.innerHeight * 0.42,
      ease: Math.max(0.08, 0.34 - idx * 0.048),
      baseR: Number(elNode.getAttribute("r") || 90),
    }));
    let targetX = window.innerWidth * 0.55;
    let targetY = window.innerHeight * 0.42;
    let fluidLoopRunning = false;

    function tickLiquidTrail() {
      let maxDelta = 0;
      let prevX = targetX;
      let prevY = targetY;
      for (let i = 0; i < fluidBlobs.length; i += 1) {
        const b = fluidBlobs[i];
        const dx = prevX - b.x;
        const dy = prevY - b.y;
        b.x += dx * b.ease;
        b.y += dy * b.ease;
        const speed = Math.hypot(dx, dy);
        if (speed > maxDelta) maxDelta = speed;
        const rDynamic = b.baseR + Math.min(48, speed * 0.38);
        b.el.setAttribute("cx", b.x.toFixed(1));
        b.el.setAttribute("cy", b.y.toFixed(1));
        b.el.setAttribute("r", rDynamic.toFixed(1));
        prevX = b.x;
        prevY = b.y;
      }
      if (maxDelta > 0.6) {
        requestAnimationFrame(tickLiquidTrail);
      } else {
        fluidLoopRunning = false;
      }
    }

    let rafPending = false;
    document.addEventListener("pointermove", (ev) => {
      targetX = ev.clientX;
      targetY = ev.clientY;
      spawnCharacterParticles(ev.clientX, ev.clientY);
      if (!fluidLoopRunning && fluidBlobs.length) {
        fluidLoopRunning = true;
        requestAnimationFrame(tickLiquidTrail);
      }
      if (rafPending) return;
      rafPending = true;
      requestAnimationFrame(() => {
        rafPending = false;
        document.documentElement.style.setProperty("--cursor-x", `${ev.clientX}px`);
        document.documentElement.style.setProperty("--cursor-y", `${ev.clientY}px`);
        const card = ev.target && ev.target.closest ? ev.target.closest(".poster-card, .turn-milo") : null;
        if (card) {
          const rect = card.getBoundingClientRect();
          card.style.setProperty("--mx", `${ev.clientX - rect.left}px`);
          card.style.setProperty("--my", `${ev.clientY - rect.top}px`);
        }
      });
    }, { passive: true });
    const topPres = document.getElementById("top-presence-pill");
    if (topPres) topPres.addEventListener("click", () => switchView("activity"));
    document.getElementById("drawer-close-btn").addEventListener("click", closeDrawer);
    document.getElementById("drawer-backdrop").addEventListener("click", (e) => {
      if (e.target.id === "drawer-backdrop") closeDrawer();
    });
    document.getElementById("palette-backdrop").addEventListener("click", (e) => {
      if (e.target.id === "palette-backdrop") closePalette();
    });

    const pInp = document.getElementById("palette-input");
    pInp.addEventListener("input", () => {
      state.paletteIndex = 0;
      state.paletteItems = buildPaletteItems(pInp.value);
      renderPaletteResults();
    });
    pInp.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        if (state.paletteItems.length) {
          state.paletteIndex = (state.paletteIndex + 1) % state.paletteItems.length;
          renderPaletteResults();
        }
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        if (state.paletteItems.length) {
          state.paletteIndex = (state.paletteIndex - 1 + state.paletteItems.length) % state.paletteItems.length;
          renderPaletteResults();
        }
      } else if (e.key === "Enter") {
        e.preventDefault();
        const item = state.paletteItems[state.paletteIndex];
        if (item) {
          closePalette();
          item.run();
        }
      }
    });

    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (state.paletteOpen) closePalette();
        else openPalette();
        return;
      }
      if (e.key === "Escape") {
        if (state.paletteOpen) {
          closePalette();
          return;
        }
        const drawerHidden = document.getElementById("drawer-backdrop").classList.contains("hidden");
        if (!drawerHidden) {
          closeDrawer();
          return;
        }
        if (state.focusMode) {
          toggleFocusMode();
          return;
        }
        return;
      }
      const tag = (document.activeElement?.tagName || "").toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select") return;
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === "[") toggleSidebar();
      if (e.key.toLowerCase() === "f") toggleFocusMode();
      if (e.key >= "1" && e.key <= "6") switchView(VIEW_ORDER[Number(e.key) - 1]);
    });

    document.getElementById("unlock-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const tokenVal = document.getElementById("unlock-token-input").value.trim();
      try {
        const res = await apiFetch("/api/auth/unlock", {
          method: "POST",
          body: JSON.stringify({ token: tokenVal }),
        });
        state.csrfToken = res.csrf_token;
        document.getElementById("unlock-overlay").classList.add("hidden");
        await Promise.all([loadVoiceCapabilities(), loadDay().catch(() => null), loadAgents().catch(() => null), refreshActiveAndOverview()]);
      } catch (err) {
        showToast(err.message, true);
      }
    });

    try {
      const sess = await apiFetch("/api/session");
      state.csrfToken = sess.csrf_token || "";
      const hashView = window.location.hash.replace(/^#/, "");
      const target = hashView && VIEW_LABELS[hashView] ? hashView : "chat";
      await Promise.all([loadVoiceCapabilities(), loadDay().catch(() => null), loadAgents().catch(() => null)]);
      await switchView(target);
      await loadOverview();
    } catch {
      /* Unlock modal shown cleanly */
    }

    state.pollTimer = setInterval(() => {
      if (document.hidden || !state.csrfToken) return;
      loadOverview(true).catch(() => {});
    }, 5000);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
