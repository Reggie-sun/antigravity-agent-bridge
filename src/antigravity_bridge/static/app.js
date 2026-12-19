"use strict";

(() => {
  const state = {
    filter: "all",
    search: "",
    overview: null,
    selectedRoom: null,
    roomDetail: null,
    sse: null,
    sseRetryTimer: null,
    stickToBottom: true,
    refreshTimer: null,
    lastRenderedSeq: 0,
  };

  const el = {
    appShell: document.getElementById("appShell"),
    mobileBackBtn: document.getElementById("mobileBackBtn"),
    sseStatus: document.getElementById("sseStatus"),
    sseStatusText: document.getElementById("sseStatusText"),
    offlineBanner: document.getElementById("offlineBanner"),
    offlineBannerText: document.getElementById("offlineBannerText"),
    retryConnectBtn: document.getElementById("retryConnectBtn"),
    metricOpen: document.getElementById("metricOpen"),
    metricWaiting: document.getElementById("metricWaiting"),
    metricAttention: document.getElementById("metricAttention"),
    metricAttentionWrap: document.getElementById("metricAttentionWrap"),
    metricMessages: document.getElementById("metricMessages"),
    roomSearch: document.getElementById("roomSearch"),
    refreshBtn: document.getElementById("refreshBtn"),
    themeToggleBtn: document.getElementById("themeToggleBtn"),
    themeIconSun: document.getElementById("themeIconSun"),
    themeIconMoon: document.getElementById("themeIconMoon"),
    globalWatchersRow: document.getElementById("globalWatchersRow"),
    globalWatchersText: document.getElementById("globalWatchersText"),
    roomList: document.getElementById("roomList"),
    emptyStage: document.getElementById("emptyStage"),
    roomStage: document.getElementById("roomStage"),
    detailRoomTitle: document.getElementById("detailRoomTitle"),
    detailHealthBadge: document.getElementById("detailHealthBadge"),
    detailRoomTask: document.getElementById("detailRoomTask"),
    detailRoomMeta: document.getElementById("detailRoomMeta"),
    toggleCloseBtn: document.getElementById("toggleCloseBtn"),
    closeConfirmBar: document.getElementById("closeConfirmBar"),
    closeSummaryInput: document.getElementById("closeSummaryInput"),
    confirmCloseBtn: document.getElementById("confirmCloseBtn"),
    cancelCloseBtn: document.getElementById("cancelCloseBtn"),
    peerLinuxState: document.getElementById("peerLinuxState"),
    peerLinuxSub: document.getElementById("peerLinuxSub"),
    peerWinState: document.getElementById("peerWinState"),
    peerWinSub: document.getElementById("peerWinSub"),
    syncHealthDetail: document.getElementById("syncHealthDetail"),
    syncStatsLine: document.getElementById("syncStatsLine"),
    extraPeersBar: document.getElementById("extraPeersBar"),
    timelineWrap: document.getElementById("timelineWrap"),
    messageTimeline: document.getElementById("messageTimeline"),
    jumpBottomBtn: document.getElementById("jumpBottomBtn"),
    composerForm: document.getElementById("composerForm"),
    composerSender: document.getElementById("composerSender"),
    composerKind: document.getElementById("composerKind"),
    composerBody: document.getElementById("composerBody"),
    composerSendBtn: document.getElementById("composerSendBtn"),
    composerFeedback: document.getElementById("composerFeedback"),
  };

  function initTheme() {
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
  }

  function applyTheme(theme, persist = true) {
    document.documentElement.setAttribute("data-theme", theme);
    if (persist) {
      try {
        localStorage.setItem("bridge_theme", theme);
      } catch {
        // ignore storage errors
      }
    }
    el.themeIconSun.toggleAttribute("hidden", theme === "light");
    el.themeIconMoon.toggleAttribute("hidden", theme === "dark");
  }

  function escapeHtml(raw) {
    return String(raw ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatInlineMarkdown(escapedLine) {
    let out = escapedLine;
    // Inline code first so contents are not bolded
    out = out.replace(/`([^`]+)`/g, "<code>$1</code>");
    out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    out = out.replace(
      /(https?:\/\/[^\s<)]+)/g,
      '<a href="$1" target="_blank" rel="noopener noreferrer">$1</a>'
    );
    return out;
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
        if (inUl) {
          html.push("</ul>");
          inUl = false;
        }
        if (inOl) {
          html.push("</ol>");
          inOl = false;
        }
      };

      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed) {
          flushPara();
          closeLists();
          continue;
        }
        const ulMatch = trimmed.match(/^[-*]\s+(.+)$/);
        if (ulMatch) {
          flushPara();
          if (inOl) {
            html.push("</ol>");
            inOl = false;
          }
          if (!inUl) {
            html.push("<ul>");
            inUl = true;
          }
          html.push(`<li>${formatInlineMarkdown(escapeHtml(ulMatch[1]))}</li>`);
          continue;
        }
        const olMatch = trimmed.match(/^\d+\.\s+(.+)$/);
        if (olMatch) {
          flushPara();
          if (inUl) {
            html.push("</ul>");
            inUl = false;
          }
          if (!inOl) {
            html.push("<ol>");
            inOl = true;
          }
          html.push(`<li>${formatInlineMarkdown(escapeHtml(olMatch[1]))}</li>`);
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
    if (sec === null || sec === undefined) return "-";
    if (sec < 60) return `${sec}s`;
    if (sec < 3600) return `${Math.floor(sec / 60)}m ${sec % 60}s`;
    return `${Math.floor(sec / 3600)}h ${Math.floor((sec % 3600) / 60)}m`;
  }

  function formatClock(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }

  function ageFromIso(iso) {
    if (!iso) return null;
    const ms = Date.now() - new Date(iso).getTime();
    if (Number.isNaN(ms)) return null;
    return Math.max(0, Math.floor(ms / 1000));
  }

  async function apiJson(url, options = {}) {
    const res = await fetch(url, {
      cache: "no-store",
      ...options,
      headers: {
        ...(options.headers || {}),
      },
    });
    const text = await res.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { error: text };
    }
    if (!res.ok) {
      throw new Error(data.error || `HTTP ${res.status}`);
    }
    return data;
  }

  function setSseState(mode, label) {
    el.sseStatus.setAttribute("data-state", mode);
    el.sseStatusText.textContent = label;
    el.offlineBanner.hidden = mode !== "offline";
  }

  function renderOverview() {
    const ov = state.overview;
    if (!ov) return;

    el.metricOpen.textContent = String(ov.open_count ?? 0);
    el.metricWaiting.textContent = String(ov.waiting_count ?? 0);
    el.metricAttention.textContent = String(ov.attention_count ?? 0);
    el.metricAttentionWrap.setAttribute("data-alert", String((ov.attention_count ?? 0) > 0));
    el.metricMessages.textContent = String(ov.total_messages ?? 0);

    const gw = Array.isArray(ov.global_watchers) ? ov.global_watchers : [];
    el.globalWatchersRow.setAttribute("data-active", String(gw.length > 0));
    el.globalWatchersText.textContent = gw.length ? gw.join(", ") : "无";

    const q = state.search.trim().toLowerCase();
    const rooms = (ov.rooms || []).filter((r) => {
      if (state.filter !== "all" && r.status !== state.filter) return false;
      if (!q) return true;
      return (
        r.room.toLowerCase().includes(q) ||
        String(r.task || "").toLowerCase().includes(q) ||
        String(r.branch || "").toLowerCase().includes(q) ||
        String(r.repo || "").toLowerCase().includes(q) ||
        String(r.last_preview || "").toLowerCase().includes(q)
      );
    });

    if (!rooms.length) {
      el.roomList.innerHTML = `<div class="state-box">${
        q ? "没有匹配当前关键词的房间" : "当前筛选下暂无房间"
      }</div>`;
      return;
    }

    const frag = document.createDocumentFragment();
    for (const r of rooms) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "room-item";
      btn.dataset.room = r.room;
      btn.setAttribute("aria-current", String(r.room === state.selectedRoom));
      const health = r.health || { severity: "muted", label: r.status };
      const age = formatRelativeSec(ageFromIso(r.last_message_at || r.updated_at));
      btn.innerHTML = `
        <div class="room-item-top">
          <span class="room-item-name" title="${escapeHtml(r.room)}">${escapeHtml(r.room)}</span>
          <span class="room-item-seq">#${Number(r.latest_seq || 0)}</span>
        </div>
        <p class="room-item-task">${escapeHtml(r.task || r.last_preview || "暂无任务描述")}</p>
        <div class="room-item-foot">
          <span class="health-chip" data-severity="${escapeHtml(health.severity)}">
            <span class="status-dot" aria-hidden="true"></span>
            ${escapeHtml(health.label)}
          </span>
          <span>${escapeHtml(r.last_sender || "-")} · ${escapeHtml(age)}</span>
        </div>
      `;
      btn.addEventListener("click", () => selectRoom(r.room, true));
      frag.appendChild(btn);
    }
    el.roomList.innerHTML = "";
    el.roomList.appendChild(frag);
  }

  function renderPeerCard(peers, osKey, stateEl, subEl) {
    const matched = peers.filter((p) => p.os === osKey);
    if (!matched.length) {
      stateEl.textContent = "未加入";
      stateEl.setAttribute("data-live", "false");
      subEl.textContent = "该端尚未在此房间登记";
      return;
    }
    const primary = matched.find((p) => p.live_waiting) || matched[0];
    const age = formatRelativeSec(primary.idle_sec);
    if (primary.live_waiting) {
      stateEl.textContent = `守望中 · ${age}`;
      stateEl.setAttribute("data-live", "true");
    } else if (primary.state === "done") {
      stateEl.textContent = `已收口 · ${age}`;
      stateEl.setAttribute("data-live", "false");
    } else {
      stateEl.textContent = `${primary.state || "active"} · ${age}`;
      stateEl.setAttribute("data-live", "false");
    }
    const parts = [];
    if (matched.length > 1) parts.push(`${matched.map((p) => p.peer).join(", ")}`);
    else parts.push(primary.peer);
    if (primary.branch) parts.push(primary.branch);
    if (primary.cwd) parts.push(primary.cwd);
    subEl.textContent = parts.join(" · ");
    subEl.title = subEl.textContent;
  }

  function renderRoomDetail() {
    const d = state.roomDetail;
    if (!d) {
      el.emptyStage.hidden = false;
      el.roomStage.hidden = true;
      return;
    }
    el.emptyStage.hidden = true;
    el.roomStage.hidden = false;

    el.detailRoomTitle.textContent = d.room;
    const health = d.health || { severity: "ok", label: d.room_status, detail: "" };
    el.detailHealthBadge.textContent = health.label;
    el.detailHealthBadge.setAttribute("data-severity", health.severity);
    el.detailRoomTask.textContent = d.task || "未填写任务摘要";

    const metaBits = [];
    if (d.repo) metaBits.push(`repo: ${d.repo}`);
    if (d.branch) metaBits.push(`branch: ${d.branch}`);
    metaBits.push(`status: ${d.room_status}`);
    metaBits.push(`messages: ${d.messages.length}`);
    el.detailRoomMeta.textContent = metaBits.join("   ·   ");

    el.toggleCloseBtn.hidden = d.room_status === "closed";
    if (d.room_status === "closed") {
      el.closeConfirmBar.hidden = true;
    }

    const peers = Array.isArray(d.peers) ? d.peers : [];
    renderPeerCard(peers, "linux", el.peerLinuxState, el.peerLinuxSub);
    renderPeerCard(peers, "windows", el.peerWinState, el.peerWinSub);

    el.syncHealthDetail.textContent = health.detail || health.label;
    const stats = [];
    stats.push(`轮次 ${d.latest_seq || 0}`);
    if (d.avg_turn_sec !== null && d.avg_turn_sec !== undefined) {
      stats.push(`平均往返 ${formatDuration(d.avg_turn_sec)}`);
    }
    if (d.global_watchers && d.global_watchers.length) {
      stats.push(`全局值班: ${d.global_watchers.join(",")}`);
    }
    el.syncStatsLine.textContent = stats.join(" · ");

    const extraPeers = peers.filter((p) => p.os !== "linux" && p.os !== "windows");
    if (extraPeers.length) {
      el.extraPeersBar.hidden = false;
      el.extraPeersBar.textContent =
        "其他参与者: " +
        extraPeers.map((p) => `${p.peer} (${p.state}, ${formatRelativeSec(p.idle_sec)})`).join(" · ");
    } else {
      el.extraPeersBar.hidden = true;
    }

    const wasNearBottom =
      el.timelineWrap.scrollHeight - el.timelineWrap.scrollTop - el.timelineWrap.clientHeight < 80;
    const hadNewMessage = (d.latest_seq || 0) > state.lastRenderedSeq;

    if (!d.messages.length) {
      el.messageTimeline.innerHTML = '<li class="state-box">该房间还没有消息记录</li>';
    } else {
      const frag = document.createDocumentFragment();
      for (const m of d.messages) {
        const li = document.createElement("li");
        li.className = "msg-row";
        const role = inferRole(m.sender);
        const clock = formatClock(m.created_at);
        const rel = formatRelativeSec(ageFromIso(m.created_at));
        const hasMeta = m.meta && typeof m.meta === "object" && Object.keys(m.meta).length > 0;
        li.innerHTML = `
          <div class="msg-header">
            <span class="role-tag" data-role="${escapeHtml(role)}">${escapeHtml(m.sender)}</span>
            <span class="msg-seq">#${Number(m.seq)}</span>
            <span class="kind-tag" data-kind="${escapeHtml(m.kind)}">${escapeHtml(m.kind)}</span>
            <span class="msg-time" title="${escapeHtml(m.created_at || "")}">${escapeHtml(clock)} · ${escapeHtml(rel)}</span>
          </div>
          <div class="msg-body">${renderSafeMarkdown(m.body)}</div>
          ${
            hasMeta
              ? `<details class="msg-meta-details"><summary>meta (${Object.keys(m.meta).length} 项)</summary><pre>${escapeHtml(
                  JSON.stringify(m.meta, null, 2)
                )}</pre></details>`
              : ""
          }
        `;
        frag.appendChild(li);
      }
      el.messageTimeline.innerHTML = "";
      el.messageTimeline.appendChild(frag);
    }

    if (state.stickToBottom || wasNearBottom) {
      el.timelineWrap.scrollTop = el.timelineWrap.scrollHeight;
      el.jumpBottomBtn.hidden = true;
    } else if (hadNewMessage) {
      el.jumpBottomBtn.hidden = false;
    }
    state.lastRenderedSeq = d.latest_seq || 0;
  }

  async function selectRoom(roomName, switchMobile = false) {
    const changed = state.selectedRoom !== roomName;
    state.selectedRoom = roomName;
    if (changed) {
      state.stickToBottom = true;
      state.lastRenderedSeq = 0;
      el.closeConfirmBar.hidden = true;
    }
    if (switchMobile) {
      el.appShell.setAttribute("data-mobile-view", "detail");
    }
    renderOverview();
    try {
      state.roomDetail = await apiJson(`/api/room?name=${encodeURIComponent(roomName)}&limit=200`);
      renderRoomDetail();
    } catch (err) {
      el.roomStage.hidden = false;
      el.emptyStage.hidden = true;
      el.messageTimeline.innerHTML = `<li class="state-box" data-error="true">加载房间失败：${escapeHtml(
        err.message
      )}</li>`;
    }
  }

  async function fetchOverviewAndActiveRoom() {
    try {
      const ov = await apiJson("/api/overview?status=all");
      state.overview = ov;
      if (!state.selectedRoom && ov.rooms && ov.rooms.length) {
        const firstOpen = ov.rooms.find((r) => r.status === "open") || ov.rooms[0];
        state.selectedRoom = firstOpen.room;
      }
      renderOverview();
      if (state.selectedRoom) {
        state.roomDetail = await apiJson(
          `/api/room?name=${encodeURIComponent(state.selectedRoom)}&limit=200`
        );
        renderRoomDetail();
      } else {
        renderRoomDetail();
      }
    } catch (err) {
      el.roomList.innerHTML = `<div class="state-box" data-error="true">无法连接 Bridge API：${escapeHtml(
        err.message
      )}</div>`;
      setSseState("offline", "连接失败");
    }
  }

  function scheduleRefresh() {
    if (state.refreshTimer) return;
    state.refreshTimer = window.setTimeout(async () => {
      state.refreshTimer = null;
      await fetchOverviewAndActiveRoom();
    }, 120);
  }

  function connectSse() {
    if (state.sse) {
      state.sse.close();
      state.sse = null;
    }
    if (state.sseRetryTimer) {
      clearTimeout(state.sseRetryTimer);
      state.sseRetryTimer = null;
    }
    setSseState("connecting", "连接中");

    const es = new EventSource("/api/events");
    state.sse = es;

    es.addEventListener("ready", () => {
      setSseState("live", "实时同步");
    });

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
        fetchOverviewAndActiveRoom();
      }, 3000);
    };
  }

  function setComposerFeedback(text, kind = "") {
    el.composerFeedback.textContent = text;
    if (kind) el.composerFeedback.setAttribute("data-state", kind);
    else el.composerFeedback.removeAttribute("data-state");
  }

  async function handleSend(ev) {
    ev.preventDefault();
    if (!state.selectedRoom) return;
    const body = el.composerBody.value.trim();
    if (!body) {
      setComposerFeedback("请输入要发送的消息内容", "error");
      el.composerBody.focus();
      return;
    }
    el.composerSendBtn.disabled = true;
    setComposerFeedback("正在发送…");
    try {
      const res = await apiJson("/api/room/messages", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Bridge-UI": "1",
        },
        body: JSON.stringify({
          room: state.selectedRoom,
          sender: el.composerSender.value,
          kind: el.composerKind.value,
          body,
        }),
      });
      el.composerBody.value = "";
      state.stickToBottom = true;
      const woken =
        res.waiting_peers && res.waiting_peers.length
          ? `已发送 #${res.seq}，已唤醒：${res.waiting_peers.join(", ")}`
          : `已发送 #${res.seq}`;
      setComposerFeedback(woken, "ok");
      await fetchOverviewAndActiveRoom();
    } catch (err) {
      setComposerFeedback(`发送失败：${err.message}`, "error");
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
        headers: {
          "Content-Type": "application/json",
          "X-Bridge-UI": "1",
        },
        body: JSON.stringify({
          room: state.selectedRoom,
          sender: "user",
          summary: el.closeSummaryInput.value.trim(),
        }),
      });
      el.closeSummaryInput.value = "";
      el.closeConfirmBar.hidden = true;
      setComposerFeedback("房间已关闭并通知对端", "ok");
      await fetchOverviewAndActiveRoom();
    } catch (err) {
      setComposerFeedback(`关闭失败：${err.message}`, "error");
    } finally {
      el.confirmCloseBtn.disabled = false;
    }
  }

  function bindEvents() {
    document.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.filter = btn.dataset.filter || "all";
        document.querySelectorAll(".seg-btn").forEach((b) => {
          b.setAttribute("aria-selected", String(b === btn));
        });
        renderOverview();
      });
    });

    el.roomSearch.addEventListener("input", () => {
      state.search = el.roomSearch.value;
      renderOverview();
    });

    el.refreshBtn.addEventListener("click", () => {
      fetchOverviewAndActiveRoom();
    });

    el.retryConnectBtn.addEventListener("click", () => {
      connectSse();
      fetchOverviewAndActiveRoom();
    });

    el.themeToggleBtn.addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") || "dark";
      applyTheme(cur === "dark" ? "light" : "dark", true);
    });

    el.mobileBackBtn.addEventListener("click", () => {
      el.appShell.setAttribute("data-mobile-view", "list");
    });

    el.toggleCloseBtn.addEventListener("click", () => {
      el.closeConfirmBar.hidden = !el.closeConfirmBar.hidden;
      if (!el.closeConfirmBar.hidden) el.closeSummaryInput.focus();
    });

    el.cancelCloseBtn.addEventListener("click", () => {
      el.closeConfirmBar.hidden = true;
    });

    el.closeConfirmBar.addEventListener("submit", handleCloseRoom);
    el.composerForm.addEventListener("submit", handleSend);

    el.composerBody.addEventListener("keydown", (ev) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter") {
        handleSend(ev);
      }
    });

    el.timelineWrap.addEventListener("scroll", () => {
      const dist =
        el.timelineWrap.scrollHeight - el.timelineWrap.scrollTop - el.timelineWrap.clientHeight;
      state.stickToBottom = dist < 80;
      if (state.stickToBottom) {
        el.jumpBottomBtn.hidden = true;
      }
    });

    el.jumpBottomBtn.addEventListener("click", () => {
      state.stickToBottom = true;
      el.timelineWrap.scrollTop = el.timelineWrap.scrollHeight;
      el.jumpBottomBtn.hidden = true;
    });

    document.addEventListener("keydown", (ev) => {
      if (
        ev.key === "/" &&
        document.activeElement?.tagName !== "INPUT" &&
        document.activeElement?.tagName !== "TEXTAREA"
      ) {
        ev.preventDefault();
        el.roomSearch.focus();
      } else if (ev.key === "Escape") {
        if (!el.closeConfirmBar.hidden) {
          el.closeConfirmBar.hidden = true;
        } else if (document.activeElement === el.roomSearch && el.roomSearch.value) {
          el.roomSearch.value = "";
          state.search = "";
          renderOverview();
        }
      }
    });

    // Periodic 15s relative-timestamp & heartbeat freshness refresh even when no new message arrives
    window.setInterval(() => {
      if (!document.hidden) {
        fetchOverviewAndActiveRoom();
      }
    }, 15000);
  }

  initTheme();
  bindEvents();
  fetchOverviewAndActiveRoom();
  connectSse();
})();
