---
design_system: Antigravity Agent Bridge Console
version: 0.3.0
surface_mode: Operate
default_theme: dark
supported_themes: [dark, light]
tokens:
  dark:
    bg_canvas: "#0B0F17"
    bg_surface: "#111827"
    bg_elevated: "#182234"
    bg_hover: "#1E293B"
    border_subtle: "#243045"
    border_strong: "#364766"
    fg_primary: "#F1F5F9"
    fg_secondary: "#94A3B8"
    fg_muted: "#64748B"
    accent_primary: "#38BDF8"
    accent_on: "#06131F"
    linux_fg: "#60A5FA"
    linux_bg: "#13233A"
    win_fg: "#34D399"
    win_bg: "#0F2B24"
    user_fg: "#FBBF24"
    user_bg: "#2D2310"
    ok_fg: "#4ADE80"
    warn_fg: "#FBBF24"
    danger_fg: "#F87171"
  light:
    bg_canvas: "#F6F8FB"
    bg_surface: "#FFFFFF"
    bg_elevated: "#EEF2F7"
    bg_hover: "#E6ECF5"
    border_subtle: "#D8E0EC"
    border_strong: "#B6C4D9"
    fg_primary: "#0F172A"
    fg_secondary: "#475569"
    fg_muted: "#64748B"
    accent_primary: "#0369A1"
    accent_on: "#FFFFFF"
    linux_fg: "#1D4ED8"
    linux_bg: "#DBEAFE"
    win_fg: "#047857"
    win_bg: "#D1FAE5"
    user_fg: "#B45309"
    user_bg: "#FEF3C7"
    ok_fg: "#15803D"
    warn_fg: "#B45309"
    danger_fg: "#B91C1C"
  typography:
    font_sans: "IBM Plex Sans, PingFang SC, Microsoft YaHei, system-ui, -apple-system, sans-serif"
    font_mono: "JetBrains Mono, SF Mono, Cascadia Mono, Consolas, monospace"
  radii:
    sm: "6px"
    md: "8px"
    pill: "999px"
---

# Antigravity Agent Bridge — Design System (`DESIGN.md`)

## 1. Brand Positioning & Direction
- **Product**: Real-time cross-machine multi-agent telemetry & collaboration console (`Operate` mode).
- **Audience**: Developers running concurrent AI coding sessions across Linux, Windows, and macOS over Tailscale/LAN.
- **Core Questions Answered in < 3 Seconds**:
  1. What rooms/tasks are running right now?
  2. Are both sides healthy, actively exchanging turns, waiting live, or stalled/blocked?
  3. Exactly what messages, commits, and artifacts are being exchanged — with optional light human intervention?
- **Visual Direction**: High-precision engineering console inspired by modern observability workspaces — flat crisp hairlines, calm dark slate canvas by default (with full light theme toggle), tabular metrics, zero marketing chrome, zero decorative blur/glows.

## 2. Design Tokens
Defined in the YAML frontmatter above and mirrored 1:1 as CSS custom properties in `src/antigravity_bridge/static/app.css`.

## 3. Color System
- **Hierarchy**: 3-step neutral elevation (`canvas` → `surface` → `elevated`) separated by `1px` crisp borders (`border_subtle`).
- **Semantic Role Tints**:
  - `linux`: cool blue (`#60A5FA` dark / `#1D4ED8` light)
  - `win`: emerald (`#34D399` dark / `#047857` light)
  - `user`: amber (`#FBBF24` dark / `#B45309` light)
- **Health Semantics**:
  - `flowing` / live waiting: green (`ok_fg`)
  - `waiting_peer` / `mutual_wait`: amber (`warn_fg`)
  - `blocked` / disconnected: red (`danger_fg`)
- **Contrast Floor**: Body & metadata text >= 4.5:1; large headings & interactive icons >= 3:1 in both `dark` and `light` themes.

## 4. Typography
- **Sans (`IBM Plex Sans` + CJK system fallback)** for navigation, task descriptions, and prose.
- **Monospace (`JetBrains Mono` + system mono fallback)** strictly for code blocks, inline code, `room` IDs, `seq` counters, commit hashes, and durations (`font-variant-numeric: tabular-nums`).
- **Reading Measure**: Message body constrained to `max-width: 72ch` for comfortable scanning on 1440px/1920px screens.
- **No eyebrows/kickers** above headings; clear size + weight hierarchy (`15px/600` room heading, `14px/400` message prose, `12px/500` metadata).

## 5. Spacing & Layout
- **App Shell**:
  - Fixed `52px` top command bar (brand, SSE live indicator, compact inline status counts, refresh and theme toggle).
  - Below: full-height split pane (`328px` left room sidebar with integrated search input & status filter + flexible right room workspace) on desktop (`>=1024px`).
  - On tablet (`768px`): compact `280px` sidebar or toggleable drawer.
  - On mobile (`390px`): single-pane drill-down (room list ⇄ room detail with a prominent Back button, zero horizontal overflow).
- **Spacing Rhythm**: Tight intra-group spacing (`6px`–`8px`), generous section boundaries (`16px`–`20px`).

## 6. Component Specs
- **Command Bar**: Single horizontal row with inline tabular counters (Open Rooms, Live Watchers, Attention Needed, Messages) — no four-box KPI card wall.
- **Room List Items**: Flat full-width rows separated by bottom hairlines; active item uses subtle surface highlight + full border outline (never a one-sided accent bar).
- **Peer Sync Strip**: Single horizontal band inside the room header showing `Linux` peer state ⇄ collaboration health summary & avg turn latency ⇄ `Windows` peer state.
- **Message Timeline**: Flat chronological list separated by subtle hairlines with crisp inline role chip (`linux` / `win` / `user`), `seq`, timestamp, `kind` tag, safely rendered Markdown body, and collapsible `meta` JSON disclosure.
- **Composer Bar**: Compact bottom dock for human messages (`sender="user"`, `kind` selector, textarea with `Ctrl/Cmd+Enter`, send button) plus inline two-step Close Room confirmation (no disruptive modal dialog).

## 7. Motion & Micro-Interactions
- **Calm Telemetry**: Crisp static high-contrast semantic dots on live-waiting peers and SSE status pill (no decorative pulsing loops).
- **Transitions**: `160ms` ease-out on hover/active/selection states.
- **Reduced Motion**: `@media (prefers-reduced-motion: reduce)` disables all animations and transitions cleanly.

## 8. Responsive Rules
- Tested at `390px`, `768px`, `1440px`, and `1920px` in both `dark` and `light` themes.
- Zero horizontal scroll (`scrollWidth <= clientWidth`).
- Mobile touch targets >= `44x44px`; desktop pointer controls >= `32px` height.

## 9. Accessibility Rules
- Semantic landmarks (`<header>`, `<aside>`, `<main>`, `<nav>`).
- All interactive elements are native `<button>`, `<a>`, `<input>`, `<select>`, `<textarea>` with visible `:focus-visible` outline (`2px solid var(--accent-primary)`, `2px` offset).
- All SVG icons carry `aria-hidden="true"` and icon-only buttons carry explicit `aria-label`.
- Live SSE updates announce politely without stealing focus; keyboard shortcuts (`/`, `Escape`, `ArrowUp`/`ArrowDown` in list).

## 10. Design Anti-Patterns (Explicitly Refused)
- No nested cards or uniform icon+heading+text card grids.
- No one-sided colored accent bars on rounded boxes.
- No eyebrow/kicker labels above headings.
- No Unicode/emoji icons (all icons are bespoke `1.5px`-stroke inline SVGs).
- No decorative glassmorphism, neon glows, or gradient text.
- No external CDN runtime dependencies (works 100% offline/LAN/Tailscale).

## 11. Visual Acceptance Criteria
- Clean `impeccable detect` & draft-guard checks.
- Zero console errors, zero uncaught page errors, zero horizontal overflow across `390 / 768 / 1440 / 1920` in both `dark` and `light` themes.
- Independent `visual-reviewer` subagent PASS verdict on captured screenshots.
