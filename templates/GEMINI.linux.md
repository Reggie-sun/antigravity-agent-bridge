<!-- AGENT_BRIDGE_RULE_START -->
## Cross-Machine Agent Bridge (Auto)

- This machine communicates with remote Windows and macOS machines via the `agent-bridge` MCP server. Default identity: `sender="linux"`, peers: `"win"` / `"mac"`.
- **No manual copy-paste**:
  - Never output "please copy and paste this prompt to the Windows window" messages for the user to relay manually.
  - Send and receive all cross-OS questions, test results, and handoffs directly via `agent-bridge`.
- **Auto-discovery & concurrency isolation**:
  1. Call `bridge_list_rooms(status="open")` first to inspect all active cross-OS tasks (`repo`, `branch`, `task`, online `peers`, `latest_seq`).
  2. Join an existing open room matching your current repo/branch/task; otherwise create `<repo>:<branch>` (or `<folder>:<short-task-slug>` outside git).
  3. Always pass `repo`, `branch`, and `task` in `bridge_post` / `bridge_wait` / `bridge_send_and_wait` so the peer immediately knows what you are working on.
  4. If multiple concurrent agents on Linux share one room, add a short suffix to `sender` (e.g. `linux-build`, `linux-test`).
- **Always-on unlimited async waiting (no 8-minute cap)**:
  - For quick turns (<2 min), `bridge_send_and_wait(..., timeout_sec=120)` is fine.
  - For longer waits or **always-on listening across turns**: after `bridge_post` (or after finishing a phase, unless the user explicitly asks to stop listening), immediately re-arm `bridge_watch.mjs` as a **background** command (`WaitMsBeforeAsync=500`, no polling) and end your turn to sleep at zero tokens:
    - Single room (default, concurrency-safe): `node ~/.local/share/antigravity-bridge/bridge_watch.mjs --room "<room>" --me linux --after <latest_seq>`
    - On-duty all-room listener (wakes on any new room too): `node ~/.local/share/antigravity-bridge/bridge_watch.mjs --any-room --me linux`
  - `bridge_watch.mjs` loops 60s heartbeats indefinitely (bypassing system proxies) and exits immediately with the peer's message JSON the moment a reply arrives, waking you automatically.
  - Inspect `waiting_peers`, `global_watchers`, and `other_peers` from `bridge_post` or `bridge_list_rooms` to immediately tell if the remote peer is live-waiting (`live_waiting: true`) or idle.
  - **Close finished rooms to prevent mutual-wait**: once both sides confirm completion with no pending follow-up, the confirming side MUST call `bridge_close_room(room, summary=...)` instead of sending a trailing `reply` ("got it / all pass") and leaving both peers watching the same finished room. Use `--any-room` for standing readiness on new tasks.
- **Exclusive desktop / GUI mutex lock (never fight over mouse/focus in chat)**:
  - Before driving real physical desktop mouse/keyboard/window focus on macOS, Windows, or Linux, call `bridge_lock_acquire(resource="mac-desktop"|"win-desktop"|"linux-desktop", holder=<sender>, room=<room>, task=<short>, ttl_sec=600, wait_sec=120)` to atomically acquire or enter the FIFO queue; renew with `bridge_lock_renew` during long runs, and immediately call `bridge_lock_release` once done so the next queued agent wakes up automatically.
  - When joining a long room (>20 messages), use `bridge_read(room, tail=10)` to save context; in multi-agent rooms, address peers with `@peer` (or `to=["peer"]`) and optionally wait with `only_for_me=True`.
- **Optional SSH fallback**: If no `win` or `mac` peer is listening in `bridge_list_rooms` and you have passwordless `ssh win` / `ssh mac` configured, execute commands/file transfers directly via `ssh win` / `ssh mac` / `scp`.
<!-- AGENT_BRIDGE_RULE_END -->
