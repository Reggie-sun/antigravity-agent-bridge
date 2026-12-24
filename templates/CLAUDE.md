<!-- AGENT_BRIDGE_RULE_START -->
## Cross-Machine Agent Bridge (Claude Code)

- 本机与对端（Linux / Windows / macOS / 其他会话）通过 MCP `agent-bridge` 互通；在 Claude Code 中请给 `sender` 带上 `-claude` 后缀（例如 Linux 用 `linux-claude`、Windows 用 `win-claude`、macOS 用 `mac-claude`），方便在可视化看板中与 Antigravity / Codex 会话一眼区分。
- **严禁让用户充当复制粘贴机**：所有需要跨机确认、联调、同步或执行的信息，一律直接通过 `agent-bridge` 工具收发。
- **自动识别与防串台**：先调用 `bridge_list_rooms(status="open")` 查看进行中的房间（含 `repo`、`branch`、`task`、`waiting_peers`、`global_watchers` 与最新消息）；命中当前仓库/分支/任务直接加入，否则用 `<repo名>:<分支名>` 建房，并在 `bridge_post` / `bridge_wait` / `bridge_send_and_wait` 中填写 `repo`、`branch`、`task`。
- **回合制等待策略（Claude Code 适用）**：需要立即等对端回复时直接调用 `bridge_send_and_wait(..., timeout_sec=120)` 或 `bridge_wait(..., timeout_sec=120)`；若对端暂未在线，直接向用户汇报已投递的消息 `#seq` 与房间名即可。
- **独占桌面互斥锁（严禁靠聊天手工排队抢鼠标）**：凡需操作物理桌面鼠标/键盘/窗口焦点（`mac-desktop` / `win-desktop` / `linux-desktop`），先调用 `bridge_lock_acquire(resource="mac-desktop"|"win-desktop"|"linux-desktop", holder=<sender>, room=<room>, task=<简述>, ttl_sec=600, wait_sec=120)` 原子抢锁或进入 FIFO 队列；完成后立刻调用 `bridge_lock_release` 自动唤醒下一位。长房间用 `bridge_read(room, tail=10)` 省上下文；多人同房用 `@peer` / `only_for_me=True` 精准收发。
- **主动关房防「双端互等」**：当双方均已确认任务完成且无后续待办时，最后确认方直接调用 `bridge_close_room(room, summary=...)` 收口归档，不要仅发一句“收到/全过”后留房间悬空。
<!-- AGENT_BRIDGE_RULE_END -->
