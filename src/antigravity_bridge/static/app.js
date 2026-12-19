"use strict";

(() => {
  const state = {
    view: "stage", // "stage" | "fleet"
    fleetFilter: "all",
    fleetSearch: "",
    overview: null,
    selectedRoom: null,
    roomDetail: null,
    drawerSeq: null,
    sse: null,
    sseRetryTimer: null,
    refreshTimer: null,
    lastFlowCount: 0,
  };

  const el = {
    tabStage: document.getElementById("tabStage"),
    tabFleet: document.getElementById("tabFleet"),
    sseStatus: document.getElementById("sseStatus"),
    sseStatusText: document.getElementById("sseStatusText"),
    offlineBanner: document.getElementById("offlineBanner"),
    retryConnectBtn: document.getElementById("retryConnectBtn"),
    metricOpen: document.getElementById("metricOpen"),
    metricWaiting: document.getElementById("metricWaiting"),
    metricAttention: document.getElementById("metricAttention"),
    metricAttentionWrap: document.getElementById("metricAttentionWrap"),
    metricMessages: document.getElementById("metricMessages"),
    refreshBtn: document.getElementById("refreshBtn"),
    themeToggleBtn: document.getElementById("themeToggleBtn"),
    themeIconSun: document.getElementById("themeIconSun"),
    themeIconMoon: document.getElementById("themeIconMoon"),
    stageView: document.getElementById("stageView"),
    fleetView: document.getElementById("fleetView"),
    roomPills: document.getElementById("roomPills"),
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
    emptyStage: document.getElementById("emptyStage"),
    emptyGraphic: document.getElementById("emptyGraphic"),
    stageContent: document.getElementById("stageContent"),
    stageRoomTitle: document.getElementById("stageRoomTitle"),
    stageHealthBadge: document.getElementById("stageHealthBadge"),
    stageTaskLine: document.getElementById("stageTaskLine"),
    stageMetaChips: document.getElementById("stageMetaChips"),
    stationLinux: document.getElementById("stationLinux"),
    bubbleLinuxText: document.getElementById("bubbleLinuxText"),
    bubbleLinuxBadges: document.getElementById("bubbleLinuxBadges"),
    avatarLinux: document.getElementById("avatarLinux"),
    stateLabelLinux: document.getElementById("stateLabelLinux"),
    subLinux: document.getElementById("subLinux"),
    stationWin: document.getElementById("stationWin"),
    bubbleWinText: document.getElementById("bubbleWinText"),
    bubbleWinBadges: document.getElementById("bubbleWinBadges"),
    avatarWin: document.getElementById("avatarWin"),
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
    fleetGlobalWatchers: document.getElementById("fleetGlobalWatchers"),
    fleetSearch: document.getElementById("fleetSearch"),
    fleetLanes: document.getElementById("fleetLanes"),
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

    const paramView = params.get("view");
    if (paramView === "fleet") {
      setView("fleet");
    }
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

  function setView(viewName) {
    state.view = viewName === "fleet" ? "fleet" : "stage";
    el.tabStage.setAttribute("aria-pressed", String(state.view === "stage"));
    el.tabFleet.setAttribute("aria-pressed", String(state.view === "fleet"));
    el.stageView.hidden = state.view !== "stage";
    el.fleetView.hidden = state.view !== "fleet";
    if (state.view === "fleet") {
      renderFleetMap();
    }
  }

  function escapeHtml(raw) {
    return String(raw ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function inferRole(sender) {
    const low = String(sender || "").toLowerCase();
    if (low.startsWith("linux")) return "linux";
    if (low.startsWith("win")) return "win";
    if (low === "user" || low === "human") return "user";
    return "other";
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
    const isLinux = osKey === "linux";
    const accent = isLinux ? "var(--linux-fg)" : "var(--win-fg)";
    const tintBg = isLinux ? "var(--linux-bg)" : "var(--win-bg)";
    const stateColor =
      charState === "blocked"
        ? "var(--danger-fg)"
        : charState === "pending"
          ? "var(--warn-fg)"
          : charState === "waiting" || charState === "working" || charState === "done"
            ? accent
            : "var(--fg-muted)";

    let eyesSvg = "";
    if (charState === "working") {
      eyesSvg = `
        <rect x="64" y="39" width="8" height="7" rx="3" fill="${accent}" />
        <rect x="80" y="39" width="8" height="7" rx="3" fill="${accent}" />
        <path d="M68 51h16" stroke="${accent}" stroke-width="1.8" stroke-linecap="round" opacity="0.7" />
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
      : `<g fill="${accent}">
           <rect x="70" y="72.5" width="5" height="4.2" rx="0.8" />
           <rect x="77" y="72.5" width="5" height="4.2" rx="0.8" />
           <rect x="70" y="78.2" width="5" height="4.2" rx="0.8" />
           <rect x="77" y="78.2" width="5" height="4.2" rx="0.8" />
         </g>`;

    // Workstation monitor screen content
    const screenContent =
      charState === "working"
        ? `<g class="code-bars-anim">
             <rect x="28" y="96" width="18" height="2.4" rx="1" fill="${accent}" />
             <rect x="28" y="101" width="26" height="2.4" rx="1" fill="${accent}" opacity="0.65" />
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
  function renderBridgeSvg(detail) {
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

    const topActive = isOpen && (lastRole === "linux" || lastRole === "user");
    const botActive = isOpen && lastRole === "win";
    const topStroke = topActive ? "var(--linux-fg)" : "var(--border-subtle)";
    const botStroke = botActive ? "var(--win-fg)" : "var(--border-subtle)";

    const avgLabel =
      detail.avg_turn_sec !== null && detail.avg_turn_sec !== undefined
        ? formatDuration(detail.avg_turn_sec)
        : "实时";

    const topPacket = topActive
      ? `<circle r="5" fill="var(--linux-fg)">
           <animateMotion dur="2.1s" repeatCount="indefinite" path="M 16 54 Q 150 12 284 54" />
         </circle>`
      : "";

    const botPacket = botActive
      ? `<circle r="5" fill="var(--win-fg)">
           <animateMotion dur="2.1s" repeatCount="indefinite" path="M 284 96 Q 150 138 16 96" />
         </circle>`
      : "";

    return `
      <svg viewBox="0 0 300 150" fill="none" xmlns="http://www.w3.org/2000/svg">
        <!-- Upper Track: Linux -> Windows -->
        <path d="M 16 54 Q 150 12 284 54" stroke="${topStroke}" stroke-width="${topActive ? 2.4 : 1.5}" class="${topActive ? "track-active-r" : ""}" fill="none" />
        <path d="M 275 47 L 285 54 L 274 58" stroke="${topStroke}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" fill="none" />
        <text x="150" y="23" text-anchor="middle" fill="var(--fg-muted)" font-family="var(--font-mono)" font-size="10">Linux → Windows</text>
        ${topPacket}

        <!-- Lower Track: Windows -> Linux -->
        <path d="M 284 96 Q 150 138 16 96" stroke="${botStroke}" stroke-width="${botActive ? 2.4 : 1.5}" class="${botActive ? "track-active-l" : ""}" fill="none" />
        <path d="M 25 103 L 15 96 L 26 92" stroke="${botStroke}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" fill="none" />
        <text x="150" y="138" text-anchor="middle" fill="var(--fg-muted)" font-family="var(--font-mono)" font-size="10">Windows → Linux</text>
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
    const peers = (detail.peers || []).filter((p) => p.os === osKey);
    const msgs = detail.messages || [];
    const lastOwnMsg = [...msgs].reverse().find((m) => inferRole(m.sender) === (osKey === "windows" ? "win" : "linux"));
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

    // If the OTHER side sent the latest ask/msg and this side is active/working
    const otherSentLatest =
      lastGlobalMsg &&
      inferRole(lastGlobalMsg.sender) !== (osKey === "windows" ? "win" : "linux") &&
      lastGlobalMsg.kind !== "done";

    if (peer && (peer.idle_sec === null || peer.idle_sec <= 600)) {
      return {
        charState: "working",
        label: `执行中 · ${formatRelativeSec(peer.idle_sec)}`,
        bubble: otherSentLatest
          ? `正在响应 #${lastGlobalMsg.seq}：${lastGlobalMsg.summary?.headline || ""}`
          : lastOwnMsg?.summary?.headline || peer.task || "正在执行本地任务…",
        badges: (otherSentLatest ? lastGlobalMsg?.summary?.badges : lastOwnMsg?.summary?.badges) || [],
        sub: `${peer.peer}${peer.branch ? " · " + peer.branch : ""}`,
      };
    }

    if (otherSentLatest) {
      return {
        charState: peer ? "working" : "pending",
        label: peer ? `上次活跃 ${formatRelativeSec(peer.idle_sec)}` : "待响应",
        bubble: `待处理 #${lastGlobalMsg.seq}：${lastGlobalMsg.summary?.headline || ""}`,
        badges: lastGlobalMsg.summary?.badges || [],
        sub: peer ? `${peer.peer} · 无活跃守望` : "尚未在此房间登记",
      };
    }

    if (lastOwnMsg || peer) {
      return {
        charState: "offline",
        label: peer ? `休眠 · ${formatRelativeSec(peer.idle_sec)}` : "休眠",
        bubble: lastOwnMsg?.summary?.headline || "已完成上一轮交接",
        badges: lastOwnMsg?.summary?.badges || [],
        sub: peer ? peer.peer : "-",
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

  function renderTopMetrics() {
    const ov = state.overview;
    if (!ov) return;
    el.metricOpen.textContent = String(ov.open_count ?? 0);
    el.metricWaiting.textContent = String(ov.waiting_count ?? 0);
    el.metricAttention.textContent = String(ov.attention_count ?? 0);
    el.metricAttentionWrap.setAttribute("data-alert", String((ov.attention_count ?? 0) > 0));
    el.metricMessages.textContent = String(ov.total_messages ?? 0);
  }

  function renderRoomPills() {
    const rooms = state.overview?.rooms || [];
    if (!rooms.length) {
      el.roomPills.innerHTML = "";
      return;
    }
    const frag = document.createDocumentFragment();
    for (const r of rooms) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "room-pill";
      btn.setAttribute("role", "tab");
      btn.setAttribute("aria-selected", String(r.room === state.selectedRoom));
      const shortName = r.room.includes(":") ? r.room.split(":").slice(1).join(":") : r.room;
      const sev = r.health?.severity || "muted";
      btn.title = `${r.room} (${r.health?.label || r.status})`;
      btn.innerHTML = `
        <span class="room-pill-dot" data-severity="${escapeHtml(sev)}" aria-hidden="true"></span>
        <span>${escapeHtml(shortName)}</span>
        <span class="room-pill-seq">#${Number(r.latest_seq || 0)}</span>
      `;
      btn.addEventListener("click", () => selectRoom(r.room));
      frag.appendChild(btn);
    }
    el.roomPills.innerHTML = "";
    el.roomPills.appendChild(frag);
  }

  function renderSingleRoomStage() {
    const d = state.roomDetail;
    if (!d) {
      el.emptyStage.hidden = false;
      el.stageContent.hidden = true;
      el.toggleCloseBtn.hidden = true;
      el.emptyGraphic.innerHTML = renderAgentCharacterSvg("linux", "waiting");
      return;
    }

    el.emptyStage.hidden = true;
    el.stageContent.hidden = false;
    el.toggleCloseBtn.hidden = d.room_status === "closed";
    if (d.room_status === "closed") el.closeConfirmBar.hidden = true;

    el.stageRoomTitle.textContent = d.room;
    const health = d.health || { severity: "ok", label: d.room_status, detail: "" };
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

    // Render Linux & Windows Visual Workstations
    const linuxState = resolveAgentState("linux", d);
    el.stationLinux.setAttribute("data-state", linuxState.charState);
    el.bubbleLinuxText.textContent = linuxState.bubble;
    el.bubbleLinuxBadges.innerHTML = renderBadgesHtml(linuxState.badges, 3);
    el.avatarLinux.innerHTML = renderAgentCharacterSvg("linux", linuxState.charState);
    el.stateLabelLinux.textContent = linuxState.label;
    el.subLinux.textContent = linuxState.sub;

    const winState = resolveAgentState("windows", d);
    el.stationWin.setAttribute("data-state", winState.charState);
    el.bubbleWinText.textContent = winState.bubble;
    el.bubbleWinBadges.innerHTML = renderBadgesHtml(winState.badges, 3);
    el.avatarWin.innerHTML = renderAgentCharacterSvg("win", winState.charState);
    el.stateLabelWin.textContent = winState.label;
    el.subWin.textContent = winState.sub;

    // Render Animated Bridge Center
    el.bridgeSvgWrap.innerHTML = renderBridgeSvg(d);
    const msgs = d.messages || [];
    const last = msgs[msgs.length - 1] || null;
    if (last) {
      const role = inferRole(last.sender);
      const dir =
        role === "linux" ? "Linux → Win" : role === "win" ? "Win → Linux" : `${last.sender} → All`;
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
      const initials = role === "linux" ? "LNX" : role === "win" ? "WIN" : role === "user" ? "USR" : "AGT";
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

  function renderFleetMap() {
    const ov = state.overview;
    if (!ov) return;
    const gw = Array.isArray(ov.global_watchers) ? ov.global_watchers : [];
    el.fleetGlobalWatchers.textContent = gw.length ? `全局值班：${gw.join(", ")}` : "全局值班：无";
    el.fleetGlobalWatchers.setAttribute("data-active", String(gw.length > 0));

    const q = state.fleetSearch.trim().toLowerCase();
    const rooms = (ov.rooms || []).filter((r) => {
      if (state.fleetFilter !== "all" && r.status !== state.fleetFilter) return false;
      if (!q) return true;
      return (
        r.room.toLowerCase().includes(q) ||
        String(r.task || "").toLowerCase().includes(q) ||
        String(r.last_summary?.headline || "").toLowerCase().includes(q)
      );
    });

    if (!rooms.length) {
      el.fleetLanes.innerHTML = `<div class="empty-stage"><h2>暂无匹配的并发房间</h2><p>调整筛选条件或等待 Agent 开启新的跨机任务房间。</p></div>`;
      return;
    }

    const frag = document.createDocumentFragment();
    for (const r of rooms) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "fleet-lane";
      const peers = r.peers || [];
      const lPeer = peers.find((p) => p.os === "linux");
      const wPeer = peers.find((p) => p.os === "windows");
      const lStatus = lPeer
        ? lPeer.live_waiting
          ? `守望 · ${formatRelativeSec(lPeer.idle_sec)}`
          : `${lPeer.state} · ${formatRelativeSec(lPeer.idle_sec)}`
        : "未加入";
      const wStatus = wPeer
        ? wPeer.live_waiting
          ? `守望 · ${formatRelativeSec(wPeer.idle_sec)}`
          : `${wPeer.state} · ${formatRelativeSec(wPeer.idle_sec)}`
        : "未加入";

      const steps = r.recent_steps || [];
      const chainHtml = steps
        .map((s, idx) => {
          const role = inferRole(s.sender);
          const act = actionMeta(s.action);
          return `${idx > 0 ? '<span class="chain-line" aria-hidden="true"></span>' : ""}<span class="chain-dot" data-role="${escapeHtml(role)}">#${s.seq} ${act.label}</span>`;
        })
        .join("");

      const health = r.health || { severity: "muted", label: r.status };
      btn.innerHTML = `
        <div class="lane-peer" data-joined="${Boolean(lPeer)}">
          <span class="os-chip" data-role="linux">Linux</span>
          <span class="lane-peer-status" data-live="${Boolean(lPeer?.live_waiting)}">${escapeHtml(lStatus)}</span>
        </div>
        <div class="lane-middle">
          <div class="lane-head">
            <span class="lane-room-name">${escapeHtml(r.room)}</span>
            <span class="health-badge" data-severity="${escapeHtml(health.severity)}">${escapeHtml(health.label)}</span>
          </div>
          <div class="lane-chain">${chainHtml || '<span class="chain-dot">暂无步骤</span>'}</div>
          <div class="lane-last">${escapeHtml(r.last_summary?.headline || r.task || "")}</div>
        </div>
        <div class="lane-peer right" data-joined="${Boolean(wPeer)}">
          <span class="os-chip" data-role="win">Windows</span>
          <span class="lane-peer-status" data-live="${Boolean(wPeer?.live_waiting)}">${escapeHtml(wStatus)}</span>
        </div>
      `;
      btn.addEventListener("click", () => {
        setView("stage");
        selectRoom(r.room);
      });
      frag.appendChild(btn);
    }
    el.fleetLanes.innerHTML = "";
    el.fleetLanes.appendChild(frag);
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
    renderRoomPills();
    try {
      state.roomDetail = await apiJson(`/api/room?name=${encodeURIComponent(roomName)}&limit=200`);
      renderSingleRoomStage();
    } catch (err) {
      el.stageTaskLine.textContent = `加载房间失败：${err.message}`;
    }
  }

  async function fetchAll() {
    try {
      const ov = await apiJson("/api/overview?status=all");
      state.overview = ov;
      if (!state.selectedRoom && ov.rooms && ov.rooms.length) {
        const firstOpen = ov.rooms.find((r) => r.status === "open") || ov.rooms[0];
        state.selectedRoom = firstOpen.room;
      }
      renderTopMetrics();
      renderRoomPills();
      if (state.selectedRoom) {
        state.roomDetail = await apiJson(
          `/api/room?name=${encodeURIComponent(state.selectedRoom)}&limit=200`
        );
      } else {
        state.roomDetail = null;
      }
      renderSingleRoomStage();
      if (state.view === "fleet") renderFleetMap();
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
    el.tabStage.addEventListener("click", () => setView("stage"));
    el.tabFleet.addEventListener("click", () => setView("fleet"));
    el.refreshBtn.addEventListener("click", () => fetchAll());
    el.retryConnectBtn.addEventListener("click", () => { connectSse(); fetchAll(); });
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
        document.querySelectorAll(".seg-btn").forEach((b) => b.setAttribute("aria-selected", String(b === btn)));
        renderFleetMap();
      });
    });

    el.fleetSearch.addEventListener("input", () => {
      state.fleetSearch = el.fleetSearch.value;
      renderFleetMap();
    });

    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        if (!el.detailDrawer.hidden) closeDrawer();
        else if (!el.composerBar.hidden) el.composerBar.hidden = true;
        else if (!el.closeConfirmBar.hidden) el.closeConfirmBar.hidden = true;
      } else if (
        ev.key === "/" &&
        state.view === "fleet" &&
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
