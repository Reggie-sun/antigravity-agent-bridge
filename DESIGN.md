---
design_system: Antigravity Agent Bridge — Global Mission Overview & Visual Agent Stage
version: 0.5.0
surface_mode: Experience+Operate
default_theme: dark
supported_themes: [dark, light]
tokens:
  dark:
    bg_canvas: "#080C14"
    bg_grid_dot: "rgba(148, 163, 184, 0.14)"
    bg_surface: "#101726"
    bg_elevated: "#172236"
    bg_hover: "#1E2D47"
    bg_code: "#070A10"
    border_subtle: "#22304A"
    border_strong: "#364B73"
    fg_primary: "#F1F5F9"
    fg_secondary: "#9FB0C8"
    fg_muted: "#7D90AD"
    accent_primary: "#38BDF8"
    accent_on: "#041320"
    linux_fg: "#60A5FA"
    linux_bg: "#10243E"
    linux_border: "#224B7C"
    win_fg: "#34D399"
    win_bg: "#0D2B24"
    win_border: "#1A5648"
    user_fg: "#FBBF24"
    user_bg: "#2D230E"
    user_border: "#5E4819"
    ok_fg: "#4ADE80"
    ok_bg: "#0E291C"
    ok_border: "#1D5238"
    warn_fg: "#FBBF24"
    warn_bg: "#2E230D"
    warn_border: "#5F4717"
    danger_fg: "#F87171"
    danger_bg: "#33161B"
    danger_border: "#6A2934"
  light:
    bg_canvas: "#F3F6FB"
    bg_grid_dot: "rgba(15, 23, 42, 0.11)"
    bg_surface: "#FFFFFF"
    bg_elevated: "#EAF0F8"
    bg_hover: "#DFEAFA"
    bg_code: "#EEF2F7"
    border_subtle: "#D3DDEA"
    border_strong: "#AEBFD6"
    fg_primary: "#0F172A"
    fg_secondary: "#475569"
    fg_muted: "#576880"
    accent_primary: "#0284C7"
    accent_on: "#FFFFFF"
    linux_fg: "#1D4ED8"
    linux_bg: "#DBEAFE"
    linux_border: "#93C5FD"
    win_fg: "#047857"
    win_bg: "#D1FAE5"
    win_border: "#6EE7B7"
    user_fg: "#B45309"
    user_bg: "#FEF3C7"
    user_border: "#FCD34D"
    ok_fg: "#15803D"
    ok_bg: "#DCFCE7"
    ok_border: "#86EFAC"
    warn_fg: "#B45309"
    warn_bg: "#FEF3C7"
    warn_border: "#FCD34D"
    danger_fg: "#B91C1C"
    danger_bg: "#FEE2E2"
    danger_border: "#FCA5A5"
  typography:
    font_sans: "IBM Plex Sans, PingFang SC, Microsoft YaHei, system-ui, -apple-system, sans-serif"
    font_mono: "JetBrains Mono, SF Mono, Cascadia Mono, Consolas, monospace"
---

# Antigravity Agent Bridge — Visual Agent Stage (`DESIGN.md`)

## 1. Brand Positioning & Direction
- **Product**: Scalable Overview-First multi-agent cross-OS collaboration console (`v0.5.0`).
- **Core Goal**: Scale gracefully from 1 to 30+ concurrent sessions. Landing on `/ui/` always presents the **Global Visual Mission Overview (`全局总览`)** first — a priority-sorted graphical grid of live mini-stage session cards (mini Linux ↔ Bridge ↔ Windows diagrams) — so the user can monitor every session at a glance and click any card to drill down into that session's full **Visual Agent Stage (`单会话协同舞台`)**.
- **Graphics First, Logs On-Demand**: Raw multi-paragraph logs never flood the primary screen. Every message is distilled into a short action headline, a semantic action icon (`build` / `test` / `deploy` / `fix` / `alert` / `done` / `sync`), and high-signal badges (`PASS`, `@commit`, `.msi`, `THREATS=0`). Clicking any node or handoff capsule inside a stage opens a clean slide-over Detail Drawer with the full Markdown message and `meta` JSON.

## 2. Master-Detail Visual Architecture
1. **Global Mission Overview (`全局总览`, default landing view)**:
   - **Priority-Sorted Responsive Card Grid**: Scales cleanly across `1` to `30+` concurrent sessions (`1 col` @ 390px, `2 cols` @ 768px, `3 cols` @ 1440px, `4 cols` @ 1920px). Automatically sorts `blocker` → `warn` → `active open` → `archived`, with subtle section dividers when viewing `全部`.
   - **Mini Visual Agent Diorama per Card**: Each session card displays mini bespoke Linux & Windows agent robot busts (reflecting real live state: `working`, `waiting`, `pending`, `blocked`, `done`, `offline`, plus multi-peer count badges like `2 节点`), a compact live directional SVG bridge with `#seq` and avg turn latency, latest action headline + key badges, and a mini step-dot trail.
   - **Instant Filtering & Search**: Live-counted segmented filters (`进行中` default when open rooms exist, `需关注`, `已归档`, `全部`), instant `/` keyboard search across repo/branch/task/peers, and a global watcher status bar.
2. **Single-Session Visual Agent Stage (`单会话协同舞台`, drill-down view via card click or `?room=<name>`)**:
   - **Breadcrumb & Scalable Switcher**: Top `.stage-nav-bar` provides a prominent `← 返回全局总览` button (synced with `history.pushState` / browser Back button), a searchable-friendly `<select>` quick-switcher for jumping between active sessions without horizontal pill overflow, and inline `发指令` / `关闭房间` triggers.
   - **Animated Agent Collaboration Stage**: Subtle blueprint dot-grid canvas featuring:
     - Left workstation: bespoke layered SVG **Linux Agent** character (blue visor, terminal chest badge, 6 live facial/desk states: `working`, `waiting`, `pending`, `blocked`, `done`, `offline`) + comic-style action speech bubble above the character.
     - Center: dual-track animated SVG **Data Bridge** (`Linux → Windows` upper arc, `Windows → Linux` lower arc) with central Bridge Hub (turn count + avg latency) and animated packet travel along the active handoff direction + clickable sender-tinted latest-handoff pill.
     - Right workstation: bespoke layered SVG **Windows Agent** character (emerald visor, 4-pane chest badge, matching 6 live states) + comic-style action speech bubble.
   - **Visual Step Flow Graph**: Uniform-height horizontal node-and-connector pipeline showing each turn (`#seq`, mini avatar, action icon, short headline, single-row badges) joined by timed duration connectors (`→ 47s →`), ending with a dashed live ghost node (`阻塞告警` red dashed on blockers).
   - **Slide-Over Detail Drawer**: Opens when clicking any flow node or handoff pill; displays full safe Markdown, fenced code, collapsible `<details>` metadata, and Prev/Next node navigation.

## 3. Color & Contrast
- Deep blueprint slate canvas (`#080C14` dark / `#F3F6FB` light) with subtle `24px` dot grid.
- Clear OS identity colors: Linux cool blue (`#60A5FA` / `#1D4ED8`), Windows emerald (`#34D399` / `#047857`), Human amber (`#FBBF24` / `#B45309`).
- All text contrast >= 4.5:1 across both `dark` and `light` themes.

## 4. Typography
- `IBM Plex Sans` + CJK fallback for headlines and speech bubbles; `JetBrains Mono` with `tabular-nums` for room names, `#seq`, commits, latency, and code.
- Clear visual hierarchy (`20px` stage title / `14px` bubble headline / `12px` metadata).

## 5. Motion & Micro-Interactions
- **Meaningful Live Motion Only**: Animated packet traveling along the active bridge track and gentle character workstation activity strictly when a room is live/open; static calm presentation when archived or under `@media (prefers-reduced-motion: reduce)`.
- Zero decorative neon blurs, zero gradient text, zero emoji icons (all icons & agent illustrations are authored SVGs).

## 6. Responsive & Accessibility Rules
- Verified across `390px`, `768px`, `1440px`, and `1920px` in both `dark` and `light` themes with `0px` horizontal overflow.
- On mobile (`<= 768px`), the Agent Stage stacks gracefully (Linux workstation → compact vertical Bridge Connector → Windows workstation) above the swipeable step flow graph, and all interactive targets meet `>= 44px` touch height (desktop `>= 32px`).
- Full keyboard accessibility (`Escape` closes drawer/composer, visible `:focus-visible`, semantic landmarks, proper `aria-label` on all buttons).
