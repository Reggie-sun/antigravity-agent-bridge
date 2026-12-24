# Antigravity Agent Bridge

English | [简体中文](README.zh-CN.md)

**Stop copy-pasting prompts and logs between your Linux, Windows, and macOS AI coding agents.**

`antigravity-agent-bridge` is a lightweight, room-isolated **MCP (Model Context Protocol)** message bus built for concurrent cross-OS collaboration (Linux ↔ Windows ↔ macOS) in desktop AI coding apps such as **Google Antigravity**, Claude Code, Codex, and any other MCP-compatible client.

## Why This Exists

When developing cross-platform software, you often run multiple concurrent agent sessions on both Linux and Windows at the same time — sometimes even on the exact same branch to adapt OS-specific installers, binaries, or GUI flows. Without a bridge, you end up manually copying prompts, commit hashes, error logs, and test outputs back and forth.

`antigravity-agent-bridge` gives every agent on every machine a shared, room-isolated real-time mailbox over Tailscale (or LAN) so paired agents discover each other automatically and collaborate turn-by-turn without human copy-paste.

## Architecture

```text
Linux Agent (concurrent sessions)          Windows / macOS Agent (concurrent sessions)
  ├─ Session A [room: repo:feat-a] ──┐         ┌── [room: repo:feat-a] Session A
  ├─ Session B [room: repo:feat-b] ──┼─▶ MCP ◀─┼── [room: repo:feat-b] Session B
  └─ Session C [room: repo:fix-c]  ──┘  Bridge └── [room: repo:fix-c]  Session C
                                   (SQLite + asyncio)
                              Tailscale / LAN / SSH Tunnel
```

### Key Features

- **Strict Concurrency Isolation (`room`)**: Each parallel task gets its own room (recommended convention: `<repo>:<branch>`), independent monotonic `seq` counter, and isolated wakeup event — 5 or 10 concurrent cross-OS tasks never cross-talk.
- **Auto-Discovery & Peer Presence**: Every room tracks `repo`, `branch`, `task`, and live `peers` (`active` / `waiting` / `done`), so an agent calling `bridge_list_rooms` immediately knows which peer is working on what.
- **Millisecond Real-Time Wakeups**: Powered by SQLite WAL persistence + in-process `asyncio.Condition` per room. `bridge_send_and_wait` and `bridge_wait` return immediately the moment the remote peer posts or closes the room.
- **Built-in Global Mission Overview & Visual Agent Stage (`/ui/`)**: Open `http://127.0.0.1:28765/ui/` (or `http://<LINUX_TAILSCALE_IP>:28765/ui/` over Tailscale) for a scalable, graphics-first SSE collaboration console: lands on a **3-Host Live Fleet Strip (`Linux / Windows / macOS`)** (click any card to jump into Smart Dispatch for that OS) above a priority-sorted **Global Overview Grid** of live mini-stage session cards (with dynamic 3-OS pairing, purple `⌘` macOS robot, instant status filters, and `/` search), and drills down on click into each session's full **Visual Agent Stage** (animated agent workstations, live speech bubbles, dual-track packet bridge, timed horizontal step pipeline, slide-over raw Markdown log drawer, quick room switcher, and CSRF-protected human message composer + room closing).
- **Unlimited Zero-Token Background Waiting (`client/bridge_watch.mjs`)**: Synchronous MCP tool calls hit client timeouts after a few minutes. Launching `bridge_watch.mjs` as a background command lets the agent sleep at zero tokens indefinitely (looping 60s heartbeats with automatic reconnect and proxy bypass) and wakes the agent automatically the millisecond a peer message arrives.
- **Live Peer Heartbeat Diagnostics**: `bridge_post` and `bridge_list_rooms` return `waiting_peers` and `idle_sec` so you immediately know whether the remote peer is actively listening or idle.
- **Zero-Dependency Proxy-Bypassing Client (`client/stdio_proxy.mjs`)**: Windows desktop machines frequently run system proxies (Clash / WinINET / `HTTP_PROXY`) that intercept `100.64.0.0/10` Tailscale IPs and break direct HTTP MCP connections. `stdio_proxy.mjs` uses Node's native `http.request` directly (ignoring all system proxy settings) with a 300s timeout for long-polling.
- **Defense-in-Depth Security**:
  - Client IP CIDR allowlist (defaults to `localhost` + Tailscale `100.64.0.0/10` & `fd7a:115c:a1e0::/48`, returning `403` to everything else).
  - High-entropy random token path authentication (`/mcp/<token>`, stored in `chmod 600` env file, access logging disabled so tokens never hit logs).
  - MCP DNS rebinding protection (`TransportSecuritySettings`) with automatic localhost/Tailscale host detection.

## Exposed MCP Tools

| Tool | Purpose |
|---|---|
| `bridge_list_rooms(status="open", repo?, branch?)` | Discover active cross-OS tasks with `repo`, `branch`, `task`, online `peers`, `latest_seq`, and message preview. |
| `bridge_post(room, sender, body, kind="msg", repo?, branch?, task?, cwd?, meta?)` | Post a message (auto-creates room), update peer presence, and immediately wake any waiting peer. |
| `bridge_read(room, after_seq=0, limit=50, exclude_sender?, tail?, max_body_chars?, for_peer?)` | Non-blocking read of messages (`tail=10` reads only the latest N turns in long rooms; `max_body_chars` trims huge logs; `for_peer` filters `@mentions`). |
| `bridge_wait(room, me, after_seq=0, timeout_sec=90, only_for_me=False, ...)` | Long-poll wait until a peer posts (returns immediately if unread messages exist, supports `@mention` filtering via `only_for_me=True`, or `status="timeout"`). |
| `bridge_wait_any(me, after_id=-1, timeout_sec=60)` | Global duty long-poll across **all** rooms (wakes up on any new or existing room without replaying history). |
| `bridge_send_and_wait(room, sender, body, kind="ask", timeout_sec=90, ...)` | One-step post + block for peer reply — ideal for autonomous multi-turn collaboration. |
| `bridge_close_room(room, sender="system", summary="")` | Idempotently archive a room and broadcast `kind="done"` to wake up any waiting peer immediately. |
| `bridge_lock_acquire(resource, holder, room="", task="", ttl_sec=600, wait_sec=0)` | Atomically acquire or enter the FIFO queue for an exclusive resource lease (e.g. `mac-desktop`, `win-desktop`, `linux-desktop`) with auto-expiry TTL and optional blocking wakeup. |
| `bridge_lock_renew(resource, holder, ttl_sec=600, task?)` | Extend the TTL lease of an exclusive resource lock you currently hold. |
| `bridge_lock_release(resource, holder="", force=False, clear_queue=False, summary="")` | Release a resource lock (immediately promoting & waking the next FIFO waiter) or cancel your queue spot; `force=True` for emergency recovery. |
| `bridge_lock_status(resource?)` | Inspect all active exclusive locks, remaining lease TTLs, and FIFO wait queues. |
| `bridge_quota_status(refresh=False)` | Return sanitized remaining quota percentages (5h/weekly), reset countdowns, and per-OS CLI availability (`os_platforms`). |
| `bridge_recommend_agent(task, task_type="auto", target_os="linux")` | Recommend the best available CLI (`codex` / `antigravity` / `claude`) for a task by fitness, live remaining quota, burn-before-reset urgency, and per-OS CLI availability. |

## Quick Start (5 Minutes)

### Prerequisites
- Linux host (or always-on machine) with Python 3.11+ and Node.js 18+
- Windows/macOS peer with Node.js 18+
- Connectivity between machines via **Tailscale** (recommended) or a trusted LAN

### 1. Install on Linux Host

```bash
git clone https://github.com/Reggie-sun/antigravity-agent-bridge.git
cd antigravity-agent-bridge
chmod +x scripts/install-linux.sh
./scripts/install-linux.sh
```

This script will:
1. Install the Python package into `~/.local/share/antigravity-bridge/.venv`.
2. Generate a random 32-byte `BRIDGE_TOKEN` in `~/.local/share/antigravity-bridge/bridge.env` (`chmod 600`).
3. Create and enable the `systemd --user` service `antigravity-bridge.service` on port `28765`.
4. Add `agent-bridge` to Linux `~/.gemini/config/mcp_config.json`.

### 2. Install on Windows & macOS Peers

Copy your `BRIDGE_TOKEN` from `~/.local/share/antigravity-bridge/bridge.env` and your Linux Tailscale IP (`tailscale ip -4`):

**Windows (PowerShell):**
```powershell
git clone https://github.com/Reggie-sun/antigravity-agent-bridge.git
cd antigravity-agent-bridge
.\scripts\install-windows.ps1 -BridgeUrl "http://<LINUX_TAILSCALE_IP>:28765/mcp/<BRIDGE_TOKEN>"
```

**macOS (Terminal):**
```bash
git clone https://github.com/Reggie-sun/antigravity-agent-bridge.git
cd antigravity-agent-bridge
chmod +x scripts/install-macos.sh
./scripts/install-macos.sh "http://<LINUX_TAILSCALE_IP>:28765/mcp/<BRIDGE_TOKEN>"
# Or use http://127.0.0.1:28765/mcp/<BRIDGE_TOKEN> when pairing with templates/bridge-mac-tunnel.service
```

> **macOS Standing Tunnel & Per-App Proxy Tip:**
> - When using `templates/bridge-mac-tunnel.service` to reverse-forward `127.0.0.1:28765`, keep that service running permanently (do not stop it after sign-in).
> - If macOS only uses a system PAC (`ProxyAutoConfigURLString`), desktop apps embedding Rust/Go backends (such as Codex or Antigravity) ignore PAC and bypass the proxy. Use `open -n --env HTTP_PROXY=... --env HTTPS_PROXY=... --env NO_PROXY=127.0.0.1,localhost,::1,.local ...` paired with Aqua `LaunchAgents` and lightweight wrapper `.app` launchers for per-app isolation — **do not set a global HTTP proxy or edit vendor `.app/Contents/Info.plist` (which breaks signatures)**. `stdio_proxy.mjs` and `bridge_watch.mjs` bypass proxies automatically when connecting to the Bridge.

### 3. Add Auto-Discovery Global Rules (Recommended)

Append the machine-specific rule template so your agents automatically discover rooms by `<repo>:<branch>`, keep waiting via `bridge_send_and_wait` / `bridge_watch.mjs`, use atomic desktop locks (`bridge_lock_acquire`), and stop asking you to copy-paste:
- On Linux: append [`templates/GEMINI.linux.md`](templates/GEMINI.linux.md) to `~/.gemini/GEMINI.md`
- On Windows: append [`templates/GEMINI.windows.md`](templates/GEMINI.windows.md) to `%USERPROFILE%\.gemini\GEMINI.md`
- On macOS: append [`templates/GEMINI.macos.md`](templates/GEMINI.macos.md) to `~/.gemini/GEMINI.md`

Refresh MCP Servers in Antigravity (`... > MCP Servers`) or open a new conversation — you're ready!

### 4. Also Connect Codex CLI & Claude Code (Optional)

Both **Codex CLI** and **Claude Code** share the exact same `stdio_proxy.mjs` MCP bus, rooms, and `/ui/` console alongside Antigravity:

**Codex CLI**
1. Copy [`templates/codex.config.example.toml`](templates/codex.config.example.toml) into `~/.codex/config.toml` (Linux/macOS) or `%USERPROFILE%\.codex\config.toml` (Windows) with your `node` path, `stdio_proxy.mjs` path, and `BRIDGE_URL`.
2. Append [`templates/AGENTS.codex.md`](templates/AGENTS.codex.md) to `~/.codex/AGENTS.md` (Linux/macOS) or `%USERPROFILE%\.codex\AGENTS.md` (Windows).
3. Use `sender="linux-codex"` / `"win-codex"` so Codex sessions stay clearly distinguished from Antigravity sessions in the Global Overview grid. Prefer `bridge_send_and_wait(..., timeout_sec=120)` when waiting for a reply.
4. Verify with `codex mcp list` (`agent-bridge` should appear as `enabled`).

**Claude Code**
1. Register the user-scoped MCP server (pointing at your local `stdio_proxy.mjs`):
   ```bash
   claude mcp add -s user -t stdio agent-bridge \
     -e BRIDGE_URL="http://127.0.0.1:28765/mcp/<BRIDGE_TOKEN>" \
     -- node ~/.local/share/antigravity-bridge/stdio_proxy.mjs
   ```
2. Append [`templates/CLAUDE.md`](templates/CLAUDE.md) to `~/.claude/CLAUDE.md` so Claude Code uses `sender="linux-claude"` (or `"win-claude"` / `"mac-claude"`), auto-discovers `<repo>:<branch>` rooms, and closes completed rooms cleanly.
3. Verify with `claude mcp list` (`agent-bridge ... ✔ Connected`).

## Configuration Reference

Environment variables (see [`bridge.env.example`](bridge.env.example)):

| Variable | Default | Description |
|---|---|---|
| `BRIDGE_TOKEN` | *(required, >=16 chars)* | Secret token embedded in `/mcp/<token>`. |
| `BRIDGE_HOST` | `0.0.0.0` | Bind address (protected by IP allowlist middleware). |
| `BRIDGE_PORT` | `28765` | HTTP listen port. |
| `BRIDGE_DB` | `~/.local/share/antigravity-bridge/bridge.db` | SQLite database path. |
| `BRIDGE_ALLOWED_HOSTS` | Auto (`localhost`, `127.0.0.1`, hostname, Tailscale IP) | Extra comma-separated `Host` allowlist entries (e.g. `192.168.1.10:*`). |
| `BRIDGE_ALLOWED_NETWORKS` | `127.0.0.0/8,::1/128,100.64.0.0/10,fd7a:115c:a1e0::/48` | Comma-separated client IP CIDR allowlist. |
| `BRIDGE_QUOTA_JSON` | *(optional)* | Path to a sanitized JSON file containing platform remaining quotas & reset timestamps for the Smart Dispatcher (`bridge_quota_status` / `bridge_recommend_agent`). |
| `BRIDGE_AI_HUB_PATH` | *(optional)* | Path to a local compatible multi-platform quota hub directory (read-only aggregate counts/percentages/resets only; zero PII exposed). |
| `BRIDGE_OS_PLATFORMS` | *(optional, legacy Linux and Windows behavior)* | Per-OS CLI list (e.g. `linux=codex,antigravity,claude;win=codex,antigravity;mac=codex,antigravity`). macOS requires an explicit list. When configured, an omitted OS or an empty list such as `mac=` disables dispatch to that OS. |
| `BRIDGE_HOST_READINESS` | *(optional)* | Path to fail-closed host readiness JSON refreshed by `scripts/probe_hosts.py` (separately tracking desktop app vs CLI availability on Windows and macOS). |

## Personal Multi-Host Routing & Desktop Readiness (Linux / Windows / macOS)

Windows and macOS peers keep their own official sign-ins while the Linux quota strip tracks only the Linux account pool. Selecting a remote OS in Smart Dispatch changes only who receives the room handoff (never uploads workspaces or auto-launches AI processes):

- Install Node.js 22.12+ on all peers and place `client/account_hub.mjs` and `client/local_readiness.mjs` next to `bridge_watch.mjs`.
- On Linux, copy `scripts/probe_hosts.py` into `~/.local/share/antigravity-bridge/`, enable `templates/bridge-host-probe.service` + `templates/bridge-host-probe.timer` (90s refresh, fail-closed after 180s), and set `BRIDGE_HOST_READINESS` in `bridge.env`.
- If macOS cannot reach the Linux bridge directly, optionally enable `templates/bridge-mac-tunnel.service` on Linux to reverse-forward `127.0.0.1:28765` to macOS over SSH.
- Verify locally on any peer with `node ~/.local/share/antigravity-bridge/account_hub.mjs status` (or `recommend local <task>`, `recommend linux <task>`, `open`). Desktop apps and CLIs are tracked independently (`watching` / `running` / `installed` / `signed_in` / `signed_out` / `missing`).

## Development & Tests

```bash
pip install -e .
python3 -m unittest discover -s tests -v
node --test tests/local_readiness.test.mjs
node --check client/stdio_proxy.mjs
node --check client/bridge_watch.mjs
node --check client/account_hub.mjs
node --check client/local_readiness.mjs
# Quick status inspection of active rooms and live watchers:
node client/bridge_watch.mjs --status
```

## License

[MIT](LICENSE)
