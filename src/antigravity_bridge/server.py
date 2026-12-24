"""Cross-machine Antigravity Agent Bridge (Streamable HTTP MCP server)."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence
from urllib.parse import urlparse

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from antigravity_bridge.router import QuotaProvider
from antigravity_bridge.store import BridgeStore


DEFAULT_ALLOWED_NETWORKS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("100.64.0.0/10"),  # Tailscale IPv4 CGNAT range
    ipaddress.ip_network("fd7a:115c:a1e0::/48"),  # Tailscale IPv6 ULA range
)


def parse_allowed_networks(raw: str | None) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    if not raw or not raw.strip():
        return DEFAULT_ALLOWED_NETWORKS
    nets = []
    for item in raw.split(","):
        cleaned = item.strip()
        if cleaned:
            nets.append(ipaddress.ip_network(cleaned, strict=False))
    return tuple(nets) if nets else DEFAULT_ALLOWED_NETWORKS


def is_allowed_client_ip(
    host: str | None,
    allowed_networks: Sequence[ipaddress.IPv4Network | ipaddress.IPv6Network] = DEFAULT_ALLOWED_NETWORKS,
) -> bool:
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return any(ip in net for net in allowed_networks)


def detect_default_allowed_hosts() -> list[str]:
    hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    hostname = socket.gethostname().strip()
    if hostname:
        hosts.append(f"{hostname}:*")
    ts_bin = shutil.which("tailscale")
    if ts_bin:
        try:
            res = subprocess.run(
                [ts_bin, "ip", "-4"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            for line in res.stdout.splitlines():
                ip_str = line.strip()
                if ip_str:
                    hosts.append(f"{ip_str}:*")
        except OSError:
            pass
    # Deduplicate preserving order
    return list(dict.fromkeys(hosts))


def _parse_host_header(raw: str | None) -> tuple[str, str | None] | None:
    """Parse an HTTP Host header into normalized (host, port_or_none), rejecting malformed input."""
    if not raw:
        return None
    text = raw.strip()
    if not text or any(ch.isspace() or ch in "/@\\" for ch in text):
        return None
    if text.startswith("["):
        end = text.find("]")
        if end <= 1:
            return None
        host = text[1:end].lower()
        rest = text[end + 1 :]
        if not rest:
            return host, None
        if rest.startswith(":") and rest[1:].isdigit():
            return host, rest[1:]
        return None
    if text.count(":") == 1:
        host, port = text.rsplit(":", 1)
        if not host or not port.isdigit():
            return None
        return host.lower(), port
    if ":" in text:
        return None
    return text.lower(), None


def _matches_allowed_host_pattern(host: str, port: str | None, pattern: str) -> bool:
    pat = pattern.strip().lower()
    if not pat:
        return False
    if pat == "*":
        return True
    if pat.startswith("["):
        end = pat.find("]")
        if end <= 1:
            return False
        pat_host = pat[1:end]
        rest = pat[end + 1 :]
        if not rest or rest == ":*":
            return host == pat_host
        if rest.startswith(":"):
            return host == pat_host and port == rest[1:]
        return False
    if pat.endswith(":*"):
        return host == pat[:-2]
    if ":" in pat:
        pat_host, pat_port = pat.rsplit(":", 1)
        return host == pat_host and port == pat_port
    return host == pat


def is_allowed_host_header(
    host_header: str | None,
    allowed_hosts: Sequence[str],
    allowed_networks: Sequence[ipaddress.IPv4Network | ipaddress.IPv6Network] = DEFAULT_ALLOWED_NETWORKS,
) -> bool:
    """CIDR-aware DNS-rebinding Host validation.

    Allows explicit host patterns (e.g. ``localhost:*``, ``myhost:*``) AND any numeric IP
    literal belonging to ``allowed_networks`` (such as Tailscale ``100.64.0.0/10``) dynamically,
    so a Tailscale interface starting or changing IP after server boot never causes HTTP 421.
    """
    if any(p.strip() == "*" for p in allowed_hosts):
        return True
    parsed = _parse_host_header(host_header)
    if parsed is None:
        return False
    host, port = parsed
    if any(_matches_allowed_host_pattern(host, port, pat) for pat in allowed_hosts):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return any(ip in net for net in allowed_networks)


_TAILSCALE_V4_NET = ipaddress.ip_network("100.64.0.0/10")
_TAILSCALE_V6_NET = ipaddress.ip_network("fd7a:115c:a1e0::/48")
_IP_ADDR_RE = re.compile(r"\binet6?\s+([0-9a-fA-F:.]+)/\d+")


def probe_host_network() -> dict[str, Any]:
    """Check whether Tailscale is installed on this host and currently holds a Tailscale IP."""
    ts_bin = shutil.which("tailscale")
    now_iso = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    if not ts_bin:
        return {
            "tailscale_installed": False,
            "tailscale_online": False,
            "checked_at": now_iso,
        }

    online = False
    ip_bin = shutil.which("ip")
    if ip_bin:
        try:
            res = subprocess.run(
                [ip_bin, "-o", "addr", "show"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            for match in _IP_ADDR_RE.finditer(res.stdout):
                try:
                    addr = ipaddress.ip_address(match.group(1))
                except ValueError:
                    continue
                if addr in _TAILSCALE_V4_NET or addr in _TAILSCALE_V6_NET:
                    online = True
                    break
        except OSError:
            pass

    if not online:
        try:
            res = subprocess.run(
                [ts_bin, "ip", "-4"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            for line in res.stdout.splitlines():
                token = line.strip()
                if not token:
                    continue
                try:
                    if ipaddress.ip_address(token) in _TAILSCALE_V4_NET:
                        online = True
                        break
                except ValueError:
                    continue
        except OSError:
            pass

    return {
        "tailscale_installed": True,
        "tailscale_online": online,
        "checked_at": now_iso,
    }


class HostNetworkMonitor:
    """Thread-safe cached host network monitor (avoids blocking HTTP handlers)."""

    def __init__(
        self,
        probe: Callable[[], dict[str, Any]] = probe_host_network,
        ttl_sec: float = 20.0,
    ) -> None:
        self._probe = probe
        self._ttl_sec = max(2.0, float(ttl_sec))
        self._lock = threading.Lock()
        self._cached: dict[str, Any] | None = None
        self._updated_mono: float = 0.0

    def get_status(self, *, force: bool = False) -> dict[str, Any]:
        now_mono = time.monotonic()
        with self._lock:
            if not force and self._cached is not None and (now_mono - self._updated_mono) < self._ttl_sec:
                return dict(self._cached)
        fresh = self._probe()
        with self._lock:
            self._cached = dict(fresh)
            self._updated_mono = time.monotonic()
            return dict(self._cached)


class ClientIpAllowlistMiddleware:
    """Reject requests from disallowed IPs (403) or foreign DNS-rebinding Host headers (421)."""

    def __init__(
        self,
        app: ASGIApp,
        allowed_networks: Sequence[ipaddress.IPv4Network | ipaddress.IPv6Network] = DEFAULT_ALLOWED_NETWORKS,
        allowed_hosts: Sequence[str] | None = None,
    ) -> None:
        self.app = app
        self.allowed_networks = tuple(allowed_networks)
        self.allowed_hosts = tuple(allowed_hosts) if allowed_hosts is not None else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in {"http", "websocket"}:
            client = scope.get("client")
            client_host = client[0] if client else None
            if not is_allowed_client_ip(client_host, self.allowed_networks):
                response = JSONResponse(
                    {"error": "forbidden", "detail": "client IP not in allowlist"},
                    status_code=403,
                )
                await response(scope, receive, send)
                return
            if self.allowed_hosts is not None:
                host_header: str | None = None
                for k, v in scope.get("headers") or ():
                    if k.lower() == b"host":
                        host_header = v.decode("latin-1", errors="ignore")
                        break
                if not is_allowed_host_header(host_header, self.allowed_hosts, self.allowed_networks):
                    response = JSONResponse(
                        {"error": "misdirected_request", "detail": "invalid Host header"},
                        status_code=421,
                    )
                    await response(scope, receive, send)
                    return
        await self.app(scope, receive, send)


BRIDGE_INSTRUCTIONS = """
Cross-machine Agent Bridge connecting concurrent Linux, Windows, and macOS AI coding sessions.

Auto-Discovery & Room Pairing (Do NOT ask the user to manually copy/paste or invent room IDs):
1. Before creating a room, call `bridge_list_rooms(status="open")` to see all active cross-OS tasks (`repo`, `branch`, `task`, active `peers`, and `latest_seq`).
2. If an open room already matches your current repo/branch/task, join it directly.
3. Otherwise derive a deterministic room name from your git context: `<repo>:<branch>` (or `<folder>:<short-task-slug>` if not in a git repo).
4. Always pass `repo`, `branch`, and `task` on your first post/wait so the other OS can immediately recognize what you are working on.
5. Use `sender="linux"` on Linux, `sender="win"` on Windows, `sender="mac"` on macOS (add a short suffix like `linux-build` only if multiple agents on the same OS share one room).
6. For short waits (<2 min), use `bridge_send_and_wait` or `bridge_wait`. For longer or always-on listening (zero tokens, no 8-minute cap), launch `bridge_watch.mjs` as a background command (`node ~/.local/share/antigravity-bridge/bridge_watch.mjs --room <room> --me <sender> --after <seq>`, or `--any-room --me <sender>` for an on-duty listener) and end your turn to sleep; re-arm `bridge_watch.mjs` with the latest `seq` after each reply unless the user explicitly asks to stop listening.
7. Check `waiting_peers`, `global_watchers`, and `other_peers` returned by `bridge_post` and `bridge_list_rooms` to see immediately whether the peer is live-waiting (`live_waiting: true`) or idle.
8. When both sides have confirmed completion with no pending follow-up action, the confirming side MUST call `bridge_close_room` instead of posting a trailing `reply` ("got it / all pass") and waiting forever in that room; use `--any-room` for standing readiness on future tasks.
9. Before driving real physical desktop mouse/keyboard/window focus on Windows or Linux, ALWAYS acquire an atomic FIFO lease lock (`bridge_lock_acquire(resource="win-desktop"|"linux-desktop", holder=<sender>, room=<room>, task=<short>, ttl_sec=600, wait_sec=120)`) instead of manually negotiating queue numbers in chat, renew if needed, and call `bridge_lock_release` immediately after freeing the desktop so the next queued agent wakes up automatically.
10. When joining a long room (>20 messages), use `bridge_read(room, tail=10)` to inspect recent turns without flooding context; in multi-agent rooms, address peers with `@peer` (or `to=["peer"]`) and optionally wait with `only_for_me=True`.
""".strip()


def _quiet_stateless_mcp_logs() -> None:
    """Suppress per-request 'Terminating session: None' info spam in stateless HTTP mode."""
    for logger_name in (
        "mcp.server.streamable_http",
        "mcp.server.streamable_http_manager",
        "mcp.server.lowlevel.server",
    ):
        logging.getLogger(logger_name).setLevel(logging.WARNING)


def build_app(
    db_path: str | Path,
    token: str,
    allowed_hosts: list[str] | None = None,
    allowed_networks: Sequence[ipaddress.IPv4Network | ipaddress.IPv6Network] = DEFAULT_ALLOWED_NETWORKS,
    quota_provider: QuotaProvider | None = None,
    host_network_probe: Callable[[], dict[str, Any]] | None = None,
) -> tuple[ASGIApp, BridgeStore]:
    if not token or len(token.strip()) < 16:
        raise ValueError("BRIDGE_TOKEN must be at least 16 characters")

    _quiet_stateless_mcp_logs()
    store = BridgeStore(db_path)
    quotas = quota_provider if quota_provider is not None else QuotaProvider.from_env()
    net_monitor = HostNetworkMonitor(probe=host_network_probe or probe_host_network)
    def current_snapshot(*, force: bool = False, wait_if_empty: bool = False) -> dict[str, Any]:
        watchers = store.get_global_watchers() if quotas.readiness_path else []
        return quotas.get_snapshot(force=force, wait_if_empty=wait_if_empty, watchers=watchers)

    if quotas.configured:
        # Warm cache asynchronously on startup so the first UI load is instant.
        current_snapshot(force=True, wait_if_empty=False)
    mcp = MCPServer(
        name="agent-bridge",
        title="Antigravity Cross-Machine Agent Bridge",
        instructions=BRIDGE_INSTRUCTIONS,
    )

    @mcp.tool(
        name="bridge_list_rooms",
        description=(
            "List bridge rooms with repo, branch, task description, active peers (and whether each peer "
            "is active/waiting/done), latest_seq, and last message preview. Use this first to auto-discover "
            "which concurrent task belongs to which room. Optional filters: status ('open'|'closed'|'all'), "
            "repo, branch."
        ),
    )
    async def bridge_list_rooms(
        status: str = "open",
        repo: str | None = None,
        branch: str | None = None,
    ) -> dict[str, Any]:
        rooms = store.list_rooms(status=status, repo=repo, branch=branch)
        return {
            "status_filter": status,
            "global_watchers": store.get_global_watchers(),
            "rooms": rooms,
        }

    @mcp.tool(
        name="bridge_post",
        description=(
            "Post a message to a task room (auto-creates room if needed), update room/peer context "
            "(repo, branch, task, cwd), and immediately wake any peer waiting in that room. "
            "kind is one of: msg, ask, reply, result, handoff, blocker, done. "
            "Optional `to` (list of peer ids or single id) or leading `@peer` mentions tag recipients."
        ),
    )
    async def bridge_post(
        room: str,
        sender: str,
        body: str,
        kind: str = "msg",
        meta: dict[str, Any] | None = None,
        description: str | None = None,
        repo: str | None = None,
        branch: str | None = None,
        task: str | None = None,
        cwd: str | None = None,
        to: list[str] | str | None = None,
    ) -> dict[str, Any]:
        return await store.post_message(
            room=room,
            sender=sender,
            body=body,
            kind=kind,
            meta=meta,
            description=description,
            repo=repo,
            branch=branch,
            task=task,
            cwd=cwd,
            to=to,
        )

    @mcp.tool(
        name="bridge_read",
        description=(
            "Non-blocking read of messages and active peer states in a room with seq > after_seq. "
            "Pass `tail=10` to fetch only the latest N messages in long rooms without flooding context, "
            "`max_body_chars` to cap huge logs, `exclude_sender` to skip your own messages, or `for_peer` "
            "to filter targeted @mention traffic."
        ),
    )
    async def bridge_read(
        room: str,
        after_seq: int = 0,
        limit: int = 50,
        exclude_sender: str | None = None,
        tail: int | None = None,
        max_body_chars: int | None = None,
        for_peer: str | None = None,
    ) -> dict[str, Any]:
        return store.read_messages(
            room=room,
            after_seq=after_seq,
            limit=limit,
            exclude_sender=exclude_sender,
            tail=tail,
            max_body_chars=max_body_chars,
            for_peer=for_peer,
        )

    @mcp.tool(
        name="bridge_wait",
        description=(
            "Register yourself as waiting in `room` (with optional repo/branch/task/cwd context) and "
            "long-poll for new peer messages with seq > after_seq (excluding `me` by default). "
            "Set `only_for_me=True` in multi-agent rooms to ignore messages addressed only to other @peers. "
            "Returns immediately if unread messages exist, wakes immediately when peer posts, "
            "or returns status='timeout' after timeout_sec (1..240, default 90)."
        ),
    )
    async def bridge_wait(
        room: str,
        me: str,
        after_seq: int = 0,
        timeout_sec: int = 90,
        include_self: bool = False,
        repo: str | None = None,
        branch: str | None = None,
        task: str | None = None,
        cwd: str | None = None,
        only_for_me: bool = False,
        max_body_chars: int | None = None,
    ) -> dict[str, Any]:
        return await store.wait_for_messages(
            room=room,
            me=me,
            after_seq=after_seq,
            timeout_sec=timeout_sec,
            include_self=include_self,
            repo=repo,
            branch=branch,
            task=task,
            cwd=cwd,
            only_for_me=only_for_me,
            max_body_chars=max_body_chars,
        )

    @mcp.tool(
        name="bridge_send_and_wait",
        description=(
            "Post a message to `room` as `sender` (with optional repo/branch/task/cwd context) and "
            "immediately block until a peer replies (seq > sent_seq). Ideal for turn-by-turn "
            "cross-OS collaboration."
        ),
    )
    async def bridge_send_and_wait(
        room: str,
        sender: str,
        body: str,
        kind: str = "ask",
        timeout_sec: int = 90,
        meta: dict[str, Any] | None = None,
        description: str | None = None,
        repo: str | None = None,
        branch: str | None = None,
        task: str | None = None,
        cwd: str | None = None,
    ) -> dict[str, Any]:
        return await store.send_and_wait(
            room=room,
            sender=sender,
            body=body,
            kind=kind,
            timeout_sec=timeout_sec,
            meta=meta,
            description=description,
            repo=repo,
            branch=branch,
            task=task,
            cwd=cwd,
        )

    @mcp.tool(
        name="bridge_wait_any",
        description=(
            "Long-poll wait across ALL rooms for any new peer message with global id > after_id "
            "(pass after_id=-1 to start watching from now without replaying history). Ideal for "
            "an always-on duty listener that wakes up whenever the remote peer opens or posts to any room."
        ),
    )
    async def bridge_wait_any(
        me: str,
        after_id: int = -1,
        timeout_sec: int = 60,
        include_self: bool = False,
    ) -> dict[str, Any]:
        return await store.wait_any_room(
            me=me,
            after_id=after_id,
            timeout_sec=timeout_sec,
            include_self=include_self,
        )

    @mcp.tool(
        name="bridge_close_room",
        description=(
            "Mark a room as closed with a summary and post a kind='done' notice to wake up "
            "any peer currently waiting in that room."
        ),
    )
    async def bridge_close_room(
        room: str,
        sender: str = "system",
        summary: str = "",
    ) -> dict[str, Any]:
        return await store.close_room(room=room, sender=sender, summary=summary)

    @mcp.tool(
        name="bridge_quota_status",
        description=(
            "Return strictly sanitized remaining quota percentages (5h / weekly), reset countdowns, "
            "and available account counts for Codex, Antigravity, and Claude (if a local quota provider "
            "is configured via BRIDGE_AI_HUB_PATH or BRIDGE_QUOTA_JSON)."
        ),
    )
    async def bridge_quota_status(refresh: bool = False) -> dict[str, Any]:
        return current_snapshot(force=refresh, wait_if_empty=True)

    @mcp.tool(
        name="bridge_recommend_agent",
        description=(
            "Automatically recommend the best agent/CLI (Codex, Antigravity, or Claude) for a task "
            "based on task fitness (backend/refactor/test -> Codex, frontend/ui/browser/orchestrate -> "
            "Antigravity, review/architecture/docs -> Claude), live remaining quota, burn-before-reset urgency, "
            "and per-OS available CLI configuration (BRIDGE_OS_PLATFORMS)."
        ),
    )
    async def bridge_recommend_agent(
        task: str,
        task_type: str = "auto",
        target_os: str = "linux",
    ) -> dict[str, Any]:
        snap = current_snapshot(wait_if_empty=True)
        return quotas.route(
            snap, task=task,
            task_type=task_type,
            target_os=target_os,
        )

    @mcp.tool(
        name="bridge_lock_acquire",
        description=(
            "Atomically acquire an exclusive FIFO lease lock on a shared physical resource "
            "(e.g. 'win-desktop', 'linux-desktop', 'release-publish') before running real mouse/keyboard/GUI "
            "automation. If already held, atomically appends you to the FIFO queue and optionally blocks up "
            "to `wait_sec` (0..240) until promoted. Auto-expires after `ttl_sec` (30..3600, default 600)."
        ),
    )
    async def bridge_lock_acquire(
        resource: str,
        holder: str,
        room: str = "",
        task: str = "",
        ttl_sec: int = 600,
        wait_sec: int = 0,
    ) -> dict[str, Any]:
        return await store.acquire_lock(
            resource=resource,
            holder=holder,
            room=room,
            task=task,
            ttl_sec=ttl_sec,
            wait_sec=wait_sec,
        )

    @mcp.tool(
        name="bridge_lock_renew",
        description="Extend the lease TTL of a resource lock you currently hold.",
    )
    async def bridge_lock_renew(
        resource: str,
        holder: str,
        ttl_sec: int = 600,
        task: str | None = None,
    ) -> dict[str, Any]:
        return await store.renew_lock(
            resource=resource,
            holder=holder,
            ttl_sec=ttl_sec,
            task=task,
        )

    @mcp.tool(
        name="bridge_lock_release",
        description=(
            "Release an exclusive resource lock (immediately promoting and waking the next FIFO queued waiter), "
            "or remove yourself from the FIFO queue if waiting. Pass force=True only for emergency recovery."
        ),
    )
    async def bridge_lock_release(
        resource: str,
        holder: str = "",
        force: bool = False,
        clear_queue: bool = False,
        summary: str = "",
    ) -> dict[str, Any]:
        return await store.release_lock(
            resource=resource,
            holder=holder or None,
            force=force,
            clear_queue=clear_queue,
            summary=summary,
        )

    @mcp.tool(
        name="bridge_lock_status",
        description=(
            "Inspect all active exclusive resource locks, remaining lease TTLs, and FIFO wait queues "
            "(optionally filtered to a single `resource` such as 'win-desktop' or 'linux-desktop')."
        ),
    )
    async def bridge_lock_status(resource: str | None = None) -> dict[str, Any]:
        locks = store.list_locks(resource=resource)
        return {"resource_filter": resource, "locks": locks}

    @mcp.custom_route("/health", methods=["GET"])
    async def health_check(_request: Request) -> JSONResponse:
        open_rooms = store.list_rooms(status="open")
        locks = store.list_locks()
        return JSONResponse(
            {
                "ok": True,
                "service": "antigravity-agent-bridge",
                "open_rooms": len(open_rooms),
                "active_locks": len(locks),
                "host_network": net_monitor.get_status(),
            }
        )

    static_dir = Path(__file__).resolve().parent / "static"

    def _check_ui_write_csrf(request: Request) -> JSONResponse | None:
        if request.headers.get("x-bridge-ui") != "1":
            return JSONResponse({"error": "missing X-Bridge-UI header"}, status_code=403)
        origin = request.headers.get("origin")
        host = request.headers.get("host")
        if origin and host:
            parsed = urlparse(origin)
            if parsed.netloc and parsed.netloc.lower() != host.lower():
                return JSONResponse({"error": "cross-origin write forbidden"}, status_code=403)
        return None

    @mcp.custom_route("/", methods=["GET"])
    async def root_redirect(_request: Request) -> RedirectResponse:
        return RedirectResponse(url="/ui/", status_code=302)

    @mcp.custom_route("/ui", methods=["GET"])
    async def ui_redirect(_request: Request) -> RedirectResponse:
        return RedirectResponse(url="/ui/", status_code=302)

    @mcp.custom_route("/ui/", methods=["GET"])
    async def ui_index(_request: Request):
        index_path = static_dir / "index.html"
        if not index_path.is_file():
            return JSONResponse({"error": "UI assets not installed"}, status_code=404)
        return FileResponse(index_path, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-cache"})

    @mcp.custom_route("/ui/app.css", methods=["GET"])
    async def ui_css(_request: Request):
        css_path = static_dir / "app.css"
        if not css_path.is_file():
            return JSONResponse({"error": "app.css not found"}, status_code=404)
        return FileResponse(css_path, media_type="text/css; charset=utf-8", headers={"Cache-Control": "no-cache"})

    @mcp.custom_route("/ui/app.js", methods=["GET"])
    async def ui_js(_request: Request):
        js_path = static_dir / "app.js"
        if not js_path.is_file():
            return JSONResponse({"error": "app.js not found"}, status_code=404)
        return FileResponse(
            js_path,
            media_type="application/javascript; charset=utf-8",
            headers={"Cache-Control": "no-cache"},
        )

    @mcp.custom_route("/api/overview", methods=["GET"])
    async def api_overview(request: Request) -> JSONResponse:
        status = request.query_params.get("status", "all")
        try:
            data = store.get_dashboard_overview(status=status)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        data["host_network"] = net_monitor.get_status()
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    @mcp.custom_route("/api/room", methods=["GET"])
    async def api_room_detail(request: Request) -> JSONResponse:
        room = request.query_params.get("name", "").strip()
        if not room:
            return JSONResponse({"error": "query parameter 'name' is required"}, status_code=400)
        limit_raw = request.query_params.get("limit", "200")
        try:
            limit = int(limit_raw)
            data = store.get_room_detail(room=room, limit=limit)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    @mcp.custom_route("/api/room/messages", methods=["POST"])
    async def api_room_post(request: Request) -> JSONResponse:
        if err := _check_ui_write_csrf(request):
            return err
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"error": "invalid JSON body"}, status_code=400)
        room = str(payload.get("room") or "").strip()
        sender = str(payload.get("sender") or "user").strip() or "user"
        body = str(payload.get("body") or "").strip()
        kind = str(payload.get("kind") or "msg").strip() or "msg"
        try:
            res = await store.post_message(room=room, sender=sender, body=body, kind=kind)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return JSONResponse(res)

    @mcp.custom_route("/api/room/close", methods=["POST"])
    async def api_room_close(request: Request) -> JSONResponse:
        if err := _check_ui_write_csrf(request):
            return err
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"error": "invalid JSON body"}, status_code=400)
        room = str(payload.get("room") or "").strip()
        sender = str(payload.get("sender") or "user").strip() or "user"
        summary = str(payload.get("summary") or "").strip()
        try:
            res = await store.close_room(room=room, sender=sender, summary=summary)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return JSONResponse(res)

    @mcp.custom_route("/api/locks", methods=["GET"])
    async def api_locks(request: Request) -> JSONResponse:
        resource = request.query_params.get("resource", "").strip() or None
        try:
            locks = store.list_locks(resource=resource)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return JSONResponse({"locks": locks}, headers={"Cache-Control": "no-store"})

    @mcp.custom_route("/api/lock/release", methods=["POST"])
    async def api_lock_release(request: Request) -> JSONResponse:
        if err := _check_ui_write_csrf(request):
            return err
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"error": "invalid JSON body"}, status_code=400)
        resource = str(payload.get("resource") or "").strip()
        holder = str(payload.get("holder") or "").strip() or None
        force = bool(payload.get("force", True))
        clear_queue = bool(payload.get("clear_queue", False))
        summary = str(payload.get("summary") or "").strip()
        try:
            res = await store.release_lock(
                resource=resource,
                holder=holder,
                force=force,
                clear_queue=clear_queue,
                summary=summary,
            )
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return JSONResponse(res)

    @mcp.custom_route("/api/quota", methods=["GET"])
    async def api_quota(request: Request) -> JSONResponse:
        force = request.query_params.get("refresh") in {"1", "true", "yes"}
        return JSONResponse(current_snapshot(force=force, wait_if_empty=False), headers={"Cache-Control": "no-store"})

    @mcp.custom_route("/api/dispatch/recommend", methods=["POST"])
    async def api_dispatch_recommend(request: Request) -> JSONResponse:
        if err := _check_ui_write_csrf(request):
            return err
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"error": "invalid JSON body"}, status_code=400)
        task = str(payload.get("task") or "").strip()
        if not task:
            return JSONResponse({"error": "task description is required"}, status_code=400)
        task_type = str(payload.get("task_type") or "auto").strip()
        target_os = str(payload.get("target_os", "linux")).strip()
        snap = current_snapshot(wait_if_empty=False)
        rec = quotas.route(
            snap, task=task,
            task_type=task_type,
            target_os=target_os,
        )
        return JSONResponse(rec, headers={"Cache-Control": "no-store"})

    @mcp.custom_route("/api/dispatch/send", methods=["POST"])
    async def api_dispatch_send(request: Request) -> JSONResponse:
        if err := _check_ui_write_csrf(request):
            return err
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"error": "invalid JSON body"}, status_code=400)
        task = str(payload.get("task") or "").strip()
        room = str(payload.get("room") or "").strip()
        if not task or not room:
            return JSONResponse({"error": "room and task are required"}, status_code=400)
        task_type = str(payload.get("task_type") or "auto").strip()
        target_os = str(payload.get("target_os", "linux")).strip()
        snap = current_snapshot(wait_if_empty=False)
        rec = quotas.route(
            snap, task=task,
            task_type=task_type,
            target_os=target_os,
        )
        if ((payload.get("expected_sender") and rec["recommended_sender"] != payload["expected_sender"])
                or (payload.get("expected_kind") and rec.get("recipient_kind") != payload["expected_kind"])):
            return JSONResponse({"error": "接收端状态已变，请重新推荐"}, status_code=409)
        if not rec["eligible"]:
            return JSONResponse(
                {"error": rec["reason"], "routing": rec},
                status_code=409,
                headers={"Cache-Control": "no-store"},
            )
        body = (
            f"[智能派单 → `{rec['recommended_sender']}` | {rec['task_type_label']}]\n"
            f"任务：{task}\n"
            f"路由依据：{rec['reason']}（评分 {rec['score']:.2f}，模式 `{rec['execution_mode']}`）"
        )
        try:
            res = await store.post_message(
                room=room,
                sender="dispatcher",
                body=body,
                kind="handoff",
                task=task[:120],
                meta={
                    "mentions": [rec["recommended_sender"]],
                    "routing": {
                        "platform": rec["recommended_platform"],
                        "sender": rec["recommended_sender"],
                        "task_type": rec["task_type"],
                        "execution_mode": rec["execution_mode"],
                        "score": rec["score"],
                        "reason": rec["reason"],
                    },
                },
            )
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return JSONResponse({**res, "routing": rec}, headers={"Cache-Control": "no-store"})

    @mcp.custom_route("/api/events", methods=["GET"])
    async def api_events(request: Request) -> StreamingResponse:
        async def event_stream():
            version = store.get_event_version()
            yield f"event: ready\ndata: {json.dumps({'version': version})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    new_ver = await store.wait_for_change(version, timeout_sec=15.0)
                except asyncio.CancelledError:
                    break
                if new_ver > version:
                    version = new_ver
                    yield f"event: update\ndata: {json.dumps({'version': version})}\n\n"
                else:
                    yield ": keepalive\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    hosts = allowed_hosts if allowed_hosts is not None else detect_default_allowed_hosts()
    # DNS-rebinding protection is enforced dynamically by ClientIpAllowlistMiddleware so
    # Tailscale IPs (100.64.0.0/10, fd7a:115c:a1e0::/48) that appear after boot never hit 421.
    security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    starlette_app = mcp.streamable_http_app(
        streamable_http_path=f"/mcp/{token.strip()}",
        json_response=True,
        stateless_http=True,
        transport_security=security,
    )
    wrapped = ClientIpAllowlistMiddleware(
        starlette_app,
        allowed_networks=allowed_networks,
        allowed_hosts=hosts,
    )
    return wrapped, store


def main() -> None:
    base_dir = Path(os.environ.get("BRIDGE_DIR", Path.home() / ".local/share/antigravity-bridge"))
    db_path = Path(os.environ.get("BRIDGE_DB", base_dir / "bridge.db"))
    token = os.environ.get("BRIDGE_TOKEN", "").strip()
    if not token:
        raise SystemExit("BRIDGE_TOKEN environment variable is required")
    host = os.environ.get("BRIDGE_HOST", "0.0.0.0")
    port = int(os.environ.get("BRIDGE_PORT", "28765"))
    extra_hosts = [
        h.strip()
        for h in os.environ.get("BRIDGE_ALLOWED_HOSTS", "").split(",")
        if h.strip()
    ]
    allowed_hosts = list(dict.fromkeys([*detect_default_allowed_hosts(), *extra_hosts]))
    allowed_networks = parse_allowed_networks(os.environ.get("BRIDGE_ALLOWED_NETWORKS"))
    app, store = build_app(
        db_path=db_path,
        token=token,
        allowed_hosts=allowed_hosts,
        allowed_networks=allowed_networks,
    )
    try:
        uvicorn.run(
            app,
            host=host,
            port=port,
            log_level="info",
            access_log=False,
            timeout_graceful_shutdown=3,
        )
    finally:
        store.close()


if __name__ == "__main__":
    main()
