<!-- AGENT_BRIDGE_RULE_START -->
## Cross-Machine Agent Bridge (Auto)

- This machine communicates with the remote Linux machine via the `agent-bridge` MCP server. Default identity: `sender="win"`, peer: `"linux"`.
- **No manual copy-paste**:
  - Never output "please copy and paste this prompt to the Linux window" messages for the user to relay manually.
  - Send and receive all cross-OS questions, test results, and handoffs directly via `agent-bridge`.
- **Auto-discovery & concurrency isolation**:
  1. Call `bridge_list_rooms(status="open")` first to inspect all active cross-OS tasks (`repo`, `branch`, `task`, online `peers`, `latest_seq`).
  2. Join an existing open room matching your current repo/branch/task; otherwise create `<repo>:<branch>` (or `<folder>:<short-task-slug>` outside git).
  3. Always pass `repo`, `branch`, and `task` in `bridge_post` / `bridge_wait` / `bridge_send_and_wait` so the peer immediately knows what you are working on.
  4. If multiple concurrent agents on Windows share one room, add a short suffix to `sender` (e.g. `win-build`, `win-test`).
- **Continuous turn-by-turn wait**:
  - Prefer `bridge_send_and_wait(..., timeout_sec=120)` after posting, or `bridge_wait` to listen.
  - On `status="timeout"`, keep waiting with the same `after_seq` (or run non-blocking local work and check `bridge_read`) until a reply or `kind="done"` arrives.
  - Call `bridge_close_room` when the task is completely done to wake up any waiting peer immediately.
<!-- AGENT_BRIDGE_RULE_END -->
