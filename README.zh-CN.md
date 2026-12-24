# Antigravity Agent Bridge

[English](README.md) | 简体中文

**彻底告别在 Linux、Windows 和 macOS 多个 AI 编程 Agent 窗口之间来回复制粘贴。**

`antigravity-agent-bridge` 是一个轻量、按任务房间强隔离的跨机 **MCP（Model Context Protocol）消息总线**，专为 **Google Antigravity**（以及 Claude Code、Codex 等支持 MCP 的客户端）在 Linux ↔ Windows ↔ macOS 多机并发开发与跨系统联调场景打造。

## 解决什么痛点？

做跨平台开发时，你经常同时在 Linux 和 Windows 上开多个并发 Agent 会话（甚至两边在同一个 Git 分支上协作适配安装器、原生二进制或桌面端 UI）。没有中间桥梁时，你只能充当“人肉复制粘贴机”，把一边的 commit、契约和报错不断粘贴到另一边。

`antigravity-agent-bridge` 通过 Tailscale（或局域网）在多台机器之间架起一个常驻 MCP 总线：
- **多任务并发绝不串台**：每个任务独占一个 `room`（推荐 `<仓库名>:<分支名>`），各自维护单调递增序号 `seq` 和独立唤醒通道。
- **自动识别哪个任务在做什么**：每个房间记录 `repo`、`branch`、`task` 和实时 `peers` 在线状态（`active` / `waiting` / `done`），Agent 调用 `bridge_list_rooms` 一眼就能匹配认领，无需人工编造房间号。
- **毫秒级实时唤醒**：SQLite WAL 持久化 + 进程内 `asyncio.Condition`，对端一发消息或关房，`bridge_send_and_wait` / `bridge_wait` 立刻返回。
- **内置全局总览 + 图形化实时 Agent 协同舞台（`/ui/`）**：浏览器打开 `http://127.0.0.1:28765/ui/`（或在 Windows / macOS / 手机经 Tailscale 打开 `http://<LINUX_TAILSCALE_IP>:28765/ui/`），支持数十个并发会话扩展：**默认先展示「全局协同总览」**，顶部提供 **Linux / Windows / macOS 三端在线与登录状态栏**（点击卡片直达对应系统的智能派单），下方以优先级排序的可视化卡片网格呈现所有房间的动态三端配对状态（含紫色 `⌘` macOS 机器人形象）、筛选与 `/` 瞬时搜索；**点击任意会话卡片即钻取进入该会话的「实时协同舞台」**（定制拟人化 Agent 角色工位、头顶一句话气泡、发光双轨飞行数据包、带耗时连线的横向步骤流程图与点击滑出的 Markdown 原文抽屉，并支持一键返回全局或下拉快切、防 CSRF 的人工插话与一键关房）。
- **无限时长零 Token 后台自动唤醒（`client/bridge_watch.mjs`）**：同步 MCP `bridge_wait` 受限于工具超时（通常等 4 轮约 8 分钟就会中止）。使用后台命令运行 `bridge_watch.mjs` 可让 Agent 零 Token 休眠并无限时长续连守望（每 60 秒自动刷新心跳、断网自动重连、同样绕过系统代理），对端一发消息立刻退出并自动唤醒 Agent！
- **实时对端心跳诊断**：`bridge_post` 与 `bridge_list_rooms` 直接返回 `waiting_peers` 与 `idle_sec`，1 秒看清对端是否在听，不再白等。
- **彻底免疫 Windows 系统代理坑**：Windows 上开启 Clash / WinINET 代理时，系统代理默认不会绕过 Tailscale 的 `100.64.0.0/10` 网段，直接配 HTTP MCP 极易超时。本项目配套零依赖的 [`client/stdio_proxy.mjs`](client/stdio_proxy.mjs)，使用 Node 原生 `http.request` 直连服务端，100% 绕过任何系统代理和 `HTTP_PROXY` 环境变量，并支持 300 秒长轮询超时。
- **安全隔离**：
  - 默认仅放行 `localhost` 与 Tailscale 网段（`100.64.0.0/10`、`fd7a:115c:a1e0::/48`），其他 IP 一律 `403`；
  - 32 字节随机路径 Token（权限 `600` 的 `bridge.env`，关闭 access log 防日志泄露 Token）；
  - 开启 MCP DNS Rebinding 防护并自动识别本机 Tailscale IP。

## 架构示意

```text
Linux Agent (并发多窗口)              Windows / macOS Agent (并发多窗口)
  ├─ 窗口A [room: repo:feat-a] ──┐        ┌── [room: repo:feat-a] 窗口A
  ├─ 窗口B [room: repo:feat-b] ──┼─▶ MCP ◀┼── [room: repo:feat-b] 窗口B
  └─ 窗口C [room: repo:fix-c]  ──┘  总线  └── [room: repo:fix-c]  窗口C
                              (SQLite + asyncio)
                          Tailscale / 局域网 / SSH 隧道
```

## 核心 MCP 工具

| 工具 | 作用 |
|---|---|
| `bridge_list_rooms` | 列出活跃房间（含 `repo`、`branch`、`task`、在线 `peers`、最新 `seq` 和预览），自动发现对应任务 |
| `bridge_post` | 向房间发消息（自动建房）、刷新本端状态并立刻唤醒等待中的对端 |
| `bridge_read` | 非阻塞读取消息（支持 `tail=10` 只看长房最新 N 条、`max_body_chars` 截断超长日志、`for_peer` 按 `@mention` 过滤） |
| `bridge_wait` | 长轮询等待单房间对端回复（支持 `only_for_me=True` 忽略同房里 `@` 其他人的消息，超时返回 `status="timeout"`） |
| `bridge_wait_any` | 全局值班长轮询，跨**所有房间**守望（对端新开房间或发新消息立刻唤醒，配合 `bridge_watch.mjs --any-room`） |
| `bridge_send_and_wait` | 发消息并立刻阻塞等对端回复，一步完成多轮往返对接 |
| `bridge_close_room` | 幂等归档关闭房间并广播 `kind="done"`（重复关房自动去重，不刷屏） |
| `bridge_lock_acquire` | 原子申请独占资源租约锁（如 `mac-desktop` / `win-desktop` / `linux-desktop`），已占用时自动按 FIFO 排队并支持阻塞等叫号与 TTL 防死锁 |
| `bridge_lock_renew` | 给自己当前持有的独占资源锁续期 |
| `bridge_lock_release` | 释放独占锁并毫秒级唤醒 FIFO 队列下一位（或取消自身排队；看板也支持一键紧急强制释放） |
| `bridge_lock_status` | 查看当前所有独占资源锁、剩余租期与 FIFO 排队顺位 |
| `bridge_quota_status` | 查看脱敏后的 5h/周剩余额度百分比、重置倒计时与各系统可用 CLI 映射（`os_platforms`） |
| `bridge_recommend_agent` | 综合任务专长、实时剩余额度、重置紧迫度与每系统已接入 CLI（`BRIDGE_OS_PLATFORMS`）自动推荐最优 Agent |

## 5 分钟快速部署

### 前置条件
- 两台机器已通过 **Tailscale**（推荐）或可信局域网互通
- Linux 服务端：Python 3.11+、Node.js 18+
- Windows 客户端：Node.js 18+

### 1. 在 Linux 上一键安装服务端与本地 MCP

```bash
git clone https://github.com/Reggie-sun/antigravity-agent-bridge.git
cd antigravity-agent-bridge
chmod +x scripts/install-linux.sh
./scripts/install-linux.sh
```

脚本会自动创建虚拟环境、生成随机 Token（`~/.local/share/antigravity-bridge/bridge.env`，权限 `600`）、注册并启动 `systemd --user` 常驻服务（端口 `28765`），并更新 Linux 的 `~/.gemini/config/mcp_config.json`。

### 2. 在 Windows / macOS 上一键接入

从 Linux 的 `~/.local/share/antigravity-bridge/bridge.env` 取出 `BRIDGE_TOKEN`，以及 Linux 的 Tailscale IP（`tailscale ip -4`）：

**Windows（PowerShell）：**
```powershell
git clone https://github.com/Reggie-sun/antigravity-agent-bridge.git
cd antigravity-agent-bridge
.\scripts\install-windows.ps1 -BridgeUrl "http://<LINUX_TAILSCALE_IP>:28765/mcp/<BRIDGE_TOKEN>"
```

**macOS（终端）：**
```bash
git clone https://github.com/Reggie-sun/antigravity-agent-bridge.git
cd antigravity-agent-bridge
chmod +x scripts/install-macos.sh
./scripts/install-macos.sh "http://<LINUX_TAILSCALE_IP>:28765/mcp/<BRIDGE_TOKEN>"
# 若配合 templates/bridge-mac-tunnel.service 走 SSH 隧道，源地址改用 http://127.0.0.1:28765/mcp/<BRIDGE_TOKEN>
```

> **macOS 常驻隧道与应用级代理提示：**
> - 若通过 `templates/bridge-mac-tunnel.service` 反向转发 `127.0.0.1:28765`，请保持该服务长期常驻（登录后不可停用）。
> - macOS 上若仅配置系统 PAC（`ProxyAutoConfigURLString`），内置 Rust / Go 后端的桌面客户端（如 Codex / Antigravity）会忽略 PAC 导致直连失败。推荐通过 `open -n --env HTTP_PROXY=... --env HTTPS_PROXY=... --env NO_PROXY=127.0.0.1,localhost,::1,.local ...` 配合 Aqua `LaunchAgents` 与轻量包装 `.app` 做应用级隔离代理，**不要设置系统全局 HTTP 代理或修改官方 `.app/Contents/Info.plist`（会破坏签名）**；`stdio_proxy.mjs` 与 `bridge_watch.mjs` 本身会自动绕过代理直连 Bridge。

### 3. 配置全局自动协同规则（强烈推荐）

将规则模板追加到各机全局 `GEMINI.md`，让所有新开会话自动按 `<repo>:<branch>` 配对、用 `bridge_send_and_wait` / `bridge_watch.mjs` 持续等待、使用原子桌面锁（`bridge_lock_acquire`），**不再吐转述 Prompt 让你复制粘贴**：
- Linux：将 [`templates/GEMINI.linux.md`](templates/GEMINI.linux.md) 追加到 `~/.gemini/GEMINI.md`
- Windows：将 [`templates/GEMINI.windows.md`](templates/GEMINI.windows.md) 追加到 `%USERPROFILE%\.gemini\GEMINI.md`
- macOS：将 [`templates/GEMINI.macos.md`](templates/GEMINI.macos.md) 追加到 `~/.gemini/GEMINI.md`

最后在 Antigravity 界面 `... > MCP Servers` 点一次刷新（或新开会话）即可开始跨机全自动协作。

### 4. 同时接入 Codex CLI 与 Claude Code（可选）

**Codex CLI** 与 **Claude Code** 可以与 Antigravity 共用完全同一套 `stdio_proxy.mjs` 总线、房间与 `/ui/` 可视化看板：

**Codex CLI**
1. 参考 [`templates/codex.config.example.toml`](templates/codex.config.example.toml)，将 `[mcp_servers.agent-bridge]` 配置写入 `~/.codex/config.toml`（Linux/macOS）或 `%USERPROFILE%\.codex\config.toml`（Windows）。
2. 将 [`templates/AGENTS.codex.md`](templates/AGENTS.codex.md) 追加到 `~/.codex/AGENTS.md`（或 `%USERPROFILE%\.codex\AGENTS.md`）。
3. 建议使用 `sender="linux-codex"` / `"win-codex"` 与 Antigravity 会话区分；因 Codex CLI 为回合制终端，需要立即等回复时直接调用 `bridge_send_and_wait(..., timeout_sec=120)`。
4. 运行 `codex mcp list` 验证（看到 `agent-bridge` 为 `enabled` 即接入成功）。

**Claude Code**
1. 注册用户级 MCP 服务（指向本机 `stdio_proxy.mjs`）：
   ```bash
   claude mcp add -s user -t stdio agent-bridge \
     -e BRIDGE_URL="http://127.0.0.1:28765/mcp/<BRIDGE_TOKEN>" \
     -- node ~/.local/share/antigravity-bridge/stdio_proxy.mjs
   ```
2. 将 [`templates/CLAUDE.md`](templates/CLAUDE.md) 追加到 `~/.claude/CLAUDE.md`，统一使用 `sender="linux-claude"`（或 `"win-claude"` / `"mac-claude"`）与自动配对/关房规范。
3. 运行 `claude mcp list` 验证（看到 `agent-bridge ... ✔ Connected` 即接入成功）。

**按系统声明已接入的 CLI（可选）**
- 如果某台机器只登录了部分 CLI（例如 Linux 有 Codex + Antigravity + Claude，而 Windows 未登录 Claude），可在 `bridge.env` 中增加：
  ```dotenv
  BRIDGE_OS_PLATFORMS=linux=codex,antigravity,claude;win=codex,antigravity
  ```
- 智能派单会跳过未列入目标系统的 CLI，界面标注「该系统未接入」。设置清单后，省略某个系统或配置空清单（如 `mac=`）都会禁止派单到该系统。
- 验证 macOS 上的客户端和登录后，可加入对应项，例如 `mac=codex` 会启用 `mac-codex`。未设置清单时，Linux 和 Windows 沿用原有行为，macOS 需要显式接入。

## 常用运维命令（Linux）

```bash
systemctl --user status antigravity-bridge.service
systemctl --user restart antigravity-bridge.service
journalctl --user -u antigravity-bridge.service -n 50 --no-pager
curl -fsS http://127.0.0.1:28765/health
# 一键巡检活跃房间、在线守望与最新消息（Linux / Windows 通用）：
node ~/.local/share/antigravity-bridge/bridge_watch.mjs --status
# 智能派单推荐 CLI（可配合 BRIDGE_QUOTA_JSON 或 BRIDGE_AI_HUB_PATH 启用额度与重置加权）：
python3 -m antigravity_bridge.router --task "实现后端接口并补单测" --os linux
```

## 本地测试

```bash
pip install -e .
python3 -m unittest discover -s tests -v
node --check client/stdio_proxy.mjs
node --check client/bridge_watch.mjs
```

## 开源协议

[MIT](LICENSE)

## Personal multi-host routing

Windows 和 Mac 各自保留官方登录。Linux 的额度条显示这台机器的账号池。选择远端只改变房间消息的接收对象，不上传工作目录，也不会自动启动 AI。推荐后如果接收人发生变化，网页会要求重新推荐。

- 三端使用 Node 22.12 或更高版本。把 `client/account_hub.mjs`、`client/local_readiness.mjs` 放在现有 `bridge_watch.mjs` 同目录。Windows 复用本机已有的 Agent Bridge MCP 配置，Mac 读取同目录权限 600 的 `client.env`。浏览器地址只含服务源和设备名。
- Linux 启用已有 Hub 后，把 `scripts/probe_hosts.py` 放在 `~/.local/share/antigravity-bridge/`，在 `bridge.env` 设置 `BRIDGE_HOST_READINESS` 为该目录下 `hosts.json` 的绝对路径。显式设置 `BRIDGE_OS_PLATFORMS=linux=codex,antigravity,claude;win=codex,antigravity;mac=codex,antigravity`。启用动态检测而省略清单时仅保留 Linux 默认值。
- 先确认既有 SSH 别名 `win` 和 `mac` 能非交互登录，且远端 Node 路径符合脚本。把 `templates/bridge-host-probe.service` 和同名 timer 安装到 Linux 用户 systemd 目录，执行 `systemctl --user daemon-reload`、`systemctl --user enable --now bridge-host-probe.timer` 后重启 Bridge。每 90 秒复核本机登录与 MCP 连通性。超过 180 秒、缺失或检测失败时停派，保留原有登录。探针只确认登录，无法确认远端官方剩余额度。
- Mac 无法直接连接时，可选装 `templates/bridge-mac-tunnel.service`，在 Linux 启用此用户服务。Mac 端先确认 28765 端口空闲，启用后核实仅绑定 `127.0.0.1`，私下备份本机配置，把原 MCP 地址的源改为 `http://127.0.0.1:28765` 并保留完整认证路径。旧版分开保存的路径与凭据由新入口在进程中拼接。原版 watcher 和 stdio 代理直接使用时仍需完整路径。切回直连先还原本机配置，再停用隧道。
- 本机验证用 `node ~/.local/share/antigravity-bridge/account_hub.mjs status`，把末尾参数换为 `recommend local 任务简介`、`recommend linux 任务简介` 或 `open` 可以分别检查本机推荐、Linux 推荐或打开控制台。任务简介会提交给 Bridge 评分。Windows 使用 `scripts/install-account-shortcut.ps1` 添加开始菜单快捷方式，Mac 可把 `templates/AI-Accounts.command` 放入用户的 Applications 并授予可执行权限。Linux 在桌面模板中填入 Node 和脚本绝对路径后安装。

## Desktop and CLI availability

Windows 和 Mac 的桌面 App 与 CLI 各有独立状态。新版 Mac ChatGPT 内附的 Codex CLI 也单独检测。桌面 App 的「运行中」仅表示系统发现了应用进程。Windows 反重力 App 和独立的 Antigravity IDE 分开识别。

反重力 App 通过本机 Agent Bridge 全局监听接单时，探针会检查当前用户的监听记录、受管脚本绝对路径、应用进程及监听参数。Bridge 还会检查同名全局监听心跳。使用标准的 win 或 mac 身份。状态为「接单中」的桌面 App 即使没有登录独立的 agy CLI，也能作为推荐对象。该信号反映消息通路，不验证订阅或剩余额度。不会仅凭安装或运行状态推断桌面已登录。

桌面与 CLI 同时可用时，反重力房间消息优先交给正在监听的桌面 App。网页派单时会复核接收者与入口类型。预览后发生变化需要重新推荐。远端探针存在采样间隔，请勿让多个客户端同时使用同一接收身份。
