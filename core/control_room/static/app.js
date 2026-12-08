(() => {
  "use strict";

  const VIEW_ORDER = ["chat", "home", "missions", "approvals", "workspaces", "notifications", "system"];
  const VIEW_LABELS = {
    chat: "Companion Chat",
    home: "Overview",
    missions: "Tasks & Reminders",
    approvals: "Approvals",
    workspaces: "Memory",
    notifications: "Activity",
    system: "Advanced Settings",
  };

  const state = {
    activeView: "chat",
    csrfToken: "",
    sidebarCollapsed: false,
    focusMode: false,
    allowAi: true,
    aiRequestInFlight: false,
    composerListening: false,
    composerDraft: "",
    autoSpeak: false,
    isSpeaking: false,
    micListening: false,
    recognition: null,
    lastSpokenMessageId: null,
    completedPulseUntil: 0,
    prevCompletedCount: null,
    overview: null,
    missions: null,
    missionGroup: "all",
    missionSearch: "",
    approvals: null,
    includeHistoricalApprovals: true,
    notifications: null,
    notifFilter: "all",
    system: null,
    credentials: null,
    memory: null,
    memorySearch: "",
    chatMessages: [],
    goalCatalog: null,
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
    if (h < 12) return "Good morning, Daksh.";
    if (h < 17) return "Good afternoon, Daksh.";
    return "Good evening, Daksh.";
  }

  function formatTime(iso) {
    if (!iso) return "-";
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
    let t = String((ms && ms.title) || "");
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

  function stripTextForSpeech(text) {
    return String(text || "")
      .replace(/```[\s\S]*?```/g, " ")
      .replace(/`([^`]*)`/g, "$1")
      .replace(/[*_#>-]/g, " ")
      .replace(/\s+/g, " ")
      .trim();
  }

  function refreshVoiceUiState() {
    document.querySelectorAll(".voice-stop-btn").forEach((btn) => {
      btn.style.display = state.isSpeaking ? "inline-flex" : "none";
    });
    document.querySelectorAll(".voice-mic-btn").forEach((btn) => {
      btn.classList.toggle("active", Boolean(state.micListening));
      btn.textContent = state.micListening ? "Listening..." : "Mic";
    });
  }

  async function stopSpeaking(notifyBackend = true) {
    try {
      if (window.speechSynthesis && typeof window.speechSynthesis.cancel === "function") {
        window.speechSynthesis.cancel();
      }
    } catch {
      /* ignore browser speechSynthesis errors */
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
    const clean = stripTextForSpeech(rawText);
    if (!clean) return;
    await stopSpeaking(true);
    state.isSpeaking = true;
    refreshVoiceUiState();

    const synth = window.speechSynthesis;
    const voices = synth && typeof synth.getVoices === "function" ? synth.getVoices() : [];
    if (synth && voices && voices.length > 0 && typeof window.SpeechSynthesisUtterance === "function") {
      try {
        const utt = new window.SpeechSynthesisUtterance(clean.slice(0, 1200));
        utt.rate = 1.02;
        utt.onend = () => {
          state.isSpeaking = false;
          refreshVoiceUiState();
        };
        utt.onerror = () => {
          state.isSpeaking = false;
          refreshVoiceUiState();
        };
        synth.speak(utt);
        return;
      } catch {
        /* fall back to Windows local SAPI endpoint */
      }
    }

    try {
      await apiFetch("/api/voice/speak", {
        method: "POST",
        body: JSON.stringify({ text: clean.slice(0, 1200), rate: 1 }),
      });
    } catch (err) {
      showToast(err.message || "Voice playback unavailable.", true);
    } finally {
      state.isSpeaking = false;
      refreshVoiceUiState();
    }
  }

  function startMicInput(ta, onSend) {
    stopSpeaking(true);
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
      showToast("Voice input isn't supported in this browser window — you can type here anytime.");
      return;
    }

    try {
      const rec = new SpeechRec();
      rec.continuous = false;
      rec.interimResults = true;
      rec.lang = "en-IN";
      state.recognition = rec;
      state.micListening = true;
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
        if (finalTranscript.trim() && typeof onSend === "function") {
          onSend(finalTranscript.trim());
        }
      };
      rec.start();
    } catch {
      state.micListening = false;
      refreshVoiceUiState();
      showToast("Could not start microphone input. Typing remains ready.");
    }
  }

  function showToast(msg, isError = false) {
    const banner = document.getElementById("toast-banner");
    banner.textContent = msg;
    banner.className = isError ? "toast-banner error" : "toast-banner";
    setTimeout(() => {
      if (banner.textContent === msg) banner.classList.add("hidden");
    }, 4500);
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
      throw new Error(data.detail || `Request failed (${resp.status})`);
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

  /* SAFE DOM RICH PROSE FORMATTER (NO innerHTML) */
  function appendFormattedInline(parent, text) {
    const tokens = String(text || "").split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
    for (const part of tokens) {
      if (!part) continue;
      if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
        parent.appendChild(el("strong", "", part.slice(2, -2)));
      } else if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
        parent.appendChild(el("code", "", part.slice(1, -1)));
      } else {
        parent.appendChild(document.createTextNode(part));
      }
    }
  }

  function renderRichText(container, text) {
    const lines = String(text || "").split("\n");
    let ul = null;
    const flushList = () => {
      if (ul) {
        container.appendChild(ul);
        ul = null;
      }
    };
    for (const raw of lines) {
      const trimmed = raw.trim();
      if (!trimmed) {
        flushList();
        continue;
      }
      if (trimmed.startsWith("- ") || trimmed.startsWith("• ")) {
        if (!ul) ul = document.createElement("ul");
        const li = document.createElement("li");
        appendFormattedInline(li, trimmed.slice(2));
        ul.appendChild(li);
      } else {
        flushList();
        const p = document.createElement("p");
        appendFormattedInline(p, raw);
        container.appendChild(p);
      }
    }
    flushList();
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

  function renderDiffViewer(diffText) {
    const box = el("div", "diff-box");
    const lines = String(diffText || "").split("\n");
    for (const ln of lines) {
      let cls = "diff-line";
      if (ln.startsWith("=== ") || ln.startsWith("--- ") || ln.startsWith("+++ ")) cls += " diff-file";
      else if (ln.startsWith("@@")) cls += " diff-hunk";
      else if (ln.startsWith("+")) cls += " diff-add";
      else if (ln.startsWith("-")) cls += " diff-del";
      box.appendChild(el("span", cls, ln));
    }
    return box;
  }

  function updateHeaderAndBadges(ov) {
    if (!ov) return;
    const status = ov.status || {};
    const ctrl = status.runner_control || {};
    const counts = ov.counts || {};
    const pres = ov.presence || { state: "idle", label: "Ready" };

    if (state.prevCompletedCount !== null && (counts.completed || 0) > state.prevCompletedCount) {
      triggerCompletionPulse();
      showToast("Mission verification completed cleanly.");
    }
    state.prevCompletedCount = counts.completed || 0;

    const dot = document.getElementById("top-status-dot");
    dot.className = "status-dot";
    if (pres.state === "idle" || pres.state === "working" || pres.state === "completed") {
      if (!ctrl.stopped_by_founder && !ctrl.paused) dot.classList.add("ok");
      else dot.classList.add("warn");
    } else if (pres.state === "approval" || pres.state === "waiting") {
      dot.classList.add("warn");
    } else if (pres.state === "error") {
      dot.classList.add("danger");
    }

    const rawLabel = String(pres.label || "Ready");
    const friendlyMap = {
      IDLE: "Ready",
      RUNNING: "Working",
      PAUSED_QUOTA: "Paused (Quota)",
      STOPPED: "Offline",
      AWAITING_APPROVAL: "Needs Review",
      AWAITING_FOUNDER_DECISION: "Needs Review",
    };
    document.getElementById("top-status-label").textContent = friendlyMap[rawLabel.toUpperCase()] || rawLabel;
    const gLabel = document.getElementById("guardrail-label");
    if (gLabel) {
      gLabel.textContent = "Private · Local Companion";
    }

    const quickBtn = document.getElementById("btn-quick-pause");
    if (ctrl.paused || ctrl.stopped_by_founder) {
      quickBtn.textContent = "Resume";
      quickBtn.dataset.action = "resume";
      quickBtn.className = "btn btn-accent btn-sm";
    } else {
      quickBtn.textContent = "Pause";
      quickBtn.dataset.action = "pause";
      quickBtn.className = "btn btn-subtle btn-sm";
    }

    const bMissions = document.getElementById("badge-missions");
    const activeTotal = (counts.active || 0) + (counts.queued || 0);
    bMissions.textContent = String(activeTotal);
    bMissions.classList.toggle("hidden", activeTotal === 0);

    const bApprovals = document.getElementById("badge-approvals");
    const actionablePend =
      (counts.actionable_pending_proposals ?? counts.pending_proposals ?? 0) + (counts.pending_subtask_gates || 0);
    bApprovals.textContent = String(actionablePend);
    bApprovals.classList.toggle("hidden", actionablePend === 0);

    const bNotifs = document.getElementById("badge-notifications");
    const unread = counts.unread_notifications || 0;
    bNotifs.textContent = String(unread);
    bNotifs.classList.toggle("hidden", unread === 0);

    syncLivePresenceMarks();
  }

  /* SLIDE-OVER APPROVAL REVIEW DRAWER */
  function closeDrawer() {
    document.getElementById("drawer-backdrop").classList.add("hidden");
  }

  function openProposalDrawer(proposal) {
    const backdrop = document.getElementById("drawer-backdrop");
    const eyebrow = document.getElementById("drawer-eyebrow");
    const titleEl = document.getElementById("drawer-title");
    const body = document.getElementById("drawer-body");
    const footer = document.getElementById("drawer-footer");
    clearNode(body);
    clearNode(footer);

    eyebrow.textContent = `${proposal.is_historical_demo ? "Historical Demo" : "Code Proposal"} · ${proposal.status}`;
    titleEl.textContent = proposal.title || proposal.proposal_id;

    const tagRow = el("div", "row-gap");
    tagRow.appendChild(el("span", tagClassForState(proposal.status), proposal.status));
    if (proposal.is_historical_demo) tagRow.appendChild(el("span", "tag", "Archived Demo Entry"));
    tagRow.appendChild(el("span", "tag", proposal.founder_approved ? "Approved" : "Unapplied until sign-off"));
    body.appendChild(tagRow);

    if (proposal.description) {
      body.appendChild(el("p", "muted-copy", proposal.description));
    }

    const prev = proposal.preview || {};
    const scopeBox = el("div", "row-item");
    scopeBox.appendChild(el("strong", "", "Target Files & Static Validation"));
    scopeBox.appendChild(
      el("div", "subtle-id", (proposal.target_files || []).join(", ") || "Read-only proposal (no file targets)")
    );
    const checksWrap = el("div", "row-gap");
    checksWrap.appendChild(el("span", "tag tag-ok", `Verification: ${prev.preview_status || "LOADED"}`));
    for (const chk of prev.static_checks || []) {
      const ok = chk.ast_valid && chk.compile_valid;
      checksWrap.appendChild(
        el("span", ok ? "tag tag-ok" : "tag tag-danger", `${chk.file}: ${ok ? "AST & Compile OK" : "Syntax error"}`)
      );
    }
    scopeBox.appendChild(checksWrap);
    if (prev.preview_error) scopeBox.appendChild(el("div", "muted-copy", prev.preview_error));
    body.appendChild(scopeBox);

    if (prev.has_diffs) {
      body.appendChild(el("strong", "", "Proposed Diff"));
      body.appendChild(renderDiffViewer(prev.combined_diff));
    } else {
      body.appendChild(el("div", "row-item", "No unified diff attached."));
    }

    const tech = el("details", "disclosure");
    tech.appendChild(el("summary", "", "Technical metadata & predicted SHA-256 hashes"));
    const techLines = [`Proposal ID: ${proposal.proposal_id}`, `Created: ${formatTime(proposal.created_at)}`];
    for (const [fp, h] of Object.entries(prev.predicted_hashes || {})) {
      techLines.push(`${fp}: ${h}`);
    }
    tech.appendChild(el("div", "subtle-id", techLines.join(" · ")));
    body.appendChild(tech);

    if (proposal.status === "AWAITING_APPROVAL") {
      const rej = el("button", "btn btn-danger", "Reject");
      rej.type = "button";
      rej.addEventListener("click", async () => {
        const done = await handleProposalDecision(proposal, "reject");
        if (done) closeDrawer();
      });
      const app = el("button", "btn btn-accent", "Approve Proposal");
      app.type = "button";
      app.addEventListener("click", async () => {
        const done = await handleProposalDecision(proposal, "approve");
        if (done) closeDrawer();
      });
      footer.appendChild(rej);
      footer.appendChild(app);
    } else {
      footer.appendChild(el("span", "muted-copy", `Recorded status: ${proposal.status}`));
    }

    backdrop.classList.remove("hidden");
  }

  /* CONVERSATION RENDERER */
  function buildConversationNodes(messages, limitCount = 40) {
    const frag = document.createDocumentFragment();
    const slice = messages.slice(-limitCount);
    for (const m of slice) {
      const turn = el("div", `turn ${m.role === "founder" ? "turn-founder" : "turn-milo"}`);
      const meta = el("div", "turn-meta");
      meta.appendChild(el("span", "turn-sender", m.role === "founder" ? "Daksh" : "MILO"));
      meta.appendChild(el("span", "subtle-id", formatTime(m.created_at)));
      if (m.role !== "founder" && m.content) {
        const spkBtn = el("button", "btn btn-subtle btn-xs voice-btn", "Speak");
        spkBtn.type = "button";
        spkBtn.title = "Listen to MILO";
        spkBtn.addEventListener("click", () => speakText(m.content));
        meta.appendChild(spkBtn);
      }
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
          pCard.appendChild(
            el("div", "subtle-id", filesList.map((f) => f.path).filter(Boolean).join(" · "))
          );
        }
        if (dp.preview_text) {
          const pre = el("pre", "preview-excerpt", dp.preview_text);
          pCard.appendChild(pre);
        }
        turn.appendChild(pCard);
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

      if (m.role !== "founder" && m.mode) {
        const det = el("details", "disclosure");
        const meta = m.metadata || {};
        const isAi = m.mode === "ai_read_only" || String(m.mode).startsWith("ai_tool_intent") || Boolean(meta.provider) || Number(m.tokens_used || 0) > 0;
        const routeInfo = isAi && meta.provider && meta.model ? ` · ${meta.provider}:${meta.model}` : "";
        det.appendChild(
          el("summary", "", `${isAi ? "AI reply" : "Local"}${routeInfo} · ${m.tokens_used || 0} tok`)
        );
        det.appendChild(
          el("div", "subtle-id", `Source: ${isAi ? "Eligible Free Provider" : "Local Companion (no AI tokens)"} · Mode: ${m.mode}${meta.usage_source ? ` · ${meta.usage_source}` : ""}`)
        );
        if (meta.route_decision && meta.route_decision.decision_reason) {
          det.appendChild(el("div", "subtle-id", `Route: ${meta.route_decision.decision_reason}`));
        }
        turn.appendChild(det);
      }
      frag.appendChild(turn);
    }
    return frag;
  }

  function buildComposerCard(quickPrompts, placeholderText) {
    const surface = el("form", "composer-surface");
    const ta = document.createElement("textarea");
    ta.className = "composer-textarea";
    ta.placeholder = placeholderText;
    ta.rows = 2;
    ta.value = state.composerDraft || "";

    ta.addEventListener("pointerdown", () => {
      state.composerListening = true;
      syncLivePresenceMarks();
    });
    ta.addEventListener("focus", () => {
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
      syncLivePresenceMarks();
    });
    ta.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        surface.requestSubmit();
      }
    });
    surface.appendChild(ta);

    const chips = el("div", "action-chips");
    for (const [label, promptText] of quickPrompts) {
      const c = el("button", "action-chip", label);
      c.type = "button";
      c.addEventListener("click", async () => {
        if (promptText === "__OPEN_APPROVALS__") {
          switchView("approvals");
          return;
        }
        if (promptText === "__OPEN_MISSIONS__") {
          switchView("missions");
          return;
        }
        if (promptText === "__INSPECT_TOP_PROPOSAL__") {
          await loadApprovals();
          const props = state.approvals?.proposals || [];
          const top = props.find((x) => !x.is_historical_demo && x.status === "AWAITING_APPROVAL") || props[0];
          if (top) openProposalDrawer(top);
          else switchView("approvals");
          return;
        }
        sendChatMessage(promptText, false);
      });
      chips.appendChild(c);
    }
    surface.appendChild(chips);

    const footer = el("div", "composer-footer");
    const togglesRow = el("div", "row-gap");
    const aiLabel = el("label", "checkbox-label");
    const aiChk = document.createElement("input");
    aiChk.type = "checkbox";
    aiChk.checked = state.allowAi;
    aiChk.addEventListener("change", () => {
      state.allowAi = aiChk.checked;
    });
    aiLabel.appendChild(aiChk);
    aiLabel.appendChild(el("span", "", "AI Companion (Quota-safe $0.00)"));
    togglesRow.appendChild(aiLabel);

    const voiceLabel = el("label", "checkbox-label");
    const voiceChk = document.createElement("input");
    voiceChk.type = "checkbox";
    voiceChk.checked = state.autoSpeak;
    voiceChk.addEventListener("change", () => {
      state.autoSpeak = voiceChk.checked;
      if (!state.autoSpeak) stopSpeaking(true);
    });
    voiceLabel.appendChild(voiceChk);
    voiceLabel.appendChild(el("span", "", "Voice Replies"));
    togglesRow.appendChild(voiceLabel);
    footer.appendChild(togglesRow);

    const sendRow = el("div", "row-gap");
    const stopVoiceBtn = el("button", "btn btn-subtle btn-sm voice-stop-btn", "Stop Voice");
    stopVoiceBtn.type = "button";
    stopVoiceBtn.style.display = state.isSpeaking ? "inline-flex" : "none";
    stopVoiceBtn.addEventListener("click", () => stopSpeaking(true));
    sendRow.appendChild(stopVoiceBtn);

    const micBtn = el("button", "btn btn-subtle btn-sm voice-btn voice-mic-btn", state.micListening ? "Listening..." : "Mic");
    micBtn.type = "button";
    micBtn.title = "Speak your message (free browser speech)";
    if (state.micListening) micBtn.classList.add("active");
    micBtn.addEventListener("click", () => startMicInput(ta));
    sendRow.appendChild(micBtn);

    sendRow.appendChild(el("span", "subtle-id", "Enter to send"));
    const sendBtn = el("button", "btn btn-accent btn-sm", state.aiRequestInFlight ? "Thinking..." : "Send");
    sendBtn.type = "submit";
    sendBtn.disabled = state.aiRequestInFlight;
    sendRow.appendChild(sendBtn);
    footer.appendChild(sendRow);

    surface.appendChild(footer);
    surface.addEventListener("submit", async (e) => {
      e.preventDefault();
      const val = ta.value.trim();
      if (!val) return;
      ta.value = "";
      state.composerDraft = "";
      state.composerListening = false;
      await sendChatMessage(val, false);
    });
    return surface;
  }

  /* 1. HOME EXPERIENCE (CONVERSATION-FIRST, ZERO EMPTY BOXES) */
  function renderHome() {
    const pane = document.getElementById("view-home");
    clearNode(pane);

    const ov = state.overview;
    if (!ov) {
      const sk = el("div", "home-canvas");
      sk.appendChild(el("div", "skeleton"));
      sk.appendChild(el("div", "skeleton"));
      pane.appendChild(sk);
      return;
    }

    const pres = ov.presence || { state: "idle", headline: "Standing by cleanly." };
    const effectiveState = computeEffectivePresence();
    const counts = ov.counts || {};
    const hasMessages = (state.chatMessages || []).length > 0;

    const canvas = el("div", `home-canvas${hasMessages ? " has-history" : ""}`);

    // Signature Hero
    const hero = el("div", "presence-hero");
    hero.appendChild(createPresenceMark(effectiveState, false));
    const heroText = el("div", "hero-text");
    heroText.appendChild(el("h1", "hero-greeting", greetingForHour()));
    heroText.appendChild(
      el(
        "div",
        "hero-status-line",
        state.aiRequestInFlight
          ? "Thinking through your question..."
          : pres.headline
      )
    );
    hero.appendChild(heroText);
    canvas.appendChild(hero);

    // State-Aware Quick Prompts
    const actionableProps = ov.actionable_proposals_preview || [];
    const quickPrompts = [
      ["What are you working on?", "What is MILO's current status?"],
      ...(actionableProps.length ? [[`Review: ${actionableProps[0].title.slice(0, 32)}...`, "__INSPECT_TOP_PROPOSAL__"]] : []),
      ["Daily mission briefing", "Give me the daily mission briefing"],
      ["Build fashion website", "Build autonomous website for AURELIA luxury brand"],
      ["Show recent accomplishments", "Show recent task results"],
      ["Autonomy boundaries", "Explain MILO's autonomy boundaries and capabilities"],
    ];

    canvas.appendChild(
      buildComposerCard(
        quickPrompts,
        "Ask MILO what is running, inspect a proposal, or propose an allowlisted development goal..."
      )
    );

    // Active Live Mission Progress Strip (Pinned cleanly above thread while working)
    const activeMs = ov.active_missions || [];
    if (activeMs.length) {
      const topMs = activeMs[0];
      const prog = topMs.progress || { completed: 0, total: 1, percent: 0 };
      const activeBox = el("div", "active-mission-banner");
      const ah = el("div", "row-between nowrap");
      ah.appendChild(el("strong", "", `Active: ${cleanDisplayTitle(topMs)}`));
      ah.appendChild(el("span", tagClassForState(topMs.state), `${prog.completed}/${prog.total} steps`));
      activeBox.appendChild(ah);

      const track = el("div", "progress-track");
      const fill = el("div", "progress-fill");
      fill.style.width = `${Math.max(8, prog.percent)}%`;
      track.appendChild(fill);
      activeBox.appendChild(track);

      if (prog.current_step) {
        activeBox.appendChild(el("div", "muted-copy", `Current step: ${prog.current_step}`));
      }
      const detSteps = el("details", "disclosure");
      detSteps.appendChild(el("summary", "", "Expand live execution steps"));
      const wrap = el("div", "stack-gap");
      for (const s of topMs.subtasks || []) {
        const line = el("div", "row-between nowrap");
        line.appendChild(el("span", "muted-copy", s.title));
        line.appendChild(el("span", tagClassForState(s.state), s.state));
        wrap.appendChild(line);
      }
      detSteps.appendChild(wrap);
      activeBox.appendChild(detSteps);
      canvas.appendChild(activeBox);
    }

    // Autonomous Development Campaign Banner
    const camp = ov.active_campaign;
    if (camp) {
      const campBox = el("div", "surface stack-gap");
      const ch = el("div", "surface-head");
      ch.appendChild(el("h2", "surface-title", `Campaign: ${camp.title || camp.campaign_id}`));
      ch.appendChild(el("span", tagClassForState(camp.status), camp.status));
      campBox.appendChild(ch);

      const meta = el("div", "subtle-id");
      meta.textContent = `ID: ${camp.campaign_id} · Model Calls: ${camp.actual_model_calls}/${camp.max_model_calls} · Tokens: ${camp.total_tokens_consumed}`;
      campBox.appendChild(meta);

      const gList = el("div", "stack-gap");
      for (const g of camp.goals || []) {
        const row = el("div", "row-between nowrap");
        const left = el("div", "row-gap nowrap");
        left.appendChild(el("span", tagClassForState(g.status), g.status));
        left.appendChild(el("span", "normal-copy", `${g.title} (${g.proposal_id || "staging"})`));
        row.appendChild(left);
        const passBadge = el("span", g.sandbox_test_passed ? "tag tag-completed" : "tag tag-queued", g.sandbox_test_passed ? "Sandbox: PASS" : "Sandbox: PENDING");
        row.appendChild(passBadge);
        gList.appendChild(row);
      }
      campBox.appendChild(gList);

      if (camp.status === "AWAITING_FOUNDER_REVIEW" || (camp.consolidated_review && camp.consolidated_review.ready_for_review)) {
        const reviewBox = el("div", "surface-highlight stack-gap");
        reviewBox.appendChild(el("strong", "", "Consolidated Founder Review Gate"));
        reviewBox.appendChild(el("p", "muted-copy", "All pilot goals executed unattended by MILO AI worker and verified in Win32 AppContainer sandbox. Explicit founder authorization is required to approve or reject."));
        const btnRow = el("div", "row-gap");
        const approveBtn = el("button", "btn btn-primary btn-sm", "Approve Campaign Proposals");
        approveBtn.type = "button";
        approveBtn.addEventListener("click", async () => {
          approveBtn.disabled = true;
          try {
            await apiFetch(`/api/campaign/${encodeURIComponent(camp.campaign_id)}/decide`, {
              method: "POST",
              body: JSON.stringify({ decision: "APPROVED", notes: "Approved by founder via Control Room" }),
            });
            showToast("Campaign approved! Proposals updated.", "success");
            await loadOverview();
          } catch (err) {
            showToast(`Approval failed: ${err.message}`, "error");
            approveBtn.disabled = false;
          }
        });
        const rejectBtn = el("button", "btn btn-subtle btn-sm", "Reject Campaign");
        rejectBtn.type = "button";
        rejectBtn.addEventListener("click", async () => {
          rejectBtn.disabled = true;
          try {
            await apiFetch(`/api/campaign/${encodeURIComponent(camp.campaign_id)}/decide`, {
              method: "POST",
              body: JSON.stringify({ decision: "REJECTED", notes: "Rejected by founder via Control Room" }),
            });
            showToast("Campaign rejected.", "info");
            await loadOverview();
          } catch (err) {
            showToast(`Rejection failed: ${err.message}`, "error");
            rejectBtn.disabled = false;
          }
        });
        btnRow.appendChild(approveBtn);
        btnRow.appendChild(rejectBtn);
        reviewBox.appendChild(btnRow);
        campBox.appendChild(reviewBox);
      }
      canvas.appendChild(campBox);
    }

    // Inline Conversation Stream (ONLY appears cleanly once messages exist)
    if (hasMessages) {
      const stream = el("div", "thread-stream");
      const sHead = el("div", "thread-stream-head");
      sHead.appendChild(el("h2", "editorial-label", "Conversation"));
      const fullBtn = el("button", "btn btn-subtle btn-sm", "Expand full chat");
      fullBtn.type = "button";
      fullBtn.addEventListener("click", () => switchView("chat"));
      sHead.appendChild(fullBtn);
      stream.appendChild(sHead);

      const listEl = el("div", "thread-list");
      listEl.appendChild(buildConversationNodes(state.chatMessages, 10));
      stream.appendChild(listEl);
      listEl.scrollTop = listEl.scrollHeight;
      canvas.appendChild(stream);
    }

    // Ready for Decision (Editorial Hairline Section, hidden in Focus Mode)
    const demoCount = counts.historical_demo_proposals || 0;
    const gatesPending = counts.pending_subtask_gates || 0;
    if (actionableProps.length || gatesPending || demoCount) {
      const decSec = el("div", "editorial-section focus-hide");
      const dHead = el("div", "editorial-head");
      dHead.appendChild(el("h2", "editorial-label", "Ready for Your Decision"));
      const openAll = el("button", "btn btn-subtle btn-sm", "All approvals");
      openAll.type = "button";
      openAll.addEventListener("click", () => switchView("approvals"));
      dHead.appendChild(openAll);
      decSec.appendChild(dHead);

      const list = el("div", "editorial-list");
      for (const p of actionableProps) {
        const row = el("div", "editorial-row clickable");
        row.addEventListener("click", async () => {
          await loadApprovals();
          const full = (state.approvals?.proposals || []).find((x) => x.proposal_id === p.proposal_id) || p;
          openProposalDrawer(full);
        });
        const main = el("div", "editorial-row-main");
        main.appendChild(el("span", "editorial-row-title", p.title));
        main.appendChild(
          el("span", "muted-copy", `Code proposal · ${(p.target_files || []).join(", ") || "read-only"}`)
        );
        row.appendChild(main);
        row.appendChild(el("span", "tag tag-warn", "Inspect Diff"));
        list.appendChild(row);
      }
      if (gatesPending > 0) {
        const row = el("div", "editorial-row clickable");
        row.addEventListener("click", () => switchView("approvals"));
        const main = el("div", "editorial-row-main");
        main.appendChild(el("span", "editorial-row-title", `${gatesPending} milestone gate(s) awaiting confirmation`));
        main.appendChild(el("span", "muted-copy", "Execution paused safely before code modification."));
        row.appendChild(main);
        row.appendChild(el("span", "tag tag-warn", "Review Gates"));
        list.appendChild(row);
      }
      decSec.appendChild(list);

      if (demoCount > 0) {
        const note = el(
          "div",
          "subtle-id",
          `${demoCount} historical demo proposal(s) archived separately in Approvals.`
        );
        decSec.appendChild(note);
      }
      canvas.appendChild(decSec);
    }

    // Recent Verified Accomplishments (Editorial Hairline Section, hidden in Focus Mode)
    const comp = ov.completed_missions || [];
    const accSec = el("div", "editorial-section focus-hide");
    const aHead = el("div", "editorial-head");
    aHead.appendChild(el("h2", "editorial-label", "Recent Verified Accomplishments"));
    const tlBtn = el("button", "btn btn-subtle btn-sm", "Missions");
    tlBtn.type = "button";
    tlBtn.addEventListener("click", () => switchView("missions"));
    aHead.appendChild(tlBtn);
    accSec.appendChild(aHead);

    const aList = el("div", "editorial-list");
    for (const m of comp.slice(0, 3)) {
      const row = el("div", "editorial-row clickable");
      row.addEventListener("click", () => switchView("missions"));
      const main = el("div", "editorial-row-main");
      main.appendChild(el("span", "editorial-row-title", cleanDisplayTitle(m)));
      main.appendChild(el("span", "subtle-id", formatTime(m.updated_at || m.created_at)));
      row.appendChild(main);
      row.appendChild(el("span", "tag tag-ok", "Verified"));
      aList.appendChild(row);
    }
    if (!comp.length) {
      aList.appendChild(el("div", "muted-copy", "No completed missions recorded yet."));
    }
    accSec.appendChild(aList);
    canvas.appendChild(accSec);

    // Daily Mission Briefing Entry (M18.1 visible card in Home)
    if (ov.latest_briefing) {
      const lb = ov.latest_briefing;
      const bSec = el("div", "editorial-section focus-hide");
      const bHead = el("div", "editorial-head");
      bHead.appendChild(el("h2", "editorial-label", `Daily Mission Briefing · ${lb.briefing_date}`));
      const genBtn = el("button", "btn btn-subtle btn-sm", "Generate New");
      genBtn.type = "button";
      genBtn.addEventListener("click", async () => {
        try {
          await apiFetch("/api/briefings/generate", { method: "POST" });
          showToast("Generated new mission briefing", "ok");
          await loadOverview();
        } catch (err) {
          showToast(`Briefing error: ${err.message}`, "error");
        }
      });
      bHead.appendChild(genBtn);
      bSec.appendChild(bHead);

      const bCard = el("div", "editorial-row");
      const bMain = el("div", "editorial-row-main");
      bMain.appendChild(el("span", "editorial-row-title", `Briefing ${lb.briefing_id} (${lb.generation_type})`));
      const firstLine = (lb.narrative || "").split("\n").find((ln) => ln.startsWith("**Status:")) || "Operational status verified.";
      bMain.appendChild(el("span", "muted-copy", firstLine));
      bCard.appendChild(bMain);

      const viewBtn = el("button", "btn btn-subtle btn-sm", "Read Full Briefing");
      viewBtn.type = "button";
      viewBtn.addEventListener("click", () => {
        switchView("chat");
        submitComposerMessage("Give me the daily mission briefing");
      });
      bCard.appendChild(viewBtn);

      bSec.appendChild(bCard);
      canvas.appendChild(bSec);
    }

    // Autonomous Mission Launcher & Live Delivery Center (M20)
    const missionSec = el("div", "editorial-section focus-hide");
    const mSurface = el("div", "mission-launcher-surface");

    // 1. Header & Governance Badges
    const mHead = el("div", "mission-launcher-header");
    const mHeadLeft = el("div", "mission-launcher-header-left");
    const mTitle = el("div", "mission-launcher-title");
    mTitle.innerHTML = `<span style="color:var(--accent);">⚡</span> One-Click Autonomous Mission Launcher`;
    mHeadLeft.appendChild(mTitle);

    const mBadges = el("div", "mission-launcher-badges");
    mBadges.appendChild(el("span", "tag tag-ok", `Workspace: ${ov.workspace_name || "Isolated"}`));
    mBadges.appendChild(el("span", "tag tag-accent", "Budget: $0.00 · Task-Aware Router"));
    mBadges.appendChild(el("span", "tag", "Pipeline: 6-Step Autonomous Loop"));
    mHeadLeft.appendChild(mBadges);
    mHead.appendChild(mHeadLeft);

    // 2. Mission Intake Form
    const mForm = el("div", "mission-intake-form");
    const pillGroup = el("div", "preset-pill-group");
    pillGroup.appendChild(el("span", "muted-copy", "Presets:"));

    const presets = [
      { name: "NOVA Horology (Cached Replay)", obj: "Build NOVA Horology luxury timepiece showcase with responsive layouts and simulated consultation" },
      { name: "AURELIA Luxury Fashion", obj: "Build AURELIA haute couture fashion landing page with responsive layouts and consultation form" },
      { name: "Custom Website Goal", obj: "" }
    ];

    const objInput = document.createElement("input");
    objInput.type = "text";
    objInput.className = "input";
    objInput.placeholder = "Enter bounded website development objective...";
    objInput.value = presets[0].obj;

    presets.forEach((p, idx) => {
      const pill = el("button", "preset-pill" + (idx === 0 ? " active" : ""), p.name);
      pill.type = "button";
      pill.addEventListener("click", () => {
        mForm.querySelectorAll(".preset-pill").forEach(b => b.classList.remove("active"));
        pill.classList.add("active");
        if (p.obj) objInput.value = p.obj;
        else objInput.focus();
      });
      pillGroup.appendChild(pill);
    });
    mForm.appendChild(pillGroup);

    const formRow = el("div", "mission-form-row");
    formRow.appendChild(objInput);

    const launchBtn = el("button", "btn btn-accent btn-sm", "Confirm & Launch Mission");
    launchBtn.type = "button";
    formRow.appendChild(launchBtn);
    mForm.appendChild(formRow);

    const authRow = el("div", "action-row");
    const authLbl = el("label", "checkbox-label");
    const authChk = document.createElement("input");
    authChk.type = "checkbox";
    authChk.checked = true;
    authLbl.appendChild(authChk);
    authLbl.appendChild(el("span", "muted-copy", "Founder Authorization: Auto-dispatch 6-step loop without repeated IDE prompts (audible 3-beep alert on completion)"));
    authRow.appendChild(authLbl);
    mForm.appendChild(authRow);

    launchBtn.addEventListener("click", async () => {
      const objText = objInput.value.trim();
      if (!objText) {
        showToast("Please enter an objective description.", "error");
        return;
      }
      try {
        launchBtn.disabled = true;
        launchBtn.textContent = "Dispatching...";
        showToast("Submitting autonomous development mission...", "info");
        await apiFetch("/api/goals/submit", {
          method: "POST",
          body: JSON.stringify({
            template: "autonomous_dev_loop",
            goal_text: objText,
            title: `Autonomous Build: ${objText.slice(0, 50)}`,
            approved: authChk.checked
          })
        });
        showToast("Autonomous mission authorized and queued for resident supervisor!", "ok");
        await loadOverview();
      } catch (err) {
        showToast(`Mission submission error: ${err.message}`, "error");
      } finally {
        launchBtn.disabled = false;
        launchBtn.textContent = "Confirm & Launch Mission";
      }
    });

    mSurface.appendChild(mHead);
    mSurface.appendChild(mForm);

    // 3. 6-Step Pipeline Tracker
    const trackerBox = el("div", "pipeline-tracker-box");
    const trHead = el("div", "surface-head");
    trHead.appendChild(el("span", "editorial-label", "Autonomous Execution Pipeline"));

    // Check if an autonomous mission is currently active
    const activeDevMs = (ov.active_missions || []).find(m =>
      (m.title && (m.title.includes("Autonomous") || m.title.includes("SITE") || m.title.includes("NOVA") || m.title.includes("AURELIA"))) ||
      (m.milestone_id && m.milestone_id.includes("AUTONOMOUS"))
    );

    const stepsRow = el("div", "pipeline-steps-row");
    const stepDefs = [
      { key: "REQ", num: "01", name: "Requirements", subids: ["S1-REQ", "STEP-1-REQUIREMENTS"] },
      { key: "IMPL", num: "02", name: "Implementation", subids: ["S2-IMPL", "STEP-2-IMPLEMENTATION"] },
      { key: "TEST", num: "03", name: "Testing", subids: ["S3-TEST", "STEP-3-TESTING"] },
      { key: "QA", num: "04", name: "Browser QA", subids: ["S4-BROWSER-QA", "STEP-4-BROWSER-QA"] },
      { key: "EVID", num: "05", name: "Evidence", subids: ["S5-EVIDENCE", "STEP-5-EVIDENCE"] },
      { key: "REV", num: "06", name: "Review", subids: ["S6-REVIEW", "STEP-6-REVIEW"] }
    ];

    stepDefs.forEach(sd => {
      const sCard = el("div", "pipeline-step-card");
      sCard.appendChild(el("span", "step-num", `STEP ${sd.num}`));
      sCard.appendChild(el("span", "step-name", sd.name));

      let stepState = "queued";
      if (activeDevMs && activeDevMs.subtasks) {
        const sub = activeDevMs.subtasks.find(s => sd.subids.includes(s.subtask_id));
        if (sub) {
          const st = String(sub.state || "").toUpperCase();
          if (st === "COMPLETED") stepState = "completed";
          else if (st === "RUNNING" || st === "IN_PROGRESS") stepState = "active";
          else if (st === "FAILED" || st === "BLOCKED") stepState = "failed";
          else stepState = "queued";
        }
      } else if (ov.latest_site) {
        stepState = "completed";
      }

      sCard.classList.add(stepState);
      const stTag = el("span", "muted-copy", stepState.toUpperCase());
      stTag.style.fontSize = "9.5px";
      sCard.appendChild(stTag);
      stepsRow.appendChild(sCard);
    });
    trackerBox.appendChild(trHead);
    trackerBox.appendChild(stepsRow);
    mSurface.appendChild(trackerBox);

    // 4. Delivery Showcase & Quality Assessment
    const ls = ov.latest_site;
    if (ls) {
      // Visual Quality Checklist Card
      const qCard = el("div", "quality-checklist-card");
      const qHead = el("div", "quality-verdict-banner");
      const qTitle = el("div", "editorial-label", `Visual Quality Checklist · ${ls.brand_name || "PROTOTYPE"}`);
      qHead.appendChild(qTitle);

      const chk = ls.quality_checklist || {
        verdict: "PROTOTYPE_DEMO_ONLY",
        client_ready: false,
        verdict_message: "Prototype demonstration verified. NOT CLIENT-READY: Production photography missing; form submissions are simulated prototype handlers.",
        checks: [
          { check_id: "navigation_integrity", name: "Navigation Integrity", status: "PASSED", detail: "Internal anchor links match DOM elements" },
          { check_id: "placeholder_content", name: "Copy & Narrative Quality", status: "PASSED", detail: "Zero placeholder or lorem-ipsum copy" },
          { check_id: "imagery_status", name: "Asset & Imagery Status", status: "PROTOTYPE_SVG", detail: "Geometric SVGs / CSS placeholders; no production photography" },
          { check_id: "simulated_forms", name: "Form Submissions", status: "SIMULATED_DEMO", detail: "Simulated prototype handlers; request not transmitted" }
        ]
      };

      const verdictTag = el("span", "quality-verdict-tag", chk.client_ready ? "CLIENT READY" : "PROTOTYPE DEMO ONLY · NOT CLIENT READY");
      qHead.appendChild(verdictTag);
      qCard.appendChild(qHead);

      const qMsg = el("div", "quality-rationale", chk.verdict_message || "Prototype demonstration verified. Not client-ready.");
      qCard.appendChild(qMsg);

      const qGrid = el("div", "quality-items-grid");
      (chk.checks || []).forEach(c => {
        const item = el("div", "quality-item-badge");
        const iHead = el("div", "quality-item-head");
        iHead.appendChild(el("span", "quality-item-title", c.name));
        const stClass = c.status === "PASSED" ? "tag tag-ok" : (c.status === "FAILED" ? "tag tag-danger" : "tag tag-warn");
        iHead.appendChild(el("span", stClass, c.status));
        item.appendChild(iHead);
        item.appendChild(el("span", "muted-copy", c.detail));
        qGrid.appendChild(item);
      });
      qCard.appendChild(qGrid);
      mSurface.appendChild(qCard);

      // Responsive Screenshots Viewer & Live Preview
      const shotSurface = el("div", "screenshot-viewer-surface");
      const shotHead = el("div", "screenshot-nav-bar");
      const shotTitle = el("div", "editorial-label", `Responsive Multi-Device Preview · ${ls.brand_name}`);
      shotHead.appendChild(shotTitle);

      const tabGroup = el("div", "screenshot-tab-group");
      const viewports = [
        { id: "desktop", label: "Desktop (1440×900)", file: "screenshot_desktop.png" },
        { id: "tablet", label: "Tablet (768×1024)", file: "screenshot_tablet.png" },
        { id: "mobile", label: "Mobile (375×812)", file: "screenshot_mobile.png" }
      ];

      const shotDisplay = el("div", "screenshot-display-area");
      const shotImg = document.createElement("img");
      shotImg.className = "screenshot-display-img";
      shotImg.alt = `${ls.brand_name} Preview Screenshot`;
      shotDisplay.appendChild(shotImg);

      function selectViewport(vpId) {
        tabGroup.querySelectorAll(".screenshot-tab-btn").forEach(b => b.classList.remove("active"));
        const btn = tabGroup.querySelector(`[data-vp="${vpId}"]`);
        if (btn) btn.classList.add("active");
        shotImg.src = `/api/sites/${ls.site_id}/screenshots/screenshot_${vpId}.png`;
      }

      viewports.forEach((vp, idx) => {
        const tBtn = el("button", "screenshot-tab-btn" + (idx === 0 ? " active" : ""), vp.label);
        tBtn.type = "button";
        tBtn.setAttribute("data-vp", vp.id);
        tBtn.addEventListener("click", () => selectViewport(vp.id));
        tabGroup.appendChild(tBtn);
      });
      shotHead.appendChild(tabGroup);

      // Preview link button
      if (ls.preview_url) {
        const pBtn = el("a", "btn btn-accent btn-sm", "Open Live Preview (Port " + (ls.preview_port || "Active") + ")");
        pBtn.href = ls.preview_url;
        pBtn.target = "_blank";
        pBtn.rel = "noopener noreferrer";
        shotHead.appendChild(pBtn);
      } else {
        const startPrevBtn = el("button", "btn btn-subtle btn-sm", "Launch Local Preview Server");
        startPrevBtn.type = "button";
        startPrevBtn.addEventListener("click", async () => {
          try {
            startPrevBtn.disabled = true;
            startPrevBtn.textContent = "Starting...";
            const pres = await apiFetch(`/api/sites/${ls.site_id}/preview`, { method: "POST" });
            showToast("Preview server started at " + pres.preview.preview_url, "ok");
            await loadOverview();
          } catch (err) {
            showToast("Preview start failed: " + err.message, "error");
          } finally {
            startPrevBtn.disabled = false;
          }
        });
        shotHead.appendChild(startPrevBtn);
      }

      shotSurface.appendChild(shotHead);
      shotSurface.appendChild(shotDisplay);
      mSurface.appendChild(shotSurface);

      // Initialize with desktop screenshot
      selectViewport("desktop");
    }

    missionSec.appendChild(mSurface);
    canvas.appendChild(missionSec);

    // ChatGPT Companion Bridge Entry
    const bridge = ov.bridge || {};
    const bridgeSec = el("div", "editorial-section focus-hide");
    const bridgeHead = el("div", "editorial-head");
    bridgeHead.appendChild(el("h2", "editorial-label", "ChatGPT Companion Bridge"));
    const bStatusTag = el(
      "span",
      bridge.running ? "tag tag-ok" : "tag tag-neutral",
      bridge.running ? "Bridge Active (8765)" : "Bridge Ready (Port 8765)"
    );
    bridgeHead.appendChild(bStatusTag);
    bridgeSec.appendChild(bridgeHead);

    const bridgeCard = el("div", "editorial-card");
    const bridgeMain = el("div", "editorial-card-main");
    const tokenConf = bridge.token_status?.configured ? "Token Authenticated" : "Token Not Configured";
    const pinnedExt = bridge.pinned_extension_id || "Pinned MV3 Extension";
    bridgeMain.appendChild(
      el("strong", "", `ChatGPT ↔ MILO ↔ Antigravity Link · ${tokenConf}`)
    );
    bridgeMain.appendChild(
      el(
        "span",
        "muted-copy",
        `${bridge.objectives_count || 0} objective(s) received · Extension: ${pinnedExt.slice(0, 12)}... · Loopback 127.0.0.1:8765`
      )
    );
    bridgeCard.appendChild(bridgeMain);

    const bridgeViewBtn = el("button", "btn btn-subtle btn-sm", "View Bridge Tasks");
    bridgeViewBtn.type = "button";
    bridgeViewBtn.addEventListener("click", () => switchView("missions"));
    bridgeCard.appendChild(bridgeViewBtn);

    bridgeSec.appendChild(bridgeCard);
    canvas.appendChild(bridgeSec);

    // Current Capability Truth & Provider Eligibility (Zero Extra AI Calls)
    const capTruth = ov.capability_truth || {};
    const liveCaps = capTruth.verified_live || [];
    const provList = ov.provider_eligibility || capTruth.provider_eligibility || [];
    if (liveCaps.length || provList.length) {
      const capSec = el("div", "editorial-section focus-hide");
      const capHead = el("div", "editorial-head");
      capHead.appendChild(el("h2", "editorial-label", "Capability Truth & Provider Eligibility"));
      const sysBtn = el("button", "btn btn-subtle btn-sm", "Inspect Routing & System");
      sysBtn.type = "button";
      sysBtn.addEventListener("click", () => switchView("system"));
      capHead.appendChild(sysBtn);
      capSec.appendChild(capHead);

      const capList = el("div", "editorial-list");
      for (const item of liveCaps) {
        const row = el("div", "editorial-row");
        const main = el("div", "editorial-row-main");
        main.appendChild(el("span", "editorial-row-title", item.name));
        main.appendChild(el("span", "muted-copy", item.detail || ""));
        row.appendChild(main);
        const cls = item.status === "OPERATIONAL" || item.status === "ELIGIBLE" ? "tag tag-ok" : "tag tag-warn";
        row.appendChild(el("span", cls, item.status || "UNKNOWN"));
        capList.appendChild(row);
      }
      for (const p of provList) {
        const row = el("div", "editorial-row");
        const main = el("div", "editorial-row-main");
        main.appendChild(el("span", "editorial-row-title", `Provider: ${p.display_name} (${p.default_model || "-"})`));
        const note = p.block_reason ? `${p.privacy_note || ""} · Hold: ${p.block_reason}` : (p.privacy_note || "");
        main.appendChild(el("span", "muted-copy", note));
        row.appendChild(main);
        const cls = p.eligible ? "tag tag-ok" : (p.credential_present ? "tag tag-warn" : "tag");
        const lbl = p.eligible ? `Eligible (${p.credential_source})` : (p.credential_present ? "Held" : "Not Configured");
        row.appendChild(el("span", cls, lbl));
        capList.appendChild(row);
      }
      capSec.appendChild(capList);
      canvas.appendChild(capSec);
    }

    // Durable Task History Preview (TaskStore)
    const dTasks = ov.durable_tasks || [];
    const dtSec = el("div", "editorial-section focus-hide");
    const dtHead = el("div", "editorial-head");
    dtHead.appendChild(el("h2", "editorial-label", "Recent Durable Tasks (TaskStore)"));
    const dtBtn = el("button", "btn btn-subtle btn-sm", "Full History");
    dtBtn.type = "button";
    dtBtn.addEventListener("click", () => switchView("missions"));
    dtHead.appendChild(dtBtn);
    dtSec.appendChild(dtHead);
    const dtList = el("div", "editorial-list");
    for (const t of dTasks.slice(0, 4)) {
      const row = el("div", "editorial-row");
      const main = el("div", "editorial-row-main");
      main.appendChild(el("span", "editorial-row-title", `${t.task_id}${t.worker_type ? " · " + t.worker_type : ""}`));
      main.appendChild(el("span", "subtle-id", `${formatTime(t.completed_at || t.started_at || t.created_at)}${t.error ? " · " + t.error : ""}`));
      row.appendChild(main);
      row.appendChild(el("span", tagClassForState(t.state), t.state));
      dtList.appendChild(row);
    }
    if (!dTasks.length) {
      dtList.appendChild(el("div", "muted-copy", "No durable TaskStore records recorded in this workspace yet."));
    }
    dtSec.appendChild(dtList);
    canvas.appendChild(dtSec);

    pane.appendChild(canvas);
  }

  /* 2. FULL COMPANION CHAT */
  function renderChat() {
    const pane = document.getElementById("view-chat");
    clearNode(pane);

    const wrap = el("div", "home-canvas has-history");
    const head = el("div", "surface-head");
    const titleGroup = el("div", "row-gap");
    titleGroup.appendChild(createPresenceMark(computeEffectivePresence(), true));
    titleGroup.appendChild(el("h1", "section-heading", "Companion Chat"));
    head.appendChild(titleGroup);
    head.appendChild(
      el("span", "tag", "Personal Companion · Private & Local")
    );
    wrap.appendChild(head);

    if ((state.chatMessages || []).length) {
      const listEl = el("div", "thread-list full-height");
      listEl.appendChild(buildConversationNodes(state.chatMessages, 80));
      wrap.appendChild(listEl);
      requestAnimationFrame(() => {
        listEl.scrollTop = listEl.scrollHeight;
      });
    } else {
      const empty = el("div", "editorial-section");
      empty.appendChild(
        el(
          "p",
          "muted-copy",
          "Hey Daksh — I'm MILO, your personal companion. Chat naturally in English or Hinglish, set reminders, check tasks, or review business updates."
        )
      );
      wrap.appendChild(empty);
    }

    wrap.appendChild(
      buildComposerCard(
        [
          ["Hello, kaise ho?", "Hello kase ho"],
          ["Remind tomorrow 9am", "Remind me tomorrow at 9am to check Solar Portal"],
          ["Business snapshot", "Show my business snapshot"],
          ["Pending approvals", "Explain pending approvals"],
        ],
        "Ask anything in English, Hindi, or Hinglish..."
      )
    );
    pane.appendChild(wrap);
  }

  async function sendChatMessage(text, confirmGoalSubmit) {
    stopSpeaking(true);
    const aiRequested = Boolean(state.allowAi);
    if (aiRequested) {
      state.aiRequestInFlight = true;
      syncLivePresenceMarks();
      if (state.activeView === "home") renderHome();
    }
    try {
      await apiFetch("/api/chat", {
        method: "POST",
        body: JSON.stringify({
          text,
          confirm_goal_submit: confirmGoalSubmit,
          allow_ai: aiRequested,
        }),
      });
      await loadChat();
      if (state.autoSpeak && Array.isArray(state.chatMessages) && state.chatMessages.length) {
        const last = state.chatMessages[state.chatMessages.length - 1];
        if (last && last.role !== "founder" && last.message_id !== state.lastSpokenMessageId) {
          state.lastSpokenMessageId = last.message_id;
          speakText(last.content);
        }
      }
      if (confirmGoalSubmit) {
        triggerCompletionPulse();
        showToast("Allowlisted mission queued cleanly.");
        await refreshActiveAndOverview();
      }
    } catch (err) {
      showToast(err.message, true);
    } finally {
      state.aiRequestInFlight = false;
      syncLivePresenceMarks();
      if (state.activeView === "home") renderHome();
      if (state.activeView === "chat") renderChat();
    }
  }

  /* 3. MISSIONS */
  function renderMissions() {
    const pane = document.getElementById("view-missions");
    const prevSearch = document.getElementById("missions-search-input");
    const hadFocus = prevSearch && document.activeElement === prevSearch;
    const selPos = hadFocus ? prevSearch.selectionStart : null;
    clearNode(pane);

    const topRow = el("div", "surface-head");
    topRow.appendChild(el("h1", "section-heading", "Missions & Worker Timeline"));
    topRow.appendChild(el("span", "tag tag-accent", "UI: Antigravity IDE · Runtime: MILO Supervisor"));
    pane.appendChild(topRow);

    // Collapsible Allowlisted Goal Intake
    const intake = el("div", "surface");
    const det = el("details", "disclosure");
    det.appendChild(el("summary", "", "+ Assign a bounded allowlisted mission"));
    const form = el("form", "two-col-grid");
    const left = el("div", "stack-gap");
    left.appendChild(el("label", "field-label", "Mission Template"));
    const tplSel = document.createElement("select");
    tplSel.className = "select";
    for (const t of (state.goalCatalog && state.goalCatalog.templates) || [
      "autonomous_dev_loop",
      "dev_goal",
      "deterministic_verify",
      "bounded_test_suite",
      "read_only_audit",
      "read_only_ai_brief",
    ]) {
      const opt = document.createElement("option");
      opt.value = t;
      opt.textContent = t;
      tplSel.appendChild(opt);
    }
    left.appendChild(tplSel);
    left.appendChild(el("label", "field-label", "Goal Description or Key"));
    const gIn = document.createElement("input");
    gIn.className = "input";
    gIn.placeholder = "e.g. Add a get_stats helper method to MemoryIndex";
    left.appendChild(gIn);

    const right = el("div", "stack-gap");
    right.appendChild(el("label", "field-label", "Optional Human Title"));
    const tIn = document.createElement("input");
    tIn.className = "input";
    tIn.placeholder = "Optional concise title";
    right.appendChild(tIn);
    const appLbl = el("label", "checkbox-label");
    const appChk = document.createElement("input");
    appChk.type = "checkbox";
    appLbl.appendChild(appChk);
    appLbl.appendChild(el("span", "", "Approve immediately for background supervisor pickup"));
    right.appendChild(appLbl);
    const qBtn = el("button", "btn btn-accent btn-sm", "Queue Bounded Mission");
    qBtn.type = "submit";
    right.appendChild(qBtn);

    form.appendChild(left);
    form.appendChild(right);
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await apiFetch("/api/goals/submit", {
          method: "POST",
          body: JSON.stringify({
            template: tplSel.value,
            goal_text: gIn.value.trim() || null,
            title: tIn.value.trim() || null,
            approved: appChk.checked,
          }),
        });
        showToast(`Queued ${res.milestone.title || res.milestone.milestone_id}`);
        gIn.value = "";
        tIn.value = "";
        await Promise.all([loadMissions(), loadOverview()]);
      } catch (err) {
        showToast(err.message, true);
      }
    });
    det.appendChild(form);
    intake.appendChild(det);
    pane.appendChild(intake);

    // Filter Toolbar
    const mData = state.missions || { missions: [], group_counts: {} };
    const counts = mData.group_counts || {};
    const bar = el("div", "surface");
    const chips = el("div", "action-chips");
    for (const [key, label] of [
      ["all", "All"],
      ["queued", "Queued"],
      ["running", "Running"],
      ["waiting_for_worker", "Worker Waiting"],
      ["verification", "Verification"],
      ["awaiting_approval", "Needs Sign-Off"],
      ["completed", "Completed"],
      ["failed_blocked", "Blocked / Failed"],
    ]) {
      const b = el("button", state.missionGroup === key ? "action-chip active" : "action-chip", `${label} (${counts[key] || 0})`);
      b.type = "button";
      b.addEventListener("click", () => {
        state.missionGroup = key;
        loadMissions();
      });
      chips.appendChild(b);
    }
    bar.appendChild(chips);

    const sIn = document.createElement("input");
    sIn.id = "missions-search-input";
    sIn.className = "input";
    sIn.placeholder = "Filter missions by title, step, or identifier...";
    sIn.value = state.missionSearch;
    sIn.addEventListener("input", () => {
      state.missionSearch = sIn.value;
      loadMissions();
    });
    bar.appendChild(sIn);
    pane.appendChild(bar);
    if (hadFocus) {
      sIn.focus();
      if (selPos !== null) sIn.setSelectionRange(selPos, selPos);
    }

    const list = el("div", "stack-gap");
    for (const ms of mData.missions || []) {
      const card = el("div", "surface");
      const mh = el("div", "row-between nowrap");
      const leftH = el("div", "stack-gap");
      leftH.appendChild(el("strong", "", cleanDisplayTitle(ms)));
      const prog = ms.progress || { completed: 0, total: (ms.subtasks || []).length, percent: 0 };
      leftH.appendChild(
        el("span", "muted-copy", `Updated ${formatTime(ms.updated_at)} · ${prog.completed}/${prog.total} steps done`)
      );
      mh.appendChild(leftH);
      mh.appendChild(el("span", tagClassForState(ms.state), formatFriendlyState(ms.state)));
      card.appendChild(mh);

      if (prog.total > 0 && ms.state !== "COMPLETED") {
        const track = el("div", "progress-track");
        const fill = el("div", "progress-fill");
        fill.style.width = `${prog.percent}%`;
        track.appendChild(fill);
        card.appendChild(track);
      }

      if (ms.error) card.appendChild(el("div", "tag tag-danger", `Blocker: ${ms.error}`));

      const detSteps = el("details", "disclosure");
      detSteps.open = ms.ui_group === "running" || ms.ui_group === "awaiting_approval";
      detSteps.appendChild(el("summary", "", `View ${(ms.subtasks || []).length} step(s) & technical details`));
      const stepsWrap = el("div", "stack-gap");
      stepsWrap.appendChild(el("div", "subtle-id", `Internal ID: ${ms.milestone_id}`));
      for (const s of ms.subtasks || []) {
        const cls =
          s.state === "COMPLETED"
            ? "timeline-step done"
            : s.state === "AWAITING_APPROVAL"
            ? "timeline-step waiting"
            : s.state === "FAILED" || s.state === "BLOCKED"
            ? "timeline-step blocked"
            : "timeline-step";
        const stEl = el("div", cls);
        const sr = el("div", "row-between nowrap");
        sr.appendChild(el("strong", "", s.title));
        sr.appendChild(el("span", tagClassForState(s.state), s.state));
        stEl.appendChild(sr);
        stEl.appendChild(
          el("div", "subtle-id", `${s.subtask_id} · ${s.execution_mode} (${s.execution_policy})${s.model ? " · " + s.model : ""}`)
        );
        if (s.error) stEl.appendChild(el("div", "muted-copy", `Error: ${s.error}`));
        if (s.evidence && Object.keys(s.evidence).length) {
          const evDet = el("details", "disclosure");
          evDet.appendChild(el("summary", "", "Worker receipt JSON"));
          const evTxt = JSON.stringify(s.evidence, null, 2);
          evDet.appendChild(el("pre", "log-pre", evTxt.length > 900 ? evTxt.slice(0, 900) + "\n..." : evTxt));
          stEl.appendChild(evDet);
        }
        stepsWrap.appendChild(stEl);
      }
      detSteps.appendChild(stepsWrap);
      card.appendChild(detSteps);
      list.appendChild(card);
    }
    if (!(mData.missions || []).length) {
      list.appendChild(el("div", "surface", "No missions match this filter."));
    }
    pane.appendChild(list);

    // Durable Task History (TaskStore) & QuotaRecovery Checkpoints
    const durableTasks = mData.durable_tasks || [];
    const dtCard = el("div", "surface");
    const dtH = el("div", "surface-head");
    dtH.appendChild(el("h2", "surface-title", "Durable Task Queue History (TaskStore)"));
    const dtCounts = mData.durable_task_counts || {};
    dtH.appendChild(
      el(
        "span",
        "tag tag-accent",
        `Done: ${dtCounts.COMPLETED || 0} · Pending: ${dtCounts.PENDING || 0} · Failed: ${dtCounts.FAILED || 0}`
      )
    );
    dtCard.appendChild(dtH);
    if (!durableTasks.length) {
      dtCard.appendChild(el("div", "muted-copy", "No durable TaskStore records recorded in this workspace yet."));
    } else {
      for (const dt of durableTasks) {
        const row = el("div", "row-item");
        const leftCol = el("div", "stack-gap");
        leftCol.appendChild(
          el(
            "strong",
            "",
            `${dt.task_id}${dt.worker_type ? " · " + dt.worker_type : ""}${dt.reserved_provider ? " (" + dt.reserved_provider + ")" : ""}`
          )
        );
        if (dt.prompt_preview) leftCol.appendChild(el("div", "muted-copy", dt.prompt_preview));
        leftCol.appendChild(
          el(
            "div",
            "subtle-id",
            `Created ${formatTime(dt.created_at)}${dt.completed_at ? " · Finished " + formatTime(dt.completed_at) : ""}${dt.error ? " · " + dt.error : ""}`
          )
        );
        row.appendChild(leftCol);
        row.appendChild(el("span", tagClassForState(dt.state), dt.state));
        dtCard.appendChild(row);
      }
    }
    pane.appendChild(dtCard);

    const qrState = mData.quota_recovery || { checkpoints: [] };
    const qrChks = qrState.checkpoints || [];
    if (qrChks.length) {
      const qrCard = el("div", "surface");
      qrCard.appendChild(el("h2", "surface-title", "Quota Recovery Checkpoints"));
      for (const c of qrChks) {
        const row = el("div", "row-item");
        const leftCol = el("div", "stack-gap");
        leftCol.appendChild(el("strong", "", `${c.task_id} (${c.provider}/${c.model})`));
        leftCol.appendChild(
          el(
            "div",
            "subtle-id",
            `Attempt ${c.attempt_count}/${c.max_attempts} · Scope: ${c.scope}${c.last_error ? " · " + c.last_error : ""}`
          )
        );
        row.appendChild(leftCol);
        row.appendChild(el("span", tagClassForState(c.status), c.status));
        qrCard.appendChild(row);
      }
      pane.appendChild(qrCard);
    }
  }

  /* 4. APPROVALS (ACTIONABLE FIRST + HISTORICAL ARCHIVE) */
  function buildProposalCard(p) {
    const card = el("div", "surface");
    const top = el("div", "row-between nowrap");
    const left = el("div", "stack-gap");
    left.appendChild(el("strong", "", p.title || p.proposal_id));
    left.appendChild(
      el("div", "muted-copy", `Targets: ${(p.target_files || []).join(", ") || "read-only"} · ${formatTime(p.created_at)}`)
    );
    top.appendChild(left);
    top.appendChild(el("span", tagClassForState(p.status), formatFriendlyState(p.status)));
    card.appendChild(top);

    if (p.description) card.appendChild(el("p", "muted-copy", p.description));

    const act = el("div", "row-gap");
    const prevBtn = el("button", "btn btn-subtle btn-sm", "Inspect Diff & Validation");
    prevBtn.type = "button";
    prevBtn.addEventListener("click", () => openProposalDrawer(p));
    act.appendChild(prevBtn);

    const checks = (p.preview || {}).static_checks || [];
    if (checks.length) {
      const allOk = checks.every((c) => c.ast_valid && c.compile_valid);
      act.appendChild(
        el("span", allOk ? "tag tag-ok" : "tag tag-danger", allOk ? `AST & Compile OK (${checks.length})` : "Static check issue")
      );
    }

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

    const tech = el("details", "disclosure");
    tech.appendChild(el("summary", "", "Technical identifier"));
    tech.appendChild(el("div", "subtle-id", p.proposal_id));
    card.appendChild(tech);
    return card;
  }

  function renderApprovals() {
    const pane = document.getElementById("view-approvals");
    clearNode(pane);
    const data = state.approvals;
    if (!data) {
      pane.appendChild(el("div", "surface", "Loading Approvals..."));
      return;
    }

    const head = el("div", "surface-head");
    head.appendChild(el("h1", "section-heading", "Approvals & Code Proposals"));
    const histLbl = el("label", "checkbox-label");
    const histChk = document.createElement("input");
    histChk.type = "checkbox";
    histChk.checked = state.includeHistoricalApprovals;
    histChk.addEventListener("change", () => {
      state.includeHistoricalApprovals = histChk.checked;
      loadApprovals();
    });
    histLbl.appendChild(histChk);
    histLbl.appendChild(el("span", "", "Include decided & historical items"));
    head.appendChild(histLbl);
    pane.appendChild(head);

    const gates = data.subtask_gates || [];
    const actionableGates = gates.filter((g) => !g.is_historical_demo && g.state === "AWAITING_APPROVAL");
    const otherGates = gates.filter((g) => g.is_historical_demo || g.state !== "AWAITING_APPROVAL");

    const proposals = data.proposals || [];
    const actionableProps = proposals.filter((p) => !p.is_historical_demo && p.status === "AWAITING_APPROVAL");
    const archiveProps = proposals.filter((p) => p.is_historical_demo || p.status !== "AWAITING_APPROVAL");

    // Current Actionable Items
    if (actionableGates.length) {
      const gSurf = el("div", "surface");
      gSurf.appendChild(el("h2", "surface-title", "Actionable Milestone Gates"));
      for (const g of actionableGates) {
        const r = el("div", "row-item");
        const top = el("div", "row-between nowrap");
        top.appendChild(el("strong", "", g.title));
        top.appendChild(el("span", tagClassForState(g.state), g.state));
        r.appendChild(top);
        r.appendChild(el("div", "subtle-id", `${g.milestone_id} / ${g.subtask_id}`));
        const btns = el("div", "row-gap");
        const appB = el("button", "btn btn-accent btn-sm", "Approve Gate");
        appB.type = "button";
        appB.addEventListener("click", () => handleSubtaskDecision(g, "approve"));
        const rejB = el("button", "btn btn-danger btn-sm", "Reject Gate");
        rejB.type = "button";
        rejB.addEventListener("click", () => handleSubtaskDecision(g, "reject"));
        btns.appendChild(appB);
        btns.appendChild(rejB);
        r.appendChild(btns);
        gSurf.appendChild(r);
      }
      pane.appendChild(gSurf);
    }

    if (actionableProps.length) {
      pane.appendChild(el("h2", "editorial-label", "Actionable Code Proposals"));
      for (const p of actionableProps) {
        pane.appendChild(buildProposalCard(p));
      }
    }

    if (!actionableProps.length && !actionableGates.length) {
      pane.appendChild(el("div", "surface", "No actionable code proposals or milestone gates waiting right now."));
    }

    // Preserved Historical / Demo Archive Section
    if (archiveProps.length || otherGates.length) {
      const archWrap = el("div", "editorial-section");
      const det = el("details", "disclosure");
      det.appendChild(
        el(
          "summary",
          "",
          `Historical, demo & decided archive (${archiveProps.length} proposal(s), ${otherGates.length} historical gate(s)) — preserved untouched`
        )
      );
      const stack = el("div", "stack-gap");
      for (const p of archiveProps) stack.appendChild(buildProposalCard(p));
      for (const g of otherGates) {
        const r = el("div", "row-item");
        const top = el("div", "row-between nowrap");
        top.appendChild(el("strong", "", g.title));
        top.appendChild(el("span", tagClassForState(g.state), g.state));
        r.appendChild(top);
        r.appendChild(el("div", "subtle-id", `${g.milestone_id} / ${g.subtask_id}`));
        stack.appendChild(r);
      }
      det.appendChild(stack);
      archWrap.appendChild(det);
      pane.appendChild(archWrap);
    }
  }

  async function handleProposalDecision(proposal, decision) {
    const res = await openConfirmModal({
      title: `${decision === "approve" ? "Approve" : "Reject"} Proposal`,
      message: `Confirm ${decision} for "${proposal.title || proposal.proposal_id}"? Changes remain unapplied until explicitly staged/applied.`,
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
      showToast(`Proposal ${decision}ed.`);
      await refreshActiveAndOverview();
      return true;
    } catch (err) {
      showToast(err.message, true);
      return false;
    }
  }

  async function handleSubtaskDecision(gate, decision) {
    const res = await openConfirmModal({
      title: `${decision === "approve" ? "Approve" : "Reject"} Milestone Gate`,
      message: `Confirm ${decision} for "${gate.title}" (${gate.milestone_id} / ${gate.subtask_id})?`,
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

  /* 5. INBOX & ALERT PREFERENCES */
  function renderNotifications() {
    const pane = document.getElementById("view-notifications");
    clearNode(pane);
    const data = state.notifications;
    if (!data) {
      pane.appendChild(el("div", "surface", "Loading Inbox..."));
      return;
    }

    const head = el("div", "surface-head");
    head.appendChild(el("h1", "section-heading", "Inbox & Alert Preferences"));
    head.appendChild(el("span", "tag", `${data.unread_count || 0} unread`));
    pane.appendChild(head);

    const prefs = data.preferences || {};
    const prefSurf = el("div", "surface");
    const prefDet = el("details", "disclosure");
    const enabledCount = ["task_completed", "approval_required", "critical_errors", "routine_progress"].filter(
      (k) => Boolean(prefs[k])
    ).length;
    prefDet.appendChild(
      el(
        "summary",
        "",
        `Notification preferences (${enabledCount}/4 event categories active · Do Not Disturb ${prefs.do_not_disturb ? "ON" : "off"})`
      )
    );
    const grid = el("div", "two-col-grid");
    for (const [k, label] of [
      ["task_completed", "Task completed alerts"],
      ["approval_required", "Approval request alerts"],
      ["critical_errors", "Critical blockers"],
      ["routine_progress", "Routine progress updates"],
      ["sound_enabled", "Audible 3-beep notifications (Windows)"],
      ["do_not_disturb", "Do Not Disturb (mute sound & counter)"],
    ]) {
      const row = el("label", "toggle-row");
      row.appendChild(el("span", "", label));
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.checked = Boolean(prefs[k]);
      chk.addEventListener("change", async () => {
        try {
          await apiFetch("/api/notifications/preferences", {
            method: "POST",
            body: JSON.stringify({ [k]: chk.checked }),
          });
          await Promise.all([loadNotifications(), loadOverview()]);
          showToast("Preference saved.");
        } catch (err) {
          showToast(err.message, true);
        }
      });
      row.appendChild(chk);
      grid.appendChild(row);
    }
    prefDet.appendChild(grid);

    const soundActions = el("div", "cluster", "");
    soundActions.style.marginTop = "0.75rem";
    soundActions.style.paddingTop = "0.5rem";
    soundActions.style.borderTop = "1px solid var(--border, #333)";
    const testSoundBtn = el("button", "btn secondary", "🔊 Test 3-Beep Sound");
    testSoundBtn.addEventListener("click", async () => {
      try {
        testSoundBtn.disabled = true;
        testSoundBtn.textContent = "🔊 Playing 3 Beeps...";
        await apiFetch("/api/audio/test", { method: "POST" });
        showToast("Audible 3 beeps played successfully.");
      } catch (err) {
        showToast(err.message, true);
      } finally {
        testSoundBtn.disabled = false;
        testSoundBtn.textContent = "🔊 Test 3-Beep Sound";
      }
    });
    soundActions.appendChild(testSoundBtn);
    prefDet.appendChild(soundActions);
    prefSurf.appendChild(prefDet);
    pane.appendChild(prefSurf);

    const categoryLabels = {
      APPROVAL_REQUIRED: "Approval needed",
      MILESTONE_COMPLETED: "Completed",
      TASK_BLOCKED: "Blocked",
      WORKER_COMPLETED: "Worker done",
    };

    const grouped = data.grouped_alerts || data.alerts || [];
    const feedSurf = el("div", "surface");
    const fh = el("div", "surface-head");
    const filterChips = el("div", "action-chips");
    for (const [fk, fl] of [
      ["all", "All"],
      ["APPROVAL_REQUIRED", "Approvals"],
      ["MILESTONE_COMPLETED", "Completed"],
      ["TASK_BLOCKED", "Blockers"],
    ]) {
      const c = el("button", state.notifFilter === fk ? "action-chip active" : "action-chip", fl);
      c.type = "button";
      c.addEventListener("click", () => {
        state.notifFilter = fk;
        renderNotifications();
      });
      filterChips.appendChild(c);
    }
    fh.appendChild(filterChips);

    const markAll = el("button", "btn btn-subtle btn-sm", "Mark all read");
    markAll.type = "button";
    markAll.addEventListener("click", async () => {
      const ids = (data.alerts || []).map((a) => a.id);
      if (!ids.length) return;
      await apiFetch("/api/notifications/read", {
        method: "POST",
        body: JSON.stringify({ ids, read: true }),
      });
      await Promise.all([loadNotifications(), loadOverview()]);
    });
    fh.appendChild(markAll);
    feedSurf.appendChild(fh);

    const filtered = grouped.filter(
      (a) => state.notifFilter === "all" || String(a.category).includes(state.notifFilter)
    );
    for (const a of filtered) {
      const item = el("div", "row-item");
      const top = el("div", "row-between nowrap");
      const tags = el("div", "row-gap");
      tags.appendChild(el("span", tagClassForState(a.category), categoryLabels[a.category] || a.category));
      if ((a.occurrences || 1) > 1) tags.appendChild(el("span", "tag tag-accent", `×${a.occurrences} grouped`));
      tags.appendChild(el("span", a.read ? "tag" : "tag tag-accent", a.read ? "Read" : "Unread"));
      top.appendChild(tags);
      top.appendChild(el("span", "subtle-id", formatTime(a.created_at)));
      item.appendChild(top);
      item.appendChild(el("strong", "", a.title));
      if (a.body) item.appendChild(el("p", "muted-copy", a.body));

      const act = el("div", "row-gap");
      const rBtn = el("button", "btn btn-subtle btn-sm", a.read ? "Mark unread" : "Mark read");
      rBtn.type = "button";
      rBtn.addEventListener("click", async () => {
        await apiFetch("/api/notifications/read", {
          method: "POST",
          body: JSON.stringify({ ids: a.ids || [a.id], read: !a.read }),
        });
        await Promise.all([loadNotifications(), loadOverview()]);
      });
      act.appendChild(rBtn);
      if (a.source === "attention_queue" && a.resolution_state !== "RESOLVED") {
        const resB = el("button", "btn btn-accent btn-sm", "Resolve");
        resB.type = "button";
        resB.addEventListener("click", async () => {
          await apiFetch(`/api/notifications/${encodeURIComponent(a.id)}/resolve`, {
            method: "POST",
            body: JSON.stringify({ state: "RESOLVED", note: "Resolved in Control Room" }),
          });
          await Promise.all([loadNotifications(), loadOverview()]);
        });
        act.appendChild(resB);
      }
      item.appendChild(act);
      feedSurf.appendChild(item);
    }
    pane.appendChild(feedSurf);
  }

  /* 6. SYSTEM HEALTH & LOGS */
  function renderSystem() {
    const pane = document.getElementById("view-system");
    clearNode(pane);
    const sys = state.system;
    if (!sys) {
      pane.appendChild(el("div", "surface", "Loading System state..."));
      return;
    }

    const st = sys.status || {};
    const health = st.runner_health || {};
    const ctrl = st.runner_control || {};
    const sched = sys.scheduled_task || {};
    const econ = sys.economy || {};
    const cons = econ.rolling_5h_consumption || {};

    pane.appendChild(el("h1", "section-heading", "System Health & Lifecycle"));

    const cSurf = el("div", "surface");
    const ch = el("div", "surface-head");
    ch.appendChild(el("h2", "surface-title", "Background Supervisor"));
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
    pane.appendChild(cSurf);

    const grid = el("div", "two-col-grid");
    const sCard = el("div", "surface");
    const sh = el("div", "surface-head");
    sh.appendChild(el("h2", "surface-title", "Windows Scheduled Task"));
    const req = el("button", "btn btn-subtle btn-sm", "Refresh Task");
    req.type = "button";
    req.addEventListener("click", () => loadSystem(true));
    sh.appendChild(req);
    sCard.appendChild(sh);
    sCard.appendChild(el("div", "mono", sched.task_name || "MILO-Dev-M2_6-Background-Supervisor"));
    sCard.appendChild(
      el("div", "subtle-id", `Exists: ${sched.exists} · State: ${sched.state || "-"} · Enabled: ${sched.enabled}`)
    );
    sCard.appendChild(el("div", "subtle-id", `Last run: ${formatTime(sched.last_run)}`));
    grid.appendChild(sCard);

    const qCard = el("div", "surface");
    qCard.appendChild(el("h2", "surface-title", "Quota Economy & Executions"));
    qCard.appendChild(el("div", "mono", `Mode: ${econ.economy_mode || "-"}`));
    qCard.appendChild(
      el(
        "div",
        "subtle-id",
        `5h Tokens: ${cons.total_tokens_window ?? 0} · Model/Subprocess calls: ${cons.total_calls_window ?? 0} · Incremental spend: $${Number(econ.incremental_spend_usd || 0).toFixed(2)}`
      )
    );
    if (sys.last_successful_execution) {
      qCard.appendChild(
        el(
          "div",
          "subtle-id",
          `Last success: ${sys.last_successful_execution.task_id} (${formatTime(sys.last_successful_execution.timestamp)})`
        )
      );
    }
    if (sys.last_failed_execution) {
      qCard.appendChild(
        el(
          "div",
          "subtle-id",
          `Last error: ${sys.last_failed_execution.task_id} — ${sys.last_failed_execution.error || "failed"}`
        )
      );
    }
    grid.appendChild(qCard);
    pane.appendChild(grid);

    if (state.credentials) {
      const credCard = el("div", "surface");
      credCard.appendChild(el("h2", "surface-title", "Credentials & Model Intelligence"));
      const hr = state.credentials.host_resources || {};
      credCard.appendChild(
        el(
          "div",
          "subtle-id",
          `Host RAM: ${hr.total_ram_gb ?? "-"} GB (avail ${hr.available_ram_gb ?? "-"} GB) · C: ${hr.c_drive_free_gb ?? "-"} GB free · Workspace drive: ${hr.workspace_drive_free_gb ?? "-"} GB free · Lightweight local only: ${Boolean(hr.lightweight_local_model_suitable)}`
        )
      );
      const plist = Object.values(state.credentials.providers || {});
      for (const p of plist) {
        const row = el("div", "row-item");
        const leftCol = el("div", "stack-gap");
        leftCol.appendChild(el("strong", "", `${p.display_name} (${p.default_model})`));
        const noteText = `${p.privacy_note}${p.block_reason ? " Status note: " + p.block_reason : ""}${p.signup_url && !p.credential_present ? " · Signup: " + p.signup_url : ""}`;
        leftCol.appendChild(el("div", "subtle-id", noteText));
        const stTag = el(
          "span",
          p.eligible ? "tag tag-ok" : (p.credential_present ? "tag tag-warn" : "tag"),
          p.eligible ? `Eligible (${p.credential_source})` : (p.credential_present ? "Present / Held" : "Missing")
        );
        row.appendChild(leftCol);
        row.appendChild(stTag);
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
      kIn.placeholder = "Paste API key locally (encrypted via Windows DPAPI, never stored in chat/GitHub)";
      const saveBtn = el("button", "btn btn-accent btn-sm", "Save Locally");
      saveBtn.type = "submit";
      onbForm.appendChild(pSel);
      onbForm.appendChild(kIn);
      onbForm.appendChild(saveBtn);
      onbForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const secretVal = kIn.value.trim();
        if (!secretVal) return;
        kIn.value = "";
        try {
          await apiFetch("/api/credentials/onboard", {
            method: "POST",
            body: JSON.stringify({ provider_id: pSel.value, api_key: secretVal }),
          });
          showToast(`Saved ${pSel.value} key in local DPAPI vault.`);
          await loadSystem(false);
        } catch (err) {
          showToast(err.message, true);
        }
      });
      credCard.appendChild(onbForm);
      pane.appendChild(credCard);
    }

    const qrSys = sys.quota_recovery || { checkpoints: [] };
    const qrSysCard = el("div", "surface");
    const qrsHead = el("div", "surface-head");
    qrsHead.appendChild(el("h2", "surface-title", "Quota Recovery Controller Checkpoints"));
    qrsHead.appendChild(
      el("span", qrSys.active_count ? "tag tag-warn" : "tag tag-ok", `Active: ${qrSys.active_count || 0}`)
    );
    qrSysCard.appendChild(qrsHead);
    const qrItems = qrSys.checkpoints || [];
    if (!qrItems.length) {
      qrSysCard.appendChild(el("div", "muted-copy", "No active quota recovery cooldowns or checkpoints recorded in this workspace."));
    } else {
      for (const c of qrItems) {
        const row = el("div", "row-item");
        const col = el("div", "stack-gap");
        col.appendChild(el("strong", "", `${c.task_id} · ${c.provider}/${c.model}`));
        col.appendChild(el("div", "subtle-id", `Attempt ${c.attempt_count}/${c.max_attempts} · ${c.last_error || "checkpointed"}`));
        row.appendChild(col);
        row.appendChild(el("span", tagClassForState(c.status), c.status));
        qrSysCard.appendChild(row);
      }
    }
    pane.appendChild(qrSysCard);

    const routeCard = el("div", "surface");
    routeCard.appendChild(el("h2", "surface-title", "Task-Aware Intelligence Router (Dry-Run · 0 AI Tokens)"));
    routeCard.appendChild(
      el("div", "subtle-id", "Inspect how MILO selects model, privacy boundary, and coding worker eligibility for any prompt.")
    );
    const rtForm = el("form", "row-gap");
    const rtPrompt = document.createElement("input");
    rtPrompt.className = "input";
    rtPrompt.type = "text";
    rtPrompt.placeholder = "Enter sample task (e.g. Review private founder budget report)...";
    rtPrompt.value = "Summarize MILO task status and privacy routing";
    const rtCls = document.createElement("select");
    rtCls.className = "select";
    for (const cVal of ["INTERNAL_WORKSPACE", "CONFIDENTIAL_PRIVATE", "PUBLIC_SYNTHETIC"]) {
      const opt = document.createElement("option");
      opt.value = cVal;
      opt.textContent = cVal;
      rtCls.appendChild(opt);
    }
    const rtBtn = el("button", "btn btn-accent btn-sm", "Evaluate Route");
    rtBtn.type = "submit";
    rtForm.appendChild(rtPrompt);
    rtForm.appendChild(rtCls);
    rtForm.appendChild(rtBtn);
    const rtResult = el("div", "subtle-id", "Submit to inspect live CapabilityRouter selection.");
    rtForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const txt = rtPrompt.value.trim();
      if (!txt) return;
      rtResult.textContent = "Evaluating route (0 AI tokens)...";
      try {
        const dec = await apiFetch("/api/routing/evaluate", {
          method: "POST",
          body: JSON.stringify({ prompt: txt, data_classification: rtCls.value, probe_runtime: true }),
        });
        const prov = dec.selected_provider || "deterministic";
        const model = dec.selected_model || "-";
        const agent = dec.selected_agent || "-";
        const cat = dec.task_category || "-";
        const comp = dec.complexity || "-";
        const reason = dec.decision_reason || "Evaluated locally.";
        rtResult.textContent = `Route: provider=${prov} · model=${model} · agent=${agent} (${cat}/${comp}) · ${reason}`;
      } catch (err) {
        rtResult.textContent = `Route evaluation failed: ${err.message}`;
      }
    });
    routeCard.appendChild(rtForm);
    routeCard.appendChild(rtResult);
    pane.appendChild(routeCard);

    const logCard = el("div", "surface");
    logCard.appendChild(el("h2", "surface-title", "Recent Control Room Server Logs"));
    const logs = sys.server_logs || [];
    logCard.appendChild(el("pre", "log-pre", logs.length ? logs.join("\n") : "No server log entries recorded yet."));
    pane.appendChild(logCard);
  }

  async function runControlAction(action, requireConfirm) {
    let notes = "";
    if (requireConfirm) {
      const res = await openConfirmModal({
        title: "Stop Background Supervisor",
        message: "Stopping sets stopped_by_founder=true so the background loop exits cleanly without picking up new tasks.",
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
        body: JSON.stringify({ confirm: requireConfirm, reason: notes || `Triggered ${action} from Control Room` }),
      });
      showToast(`Supervisor ${action} recorded.`);
      await refreshActiveAndOverview();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  /* 7. MEMORY & WORKSPACES */
  function renderWorkspaces() {
    const pane = document.getElementById("view-workspaces");
    const prevIn = document.getElementById("memory-search-input");
    const hadFocus = prevIn && document.activeElement === prevIn;
    const selPos = hadFocus ? prevIn.selectionStart : null;
    clearNode(pane);

    const data = state.memory;
    if (!data) {
      pane.appendChild(el("div", "surface", "Loading Memory & Workspaces..."));
      return;
    }

    pane.appendChild(el("h1", "section-heading", "Memory & Workspaces"));

    const wsGrid = el("div", "two-col-grid");
    for (const w of data.workspaces || []) {
      const card = el("div", "surface");
      const top = el("div", "surface-head");
      top.appendChild(el("strong", "", w.name));
      top.appendChild(el("span", tagClassForState(w.status), w.status === "OFFLINE_PLANNED" ? "Not Yet Available" : w.status));
      card.appendChild(top);
      card.appendChild(el("p", "muted-copy", w.description));
      if (w.path) card.appendChild(el("div", "subtle-id", w.path));
      wsGrid.appendChild(card);
    }
    pane.appendChild(wsGrid);

    const searchCard = el("div", "surface");
    const sIn = document.createElement("input");
    sIn.id = "memory-search-input";
    sIn.className = "input";
    sIn.placeholder = "Filter indexed memory records or curated files...";
    sIn.value = state.memorySearch;
    sIn.addEventListener("input", () => {
      state.memorySearch = sIn.value;
      renderWorkspaces();
    });
    searchCard.appendChild(sIn);
    searchCard.appendChild(el("div", "subtle-id", data.secret_hygiene || ""));
    pane.appendChild(searchCard);
    if (hadFocus) {
      sIn.focus();
      if (selPos !== null) sIn.setSelectionRange(selPos, selPos);
    }

    const q = state.memorySearch.trim().toLowerCase();
    for (const db of data.memory_databases || []) {
      const dbCard = el("div", "surface");
      const dh = el("div", "surface-head");
      dh.appendChild(el("h2", "surface-title", `SQLite Index · ${db.relative_path}`));
      dh.appendChild(el("span", db.exists ? "tag tag-ok" : "tag", db.exists ? `${db.size_bytes} B` : "Missing"));
      dbCard.appendChild(dh);
      const recs = (db.recent_records || []).filter(
        (r) => !q || `${r.namespace} ${r.source_path} ${r.excerpt}`.toLowerCase().includes(q)
      );
      for (const r of recs) {
        const it = el("div", "row-item");
        it.appendChild(el("div", "subtle-id", `${r.namespace} · ${r.source_path}`));
        it.appendChild(el("div", "muted-copy", r.excerpt));
        dbCard.appendChild(it);
      }
      if (!recs.length) dbCard.appendChild(el("p", "muted-copy", "No matching non-secret indexed records."));
      pane.appendChild(dbCard);
    }

    const curCard = el("div", "surface");
    curCard.appendChild(el("h2", "surface-title", "Curated Memory Notes"));
    const files = (data.curated_memory_files || []).filter(
      (f) => !q || `${f.relative_path} ${f.excerpt}`.toLowerCase().includes(q)
    );
    for (const f of files) {
      const it = el("div", "row-item");
      it.appendChild(el("div", "subtle-id", `${f.relative_path} · ${formatTime(f.modified_at)}`));
      it.appendChild(el("div", "muted-copy", f.excerpt));
      curCard.appendChild(it);
    }
    if (!files.length) curCard.appendChild(el("p", "muted-copy", "No matching curated files."));
    pane.appendChild(curCard);
  }

  /* GROUPED RAYCAST-STYLE COMMAND PALETTE */
  function buildPaletteItems(query) {
    const q = (query || "").trim().toLowerCase();
    const ctrl = (state.overview?.status || {}).runner_control || {};
    const items = [];

    // 1. Contextual Quick Actions
    items.push(
      {
        group: "Actions",
        label: state.focusMode ? "Exit Focus Mode" : "Enter Focus Mode (hide sidebar & distractions)",
        shortcut: "F",
        run: () => toggleFocusMode(),
      },
      {
        group: "Actions",
        label: ctrl.paused || ctrl.stopped_by_founder ? "Resume background supervisor" : "Pause background supervisor",
        shortcut: "Control",
        run: () => runControlAction(ctrl.paused || ctrl.stopped_by_founder ? "resume" : "pause", false),
      },
      {
        group: "Actions",
        label: "Refresh workspace state",
        shortcut: "R",
        run: () => refreshActiveAndOverview(),
      },
      {
        group: "Actions",
        label: "Toggle navigation sidebar",
        shortcut: "[",
        run: () => toggleSidebar(),
      }
    );

    // 2. Actionable Decisions
    for (const p of state.overview?.actionable_proposals_preview || []) {
      items.push({
        group: "Actionable Proposals",
        label: `Inspect diff: ${p.title}`,
        shortcut: "Drawer",
        run: async () => {
          await loadApprovals();
          const full = (state.approvals?.proposals || []).find((x) => x.proposal_id === p.proposal_id) || p;
          openProposalDrawer(full);
        },
      });
    }

    // 3. Deterministic Ask MILO Prompts (0 tokens)
    items.push(
      {
        group: "Ask MILO (0 tokens)",
        label: "What is MILO doing right now?",
        shortcut: "Chat",
        run: () => sendChatMessage("What is MILO's current status?", false),
      },
      {
        group: "Ask MILO (0 tokens)",
        label: "Why is M4 waiting for approval?",
        shortcut: "Chat",
        run: () => sendChatMessage("Why is M4 gated?", false),
      },
      {
        group: "Ask MILO (0 tokens)",
        label: "Show recent verified results",
        shortcut: "Chat",
        run: () => sendChatMessage("Show recent task results", false),
      },
      {
        group: "Ask MILO (0 tokens)",
        label: "Explain autonomy & capability boundaries",
        shortcut: "Chat",
        run: () => sendChatMessage("Explain MILO's autonomy boundaries and capabilities", false),
      }
    );

    // 4. Navigation
    VIEW_ORDER.forEach((v, idx) => {
      items.push({
        group: "Navigation",
        label: `Go to ${VIEW_LABELS[v]}`,
        shortcut: String(idx + 1),
        run: () => switchView(v),
      });
    });

    // 5. Recent Missions Search
    for (const m of (state.missions?.missions || []).slice(0, 6)) {
      items.push({
        group: "Missions",
        label: cleanDisplayTitle(m),
        shortcut: m.state,
        run: () => {
          state.missionGroup = "all";
          state.missionSearch = m.milestone_id;
          switchView("missions");
        },
      });
    }

    return q ? items.filter((it) => `${it.group} ${it.label} ${it.shortcut}`.toLowerCase().includes(q)) : items;
  }

  function renderPaletteResults() {
    const list = document.getElementById("palette-results");
    clearNode(list);
    const items = state.paletteItems;
    if (!items.length) {
      list.appendChild(el("div", "muted-copy", "No matching actions or workspace items."));
      return;
    }
    let lastGroup = null;
    items.forEach((it, idx) => {
      if (it.group !== lastGroup) {
        lastGroup = it.group;
        list.appendChild(el("div", "palette-group-label", it.group));
      }
      const btn = el("button", idx === state.paletteIndex ? "palette-item selected" : "palette-item");
      btn.type = "button";
      const left = el("span", "palette-item-left", it.label);
      btn.appendChild(left);
      btn.appendChild(el("kbd", "kbd", it.shortcut));
      btn.addEventListener("click", () => {
        closePalette();
        it.run();
      });
      list.appendChild(btn);
    });
    const activeEl = list.querySelector(".palette-item.selected");
    if (activeEl && activeEl.scrollIntoView) activeEl.scrollIntoView({ block: "nearest" });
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
    document.getElementById("focus-badge").classList.toggle("hidden", !state.focusMode);
    const fBtn = document.getElementById("btn-focus-mode");
    fBtn.classList.toggle("is-active", state.focusMode);
    fBtn.textContent = state.focusMode ? "Exit Focus" : "Focus";
  }

  /* DATA LOADERS */
  async function loadOverview() {
    state.overview = await apiFetch("/api/overview");
    updateHeaderAndBadges(state.overview);
    if (state.activeView === "home") {
      const ae = document.activeElement;
      if (!ae || !ae.classList.contains("composer-textarea")) {
        renderHome();
      }
    }
  }

  async function loadChat() {
    const res = await apiFetch("/api/chat?limit=80");
    state.chatMessages = res.messages || [];
    if (state.activeView === "home") renderHome();
    if (state.activeView === "chat") renderChat();
  }

  async function loadMissions() {
    const params = new URLSearchParams();
    if (state.missionGroup && state.missionGroup !== "all") params.set("group", state.missionGroup);
    if (state.missionSearch.trim()) params.set("search", state.missionSearch.trim());
    state.missions = await apiFetch(`/api/missions?${params.toString()}`);
    if (!state.goalCatalog) state.goalCatalog = await apiFetch("/api/goals/catalog");
    if (state.activeView === "missions") renderMissions();
  }

  async function loadApprovals() {
    state.approvals = await apiFetch(`/api/approvals?include_all=${state.includeHistoricalApprovals ? "true" : "false"}`);
    if (state.activeView === "approvals") renderApprovals();
  }

  async function loadNotifications() {
    state.notifications = await apiFetch("/api/notifications");
    if (state.activeView === "notifications") renderNotifications();
  }

  async function loadSystem(refreshScheduler = false) {
    const [sys, creds] = await Promise.all([
      apiFetch(`/api/system?refresh_scheduler=${refreshScheduler ? "true" : "false"}`),
      apiFetch("/api/credentials/status?probe_runtime=true").catch(() => null),
    ]);
    state.system = sys;
    if (creds) state.credentials = creds;
    if (state.activeView === "system") renderSystem();
  }

  async function loadMemory() {
    state.memory = await apiFetch("/api/memory");
    if (state.activeView === "workspaces") renderWorkspaces();
  }

  async function refreshActiveView() {
    const loaders = {
      home: () => Promise.all([loadOverview(), loadChat()]),
      chat: loadChat,
      missions: loadMissions,
      approvals: loadApprovals,
      notifications: loadNotifications,
      system: () => loadSystem(false),
      workspaces: loadMemory,
    };
    await (loaders[state.activeView] || loaders.home)();
  }

  async function refreshActiveAndOverview() {
    await loadOverview();
    if (state.activeView !== "home") await refreshActiveView();
    else await loadChat();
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
    document.getElementById("btn-home-brand").addEventListener("click", () => switchView("home"));
    document.getElementById("btn-toggle-sidebar").addEventListener("click", toggleSidebar);
    document.getElementById("btn-focus-mode").addEventListener("click", toggleFocusMode);
    document.getElementById("btn-open-palette").addEventListener("click", openPalette);
    document.getElementById("btn-mobile-palette").addEventListener("click", openPalette);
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
      if (e.key === "[") toggleSidebar();
      if (e.key.toLowerCase() === "f") toggleFocusMode();
      if (e.key.toLowerCase() === "r" && !e.ctrlKey && !e.metaKey) {
        refreshActiveAndOverview().catch(() => {});
      }
      if (e.key >= "1" && e.key <= "7") switchView(VIEW_ORDER[Number(e.key) - 1]);
    });

    document.getElementById("btn-refresh-now").addEventListener("click", () => {
      refreshActiveAndOverview().catch((e) => showToast(e.message, true));
    });
    document.getElementById("btn-quick-pause").addEventListener("click", (e) => {
      runControlAction(e.currentTarget.dataset.action || "pause", false);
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
        await refreshActiveAndOverview();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    try {
      const sess = await apiFetch("/api/session");
      state.csrfToken = sess.csrf_token || "";
      const hashView = window.location.hash.replace(/^#/, "");
      const target = hashView === "overview" ? "home" : hashView;
      if (target && VIEW_LABELS[target]) {
        await switchView(target);
        await loadOverview();
      } else {
        await refreshActiveAndOverview();
      }
    } catch {
      // Unlock modal shown cleanly
    }

    state.pollTimer = setInterval(() => {
      if (document.hidden || !state.csrfToken) return;
      loadOverview().catch(() => {});
    }, 3500);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
