"use strict";

(() => {
  const ACTIVE_WORK_WINDOW_SEC = 1200;
  const EXPECTS_REPLY_KINDS = new Set(["ask", "handoff", "msg", "blocker"]);

  const state = {
    view: "overview", // "overview" | "stage"
    fleetFilter: "open", // "open" | "attention" | "closed" | "all"
    userPinnedFilter: false,
    fleetSearch: "",
    overview: null,
    selectedRoom: null,
    roomDetail: null,
    drawerSeq: null,
    sse: null,
    sseRetryTimer: null,
    refreshTimer: null,
    lastFlowCount: 0,
    selectedQuotaSeat: {},
    openQuotaPopover: null,
  };

  const el = {
    brandHomeBtn: document.getElementById("brandHomeBtn"),
    topbarCrumb: document.getElementById("topbarCrumb"),
    topbarCrumbRoom: document.getElementById("topbarCrumbRoom"),
    sseStatus: document.getElementById("sseStatus"),
    sseStatusText: document.getElementById("sseStatusText"),
    offlineBanner: document.getElementById("offlineBanner"),
    retryConnectBtn: document.getElementById("retryConnectBtn"),
    tailscaleAlertBanner: document.getElementById("tailscaleAlertBanner"),
    recheckNetBtn: document.getElementById("recheckNetBtn"),
    metricOpen: document.getElementById("metricOpen"),
    metricWaiting: document.getElementById("metricWaiting"),
    metricAttention: document.getElementById("metricAttention"),
    metricAttentionWrap: document.getElementById("metricAttentionWrap"),
    metricMessages: document.getElementById("metricMessages"),
    refreshBtn: document.getElementById("refreshBtn"),
    themeToggleBtn: document.getElementById("themeToggleBtn"),
    themeIconSun: document.getElementById("themeIconSun"),
    themeIconMoon: document.getElementById("themeIconMoon"),
    overviewView: document.getElementById("overviewView"),
    overviewSub: document.getElementById("overviewSub"),
    overviewEmpty: document.getElementById("overviewEmpty"),
    overviewEmptyTitle: document.getElementById("overviewEmptyTitle"),
    overviewEmptyDesc: document.getElementById("overviewEmptyDesc"),
    overviewResetFilterBtn: document.getElementById("overviewResetFilterBtn"),
    emptyGraphic: document.getElementById("emptyGraphic"),
    missionSections: document.getElementById("missionSections"),
    fleetGlobalWatchers: document.getElementById("fleetGlobalWatchers"),
    fleetSearch: document.getElementById("fleetSearch"),
    toggleDispatchBtn: document.getElementById("toggleDispatchBtn"),
    lockStrip: document.getElementById("lockStrip"),
    lockCards: document.getElementById("lockCards"),
    hostFleetStrip: document.getElementById("hostFleetStrip"),
    hostFleetCards: document.getElementById("hostFleetCards"),
    quotaStrip: document.getElementById("quotaStrip"),
    quotaCards: document.getElementById("quotaCards"),
    dispatchPanel: document.getElementById("dispatchPanel"),
    dispatchForm: document.getElementById("dispatchForm"),
    dispatchTaskInput: document.getElementById("dispatchTaskInput"),
    dispatchTypeSelect: document.getElementById("dispatchTypeSelect"),
    dispatchOsSelect: document.getElementById("dispatchOsSelect"),
    dispatchRecommendBtn: document.getElementById("dispatchRecommendBtn"),
    closeDispatchBtn: document.getElementById("closeDispatchBtn"),
    dispatchResult: document.getElementById("dispatchResult"),
    countOpen: document.getElementById("countOpen"),
    countAttention: document.getElementById("countAttention"),
    countClosed: document.getElementById("countClosed"),
    countAll: document.getElementById("countAll"),
    stageView: document.getElementById("stageView"),
    backToOverviewBtn: document.getElementById("backToOverviewBtn"),
    quickRoomSelect: document.getElementById("quickRoomSelect"),
    openComposerBtn: document.getElementById("openComposerBtn"),
    toggleCloseBtn: document.getElementById("toggleCloseBtn"),
    closeConfirmBar: document.getElementById("closeConfirmBar"),
    closeSummaryInput: document.getElementById("closeSummaryInput"),
    confirmCloseBtn: document.getElementById("confirmCloseBtn"),
    cancelCloseBtn: document.getElementById("cancelCloseBtn"),
    composerBar: document.getElementById("composerBar"),
    composerSender: document.getElementById("composerSender"),
    composerKind: document.getElementById("composerKind"),
    composerInput: document.getElementById("composerInput"),
    composerSendBtn: document.getElementById("composerSendBtn"),
    cancelComposerBtn: document.getElementById("cancelComposerBtn"),
    composerFeedback: document.getElementById("composerFeedback"),
    stageContent: document.getElementById("stageContent"),
    stageRoomTitle: document.getElementById("stageRoomTitle"),
    stageHealthBadge: document.getElementById("stageHealthBadge"),
    stageTaskLine: document.getElementById("stageTaskLine"),
    stageMetaChips: document.getElementById("stageMetaChips"),
    stagePeerChips: document.getElementById("stagePeerChips"),
    stationLinux: document.getElementById("stationLinux"),
    bubbleLinuxText: document.getElementById("bubbleLinuxText"),
    bubbleLinuxBadges: document.getElementById("bubbleLinuxBadges"),
    avatarLinux: document.getElementById("avatarLinux"),
    osChipLeft: document.getElementById("osChipLeft"),
    stateLabelLinux: document.getElementById("stateLabelLinux"),
    subLinux: document.getElementById("subLinux"),
    stationWin: document.getElementById("stationWin"),
    bubbleWinText: document.getElementById("bubbleWinText"),
    bubbleWinBadges: document.getElementById("bubbleWinBadges"),
    avatarWin: document.getElementById("avatarWin"),
    osChipRight: document.getElementById("osChipRight"),
    stateLabelWin: document.getElementById("stateLabelWin"),
    subWin: document.getElementById("subWin"),
    bridgeSvgWrap: document.getElementById("bridgeSvgWrap"),
    latestHandoffPill: document.getElementById("latestHandoffPill"),
    handoffDir: document.getElementById("handoffDir"),
    handoffText: document.getElementById("handoffText"),
    bridgeDiag: document.getElementById("bridgeDiag"),
    flowSummaryHint: document.getElementById("flowSummaryHint"),
    flowScroll: document.getElementById("flowScroll"),
    flowTrack: document.getElementById("flowTrack"),
    drawerBackdrop: document.getElementById("drawerBackdrop"),
    detailDrawer: document.getElementById("detailDrawer"),
    drawerRoleChip: document.getElementById("drawerRoleChip"),
    drawerSeq: document.getElementById("drawerSeq"),
    drawerKindTag: document.getElementById("drawerKindTag"),
    drawerPrevBtn: document.getElementById("drawerPrevBtn"),
    drawerNextBtn: document.getElementById("drawerNextBtn"),
    drawerCloseBtn: document.getElementById("drawerCloseBtn"),
    drawerSubmeta: document.getElementById("drawerSubmeta"),
    drawerBody: document.getElementById("drawerBody"),
  };

  function syncUrlRoom(roomName, mode = "push") {
    try {
      const url = new URL(window.location.href);
      if (roomName) {
        url.searchParams.set("room", roomName);
      } else {
        url.searchParams.delete("room");
      }
      url.searchParams.delete("view");
      if (mode === "replace") {
        window.history.replaceState({ room: roomName || null }, "", url.toString());
      } else if (mode === "push") {
        window.history.pushState({ room: roomName || null }, "", url.toString());
      }
    } catch {
      // ignore history errors
    }
  }

  function initThemeAndView() {
    const params = new URLSearchParams(window.location.search);
    const paramTheme = params.get("theme");
    const saved = localStorage.getItem("bridge_theme");
    const prefersLight =
      window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches;
    const theme =
      paramTheme === "light" || paramTheme === "dark"
        ? paramTheme
        : saved === "light" || saved === "dark"
          ? saved
          : prefersLight
            ? "light"
            : "dark";
    applyTheme(theme, false);

    const paramFilter = params.get("filter");
    if (paramFilter && ["open", "attention", "closed", "all"].includes(paramFilter)) {
      state.fleetFilter = paramFilter;
      state.userPinnedFilter = true;
      updateFilterTabUI();
    }

    const device = params.get("device");
    if (["win", "mac", "linux"].includes(device)) {
      el.dispatchOsSelect.value = device;
      el.dispatchPanel.hidden = false;
      el.toggleDispatchBtn.setAttribute("aria-expanded", "true");
    }
    const paramRoom = params.get("room");
    if (paramRoom) {
      state.view = "stage";
      state.selectedRoom = paramRoom;
    } else {
      state.view = "overview";
      state.selectedRoom = null;
    }
    applyViewVisibility();
  }

  function applyTheme(theme, persist = true) {
    document.documentElement.setAttribute("data-theme", theme);
    if (persist) {
      try {
        localStorage.setItem("bridge_theme", theme);
      } catch {
        // ignore
      }
    }
    el.themeIconSun.toggleAttribute("hidden", theme === "light");
    el.themeIconMoon.toggleAttribute("hidden", theme === "dark");
  }

  function updateFilterTabUI() {
    document.querySelectorAll(".seg-btn").forEach((b) => {
      b.setAttribute("aria-selected", String(b.dataset.filter === state.fleetFilter));
    });
  }

  function applyViewVisibility() {
    const isStage = state.view === "stage";
    el.overviewView.hidden = isStage;
    el.stageView.hidden = !isStage;
    el.topbarCrumb.hidden = !isStage || !state.selectedRoom;
    if (isStage && state.selectedRoom) {
      el.topbarCrumbRoom.textContent = state.selectedRoom;
    }
  }

  function returnToOverview(historyMode = "push") {
    state.view = "overview";
    state.drawerSeq = null;
    el.detailDrawer.hidden = true;
    el.drawerBackdrop.hidden = true;
    el.composerBar.hidden = true;
    el.closeConfirmBar.hidden = true;
    applyViewVisibility();
    if (historyMode !== "none") syncUrlRoom(null, historyMode);
    renderOverview();
    window.scrollTo({ top: 0, behavior: "instant" });
  }

  async function enterRoomStage(roomName, historyMode = "push") {
    if (!roomName) return;
    state.view = "stage";
    state.selectedRoom = roomName;
    applyViewVisibility();
    if (historyMode !== "none") syncUrlRoom(roomName, historyMode);
    window.scrollTo({ top: 0, behavior: "instant" });
    await selectRoom(roomName);
  }

  function escapeHtml(raw) {
    return String(raw ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  const OS_META = {
    linux: {
      key: "linux",
      role: "linux",
      cssOs: "linux",
      label: "Linux",
      agentTitle: "Linux Agent",
      short: "LNX",
      fgVar: "var(--linux-fg)",
      bgVar: "var(--linux-bg)",
    },
    windows: {
      key: "windows",
      role: "win",
      cssOs: "win",
      label: "Windows",
      agentTitle: "Windows Agent",
      short: "WIN",
      fgVar: "var(--win-fg)",
      bgVar: "var(--win-bg)",
    },
    macos: {
      key: "macos",
      role: "mac",
      cssOs: "mac",
      label: "macOS",
      agentTitle: "macOS Agent",
      short: "MAC",
      fgVar: "var(--mac-fg)",
      bgVar: "var(--mac-bg)",
    },
  };

  function getOsMeta(osOrRole) {
    if (osOrRole === "macos" || osOrRole === "mac") return OS_META.macos;
    if (osOrRole === "windows" || osOrRole === "win") return OS_META.windows;
    return OS_META.linux;
  }

  function inferRole(sender) {
    const low = String(sender || "").toLowerCase();
    if (low.startsWith("linux")) return "linux";
    if (low.startsWith("win")) return "win";
    if (low.startsWith("mac") || low.startsWith("darwin")) return "mac";
    if (low === "user" || low === "human") return "user";
    return "other";
  }

  function findGlobalWatcherForRole(globalWatchers, roleKey) {
    if (!Array.isArray(globalWatchers)) return null;
    for (const gw of globalWatchers) {
      if (inferRole(gw) === roleKey) return gw;
    }
    return null;
  }

  function collectRoomMentions(roomOrDetail) {
    const set = new Set();
    const addToken = (tok) => {
      const low = String(tok || "").trim().replace(/^@/, "").toLowerCase();
      if (low) set.add(low);
    };
    if (Array.isArray(roomOrDetail?.last_mentions)) {
      roomOrDetail.last_mentions.forEach(addToken);
    }
    const msgs = Array.isArray(roomOrDetail?.messages) ? roomOrDetail.messages : [];
    const mentionRe = /(?:^|[\s(`"'\[，。；：])@([A-Za-z0-9][A-Za-z0-9._-]{0,63})/g;
    for (const m of msgs) {
      if (Array.isArray(m?.meta?.mentions)) {
        m.meta.mentions.forEach(addToken);
      }
      const matches = String(m?.body || "").match(mentionRe);
      if (matches) matches.forEach((raw) => addToken(raw.slice(raw.indexOf("@") + 1)));
    }
    const previewMatches = String(roomOrDetail?.last_preview || "").match(mentionRe);
    if (previewMatches) previewMatches.forEach((raw) => addToken(raw.slice(raw.indexOf("@") + 1)));
    return set;
  }

  function extractLeadingMentions(text) {
    const m = String(text || "").match(/^\s*(?:[>*\-•`]\s*)*((?:@[A-Za-z0-9][A-Za-z0-9._-]{0,63}[\s,，、:：;；]*)+)/);
    if (!m) return [];
    const out = [];
    for (const tok of m[1].matchAll(/@([A-Za-z0-9][A-Za-z0-9._-]{0,63})/g)) {
      const low = tok[1].trim().toLowerCase();
      if (low && !out.includes(low)) out.push(low);
    }
    return out;
  }

  function resolveRoomOsPair(roomOrDetail) {
    const peers = Array.isArray(roomOrDetail?.peers) ? roomOrDetail.peers : [];
    const msgs = Array.isArray(roomOrDetail?.messages) ? roomOrDetail.messages : [];
    const mentions = collectRoomMentions(roomOrDetail);
    const latestText = msgs.length ? msgs[msgs.length - 1]?.body || "" : roomOrDetail?.last_preview || "";
    const leadingMentions = extractLeadingMentions(latestText);
    const leadingMac = leadingMentions.some((m) => /^(mac|macos|darwin)([_-]|$)/i.test(m));
    const leadingWin = leadingMentions.some((m) => /^(win|windows)([_-]|$)/i.test(m));

    if (leadingMac && !leadingWin) return ["linux", "macos"];
    if (leadingWin && !leadingMac) return ["linux", "windows"];

    const hasPeerOs = (osKey) => peers.some((p) => p && p.os === osKey);
    const hasSenderRole = (role) => {
      if (roomOrDetail?.last_sender && inferRole(roomOrDetail.last_sender) === role) return true;
      return msgs.some((m) => inferRole(m?.sender) === role);
    };
    const hasMentionPrefix = (prefixes) => {
      for (const m of mentions) {
        if (prefixes.some((pre) => m === pre || m.startsWith(pre + "-") || m.startsWith(pre + "_"))) {
          return true;
        }
      }
      return false;
    };

    const hintText = `${roomOrDetail?.room || ""} ${roomOrDetail?.branch || ""} ${roomOrDetail?.task || ""}`;
    const macHint = /\b(macos|darwin)\b|mac-arm64|mac\s*mini/i.test(hintText);

    const hasLinux = hasPeerOs("linux") || hasSenderRole("linux") || hasMentionPrefix(["linux"]);
    const hasWin = hasPeerOs("windows") || hasSenderRole("win") || hasMentionPrefix(["win", "windows"]);
    const hasMac =
      hasPeerOs("macos") ||
      hasSenderRole("mac") ||
      hasMentionPrefix(["mac", "macos", "darwin"]) ||
      macHint;

    if (hasMac && hasWin && !hasLinux) return ["macos", "windows"];
    if (hasMac && !hasWin) return ["linux", "macos"];
    if (hasMac && hasLinux && hasWin) {
      const macActive = hasPeerOs("macos") || hasSenderRole("mac") || hasMentionPrefix(["mac", "macos", "darwin"]);
      const winActive = hasPeerOs("windows") || hasSenderRole("win") || hasMentionPrefix(["win", "windows"]);
      if (macActive && !winActive) return ["linux", "macos"];
      const lastMentions = Array.isArray(roomOrDetail?.last_mentions) ? roomOrDetail.last_mentions : [];
      if (lastMentions.some((m) => /^(mac|macos|darwin)([_-]|$)/i.test(String(m)))) return ["linux", "macos"];
      if (roomOrDetail?.last_sender && inferRole(roomOrDetail.last_sender) === "mac") return ["linux", "macos"];
    }
    return ["linux", "windows"];
  }

  function formatRelativeSec(sec) {
    if (sec === null || sec === undefined || Number.isNaN(sec)) return "-";
    if (sec < 5) return "刚刚";
    if (sec < 60) return `${sec}s 前`;
    if (sec < 3600) return `${Math.floor(sec / 60)}m 前`;
    if (sec < 86400) return `${Math.floor(sec / 3600)}h 前`;
    return `${Math.floor(sec / 86400)}d 前`;
  }

  function formatDuration(sec) {
    if (sec === null || sec === undefined) return "";
    if (sec < 60) return `${sec}s`;
    if (sec < 3600) return `${Math.floor(sec / 60)}m ${sec % 60}s`;
    return `${Math.floor(sec / 3600)}h ${Math.floor((sec % 3600) / 60)}m`;
  }

  function ageFromIso(iso) {
    if (!iso) return null;
    const ms = Date.now() - new Date(iso).getTime();
    if (Number.isNaN(ms)) return null;
    return Math.max(0, Math.floor(ms / 1000));
  }

  function formatClock(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }

  function formatInlineMarkdown(escapedLine) {
    return escapedLine
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(
        /(https?:\/\/[^\s<)]+)/g,
        '<a href="$1" target="_blank" rel="noopener noreferrer">$1</a>'
      );
  }

  function renderSafeMarkdown(rawText) {
    const text = String(rawText ?? "");
    const parts = text.split(/```/);
    const html = [];
    for (let i = 0; i < parts.length; i++) {
      if (i % 2 === 1) {
        const block = parts[i].replace(/^[a-zA-Z0-9_+-]*\r?\n/, "");
        html.push(`<pre><code>${escapeHtml(block)}</code></pre>`);
        continue;
      }
      const lines = parts[i].split(/\r?\n/);
      let inUl = false;
      let inOl = false;
      let paraLines = [];
      const flushPara = () => {
        if (paraLines.length) {
          html.push(`<p>${paraLines.map((l) => formatInlineMarkdown(escapeHtml(l))).join("<br />")}</p>`);
          paraLines = [];
        }
      };
      const closeLists = () => {
        if (inUl) { html.push("</ul>"); inUl = false; }
        if (inOl) { html.push("</ol>"); inOl = false; }
      };
      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed) { flushPara(); closeLists(); continue; }
        const ul = trimmed.match(/^[-*]\s+(.+)$/);
        if (ul) {
          flushPara();
          if (inOl) { html.push("</ol>"); inOl = false; }
          if (!inUl) { html.push("<ul>"); inUl = true; }
          html.push(`<li>${formatInlineMarkdown(escapeHtml(ul[1]))}</li>`);
          continue;
        }
        const ol = trimmed.match(/^\d+\.\s+(.+)$/);
        if (ol) {
          flushPara();
          if (inUl) { html.push("</ul>"); inUl = false; }
          if (!inOl) { html.push("<ol>"); inOl = true; }
          html.push(`<li>${formatInlineMarkdown(escapeHtml(ol[1]))}</li>`);
          continue;
        }
        closeLists();
        paraLines.push(line);
      }
      flushPara();
      closeLists();
    }
    return html.join("");
  }

  // Bespoke Layered SVG Agent Character + Workstation Illustration
  function renderAgentCharacterSvg(osKey, charState) {
    const meta = getOsMeta(osKey);
    const accent = meta.fgVar;
    const tintBg = meta.bgVar;
    const isLinux = meta.key === "linux";
    const isMac = meta.key === "macos";
    const stateColor =
      charState === "blocked"
        ? "var(--danger-fg)"
        : charState === "pending"
          ? "var(--warn-fg)"
          : charState === "busy"
            ? "var(--linux-fg)"
            : charState === "waiting" || charState === "working" || charState === "done"
              ? accent
              : "var(--fg-muted)";

    let eyesSvg = "";
    if (charState === "working" || charState === "busy") {
      const eyeColor = charState === "busy" ? "var(--linux-fg)" : accent;
      eyesSvg = `
        <rect x="64" y="39" width="8" height="7" rx="3" fill="${eyeColor}" />
        <rect x="80" y="39" width="8" height="7" rx="3" fill="${eyeColor}" />
        <path d="M68 51h16" stroke="${eyeColor}" stroke-width="1.8" stroke-linecap="round" opacity="0.7" />
      `;
    } else if (charState === "waiting") {
      eyesSvg = `
        <circle cx="68" cy="43" r="3.5" fill="${accent}" />
        <circle cx="84" cy="43" r="3.5" fill="${accent}" />
        <path d="M72 51q4 2.5 8 0" stroke="${accent}" stroke-width="1.6" stroke-linecap="round" fill="none" />
      `;
    } else if (charState === "done") {
      eyesSvg = `
        <path d="M64 44q4-4 8 0" stroke="var(--ok-fg)" stroke-width="2.2" stroke-linecap="round" fill="none" />
        <path d="M80 44q4-4 8 0" stroke="var(--ok-fg)" stroke-width="2.2" stroke-linecap="round" fill="none" />
        <path d="M71 50q5 4 10 0" stroke="var(--ok-fg)" stroke-width="1.8" stroke-linecap="round" fill="none" />
      `;
    } else if (charState === "blocked") {
      eyesSvg = `
        <path d="M65 39l6 6m0-6l-6 6" stroke="var(--danger-fg)" stroke-width="2.2" stroke-linecap="round" />
        <path d="M81 39l6 6m0-6l-6 6" stroke="var(--danger-fg)" stroke-width="2.2" stroke-linecap="round" />
        <path d="M71 52q5-3 10 0" stroke="var(--danger-fg)" stroke-width="1.8" stroke-linecap="round" fill="none" />
      `;
    } else if (charState === "pending") {
      eyesSvg = `
        <circle cx="68" cy="43" r="3" fill="var(--warn-fg)" />
        <circle cx="84" cy="43" r="3" fill="var(--warn-fg)" />
        <path d="M72 51h8" stroke="var(--warn-fg)" stroke-width="1.6" stroke-linecap="round" opacity="0.8" />
      `;
    } else {
      eyesSvg = `
        <path d="M64 43h8M80 43h8" stroke="var(--fg-muted)" stroke-width="2" stroke-linecap="round" />
      `;
    }

    // Antenna signal / state indicator above head
    let topCue = "";
    if (charState === "waiting") {
      topCue = `
        <g class="radar-arc-anim">
          <path d="M65 13a14 14 0 0 1 22 0" stroke="${accent}" stroke-width="1.6" stroke-linecap="round" fill="none" />
          <path d="M60 8a21 21 0 0 1 32 0" stroke="${accent}" stroke-width="1.4" stroke-linecap="round" fill="none" opacity="0.55" />
        </g>
      `;
    } else if (charState === "blocked") {
      topCue = `
        <polygon points="116,12 126,28 106,28" fill="var(--danger-bg)" stroke="var(--danger-fg)" stroke-width="1.6" />
        <path d="M116 17v5" stroke="var(--danger-fg)" stroke-width="1.8" stroke-linecap="round" />
        <circle cx="116" cy="25" r="1" fill="var(--danger-fg)" />
      `;
    } else if (charState === "done") {
      topCue = `
        <circle cx="116" cy="22" r="9" fill="var(--ok-bg)" stroke="var(--ok-fg)" stroke-width="1.6" />
        <path d="M112 22l3 3 5-6" stroke="var(--ok-fg)" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" fill="none" />
      `;
    }

    // Chest OS Emblem
    const chestEmblem = isLinux
      ? `<path d="M70 74l4 3.5-4 3.5M77 81h6" stroke="${accent}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" fill="none" />`
      : isMac
        ? `<g stroke="${accent}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" fill="none">
             <rect x="73.2" y="74.7" width="5.6" height="5.6" rx="0.8" />
             <circle cx="71.6" cy="73.1" r="2.1" />
             <circle cx="80.4" cy="73.1" r="2.1" />
             <circle cx="71.6" cy="81.9" r="2.1" />
             <circle cx="80.4" cy="81.9" r="2.1" />
           </g>`
        : `<g fill="${accent}">
             <rect x="70" y="72.5" width="5" height="4.2" rx="0.8" />
             <rect x="77" y="72.5" width="5" height="4.2" rx="0.8" />
             <rect x="70" y="78.2" width="5" height="4.2" rx="0.8" />
             <rect x="77" y="78.2" width="5" height="4.2" rx="0.8" />
           </g>`;

    // Workstation monitor screen content
    const screenContent =
      charState === "working" || charState === "busy"
        ? `<g class="code-bars-anim">
             <rect x="28" y="96" width="18" height="2.4" rx="1" fill="${charState === "busy" ? "var(--linux-fg)" : accent}" />
             <rect x="28" y="101" width="26" height="2.4" rx="1" fill="${charState === "busy" ? "var(--linux-fg)" : accent}" opacity="0.65" />
             <rect x="28" y="106" width="14" height="2.4" rx="1" fill="var(--fg-muted)" />
           </g>`
        : `<rect x="28" y="101" width="20" height="2.2" rx="1" fill="${stateColor}" opacity="0.45" />`;

    return `
      <svg viewBox="0 0 152 124" fill="none" xmlns="http://www.w3.org/2000/svg">
        ${topCue}
        <!-- Antenna -->
        <line x1="76" y1="16" x2="76" y2="24" stroke="var(--border-strong)" stroke-width="2" stroke-linecap="round" />
        <circle cx="76" cy="14" r="3.2" fill="${stateColor}" />

        <!-- Head Helmet -->
        <rect x="49" y="24" width="54" height="38" rx="14" fill="var(--bg-elevated)" stroke="${stateColor}" stroke-width="1.8" />
        <!-- Ear pods -->
        <rect x="43" y="36" width="6" height="14" rx="3" fill="${tintBg}" stroke="${stateColor}" stroke-width="1.4" />
        <rect x="103" y="36" width="6" height="14" rx="3" fill="${tintBg}" stroke="${stateColor}" stroke-width="1.4" />
        <!-- Visor Screen -->
        <rect x="56" y="31" width="40" height="25" rx="8" fill="var(--bg-code)" stroke="var(--border-subtle)" stroke-width="1.2" />
        ${eyesSvg}

        <!-- Torso -->
        <path d="M55 66c0-2.5 2-4.5 4.5-4.5h33c2.5 0 4.5 2 4.5 4.5v22H55V66z" fill="${tintBg}" stroke="${stateColor}" stroke-width="1.6" />
        ${chestEmblem}

        <!-- Desk Surface -->
        <line x1="12" y1="115" x2="140" y2="115" stroke="var(--border-strong)" stroke-width="2" stroke-linecap="round" />

        <!-- Side Mini Monitor on Desk -->
        <rect x="22" y="90" width="38" height="23" rx="4" fill="var(--bg-code)" stroke="var(--border-strong)" stroke-width="1.4" />
        <clipPath id="scr-${osKey}"><rect x="24" y="92" width="34" height="19" rx="2" /></clipPath>
        <g clip-path="url(#scr-${osKey})">${screenContent}</g>

        <!-- Right Keyboard / Console Pad -->
        <rect x="96" y="106" width="30" height="7" rx="2.5" fill="var(--bg-elevated)" stroke="var(--border-strong)" stroke-width="1.3" />
        <line x1="101" y1="109.5" x2="121" y2="109.5" stroke="${stateColor}" stroke-width="1.5" stroke-dasharray="3 3" stroke-linecap="round" />
      </svg>
    `;
  }

  // Animated Dual-Track SVG Bridge with Moving Packet
  function renderBridgeSvg(detail, leftKey = "linux", rightKey = "windows") {
    const leftMeta = getOsMeta(leftKey);
    const rightMeta = getOsMeta(rightKey);
    const msgs = detail.messages || [];
    const last = msgs[msgs.length - 1] || null;
    const lastRole = last ? inferRole(last.sender) : "other";
    const isOpen = detail.room_status === "open";
    const sev = detail.health?.severity || "ok";

    const hubStroke =
      sev === "danger"
        ? "var(--danger-fg)"
        : sev === "warn"
          ? "var(--warn-fg)"
          : sev === "muted"
            ? "var(--border-strong)"
            : "var(--accent-primary)";

    const topActive = isOpen && (lastRole === leftMeta.role || lastRole === "user");
    const botActive = isOpen && lastRole === rightMeta.role;
    const topStroke = topActive ? leftMeta.fgVar : "var(--border-subtle)";
    const botStroke = botActive ? rightMeta.fgVar : "var(--border-subtle)";

    const avgLabel =
      detail.avg_turn_sec !== null && detail.avg_turn_sec !== undefined
        ? formatDuration(detail.avg_turn_sec)
        : "实时";

    const topPacket = topActive
      ? `<circle r="5" fill="${leftMeta.fgVar}">
           <animateMotion dur="2.1s" repeatCount="indefinite" path="M 16 54 Q 150 12 284 54" />
         </circle>`
      : "";

    const botPacket = botActive
      ? `<circle r="5" fill="${rightMeta.fgVar}">
           <animateMotion dur="2.1s" repeatCount="indefinite" path="M 284 96 Q 150 138 16 96" />
         </circle>`
      : "";

    return `
      <svg viewBox="0 0 300 150" fill="none" xmlns="http://www.w3.org/2000/svg">
        <!-- Upper Track: Left -> Right -->
        <path d="M 16 54 Q 150 12 284 54" stroke="${topStroke}" stroke-width="${topActive ? 2.4 : 1.5}" class="${topActive ? "track-active-r" : ""}" fill="none" />
        <path d="M 275 47 L 285 54 L 274 58" stroke="${topStroke}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" fill="none" />
        <text x="150" y="23" text-anchor="middle" fill="var(--fg-muted)" font-family="var(--font-mono)" font-size="10">${escapeHtml(leftMeta.label)} → ${escapeHtml(rightMeta.label)}</text>
        ${topPacket}

        <!-- Lower Track: Right -> Left -->
        <path d="M 284 96 Q 150 138 16 96" stroke="${botStroke}" stroke-width="${botActive ? 2.4 : 1.5}" class="${botActive ? "track-active-l" : ""}" fill="none" />
        <path d="M 25 103 L 15 96 L 26 92" stroke="${botStroke}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" fill="none" />
        <text x="150" y="138" text-anchor="middle" fill="var(--fg-muted)" font-family="var(--font-mono)" font-size="10">${escapeHtml(rightMeta.label)} → ${escapeHtml(leftMeta.label)}</text>
        ${botPacket}

        <!-- Center Bridge Hub -->
        <circle cx="150" cy="75" r="32" fill="var(--bg-surface)" stroke="${hubStroke}" stroke-width="2" />
        <circle cx="150" cy="75" r="25" fill="var(--bg-elevated)" stroke="var(--border-subtle)" stroke-width="1" />
        <text x="150" y="72" text-anchor="middle" fill="var(--fg-primary)" font-family="var(--font-mono)" font-size="15" font-weight="700">#${Number(detail.latest_seq || 0)}</text>
        <text x="150" y="88" text-anchor="middle" fill="var(--fg-secondary)" font-family="var(--font-mono)" font-size="10">${escapeHtml(avgLabel)}</text>
      </svg>
    `;
  }

  function actionMeta(action) {
    const map = {
      build: {
        label: "构建",
        svg: '<svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M8 2l5.5 3v6L8 14l-5.5-3V5L8 2zM8 8v6M2.5 5L8 8l5.5-3"/></svg>',
      },
      test: {
        label: "验收",
        svg: '<svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M8 2l5 2v4c0 3-2.1 5.2-5 6-2.9-.8-5-3-5-6V4l5-2z"/><path d="M6 8.2l1.5 1.5L10.5 6.5"/></svg>',
      },
      deploy: {
        label: "发布",
        svg: '<svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M8 12V3M4.5 6.5L8 3l3.5 3.5M3 13.5h10"/></svg>',
      },
      fix: {
        label: "修复",
        svg: '<svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M10.5 3.5a3 3 0 0 0-3.8 3.8L3 11l2 2 3.7-3.7a3 3 0 0 0 3.8-3.8l-1.8 1.8-2-2 1.8-1.8z"/></svg>',
      },
      alert: {
        label: "告警",
        svg: '<svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M8 2.5L14 13H2L8 2.5zM8 6.5v3M8 11.2v.4"/></svg>',
      },
      done: {
        label: "收口",
        svg: '<svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><circle cx="8" cy="8" r="5.5"/><path d="M5.5 8.2l1.8 1.8 3.2-3.5"/></svg>',
      },
      sync: {
        label: "同步",
        svg: '<svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M3 6h9.5l-2.5-2.5M13 10H3.5L6 12.5"/></svg>',
      },
    };
    return map[action] || map.sync;
  }

  function renderBadgesHtml(badges, limit = 3) {
    if (!Array.isArray(badges) || !badges.length) return "";
    return badges
      .slice(0, limit)
      .map((b) => `<span class="micro-badge" data-tone="${escapeHtml(b.tone || "neutral")}">${escapeHtml(b.label)}</span>`)
      .join("");
  }

  function resolveAgentState(osKey, detail) {
    const meta = getOsMeta(osKey);
    const peers = (detail.peers || []).filter((p) => p.os === meta.key);
    const msgs = detail.messages || [];
    const lastOwnMsg = [...msgs].reverse().find((m) => inferRole(m.sender) === meta.role);
    const lastGlobalMsg = msgs[msgs.length - 1] || null;
    const peer = peers.find((p) => p.live_waiting) || peers[0] || null;

    if (detail.room_status === "closed") {
      return {
        charState: peer || lastOwnMsg ? "done" : "offline",
        label: peer || lastOwnMsg ? "已收口" : "未参与",
        bubble: lastOwnMsg?.summary?.headline || (detail.summary ? detail.summary.slice(0, 44) : "本轮协作已归档完成"),
        badges: lastOwnMsg?.summary?.badges || [{ label: "DONE", tone: "ok" }],
        sub: peer ? `${peer.peer}${peer.branch ? " · " + peer.branch : ""}` : "已归档",
      };
    }

    if (lastOwnMsg && lastOwnMsg.kind === "blocker" && lastGlobalMsg?.seq === lastOwnMsg.seq) {
      return {
        charState: "blocked",
        label: `阻塞 · ${formatRelativeSec(ageFromIso(lastOwnMsg.created_at))}`,
        bubble: lastOwnMsg.summary?.headline || "报告阻塞告警",
        badges: lastOwnMsg.summary?.badges || [{ label: "ALERT", tone: "danger" }],
        sub: peer ? `${peer.peer} · 等待排查` : "报告阻塞",
      };
    }

    const globalWatchers = Array.isArray(detail.global_watchers) ? detail.global_watchers : [];
    const roleGlobalWatcher = findGlobalWatcherForRole(globalWatchers, meta.role);
    const peerGlobalWatching = (peer && globalWatchers.includes(peer.peer)) || (!peer && Boolean(roleGlobalWatcher));

    if (peer && peer.live_waiting) {
      return {
        charState: "waiting",
        label: `在线守望 · ${formatRelativeSec(peer.idle_sec)}`,
        bubble: lastOwnMsg
          ? `已发 #${lastOwnMsg.seq}：${lastOwnMsg.summary?.headline || ""}`
          : "正在后台零 Token 守望对端消息…",
        badges: lastOwnMsg?.summary?.badges || [],
        sub: `${peer.peer} · bridge_watch 心跳正常`,
      };
    }

    const expectsReply =
      typeof detail.last_expects_reply === "boolean"
        ? detail.last_expects_reply
        : EXPECTS_REPLY_KINDS.has(lastGlobalMsg?.kind || "");
    const otherSentLatest = Boolean(
      lastGlobalMsg &&
        inferRole(lastGlobalMsg.sender) !== meta.role &&
        expectsReply
    );

    if (peerGlobalWatching) {
      const watcherName = peer ? peer.peer : roleGlobalWatcher;
      return {
        charState: "waiting",
        label: peer ? `全局守望 · ${formatRelativeSec(peer.idle_sec)}` : "全局守望",
        bubble: otherSentLatest
          ? `待读取 #${lastGlobalMsg.seq}：${lastGlobalMsg.summary?.headline || ""}`
          : lastOwnMsg
            ? `已发 #${lastOwnMsg.seq}：${lastOwnMsg.summary?.headline || ""}`
            : "已开启 --any-room 全局零 Token 守望…",
        badges: (otherSentLatest ? lastGlobalMsg?.summary?.badges : lastOwnMsg?.summary?.badges) || [],
        sub: `${watcherName} · --any-room 守望中`,
      };
    }

    if (otherSentLatest) {
      if (!peer) {
        return {
          charState: "pending",
          label: "待响应",
          bubble: `待处理 #${lastGlobalMsg.seq}：${lastGlobalMsg.summary?.headline || ""}`,
          badges: lastGlobalMsg.summary?.badges || [],
          sub: "尚未在此房间登记",
        };
      }
      if (peer.idle_sec === null || peer.idle_sec < ACTIVE_WORK_WINDOW_SEC) {
        return {
          charState: "busy",
          label: `可能执行中 · ${formatRelativeSec(peer.idle_sec)}`,
          bubble: `可能正在处理 #${lastGlobalMsg.seq}：${lastGlobalMsg.summary?.headline || ""}`,
          badges: lastGlobalMsg.summary?.badges || [],
          sub: `${peer.peer} · 未挂守望，可能在跑任务`,
        };
      }
      return {
        charState: "pending",
        label: `未监听 · ${formatRelativeSec(peer.idle_sec)}`,
        bubble: `待唤醒 #${lastGlobalMsg.seq}：${lastGlobalMsg.summary?.headline || ""}`,
        badges: lastGlobalMsg.summary?.badges || [],
        sub: `${peer.peer} · 无活跃守望，需唤醒`,
      };
    }

    if (peer && (peer.idle_sec === null || peer.idle_sec <= 300)) {
      return {
        charState: "working",
        label: `活跃中 · ${formatRelativeSec(peer.idle_sec)}`,
        bubble: lastOwnMsg?.summary?.headline || peer.task || "正在执行本地任务…",
        badges: lastOwnMsg?.summary?.badges || [],
        sub: `${peer.peer}${peer.branch ? " · " + peer.branch : ""}`,
      };
    }

    if (lastOwnMsg || peer) {
      const otherTookOver =
        Boolean(detail.last_takeover) &&
        lastGlobalMsg &&
        inferRole(lastGlobalMsg.sender) !== meta.role;
      return {
        charState: "offline",
        label: peer ? `休眠 · ${formatRelativeSec(peer.idle_sec)}` : "休眠",
        bubble: otherTookOver
          ? "对端已自行接管执行，当前无需响应"
          : lastOwnMsg?.summary?.headline || "已完成上一轮交接",
        badges: lastOwnMsg?.summary?.badges || [],
        sub: otherTookOver ? `${peer ? peer.peer + " · " : ""}对端接管中` : peer ? peer.peer : "-",
      };
    }

    return {
      charState: "offline",
      label: "未加入",
      bubble: "尚未加入本任务房间",
      badges: [],
      sub: "等待对端上线",
    };
  }

  function isHostTailscaleOffline() {
    const net = state.overview?.host_network;
    return Boolean(net && net.tailscale_installed && !net.tailscale_online);
  }

  function effectiveRoomHealth(rawHealth, roomStatus) {
    const base = rawHealth || { severity: "muted", label: roomStatus || "open", detail: "" };
    if (
      roomStatus === "open" &&
      isHostTailscaleOffline() &&
      (base.code === "peer_idle" || base.code === "peer_busy")
    ) {
      return {
        ...base,
        code: "host_tailscale_offline",
        severity: "danger",
        label: "本机断网",
        detail: "本机 Tailscale 离线（未检测到 100.x 地址），远程对端无法回连",
      };
    }
    return base;
  }

  function renderTopMetrics() {
    const ov = state.overview;
    if (!ov) return;
    el.metricOpen.textContent = String(ov.open_count ?? 0);
    el.metricWaiting.textContent = String(ov.waiting_count ?? 0);
    el.metricAttention.textContent = String(ov.attention_count ?? 0);
    el.metricAttentionWrap.setAttribute("data-alert", String((ov.attention_count ?? 0) > 0));
    el.metricMessages.textContent = String(ov.total_messages ?? 0);
    if (el.tailscaleAlertBanner) {
      el.tailscaleAlertBanner.hidden = !isHostTailscaleOffline();
    }
    renderLockStrip(ov.locks || []);
    if (state.quota) renderHostFleetStrip(state.quota);
  }

  function renderLockStrip(locks) {
    if (!el.lockStrip || !el.lockCards) return;
    const active = Array.isArray(locks) ? locks.filter((l) => l && (l.holder || l.queue_length > 0)) : [];
    if (!active.length) {
      el.lockStrip.hidden = true;
      el.lockCards.innerHTML = "";
      return;
    }
    el.lockStrip.hidden = false;
    const frag = document.createDocumentFragment();
    for (const lk of active) {
      const card = document.createElement("div");
      card.className = "lock-card";
      const remLabel = lk.remaining_sec > 0 ? `剩余 ${formatDuration(lk.remaining_sec)}` : "即将到期";
      const roomBtnHtml = lk.room
        ? `<button type="button" class="lock-room-link" data-room="${escapeHtml(lk.room)}">${escapeHtml(lk.room)}</button>`
        : "";
      const taskHtml = lk.task ? `<span>${escapeHtml(lk.task)}</span>` : "";
      const queueItems = Array.isArray(lk.queue) ? lk.queue : [];
      const queueHtml = queueItems.length
        ? `<div class="lock-queue">
            <span>排队 (${queueItems.length})：</span>
            ${queueItems
              .map(
                (q) =>
                  `<span class="lock-queue-pill" title="${escapeHtml(q.task || q.room || "")}">#${q.position} ${escapeHtml(q.requester)}</span>`
              )
              .join("")}
          </div>`
        : "";

      card.innerHTML = `
        <div class="lock-card-head">
          <div class="lock-card-left">
            <span class="lock-res-badge">${escapeHtml(lk.resource)}</span>
            <span class="lock-holder-pill" data-os="${escapeHtml(lk.holder_os || "unknown")}">${escapeHtml(lk.holder || "空")}</span>
          </div>
          <div class="lock-card-right">
            <span class="lock-ttl">${escapeHtml(remLabel)}</span>
            <button type="button" class="lock-release-btn" data-resource="${escapeHtml(lk.resource)}">强制释放</button>
          </div>
        </div>
        ${roomBtnHtml || taskHtml ? `<div class="lock-meta">${roomBtnHtml}${taskHtml}</div>` : ""}
        ${queueHtml}
      `;

      const roomBtn = card.querySelector(".lock-room-link");
      if (roomBtn) {
        roomBtn.addEventListener("click", () => enterRoomStage(lk.room, "push"));
      }
      const relBtn = card.querySelector(".lock-release-btn");
      if (relBtn) {
        relBtn.addEventListener("click", async () => {
          relBtn.disabled = true;
          try {
            await apiJson("/api/lock/release", {
              method: "POST",
              headers: { "Content-Type": "application/json", "X-Bridge-UI": "1" },
              body: JSON.stringify({ resource: lk.resource, force: true, summary: "released via UI" }),
            });
            await fetchAll();
          } finally {
            relBtn.disabled = false;
          }
        });
      }
      frag.appendChild(card);
    }
    el.lockCards.innerHTML = "";
    el.lockCards.appendChild(frag);
  }

  function sortRoomsByPriority(rooms) {
    const rank = (r) => {
      if (r.status === "closed") return 4;
      const sev = r.health?.severity;
      if (sev === "danger") return 0;
      if (sev === "warn") return 1;
      if (sev === "info") return 2;
      return 3;
    };
    return [...rooms].sort((a, b) => {
      const dr = rank(a) - rank(b);
      if (dr !== 0) return dr;
      const ta = String(a.last_message_at || a.updated_at || "");
      const tb = String(b.last_message_at || b.updated_at || "");
      return tb.localeCompare(ta);
    });
  }

  function renderQuickRoomSelect() {
    const rooms = sortRoomsByPriority(state.overview?.rooms || []);
    const sel = el.quickRoomSelect;
    if (!sel) return;
    const openRooms = rooms.filter((r) => r.status === "open");
    const closedRooms = rooms.filter((r) => r.status !== "open");

    const buildOpts = (list, groupLabel) => {
      if (!list.length) return null;
      const grp = document.createElement("optgroup");
      grp.label = groupLabel;
      for (const r of list) {
        const opt = document.createElement("option");
        opt.value = r.room;
        const badge = r.health?.label ? `[${r.health.label}] ` : "";
        opt.textContent = `${badge}${r.room} (#${Number(r.latest_seq || 0)})`;
        if (r.room === state.selectedRoom) opt.selected = true;
        grp.appendChild(opt);
      }
      return grp;
    };

    sel.innerHTML = "";
    const gOpen = buildOpts(openRooms, `进行中 (${openRooms.length})`);
    const gClosed = buildOpts(closedRooms, `已归档 (${closedRooms.length})`);
    if (gOpen) sel.appendChild(gOpen);
    if (gClosed) sel.appendChild(gClosed);
    if (state.selectedRoom) {
      sel.value = state.selectedRoom;
    }
  }

  function renderSingleRoomStage() {
    const d = state.roomDetail;
    if (!d) {
      el.stageContent.hidden = true;
      el.toggleCloseBtn.hidden = true;
      return;
    }

    el.stageContent.hidden = false;
    el.toggleCloseBtn.hidden = d.room_status === "closed";
    if (d.room_status === "closed") el.closeConfirmBar.hidden = true;

    el.stageRoomTitle.textContent = d.room;
    el.topbarCrumbRoom.textContent = d.room;
    const health = effectiveRoomHealth(d.health, d.room_status);
    el.stageHealthBadge.textContent = health.label;
    el.stageHealthBadge.setAttribute("data-severity", health.severity);
    el.stageTaskLine.textContent = d.task || "跨机协同任务";

    const chips = [];
    if (d.repo) chips.push(`repo: ${d.repo}`);
    if (d.branch) chips.push(`branch: ${d.branch}`);
    chips.push(`status: ${d.room_status}`);
    if (d.global_watchers && d.global_watchers.length) {
      chips.push(`全局值班: ${d.global_watchers.join(",")}`);
    }
    el.stageMetaChips.textContent = chips.join("   ·   ");

    if (el.stagePeerChips) {
      const peerList = Array.isArray(d.peers) ? d.peers : [];
      if (peerList.length >= 2) {
        el.stagePeerChips.hidden = false;
        el.stagePeerChips.innerHTML = peerList
          .map((p) => {
            const st = p.live_waiting
              ? "守望"
              : p.state === "done"
                ? "完成"
                : p.idle_sec !== null && p.idle_sec <= 300
                  ? "活跃"
                  : formatRelativeSec(p.idle_sec);
            return `<span class="stage-peer-chip" data-os="${escapeHtml(p.os || "unknown")}" data-waiting="${Boolean(p.live_waiting)}">${escapeHtml(p.peer)} · ${escapeHtml(st)}</span>`;
          })
          .join("");
      } else {
        el.stagePeerChips.hidden = true;
        el.stagePeerChips.innerHTML = "";
      }
    }

    // Render dynamic OS pair Visual Workstations
    const [leftOs, rightOs] = resolveRoomOsPair(d);
    const leftMeta = getOsMeta(leftOs);
    const rightMeta = getOsMeta(rightOs);

    const leftState = resolveAgentState(leftOs, d);
    el.stationLinux.setAttribute("data-os", leftMeta.cssOs);
    el.stationLinux.setAttribute("data-state", leftState.charState);
    if (el.osChipLeft) {
      el.osChipLeft.setAttribute("data-role", leftMeta.role);
      el.osChipLeft.textContent = leftMeta.agentTitle;
    }
    el.bubbleLinuxText.textContent = leftState.bubble;
    el.bubbleLinuxBadges.innerHTML = renderBadgesHtml(leftState.badges, 3);
    el.avatarLinux.innerHTML = renderAgentCharacterSvg(leftOs, leftState.charState);
    el.stateLabelLinux.textContent = leftState.label;
    el.subLinux.textContent = leftState.sub;

    const rightState = resolveAgentState(rightOs, d);
    el.stationWin.setAttribute("data-os", rightMeta.cssOs);
    el.stationWin.setAttribute("data-state", rightState.charState);
    if (el.osChipRight) {
      el.osChipRight.setAttribute("data-role", rightMeta.role);
      el.osChipRight.textContent = rightMeta.agentTitle;
    }
    el.bubbleWinText.textContent = rightState.bubble;
    el.bubbleWinBadges.innerHTML = renderBadgesHtml(rightState.badges, 3);
    el.avatarWin.innerHTML = renderAgentCharacterSvg(rightOs, rightState.charState);
    el.stateLabelWin.textContent = rightState.label;
    el.subWin.textContent = rightState.sub;

    // Render Animated Bridge Center
    el.bridgeSvgWrap.innerHTML = renderBridgeSvg(d, leftOs, rightOs);
    const msgs = d.messages || [];
    const last = msgs[msgs.length - 1] || null;
    if (last) {
      const role = inferRole(last.sender);
      const dir =
        role === leftMeta.role
          ? `${leftMeta.label} → ${rightMeta.label}`
          : role === rightMeta.role
            ? `${rightMeta.label} → ${leftMeta.label}`
            : `${last.sender} → All`;
      el.handoffDir.textContent = `#${last.seq} ${dir}`;
      el.handoffDir.setAttribute("data-role", role);
      el.handoffText.textContent = last.summary?.headline || last.body.slice(0, 44);
      el.latestHandoffPill.disabled = false;
      el.latestHandoffPill.onclick = () => openDrawer(last.seq);
    } else {
      el.handoffDir.textContent = "#0";
      el.handoffDir.removeAttribute("data-role");
      el.handoffText.textContent = "等待首条消息…";
      el.latestHandoffPill.disabled = true;
    }
    el.bridgeDiag.textContent = health.detail || "";

    // Render Horizontal Visual Step Flow Pipeline
    el.flowSummaryHint.textContent = `共 ${msgs.length} 个交接节点 · 点击任意节点展开完整日志`;
    const frag = document.createDocumentFragment();
    msgs.forEach((m, idx) => {
      const li = document.createElement("li");
      li.className = "flow-step-item";

      if (idx > 0) {
        const conn = document.createElement("div");
        conn.className = "flow-connector";
        conn.setAttribute("aria-hidden", "true");
        const dur = m.turn_sec !== null && m.turn_sec !== undefined ? formatDuration(m.turn_sec) : "";
        conn.innerHTML = `
          <span class="flow-connector-time">${escapeHtml(dur)}</span>
          <svg viewBox="0 0 56 12" width="56" height="12" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
            <path d="M2 6h49M46 2l5 4-5 4" />
          </svg>
        `;
        li.appendChild(conn);
      }

      const role = inferRole(m.sender);
      const act = actionMeta(m.summary?.action || "sync");
      const initials =
        role === "linux" ? "LNX" : role === "win" ? "WIN" : role === "mac" ? "MAC" : role === "user" ? "USR" : "AGT";
      const node = document.createElement("button");
      node.type = "button";
      node.className = "flow-node";
      node.dataset.seq = String(m.seq);
      node.dataset.action = m.summary?.action || "sync";
      node.setAttribute("aria-current", String(state.drawerSeq === m.seq));
      node.innerHTML = `
        <div class="flow-node-top">
          <span class="flow-node-actor">
            <span class="mini-avatar" data-role="${escapeHtml(role)}">${initials}</span>
            <span class="flow-node-seq">#${Number(m.seq)} · ${escapeHtml(m.sender)}</span>
          </span>
          <span class="flow-action-pill">${act.svg}<span>${act.label}</span></span>
        </div>
        <p class="flow-node-headline">${escapeHtml(m.summary?.headline || "")}</p>
        <div class="flow-node-foot">
          <div class="flow-node-badges">${renderBadgesHtml(m.summary?.badges, 2)}</div>
          <span class="flow-node-age">${escapeHtml(formatRelativeSec(ageFromIso(m.created_at)))}</span>
        </div>
      `;
      node.addEventListener("click", () => openDrawer(m.seq));
      li.appendChild(node);
      frag.appendChild(li);
    });

    // Live trailing ghost node when room is open
    if (d.room_status === "open") {
      const li = document.createElement("li");
      li.className = "flow-step-item";
      if (msgs.length > 0) {
        const conn = document.createElement("div");
        conn.className = "flow-connector";
        conn.setAttribute("aria-hidden", "true");
        conn.innerHTML = `
          <span class="flow-connector-time">进行中</span>
          <svg viewBox="0 0 56 12" width="56" height="12" fill="none" stroke="currentColor" stroke-width="1.5" stroke-dasharray="4 4" stroke-linecap="round">
            <path d="M2 6h50" />
          </svg>
        `;
        li.appendChild(conn);
      }
      const ghost = document.createElement("div");
      ghost.className = "flow-ghost-node";
      ghost.setAttribute("data-severity", health.severity);
      const nextTitle =
        d.waiting_peers && d.waiting_peers.length
          ? `${d.waiting_peers.join(", ")} 守望等待中`
          : health.label;
      ghost.innerHTML = `
        <span class="flow-ghost-title">${escapeHtml(nextTitle)}</span>
        <span class="flow-ghost-sub">${escapeHtml(health.detail || "等待下一跳消息")}</span>
      `;
      li.appendChild(ghost);
      frag.appendChild(li);
    }

    el.flowTrack.innerHTML = "";
    el.flowTrack.appendChild(frag);

    if (msgs.length !== state.lastFlowCount) {
      el.flowScroll.scrollLeft = el.flowScroll.scrollWidth;
      state.lastFlowCount = msgs.length;
    }

    if (state.drawerSeq !== null) {
      renderDrawerContent();
    }
  }

  function resolveCardAgentState(osKey, room) {
    const meta = getOsMeta(osKey);
    const roleKey = meta.role;
    const peers = (room.peers || []).filter((p) => p.os === meta.key);
    const peer = peers.find((p) => p.live_waiting) || peers[0] || null;
    const lastRole = room.last_sender ? inferRole(room.last_sender) : null;
    const joined = peers.length > 0;
    const peerLabel = !joined
      ? meta.label
      : peers.length > 1
        ? `${meta.role} · ${peers.length} 节点`
        : peer.peer;

    if (room.status === "closed") {
      return {
        joined,
        charState: joined ? "done" : "offline",
        peerLabel,
        stateText: joined ? "已收口" : "未参与",
      };
    }

    if (room.last_kind === "blocker" && lastRole === roleKey) {
      return {
        joined: true,
        charState: "blocked",
        peerLabel,
        stateText: "阻塞告警",
      };
    }

    const globalWatchers = Array.isArray(state.overview?.global_watchers)
      ? state.overview.global_watchers
      : [];
    const roleGlobalWatcher = findGlobalWatcherForRole(globalWatchers, roleKey);
    const peerGlobalWatching = (peer && globalWatchers.includes(peer.peer)) || (!peer && Boolean(roleGlobalWatcher));

    if (peer && peer.live_waiting) {
      return {
        joined: true,
        charState: "waiting",
        peerLabel,
        stateText: `守望 · ${formatRelativeSec(peer.idle_sec)}`,
      };
    }

    const expectsReply =
      typeof room.last_expects_reply === "boolean"
        ? room.last_expects_reply
        : EXPECTS_REPLY_KINDS.has(room.last_kind || "");
    const otherSentLatest = Boolean(lastRole && lastRole !== roleKey && expectsReply);

    if (peerGlobalWatching) {
      return {
        joined: true,
        charState: "waiting",
        peerLabel: peer ? peerLabel : roleGlobalWatcher,
        stateText: "全局守望",
      };
    }

    if (otherSentLatest) {
      if (!joined) {
        return {
          joined: false,
          charState: "pending",
          peerLabel,
          stateText: "待响应",
        };
      }
      if (peer.idle_sec === null || peer.idle_sec < ACTIVE_WORK_WINDOW_SEC) {
        return {
          joined: true,
          charState: "busy",
          peerLabel,
          stateText: `可能忙 · ${formatRelativeSec(peer.idle_sec)}`,
        };
      }
      return {
        joined: true,
        charState: "pending",
        peerLabel,
        stateText: `未监听 · ${formatRelativeSec(peer.idle_sec)}`,
      };
    }

    if (peer && (peer.idle_sec === null || peer.idle_sec <= 300)) {
      return {
        joined: true,
        charState: "working",
        peerLabel,
        stateText: `活跃 · ${formatRelativeSec(peer.idle_sec)}`,
      };
    }

    if (joined) {
      return {
        joined: true,
        charState: "offline",
        peerLabel,
        stateText: `休眠 · ${formatRelativeSec(peer.idle_sec)}`,
      };
    }

    return {
      joined: false,
      charState: "offline",
      peerLabel,
      stateText: "未加入",
    };
  }

  function renderMiniAgentSvg(osKey, charState) {
    const meta = getOsMeta(osKey);
    const isLinux = meta.key === "linux";
    const isMac = meta.key === "macos";
    const accent = meta.fgVar;
    const tintBg = meta.bgVar;
    const stroke =
      charState === "blocked"
        ? "var(--danger-fg)"
        : charState === "pending"
          ? "var(--warn-fg)"
          : charState === "busy"
            ? "var(--linux-fg)"
            : charState === "done"
              ? "var(--ok-fg)"
              : charState === "working" || charState === "waiting"
                ? accent
                : "var(--fg-muted)";

    let eyes = `<path d="M18 22h5M27 22h5" stroke="var(--fg-muted)" stroke-width="1.8" stroke-linecap="round" />`;
    if (charState === "working" || charState === "busy") {
      const eyeColor = charState === "busy" ? "var(--linux-fg)" : accent;
      eyes = `<rect x="18" y="19.5" width="4.5" height="4.5" rx="1.6" fill="${eyeColor}" /><rect x="27.5" y="19.5" width="4.5" height="4.5" rx="1.6" fill="${eyeColor}" />`;
    } else if (charState === "waiting") {
      eyes = `<circle cx="20.2" cy="21.8" r="2.2" fill="${accent}" /><circle cx="29.8" cy="21.8" r="2.2" fill="${accent}" />`;
    } else if (charState === "pending") {
      eyes = `<circle cx="20.2" cy="21.8" r="2" fill="var(--warn-fg)" /><circle cx="29.8" cy="21.8" r="2" fill="var(--warn-fg)" />`;
    } else if (charState === "done") {
      eyes = `<path d="M18 22.5q2.2-2.6 4.4 0M27.6 22.5q2.2-2.6 4.4 0" stroke="var(--ok-fg)" stroke-width="1.8" stroke-linecap="round" fill="none" />`;
    } else if (charState === "blocked") {
      eyes = `<path d="M18.5 19.8l3.8 3.8m0-3.8l-3.8 3.8M27.7 19.8l3.8 3.8m0-3.8l-3.8 3.8" stroke="var(--danger-fg)" stroke-width="1.7" stroke-linecap="round" />`;
    }

    let cue = "";
    if (charState === "waiting") {
      cue = `<path d="M19 6.5a8.5 8.5 0 0 1 12 0" stroke="${accent}" stroke-width="1.4" stroke-linecap="round" fill="none" />`;
    } else if (charState === "blocked") {
      cue = `<polygon points="43,4 48.5,13 37.5,13" fill="var(--danger-bg)" stroke="var(--danger-fg)" stroke-width="1.3" /><path d="M43 7.2v2.8" stroke="var(--danger-fg)" stroke-width="1.4" stroke-linecap="round" />`;
    } else if (charState === "done") {
      cue = `<circle cx="43" cy="9" r="5" fill="var(--ok-bg)" stroke="var(--ok-fg)" stroke-width="1.3" /><path d="M40.7 9.1l1.6 1.6 2.9-3.2" stroke="var(--ok-fg)" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" fill="none" />`;
    }

    const chest = isLinux
      ? `<path d="M22 36l2.5 2-2.5 2M26 40h3.5" stroke="${accent}" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" fill="none" />`
      : isMac
        ? `<g stroke="${accent}" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round" fill="none">
             <rect x="23.4" y="36.4" width="3.2" height="3.2" rx="0.5" />
             <circle cx="22.4" cy="35.4" r="1.2" />
             <circle cx="27.6" cy="35.4" r="1.2" />
             <circle cx="22.4" cy="40.6" r="1.2" />
             <circle cx="27.6" cy="40.6" r="1.2" />
           </g>`
        : `<g fill="${accent}"><rect x="21.5" y="35.5" width="3" height="2.4" rx="0.5"/><rect x="25.5" y="35.5" width="3" height="2.4" rx="0.5"/><rect x="21.5" y="38.8" width="3" height="2.4" rx="0.5"/><rect x="25.5" y="38.8" width="3" height="2.4" rx="0.5"/></g>`;

    return `
      <svg viewBox="0 0 50 44" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        ${cue}
        <line x1="25" y1="8" x2="25" y2="12" stroke="var(--border-strong)" stroke-width="1.6" stroke-linecap="round" />
        <circle cx="25" cy="7.2" r="2" fill="${stroke}" />
        <rect x="11" y="12" width="28" height="20" rx="7.5" fill="var(--bg-elevated)" stroke="${stroke}" stroke-width="1.5" />
        <rect x="14.5" y="15.5" width="21" height="13" rx="4.5" fill="var(--bg-code)" stroke="var(--border-subtle)" stroke-width="1" />
        ${eyes}
        <path d="M15 35c0-1.6 1.3-2.8 2.8-2.8h14.4c1.5 0 2.8 1.2 2.8 2.8V42H15v-7z" fill="${tintBg}" stroke="${stroke}" stroke-width="1.3" />
        ${chest}
      </svg>
    `;
  }

  function renderMiniBridgeSvg(room, leftKey = "linux", rightKey = "windows") {
    const leftMeta = getOsMeta(leftKey);
    const rightMeta = getOsMeta(rightKey);
    const lastRole = room.last_sender ? inferRole(room.last_sender) : null;
    const isLive = room.status === "open";
    const sev = room.health?.severity || "muted";
    const toRight = lastRole === leftMeta.role;
    const toLeft = lastRole === rightMeta.role;
    const topStroke = toRight ? leftMeta.fgVar : "var(--border-strong)";
    const botStroke = toLeft ? rightMeta.fgVar : "var(--border-strong)";
    const hubStroke =
      sev === "danger"
        ? "var(--danger-fg)"
        : sev === "warn"
          ? "var(--warn-fg)"
          : isLive
            ? "var(--accent-primary)"
            : "var(--border-strong)";

    const topActive = toRight && isLive;
    const botActive = toLeft && isLive;

    return `
      <svg viewBox="0 0 88 42" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <path d="M6 12 Q44 3 82 12" stroke="${topStroke}" stroke-width="${topActive ? "2" : "1.2"}" stroke-dasharray="${topActive ? "4 3" : "none"}" opacity="${topActive ? "0.95" : "0.42"}" />
        <path d="M77 9l5 3-5 3" stroke="${topStroke}" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" opacity="${topActive ? "0.95" : "0.4"}" />
        <path d="M82 30 Q44 39 6 30" stroke="${botStroke}" stroke-width="${botActive ? "2" : "1.2"}" stroke-dasharray="${botActive ? "4 3" : "none"}" opacity="${botActive ? "0.95" : "0.42"}" />
        <path d="M11 27l-5 3 5 3" stroke="${botStroke}" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" opacity="${botActive ? "0.95" : "0.4"}" />
        <circle cx="44" cy="21" r="12" fill="var(--bg-surface)" stroke="${hubStroke}" stroke-width="1.6" />
        <text x="44" y="24.5" text-anchor="middle" fill="var(--fg-primary)" font-family="var(--font-mono)" font-size="9.5" font-weight="700">#${Number(room.latest_seq || 0)}</text>
      </svg>
    `;
  }

  function createMissionCard(r) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "mission-card";
    const health = effectiveRoomHealth(r.health, r.status);
    btn.setAttribute("data-severity", health.severity || "muted");
    btn.setAttribute("data-status", r.status || "open");
    btn.setAttribute("aria-label", `进入会话 ${r.room} 的协同舞台`);

    const hasColon = r.room.includes(":");
    const repoPart = r.repo || (hasColon ? r.room.split(":")[0] : "bridge-room");
    const branchPart = hasColon ? r.room.split(":").slice(1).join(":") : r.room;
    const [leftOs, rightOs] = resolveRoomOsPair(r);
    const leftMeta = getOsMeta(leftOs);
    const rightMeta = getOsMeta(rightOs);
    const lAgent = resolveCardAgentState(leftOs, r);
    const rAgent = resolveCardAgentState(rightOs, r);
    const lastSummary = r.last_summary || { action: "sync", headline: r.task || "等待首条消息", badges: [] };
    const act = actionMeta(lastSummary.action || "sync");
    const steps = r.recent_steps || [];
    const avgLabel =
      r.avg_turn_sec !== null && r.avg_turn_sec !== undefined
        ? `均 ${formatDuration(r.avg_turn_sec)}`
        : r.status === "closed"
          ? "已归档"
          : "实时";

    const stepPipsHtml = steps
      .slice(-5)
      .map((s) => {
        const role = inferRole(s.sender);
        return `<span class="step-pip" data-role="${escapeHtml(role)}" data-action="${escapeHtml(s.action || "sync")}" title="#${s.seq} ${escapeHtml(s.sender)}"></span>`;
      })
      .join("");

    const lPeers = (r.peers || []).filter((p) => p.os === leftMeta.key).map((p) => p.peer);
    const rPeers = (r.peers || []).filter((p) => p.os === rightMeta.key).map((p) => p.peer);

    btn.innerHTML = `
      <div class="card-head">
        <div class="card-title-col">
          <span class="card-repo-tag">${escapeHtml(repoPart)}</span>
          <span class="card-branch-title">${escapeHtml(branchPart)}</span>
          <span class="card-task-desc">${escapeHtml(r.task || r.summary || "跨机协同任务")}</span>
        </div>
        <div class="card-head-right">
          <span class="health-badge" data-severity="${escapeHtml(health.severity)}">${escapeHtml(health.label)}</span>
          <span class="card-age">${escapeHtml(formatRelativeSec(ageFromIso(r.last_message_at || r.updated_at)))}</span>
        </div>
      </div>

      <div class="card-diorama">
        <div class="mini-agent" data-os="${escapeHtml(leftMeta.cssOs)}" data-joined="${lAgent.joined}" data-state="${escapeHtml(lAgent.charState)}" title="${escapeHtml(lPeers.join(", "))}">
          <div class="card-mini-avatar">${renderMiniAgentSvg(leftOs, lAgent.charState)}</div>
          <span class="mini-peer-name">${escapeHtml(lAgent.peerLabel)}</span>
          <span class="mini-agent-state">${escapeHtml(lAgent.stateText)}</span>
        </div>

        <div class="mini-bridge">
          ${renderMiniBridgeSvg(r, leftOs, rightOs)}
          <span class="mini-bridge-meta">${escapeHtml(avgLabel)}</span>
        </div>

        <div class="mini-agent" data-os="${escapeHtml(rightMeta.cssOs)}" data-joined="${rAgent.joined}" data-state="${escapeHtml(rAgent.charState)}" title="${escapeHtml(rPeers.join(", "))}">
          <div class="card-mini-avatar">${renderMiniAgentSvg(rightOs, rAgent.charState)}</div>
          <span class="mini-peer-name">${escapeHtml(rAgent.peerLabel)}</span>
          <span class="mini-agent-state">${escapeHtml(rAgent.stateText)}</span>
        </div>
      </div>

      <div class="card-footer">
        <div class="card-latest-line">
          <span class="card-action-icon" data-action="${escapeHtml(lastSummary.action || "sync")}" aria-hidden="true">${act.svg}</span>
          <span class="card-latest-text">${escapeHtml(lastSummary.headline || "")}</span>
        </div>
        <div class="card-bottom-row">
          <div class="card-badges">${renderBadgesHtml(lastSummary.badges, 2)}</div>
          <div class="card-bottom-right">
            <span class="card-step-dots" aria-hidden="true">${stepPipsHtml}</span>
            <span class="card-enter-cue">进入舞台 →</span>
          </div>
        </div>
      </div>
    `;

    btn.addEventListener("click", () => enterRoomStage(r.room, "push"));
    return btn;
  }

  function renderOverview() {
    const ov = state.overview;
    if (!ov) return;

    const allRooms = sortRoomsByPriority(ov.rooms || []);
    const openRooms = allRooms.filter((r) => r.status === "open");
    const attentionRooms = openRooms.filter((r) => r.health?.severity === "danger" || r.health?.severity === "warn");
    const closedRooms = allRooms.filter((r) => r.status !== "open");

    // Smart default: if user hasn't manually pinned a filter and there are 0 open rooms, show all so history is visible
    if (!state.userPinnedFilter && state.fleetFilter === "open" && openRooms.length === 0 && allRooms.length > 0) {
      state.fleetFilter = "all";
      updateFilterTabUI();
    }

    el.countOpen.textContent = String(openRooms.length);
    el.countAttention.textContent = String(attentionRooms.length);
    el.countClosed.textContent = String(closedRooms.length);
    el.countAll.textContent = String(allRooms.length);

    const attnBtn = document.querySelector('.seg-btn[data-filter="attention"]');
    if (attnBtn) attnBtn.setAttribute("data-has-alert", String(attentionRooms.length > 0));

    const gw = Array.isArray(ov.global_watchers) ? ov.global_watchers : [];
    el.fleetGlobalWatchers.textContent = gw.length ? `全局值班：${gw.join(", ")}` : "全局值班：无";
    el.fleetGlobalWatchers.setAttribute("data-active", String(gw.length > 0));

    const subParts = [`共 ${allRooms.length} 个会话`];
    if (openRooms.length) subParts.push(`${openRooms.length} 个进行中`);
    if (attentionRooms.length) subParts.push(`${attentionRooms.length} 个需关注`);
    if (closedRooms.length) subParts.push(`${closedRooms.length} 个已归档`);
    subParts.push("点击任意卡片钻取进入单会话实时舞台");
    el.overviewSub.textContent = subParts.join(" · ");

    const q = state.fleetSearch.trim().toLowerCase();
    const filtered = allRooms.filter((r) => {
      if (state.fleetFilter === "open" && r.status !== "open") return false;
      if (
        state.fleetFilter === "attention" &&
        !(r.status === "open" && (r.health?.severity === "danger" || r.health?.severity === "warn"))
      ) {
        return false;
      }
      if (state.fleetFilter === "closed" && r.status !== "closed") return false;
      if (!q) return true;
      const peerNames = (r.peers || []).map((p) => p.peer).join(" ").toLowerCase();
      return (
        r.room.toLowerCase().includes(q) ||
        String(r.repo || "").toLowerCase().includes(q) ||
        String(r.branch || "").toLowerCase().includes(q) ||
        String(r.task || "").toLowerCase().includes(q) ||
        String(r.last_summary?.headline || "").toLowerCase().includes(q) ||
        peerNames.includes(q)
      );
    });

    if (!filtered.length) {
      el.missionSections.innerHTML = "";
      el.overviewEmpty.hidden = false;
      el.emptyGraphic.innerHTML = renderAgentCharacterSvg("linux", "waiting");
      if (allRooms.length > 0) {
        el.overviewEmptyTitle.textContent = "当前筛选条件下没有会话";
        el.overviewEmptyDesc.textContent = `总计存在 ${allRooms.length} 个会话（进行中 ${openRooms.length} / 已归档 ${closedRooms.length}），可清空搜索或切换到「全部」。`;
        el.overviewResetFilterBtn.hidden = false;
      } else {
        el.overviewEmptyTitle.textContent = "等待跨机 Agent 加入桥梁";
        el.overviewEmptyDesc.textContent = "当 Linux 或 Windows 上的 Antigravity 会话通过 agent-bridge 发起协作时，实时会话卡片会自动出现在这里。";
        el.overviewResetFilterBtn.hidden = true;
      }
      return;
    }

    el.overviewEmpty.hidden = true;
    const frag = document.createDocumentFragment();
    const appendSection = (title, items) => {
      const sec = document.createElement("div");
      sec.className = "mission-section";
      if (title) {
        const head = document.createElement("div");
        head.className = "mission-section-head";
        head.innerHTML = `<h2 class="mission-section-title">${escapeHtml(title)}</h2><span class="mission-section-count">${items.length} 个会话</span>`;
        sec.appendChild(head);
      }
      const grid = document.createElement("div");
      grid.className = "mission-grid";
      for (const r of items) {
        grid.appendChild(createMissionCard(r));
      }
      sec.appendChild(grid);
      frag.appendChild(sec);
    };

    if (state.fleetFilter === "all") {
      const fOpen = filtered.filter((r) => r.status === "open");
      const fClosed = filtered.filter((r) => r.status !== "open");
      if (fOpen.length && fClosed.length) {
        appendSection("进行中会话", fOpen);
        appendSection("已归档会话", fClosed);
      } else {
        appendSection("", filtered);
      }
    } else {
      appendSection("", filtered);
    }

    el.missionSections.innerHTML = "";
    el.missionSections.appendChild(frag);
  }

  function openDrawer(seq) {
    state.drawerSeq = seq;
    el.drawerBackdrop.hidden = false;
    el.detailDrawer.hidden = false;
    renderDrawerContent();
    renderSingleRoomStage();
  }

  function closeDrawer() {
    state.drawerSeq = null;
    el.drawerBackdrop.hidden = true;
    el.detailDrawer.hidden = true;
    renderSingleRoomStage();
  }

  function renderDrawerContent() {
    const msgs = state.roomDetail?.messages || [];
    const idx = msgs.findIndex((m) => m.seq === state.drawerSeq);
    if (idx < 0) return;
    const m = msgs[idx];
    const role = inferRole(m.sender);
    el.drawerRoleChip.textContent = m.sender;
    el.drawerRoleChip.setAttribute("data-role", role);
    el.drawerSeq.textContent = `#${m.seq}`;
    el.drawerKindTag.textContent = m.kind;

    el.drawerPrevBtn.disabled = idx <= 0;
    el.drawerNextBtn.disabled = idx >= msgs.length - 1;
    el.drawerPrevBtn.onclick = () => idx > 0 && openDrawer(msgs[idx - 1].seq);
    el.drawerNextBtn.onclick = () => idx < msgs.length - 1 && openDrawer(msgs[idx + 1].seq);

    const sub = [
      `时间: ${formatClock(m.created_at)} (${formatRelativeSec(ageFromIso(m.created_at))})`,
      `动作: ${actionMeta(m.summary?.action).label}`,
    ];
    if (m.turn_sec !== null && m.turn_sec !== undefined) {
      sub.push(`距上一跳: ${formatDuration(m.turn_sec)}`);
    }
    el.drawerSubmeta.textContent = sub.join("   ·   ");

    const hasMeta = m.meta && typeof m.meta === "object" && Object.keys(m.meta).length > 0;
    el.drawerBody.innerHTML =
      renderSafeMarkdown(m.body) +
      (hasMeta
        ? `<details class="drawer-meta-details"><summary>结构化元数据 meta (${Object.keys(m.meta).length} 项)</summary><pre><code>${escapeHtml(
            JSON.stringify(m.meta, null, 2)
          )}</code></pre></details>`
        : "");
  }

  async function apiJson(url, options = {}) {
    const res = await fetch(url, { cache: "no-store", ...options });
    const text = await res.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch { data = { error: text }; }
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  async function selectRoom(roomName) {
    if (state.selectedRoom !== roomName) {
      state.selectedRoom = roomName;
      state.drawerSeq = null;
      state.lastFlowCount = 0;
      el.detailDrawer.hidden = true;
      el.drawerBackdrop.hidden = true;
      el.closeConfirmBar.hidden = true;
    }
    renderQuickRoomSelect();
    applyViewVisibility();
    try {
      state.roomDetail = await apiJson(`/api/room?name=${encodeURIComponent(roomName)}&limit=200`);
      renderSingleRoomStage();
    } catch (err) {
      el.stageTaskLine.textContent = `加载房间失败：${err.message}`;
    }
  }

  function quotaTone(pct, eligible = true) {
    if (!eligible) return "danger";
    if (pct === null || pct === undefined) return "muted";
    if (pct < 10) return "danger";
    if (pct < 30) return "warn";
    return "ok";
  }

  function quotaSeatStatusText(status) {
    if (status === "available") return "可用";
    if (status === "warning") return "偏低";
    if (status === "exhausted") return "耗尽";
    if (status === "disabled") return "停用";
    return "不可用";
  }

  function renderDeviceStatus(snapshot) {
    const status = document.getElementById("deviceStatus");
    const managed = snapshot?.pool_os === "linux";
    document.getElementById("poolScope").hidden = !managed;
    status.hidden = !managed;
    if (!managed) return;
    const target = el.dispatchOsSelect.value;
    const local = new URLSearchParams(window.location.search).get("device");
    const label = { linux: "Linux", mac: "Mac", win: "Windows" }[target];
    const scope = !local ? label : local === target ? label + "（本机）" : label + "（远程）";
    if (target === "linux") {
      status.textContent = scope + " · 按账号池可用额度推荐。派单会写入房间，接收端需在线接单。";
      return;
    }
    const states = { signed_out: "未登录", signed_in: "已登录", unknown: "未确认", missing: "未安装" };
    const tools = { codex: "Codex", antigravity: "Antigravity", claude: "Claude" };
    const summary = Object.entries(tools).map(([key, name]) =>
      name + " " + (states[snapshot.host_readiness?.[target]?.[key]] || "未确认"));
    const apps = snapshot.host_desktop?.[target];
    const appLabels = { connected: "接单中", installed: "已安装", running: "运行中", missing: "未安装" };
    const appState = key => appLabels[apps?.[key]] || "未确认";
    const desktop = document.createElement("div");
    desktop.textContent = scope + " · 桌面 App · Antigravity " + appState("antigravity") +
      "，Codex " + appState("codex");
    const cli = document.createElement("div");
    cli.textContent = "CLI · " + summary.join("，") + "。选择 Linux 可使用共享池，本机文件不会自动传送。";
    status.replaceChildren(desktop, cli);
  }

  function renderQuotaStrip(snapshot) {
    if (!snapshot || !snapshot.configured || !Array.isArray(snapshot.platforms) || !snapshot.platforms.length) {
      el.quotaStrip.hidden = true;
      el.quotaCards.innerHTML = "";
      return;
    }
    el.quotaStrip.hidden = false;
    const frag = document.createDocumentFragment();
    for (const p of snapshot.platforms) {
      const card = document.createElement("div");
      card.className = "quota-card";
      card.dataset.platform = p.platform;
      const avail = Number(p.available_accounts || 0);
      const total = Number(p.total_accounts || 0);
      const accounts = Array.isArray(p.accounts) ? p.accounts : [];
      const availSeats = accounts.filter((a) => a && a.available);
      const otherSeats = accounts.filter((a) => a && !a.available);

      const savedLabel = state.selectedQuotaSeat[p.platform];
      let activeSeat = savedLabel ? accounts.find((a) => a.label === savedLabel) || null : null;
      if (!activeSeat) {
        activeSeat = availSeats[0] || accounts[0] || null;
      }

      const displayFhPct = activeSeat ? activeSeat.five_hour_pct : p.five_hour_pct;
      const displayFhCd = activeSeat ? activeSeat.five_hour_countdown : p.five_hour_countdown;
      const displayWkPct = activeSeat ? activeSeat.weekly_pct : p.weekly_pct;
      const displayWkCd = activeSeat ? activeSeat.weekly_countdown : p.weekly_countdown;
      const displayEff = activeSeat ? activeSeat.effective_pct : p.effective_pct;
      const displayEligible = activeSeat ? Boolean(p.service_running) && Boolean(activeSeat.available) : Boolean(p.service_running) && avail > 0;
      const headEligible = Boolean(p.service_running) && avail > 0;
      const headTone = quotaTone(p.effective_pct, headEligible);

      const renderRow = (winLabel, pct, countdown) => {
        if (pct === null || pct === undefined) {
          return `<div class="quota-row">
            <span class="quota-win-label">${escapeHtml(winLabel)}</span>
            <div class="quota-track"><div class="quota-fill" style="width:0%"></div></div>
            <span class="quota-row-meta">-</span>
          </div>`;
        }
        const safePct = Math.max(0, Math.min(100, Number(pct)));
        const rTone = quotaTone(safePct, displayEligible);
        const cdText = countdown ? `${countdown} 后重置` : "";
        return `<div class="quota-row">
          <span class="quota-win-label">${escapeHtml(winLabel)}</span>
          <div class="quota-track"><div class="quota-fill" data-tone="${escapeHtml(rTone)}" style="width:${safePct.toFixed(0)}%"></div></div>
          <span class="quota-row-meta">${safePct.toFixed(0)}%${cdText ? " · " + escapeHtml(cdText) : ""}</span>
        </div>`;
      };

      // Inline zero-bloat seat switcher pills when >= 2 available seats (or user inspecting a non-default seat)
      let pillsHtml = "";
      if (availSeats.length >= 2 || (activeSeat && !activeSeat.available)) {
        const shown = availSeats.slice(0, 3);
        if (activeSeat && !shown.some((s) => s.label === activeSeat.label)) {
          shown.splice(Math.min(2, shown.length), shown.length >= 3 ? 1 : 0, activeSeat);
        }
        const overflow = Math.max(0, availSeats.length - shown.filter((s) => s.available).length);
        const pillItems = shown
          .map((s) => {
            const isActive = activeSeat && s.label === activeSeat.label;
            const sTone = quotaTone(s.effective_pct, Boolean(p.service_running) && Boolean(s.available));
            const pctTxt =
              s.effective_pct !== null && s.effective_pct !== undefined ? `${Math.round(Number(s.effective_pct))}%` : "";
            const titleTxt = `席位 ${s.label} · ${quotaSeatStatusText(s.status)}${pctTxt ? " · 有效剩余 " + pctTxt : ""}`;
            return `<button type="button" class="quota-seat-pill" data-platform="${escapeHtml(p.platform)}" data-seat="${escapeHtml(s.label)}" data-active="${isActive ? "true" : "false"}" aria-pressed="${isActive ? "true" : "false"}" title="${escapeHtml(titleTxt)}">
              <span class="quota-seat-dot" data-tone="${escapeHtml(sTone)}" aria-hidden="true"></span>
              <span>${escapeHtml(s.label)}</span>${pctTxt ? `<span class="quota-seat-pct">${escapeHtml(pctTxt)}</span>` : ""}
            </button>`;
          })
          .join("");
        const moreBtn =
          overflow > 0
            ? `<button type="button" class="quota-seat-pill quota-seat-more" data-platform="${escapeHtml(p.platform)}" title="查看其余 ${overflow} 个可用席位">+${overflow}</button>`
            : "";
        pillsHtml = `<div class="quota-seat-pills" role="group" aria-label="${escapeHtml(p.label || p.platform)} 席位切换">${pillItems}${moreBtn}</div>`;
      }

      const isPopOpen = state.openQuotaPopover === p.platform;
      const availControl =
        accounts.length > 0
          ? `<button type="button" class="quota-avail quota-avail-btn" data-platform="${escapeHtml(p.platform)}" aria-expanded="${isPopOpen ? "true" : "false"}" title="点击查看全部 ${total} 个席位额度与重置时间">${avail}/${total} 可用 <span class="quota-caret" aria-hidden="true">▾</span></button>`
          : `<span class="quota-avail">${avail}/${total} 可用</span>`;

      let popoverHtml = "";
      if (isPopOpen && accounts.length > 0) {
        const renderPopRow = (s) => {
          const isSelected = activeSeat && s.label === activeSeat.label;
          const sTone = quotaTone(s.effective_pct, Boolean(p.service_running) && Boolean(s.available));
          const fhStr = s.five_hour_pct !== null && s.five_hour_pct !== undefined ? `5h ${Math.round(Number(s.five_hour_pct))}%` : "5h -";
          const wkStr = s.weekly_pct !== null && s.weekly_pct !== undefined ? `周 ${Math.round(Number(s.weekly_pct))}%` : "周 -";
          const resetHint = s.five_hour_countdown || s.weekly_countdown ? `${s.five_hour_countdown || s.weekly_countdown} 后重置` : quotaSeatStatusText(s.status);
          return `<button type="button" class="quota-pop-row" data-platform="${escapeHtml(p.platform)}" data-seat="${escapeHtml(s.label)}" data-selected="${isSelected ? "true" : "false"}" data-available="${s.available ? "true" : "false"}">
            <span class="quota-pop-left">
              <span class="quota-seat-dot" data-tone="${escapeHtml(sTone)}" aria-hidden="true"></span>
              <span class="quota-pop-seat">${escapeHtml(s.label)}</span>
              <span class="quota-pop-badge" data-tone="${escapeHtml(sTone)}">${escapeHtml(quotaSeatStatusText(s.status))}</span>
            </span>
            <span class="quota-pop-metrics">${escapeHtml(fhStr)} · ${escapeHtml(wkStr)}</span>
            <span class="quota-pop-reset">${escapeHtml(resetHint)}</span>
          </button>`;
        };
        const availRows = availSeats.map(renderPopRow).join("");
        const otherSection = otherSeats.length
          ? `<div class="quota-pop-divider">其他席位 (${otherSeats.length})</div>${otherSeats.map(renderPopRow).join("")}`
          : "";
        popoverHtml = `<div class="quota-popover" role="dialog" aria-label="${escapeHtml(p.label || p.platform)} 席位额度列表">
          <div class="quota-pop-head">
            <span>${escapeHtml(p.label || p.platform)} 席位明细</span>
            <span class="quota-pop-sub">${avail}/${total} 可用</span>
          </div>
          <div class="quota-pop-list">${availRows || '<div class="quota-pop-empty">暂无可用席位</div>'}${otherSection}</div>
        </div>`;
      }

      card.innerHTML = `
        <div class="quota-card-head">
          <span class="quota-platform">
            <span class="quota-dot" data-tone="${escapeHtml(headTone)}" aria-hidden="true"></span>
            <span>${escapeHtml(p.label || p.platform)}</span>
          </span>
          ${pillsHtml}
          ${availControl}
        </div>
        <div class="quota-bars" data-selected-seat="${escapeHtml(activeSeat ? activeSeat.label : "")}">
          ${renderRow("5h", displayFhPct, displayFhCd)}
          ${renderRow("周", displayWkPct, displayWkCd)}
        </div>
        ${popoverHtml}
      `;
      frag.appendChild(card);
    }
    el.quotaCards.innerHTML = "";
    el.quotaCards.appendChild(frag);
  }

  function renderHostFleetStrip(snapshot) {
    if (!el.hostFleetStrip || !el.hostFleetCards) return;
    const managed = snapshot?.pool_os === "linux" || Boolean(snapshot?.host_desktop || snapshot?.host_readiness);
    if (!managed) {
      el.hostFleetStrip.hidden = true;
      el.hostFleetCards.innerHTML = "";
      return;
    }
    el.hostFleetStrip.hidden = false;
    const gw = Array.isArray(state.overview?.global_watchers) ? state.overview.global_watchers : [];
    const cliLabels = { signed_in: "已登录", signed_out: "未登录", unknown: "未确认", missing: "未装" };
    const appLabels = { connected: "接单中", running: "运行中", installed: "已装", missing: "未装" };

    const hosts = [
      { key: "linux", os: "linux", label: "Linux" },
      { key: "win", os: "win", label: "Windows" },
      { key: "mac", os: "mac", label: "macOS" },
    ];

    const frag = document.createDocumentFragment();
    for (const h of hosts) {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "host-card";
      card.dataset.os = h.os;
      card.setAttribute("aria-label", `选择 ${h.label} 智能派单`);

      const watcher = findGlobalWatcherForRole(gw, h.key);
      let badgeText = "待确认";
      let badgeTone = "muted";
      let metaLine = "";

      if (h.key === "linux") {
        const plats = Array.isArray(snapshot?.platforms) ? snapshot.platforms : [];
        const parts = plats.map((p) => `${p.label || p.platform} ${Number(p.available_accounts || 0)}/${Number(p.total_accounts || 0)}`);
        if (watcher) {
          badgeText = "在线守望";
          badgeTone = "ok";
        } else if (plats.some((p) => Number(p.available_accounts || 0) > 0)) {
          badgeText = "账号池就绪";
          badgeTone = "info";
        } else {
          badgeText = "待就绪";
          badgeTone = "warn";
        }
        metaLine = parts.length ? `共享池 · ${parts.join(" · ")}` : "共享池运行中";
      } else {
        const desktop = snapshot?.host_desktop?.[h.key] || {};
        const readiness = snapshot?.host_readiness?.[h.key] || {};
        const agyApp = desktop.antigravity;
        const codexApp = desktop.codex;
        if (watcher || agyApp === "connected") {
          badgeText = watcher ? "全局守望" : "接单中";
          badgeTone = "ok";
        } else if (agyApp === "running" || codexApp === "running") {
          badgeText = readiness.codex === "signed_in" ? "待接单" : "待登录/接单";
          badgeTone = "warn";
        } else {
          badgeText = "未连接";
          badgeTone = "muted";
        }
        const appPart = `App: AGY ${appLabels[agyApp] || "未确认"} · Codex ${appLabels[codexApp] || "未确认"}`;
        const cliParts = [];
        for (const [ck, cname] of [["codex", "Codex"], ["antigravity", "AGY"], ["claude", "Claude"]]) {
          if (readiness[ck] !== undefined) cliParts.push(`${cname} ${cliLabels[readiness[ck]] || "未确认"}`);
        }
        metaLine = cliParts.length ? `${appPart} ｜ CLI: ${cliParts.join(" · ")}` : appPart;
      }

      card.innerHTML = `
        <div class="host-card-head">
          <span class="host-name-wrap">
            <span class="host-os-dot" data-os="${escapeHtml(h.os)}" aria-hidden="true"></span>
            <span>${escapeHtml(h.label)}</span>
          </span>
          <span class="host-badge" data-tone="${escapeHtml(badgeTone)}">${escapeHtml(badgeText)}</span>
        </div>
        <div class="host-card-meta">${escapeHtml(metaLine)}</div>
      `;

      card.addEventListener("click", () => {
        el.dispatchPanel.hidden = false;
        el.toggleDispatchBtn.setAttribute("aria-expanded", "true");
        el.dispatchOsSelect.value = h.key;
        renderDeviceStatus(state.quota);
        renderDispatchResult(null);
        el.dispatchTaskInput.focus();
      });
      frag.appendChild(card);
    }

    el.hostFleetCards.innerHTML = "";
    el.hostFleetCards.appendChild(frag);
  }

  async function fetchQuota() {
    try {
      const data = await apiJson("/api/quota");
      state.quota = data;
      renderHostFleetStrip(data);
      renderDeviceStatus(data);
      renderQuotaStrip(data);
    } catch {
      // Keep quota strip hidden on fetch error without disrupting rooms
    }
  }

  function renderDispatchResult(rec) {
    if (!rec || !Array.isArray(rec.candidates)) {
      el.dispatchResult.hidden = true;
      return;
    }
    el.dispatchResult.hidden = false;
    const defaultRoom = `${rec.target_os}:${rec.task_type}`;
    const candsHtml = rec.candidates
      .map((c) => {
        const isWinner = rec.eligible && c.platform === rec.recommended_platform;
        const flags = c.flags || [];
        const unavailOnOs = flags.includes("cli_unavailable_on_os");
        const pctLabel =
          c.effective_pct !== null && c.effective_pct !== undefined ? `${Math.round(c.effective_pct)}%` : "未知";
        const resetLabel = c.reset_note || (c.weekly_countdown ? `周重置 ${c.weekly_countdown} 后` : "-");
        const tags = [];
        if (unavailOnOs) tags.push("该系统未接入");
        if (flags.includes("burn_before_reset")) tags.push("快重置");
        if (flags.includes("tight_quota")) tags.push("额度紧");
        if (flags.includes("low_quota")) tags.push("低额度");
        const tagSuffix = tags.length ? ` · ${tags.join("/")}` : "";
        const scoreText = c.eligible ? Number(c.score).toFixed(2) : unavailOnOs ? "该系统未接入" : "不可用";
        return `<div class="dispatch-cand" data-winner="${isWinner}" data-eligible="${Boolean(c.eligible)}">
          <div class="dispatch-cand-top">
            <span>${escapeHtml(c.label)}${c.sender ? ` (${escapeHtml(c.sender)})` : ""}</span>
            <span>${escapeHtml(scoreText)}</span>
          </div>
          <span>适配 ${Math.round(c.fitness * 100)}% · 额度系数×${Number(c.health_factor).toFixed(2)} (${escapeHtml(pctLabel)}) · 重置×${Number(c.reset_bonus).toFixed(2)}</span>
          <span>${escapeHtml(resetLabel + tagSuffix)}</span>
        </div>`;
      })
      .join("");

    const winnerTitle = rec.eligible
      ? `推荐派给：${escapeHtml(rec.recommended_label)}（<code>${escapeHtml(rec.recommended_sender)}</code> · 评分 ${Number(rec.score).toFixed(2)}）`
      : "当前没有可派单的 Agent";
    const sendRow = rec.eligible ? `
      <div class="dispatch-send-row">
        <input type="text" id="dispatchRoomInput" value="${escapeHtml(state.selectedRoom || defaultRoom)}" aria-label="目标房间名" />
        <button type="button" class="btn-primary" id="dispatchSendBtn">派入房间</button>
      </div>` : "";
    el.dispatchResult.innerHTML = `
      <div class="dispatch-winner-bar">
        <div class="dispatch-winner-info">
          <span class="dispatch-winner-title">${winnerTitle}</span>
          <span class="dispatch-winner-reason">${escapeHtml(rec.reason || "")}</span>
        </div>
        ${sendRow}
      </div>
      <div class="dispatch-rank-grid">${candsHtml}</div>
      <span class="dispatch-feedback" id="dispatchFeedback" hidden></span>
    `;

    const sendBtn = document.getElementById("dispatchSendBtn");
    if (sendBtn) {
      sendBtn.addEventListener("click", () => handleDispatchSend(rec.recommended_sender, rec.recipient_kind));
    }
  }

  function dispatchInput() {
    return {
      task: el.dispatchTaskInput.value.trim(),
      task_type: el.dispatchTypeSelect.value,
      target_os: el.dispatchOsSelect.value,
    };
  }

  async function handleDispatchRecommend(ev) {
    ev.preventDefault();
    const input = dispatchInput();
    if (!input.task) {
      el.dispatchTaskInput.focus();
      return;
    }
    renderDispatchResult(null);
    el.dispatchRecommendBtn.disabled = true;
    const body = JSON.stringify(input);
    try {
      const rec = await apiJson("/api/dispatch/recommend", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Bridge-UI": "1" },
        body,
      });
      if (body === JSON.stringify(dispatchInput())) renderDispatchResult(rec);
    } catch (err) {
      if (body === JSON.stringify(dispatchInput())) {
        el.dispatchResult.textContent = `推荐失败：${err.message}`;
        el.dispatchResult.hidden = false;
      }
    } finally {
      el.dispatchRecommendBtn.disabled = false;
    }
  }

  async function handleDispatchSend(expectedSender, expectedKind) {
    const input = dispatchInput();
    const roomInput = document.getElementById("dispatchRoomInput");
    const fb = document.getElementById("dispatchFeedback");
    const sendBtn = document.getElementById("dispatchSendBtn");
    const room = roomInput ? roomInput.value.trim() : "";
    if (el.dispatchResult.hidden || !input.task || !room) return;
    if (sendBtn) sendBtn.disabled = true;
    try {
      const res = await apiJson("/api/dispatch/send", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Bridge-UI": "1" },
        body: JSON.stringify({ ...input, room, expected_sender: expectedSender, expected_kind: expectedKind }),
      });
      if (fb) {
        fb.hidden = false;
        fb.removeAttribute("data-state");
        fb.textContent = `已写入房间 ${res.room} #${res.seq}（等待 ${res.routing?.recommended_sender || ""} 接单）`;
      }
      await fetchAll();
    } catch (err) {
      if (fb) {
        fb.hidden = false;
        fb.setAttribute("data-state", "error");
        fb.textContent = `派单失败：${err.message}`;
      }
    } finally {
      if (sendBtn) sendBtn.disabled = false;
    }
  }

  async function fetchAll() {
    try {
      const ov = await apiJson("/api/overview?status=all");
      state.overview = ov;
      renderTopMetrics();
      renderOverview();
      renderQuickRoomSelect();
      fetchQuota();
      if (state.view === "stage" && state.selectedRoom) {
        state.roomDetail = await apiJson(
          `/api/room?name=${encodeURIComponent(state.selectedRoom)}&limit=200`
        );
        renderSingleRoomStage();
      }
    } catch {
      setSseState("offline", "连接失败");
    }
  }

  function scheduleRefresh() {
    if (state.refreshTimer) return;
    state.refreshTimer = window.setTimeout(async () => {
      state.refreshTimer = null;
      await fetchAll();
    }, 120);
  }

  function setSseState(mode, label) {
    el.sseStatus.setAttribute("data-state", mode);
    el.sseStatusText.textContent = label;
    el.offlineBanner.hidden = mode !== "offline";
  }

  function connectSse() {
    if (state.sse) { state.sse.close(); state.sse = null; }
    if (state.sseRetryTimer) { clearTimeout(state.sseRetryTimer); state.sseRetryTimer = null; }
    setSseState("connecting", "连接中");
    const es = new EventSource("/api/events");
    state.sse = es;
    es.addEventListener("ready", () => setSseState("live", "实时同步"));
    es.addEventListener("update", () => {
      setSseState("live", "实时同步");
      scheduleRefresh();
    });
    es.onerror = () => {
      es.close();
      state.sse = null;
      setSseState("offline", "重连中");
      state.sseRetryTimer = window.setTimeout(() => {
        connectSse();
        fetchAll();
      }, 3000);
    };
  }

  function showComposerFeedback(text, tone = "") {
    el.composerFeedback.hidden = !text;
    el.composerFeedback.textContent = text;
    if (tone) el.composerFeedback.setAttribute("data-state", tone);
    else el.composerFeedback.removeAttribute("data-state");
  }

  async function handleComposerSubmit(ev) {
    ev.preventDefault();
    if (!state.selectedRoom) return;
    const body = el.composerInput.value.trim();
    if (!body) {
      showComposerFeedback("请输入指令内容", "error");
      el.composerInput.focus();
      return;
    }
    el.composerSendBtn.disabled = true;
    showComposerFeedback("发送中…");
    try {
      const res = await apiJson("/api/room/messages", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Bridge-UI": "1" },
        body: JSON.stringify({
          room: state.selectedRoom,
          sender: el.composerSender.value,
          kind: el.composerKind.value,
          body,
        }),
      });
      el.composerInput.value = "";
      const woken = res.waiting_peers?.length ? `，已实时唤醒：${res.waiting_peers.join(", ")}` : "";
      showComposerFeedback(`已发送 #${res.seq}${woken}`, "ok");
      await fetchAll();
    } catch (err) {
      showComposerFeedback(`发送失败：${err.message}`, "error");
    } finally {
      el.composerSendBtn.disabled = false;
    }
  }

  async function handleCloseRoom(ev) {
    ev.preventDefault();
    if (!state.selectedRoom) return;
    el.confirmCloseBtn.disabled = true;
    try {
      await apiJson("/api/room/close", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Bridge-UI": "1" },
        body: JSON.stringify({
          room: state.selectedRoom,
          sender: "user",
          summary: el.closeSummaryInput.value.trim(),
        }),
      });
      el.closeSummaryInput.value = "";
      el.closeConfirmBar.hidden = true;
      await fetchAll();
    } finally {
      el.confirmCloseBtn.disabled = false;
    }
  }

  function bindEvents() {
    el.brandHomeBtn.addEventListener("click", () => {
      if (state.view !== "overview") returnToOverview("push");
      else window.scrollTo({ top: 0, behavior: "smooth" });
    });
    el.backToOverviewBtn.addEventListener("click", () => returnToOverview("push"));
    el.quickRoomSelect.addEventListener("change", () => {
      const nextRoom = el.quickRoomSelect.value;
      if (nextRoom && nextRoom !== state.selectedRoom) {
        enterRoomStage(nextRoom, "replace");
      }
    });
    el.overviewResetFilterBtn.addEventListener("click", () => {
      state.fleetFilter = "all";
      state.userPinnedFilter = true;
      state.fleetSearch = "";
      el.fleetSearch.value = "";
      updateFilterTabUI();
      renderOverview();
    });

    el.refreshBtn.addEventListener("click", () => fetchAll());
    el.retryConnectBtn.addEventListener("click", () => { connectSse(); fetchAll(); });
    if (el.recheckNetBtn) {
      el.recheckNetBtn.addEventListener("click", () => fetchAll());
    }
    el.themeToggleBtn.addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") || "dark";
      applyTheme(cur === "dark" ? "light" : "dark", true);
    });

    el.openComposerBtn.addEventListener("click", () => {
      el.composerBar.hidden = !el.composerBar.hidden;
      if (!el.composerBar.hidden) {
        el.closeConfirmBar.hidden = true;
        el.composerInput.focus();
      }
    });
    el.cancelComposerBtn.addEventListener("click", () => { el.composerBar.hidden = true; });
    el.composerBar.addEventListener("submit", handleComposerSubmit);

    el.toggleCloseBtn.addEventListener("click", () => {
      el.closeConfirmBar.hidden = !el.closeConfirmBar.hidden;
      if (!el.closeConfirmBar.hidden) {
        el.composerBar.hidden = true;
        el.closeSummaryInput.focus();
      }
    });
    el.cancelCloseBtn.addEventListener("click", () => { el.closeConfirmBar.hidden = true; });
    el.closeConfirmBar.addEventListener("submit", handleCloseRoom);

    el.drawerBackdrop.addEventListener("click", closeDrawer);
    el.drawerCloseBtn.addEventListener("click", closeDrawer);

    document.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.fleetFilter = btn.dataset.filter || "all";
        state.userPinnedFilter = true;
        updateFilterTabUI();
        renderOverview();
      });
    });

    el.fleetSearch.addEventListener("input", () => {
      state.fleetSearch = el.fleetSearch.value;
      renderOverview();
    });

    el.toggleDispatchBtn.addEventListener("click", () => {
      const willOpen = el.dispatchPanel.hidden;
      el.dispatchPanel.hidden = !willOpen;
      el.toggleDispatchBtn.setAttribute("aria-expanded", String(willOpen));
      if (willOpen) el.dispatchTaskInput.focus();
    });
    el.closeDispatchBtn.addEventListener("click", () => {
      el.dispatchPanel.hidden = true;
      el.toggleDispatchBtn.setAttribute("aria-expanded", "false");
    });
    el.dispatchForm.addEventListener("submit", handleDispatchRecommend);
    el.dispatchOsSelect.addEventListener("change", () => renderDeviceStatus(state.quota));
    for (const input of [el.dispatchTaskInput, el.dispatchTypeSelect, el.dispatchOsSelect]) {
      input.addEventListener("input", () => renderDispatchResult(null));
    }

    el.quotaCards.addEventListener("click", (ev) => {
      const target = ev.target instanceof Element ? ev.target : null;
      if (!target) return;
      const moreBtn = target.closest(".quota-seat-more");
      if (moreBtn) {
        const plat = moreBtn.dataset.platform;
        state.openQuotaPopover = state.openQuotaPopover === plat ? null : plat;
        renderQuotaStrip(state.quota);
        return;
      }
      const pill = target.closest(".quota-seat-pill");
      if (pill && pill.dataset.platform && pill.dataset.seat) {
        state.selectedQuotaSeat[pill.dataset.platform] = pill.dataset.seat;
        state.openQuotaPopover = null;
        renderQuotaStrip(state.quota);
        return;
      }
      const availBtn = target.closest(".quota-avail-btn");
      if (availBtn && availBtn.dataset.platform) {
        const plat = availBtn.dataset.platform;
        state.openQuotaPopover = state.openQuotaPopover === plat ? null : plat;
        renderQuotaStrip(state.quota);
        return;
      }
      const popRow = target.closest(".quota-pop-row");
      if (popRow && popRow.dataset.platform && popRow.dataset.seat) {
        state.selectedQuotaSeat[popRow.dataset.platform] = popRow.dataset.seat;
        state.openQuotaPopover = null;
        renderQuotaStrip(state.quota);
      }
    });

    document.addEventListener("click", (ev) => {
      if (!state.openQuotaPopover) return;
      const target = ev.target instanceof Element ? ev.target : null;
      if (!target || !target.closest(".quota-card")) {
        state.openQuotaPopover = null;
        renderQuotaStrip(state.quota);
      }
    });

    window.addEventListener("popstate", () => {
      const params = new URLSearchParams(window.location.search);
      const room = params.get("room");
      if (room) {
        enterRoomStage(room, "none");
      } else {
        returnToOverview("none");
      }
    });

    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        if (state.openQuotaPopover) {
          state.openQuotaPopover = null;
          renderQuotaStrip(state.quota);
        }
        else if (!el.detailDrawer.hidden) closeDrawer();
        else if (!el.dispatchPanel.hidden) {
          el.dispatchPanel.hidden = true;
          el.toggleDispatchBtn.setAttribute("aria-expanded", "false");
        }
        else if (!el.composerBar.hidden) el.composerBar.hidden = true;
        else if (!el.closeConfirmBar.hidden) el.closeConfirmBar.hidden = true;
      } else if (
        ev.key === "/" &&
        state.view === "overview" &&
        document.activeElement?.tagName !== "INPUT"
      ) {
        ev.preventDefault();
        el.fleetSearch.focus();
      }
    });

    window.setInterval(() => {
      if (!document.hidden) fetchAll();
    }, 15000);
  }

  initThemeAndView();
  bindEvents();
  fetchAll();
  connectSse();
})();
