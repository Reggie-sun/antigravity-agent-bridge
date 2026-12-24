"""Quota-aware, reset-time-aware, task-fitness agent router and dispatcher.

Aggregates strictly sanitized platform counts, remaining quota percentages, and
reset timestamps from an optional pluggable provider (either a JSON snapshot
file via ``BRIDGE_QUOTA_JSON`` or an ``ai-account-hub``-compatible directory
via ``BRIDGE_AI_HUB_PATH``). Never reads, logs, or exposes credentials, emails,
account aliases, or tokens.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import platform
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


PLATFORMS = ("codex", "antigravity", "claude")

PLATFORM_LABELS: dict[str, str] = {
    "codex": "Codex",
    "antigravity": "Antigravity",
    "claude": "Claude",
}

EXECUTION_MODES: dict[str, str] = {
    "codex": "codex_exec",
    "antigravity": "bridge_watch",
    "claude": "claude_cli",
}

HUB_ADAPTER_MAP: dict[str, str] = {
    "gpt": "codex",
    "codex": "codex",
    "antigravity": "antigravity",
    "claude": "claude",
}

LOW_QUOTA_THRESHOLD_PCT = 10.0

TASK_TYPE_LABELS: dict[str, str] = {
    "backend": "后端开发",
    "refactor": "重构迁移",
    "test": "单测回归",
    "debug": "排障修复",
    "frontend": "前端界面",
    "ui": "视觉设计",
    "browser": "浏览器实测",
    "orchestrate": "全局统筹",
    "review": "代码审查",
    "architecture": "架构设计",
    "docs": "文档规范",
    "general": "通用任务",
}

# Fitness weights (0..1) per task category.
TASK_FITNESS: dict[str, dict[str, float]] = {
    "backend": {"codex": 1.00, "claude": 0.90, "antigravity": 0.76},
    "refactor": {"codex": 1.00, "claude": 0.90, "antigravity": 0.76},
    "test": {"codex": 0.96, "claude": 0.86, "antigravity": 0.80},
    "debug": {"codex": 0.96, "claude": 0.92, "antigravity": 0.82},
    "frontend": {"antigravity": 1.00, "claude": 0.86, "codex": 0.70},
    "ui": {"antigravity": 1.00, "claude": 0.85, "codex": 0.68},
    "browser": {"antigravity": 1.00, "claude": 0.74, "codex": 0.64},
    "orchestrate": {"antigravity": 1.00, "claude": 0.90, "codex": 0.76},
    "review": {"claude": 1.00, "codex": 0.86, "antigravity": 0.85},
    "architecture": {"claude": 1.00, "codex": 0.88, "antigravity": 0.86},
    "docs": {"claude": 0.95, "antigravity": 0.90, "codex": 0.80},
    "general": {"antigravity": 0.92, "codex": 0.90, "claude": 0.90},
}

_TASK_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("browser", ("浏览器", "playwright", "webview", "e2e", "截图", "点击", "browser", "screenshot")),
    ("ui", ("视觉", "配色", "排版", "动画", "svg", "css", "design.md", "ui", "ux", "响应式", "深色", "浅色")),
    ("frontend", ("前端", "页面", "组件", "卡片", "看板", "react", "vue", "html", "dom", "frontend", "modal", "drawer")),
    ("review", ("审查", "review", "复核", "审计", "audit", "diff", "code review")),
    ("architecture", ("架构", "方案", "契约", "协议", "规范", "rfc", "architecture", "spec")),
    ("docs", ("文档", "readme", "changelog", "说明", "手册", "doc")),
    ("test", ("单测", "单元测试", "测试", "回归", "pytest", "unittest", "selftest", "门禁", "验收")),
    ("debug", ("排查", "报错", "修复", "根因", "bug", "crash", "timeout", "503", "500", "401", "闪退")),
    ("refactor", ("重构", "迁移", "拆分", "cleanup", "refactor", "dedupe")),
    ("backend", ("后端", "接口", "数据库", "sqlite", "sql", "api", "mcp", "服务", "backend", "server", "cli", "打包", "msi")),
    ("orchestrate", ("统筹", "协同", "派单", "总控", "编排", "调度", "orchestrate")),
)


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _seconds_until(iso_ts: str | None, now: datetime | None = None) -> int | None:
    dt = _parse_iso_utc(iso_ts)
    if dt is None:
        return None
    ref = now or datetime.now(timezone.utc)
    return max(0, int((dt - ref).total_seconds()))


def format_countdown(seconds: int | None) -> str:
    if seconds is None:
        return "-"
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        h = seconds // 3600
        m = (seconds % 3600) // 60
        return f"{h}h {m}m" if m else f"{h}h"
    d = seconds // 86400
    h = (seconds % 86400) // 3600
    return f"{d}d {h}h" if h else f"{d}d"


def infer_task_type(task: str, explicit_type: str = "auto") -> str:
    clean_explicit = str(explicit_type or "auto").strip().lower()
    if clean_explicit and clean_explicit != "auto" and clean_explicit in TASK_FITNESS:
        return clean_explicit
    low = str(task or "").lower()
    if not low.strip():
        return "general"
    for cat, keywords in _TASK_KEYWORDS:
        if any(k in low for k in keywords):
            return cat
    return "general"


def normalize_os(target_os: str | None) -> str | None:
    os_norm = str(target_os or "").strip().lower()
    if os_norm == "linux":
        return "linux"
    if os_norm in {"win", "windows", "win32"}:
        return "win"
    if os_norm in {"mac", "macos", "darwin", "osx"}:
        return "mac"
    return None


def parse_os_platforms(raw: str | None) -> dict[str, set[str]] | None:
    """Parse per-OS available CLI map from ``linux=codex,antigravity,claude;win=codex,antigravity``."""
    result: dict[str, set[str]] = {}
    if not raw or not raw.strip():
        return None
    for chunk in raw.split(";"):
        part = chunk.strip()
        if not part or "=" not in part:
            continue
        os_key_raw, plats_raw = part.split("=", 1)
        os_key = normalize_os(os_key_raw)
        if os_key is None:
            continue
        allowed: set[str] = set()
        for item in plats_raw.split(","):
            mapped = HUB_ADAPTER_MAP.get(item.strip().lower())
            if mapped in PLATFORMS:
                allowed.add(mapped)
        result[os_key] = allowed
    return result


def sender_for_platform(platform: str, target_os: str | None = "linux") -> str | None:
    os_prefix = normalize_os(target_os)
    if os_prefix is None:
        return None

    if platform == "antigravity":
        return os_prefix
    if platform == "codex":
        return f"{os_prefix}-codex"
    if platform == "claude":
        return f"{os_prefix}-claude"
    return f"{os_prefix}-{platform}"


def _window_value(win: dict[str, Any] | None) -> tuple[float | None, str | None]:
    if not isinstance(win, dict):
        return None, None
    rem = win.get("remaining_percent")
    if rem is None:
        return None, None
    try:
        pct = max(0.0, min(100.0, float(rem)))
    except (TypeError, ValueError):
        return None, None
    resets_at = win.get("resets_at")
    return round(pct, 1), str(resets_at) if resets_at else None


def _aggregate_hub_snapshot(platform: str, raw_snap: dict[str, Any]) -> dict[str, Any]:
    """Strip all PII and return strictly sanitized platform + anonymous per-seat quota metrics."""
    summary = raw_snap.get("summary") or {}
    accounts = raw_snap.get("accounts") or []
    service_running = bool(summary.get("service_running", False))
    total_accounts = len(accounts)

    eligible_accounts: list[dict[str, Any]] = []
    all_seats: list[dict[str, Any]] = []
    used_seat_nums: set[int] = set()
    next_fallback_seat = 1

    for a in accounts:
        if not isinstance(a, dict):
            continue
        raw_slot = a.get("slot")
        if isinstance(raw_slot, int) and not isinstance(raw_slot, bool) and raw_slot > 0 and raw_slot not in used_seat_nums:
            seat_num = raw_slot
        else:
            while next_fallback_seat in used_seat_nums:
                next_fallback_seat += 1
            seat_num = next_fallback_seat
        used_seat_nums.add(seat_num)

        raw_status = str(a.get("status") or "unknown").strip().lower()
        is_enabled = a.get("enabled") is not False and a.get("paused") is not True
        is_available = is_enabled and raw_status in ("available", "warning")

        fh_pct, fh_reset = _window_value(a.get("five_hour"))
        wk_pct, wk_reset = _window_value(a.get("weekly"))
        eff_candidates = [p for p in (fh_pct, wk_pct) if p is not None]
        eff_pct = min(eff_candidates) if eff_candidates else None

        if eff_pct == 0:
            is_available = False
            raw_status = "exhausted"
        norm_status = (
            "available"
            if is_available and raw_status == "available"
            else "warning"
            if is_available
            else "exhausted"
            if raw_status in ("exhausted", "limited")
            else "disabled"
            if not is_enabled
            else "unavailable"
        )
        seat_entry = {
            "seat": seat_num,
            "label": f"#{seat_num}",
            "status": norm_status,
            "available": is_available,
            "is_current": bool(a.get("is_current", False)),
            "five_hour_pct": fh_pct,
            "five_hour_reset_at": fh_reset,
            "weekly_pct": wk_pct,
            "weekly_reset_at": wk_reset,
            "effective_pct": eff_pct,
        }
        all_seats.append(seat_entry)
        if is_available:
            eligible_accounts.append(seat_entry)

    # Sort seats: available first (highest effective/weekly quota first, then seat#), then others by seat#.
    all_seats.sort(
        key=lambda x: (
            0 if x["available"] else 1,
            -(x["effective_pct"] if x["effective_pct"] is not None else -1.0),
            -(x["weekly_pct"] if x["weekly_pct"] is not None else -1.0),
            x["seat"],
        )
    )

    best: dict[str, Any] | None = None
    if eligible_accounts:
        best = max(
            eligible_accounts,
            key=lambda x: (
                x["effective_pct"] if x["effective_pct"] is not None else -1.0,
                x["weekly_pct"] if x["weekly_pct"] is not None else -1.0,
                -x["seat"],
            ),
        )

    return {
        "platform": platform,
        "label": PLATFORM_LABELS.get(platform, platform),
        "service_running": service_running,
        "available_accounts": len(eligible_accounts),
        "total_accounts": total_accounts,
        "five_hour_pct": best["five_hour_pct"] if best else None,
        "five_hour_reset_at": best["five_hour_reset_at"] if best else None,
        "weekly_pct": best["weekly_pct"] if best else None,
        "weekly_reset_at": best["weekly_reset_at"] if best else None,
        "effective_pct": best["effective_pct"] if best else None,
        "quota_known": bool(best and best["effective_pct"] is not None),
        "best_seat": best["label"] if best else None,
        "accounts": all_seats,
        "error": str(raw_snap.get("error"))[:120] if raw_snap.get("error") else None,
    }


def _normalize_external_snapshot(item: dict[str, Any]) -> dict[str, Any] | None:
    plat = HUB_ADAPTER_MAP.get(str(item.get("platform") or "").strip().lower())
    if not plat:
        return None
    fh = item.get("five_hour_pct")
    wk = item.get("weekly_pct")
    fh_val = round(max(0.0, min(100.0, float(fh))), 1) if fh is not None else None
    wk_val = round(max(0.0, min(100.0, float(wk))), 1) if wk is not None else None
    eff_list = [p for p in (fh_val, wk_val) if p is not None]
    eff_val = min(eff_list) if eff_list else None
    avail = int(item.get("available_accounts", 1 if (eff_val is None or eff_val > 0) else 0))
    total = max(avail, int(item.get("total_accounts", 1)))
    return {
        "platform": plat,
        "label": PLATFORM_LABELS.get(plat, plat),
        "service_running": bool(item.get("service_running", True)),
        "available_accounts": avail,
        "total_accounts": total,
        "five_hour_pct": fh_val,
        "five_hour_reset_at": item.get("five_hour_reset_at"),
        "weekly_pct": wk_val,
        "weekly_reset_at": item.get("weekly_reset_at"),
        "effective_pct": eff_val,
        "quota_known": eff_val is not None,
        "error": str(item.get("error"))[:120] if item.get("error") else None,
    }


def _score_reset_bonus(
    *,
    five_hour_pct: float | None,
    five_hour_reset_at: str | None,
    weekly_pct: float | None,
    weekly_reset_at: str | None,
    now: datetime,
) -> tuple[float, str | None]:
    """Reward platforms with meaningful quota nearing its reset deadline."""
    bonus = 1.0
    note: str | None = None

    fh_sec = _seconds_until(five_hour_reset_at, now)
    if fh_sec is not None and five_hour_pct is not None and five_hour_pct >= 25.0:
        if fh_sec <= 2700:  # <= 45 min
            urgency = 0.20 * (1.0 - (fh_sec / 2700.0) * 0.4)
            bonus += urgency
            note = f"5h 剩余 {five_hour_pct:.0f}% · {format_countdown(fh_sec)} 后重置"
        elif fh_sec <= 5400 and five_hour_pct >= 50.0:  # <= 90 min
            bonus += 0.08
            note = f"5h 剩余 {five_hour_pct:.0f}% · {format_countdown(fh_sec)} 后重置"

    wk_sec = _seconds_until(weekly_reset_at, now)
    if wk_sec is not None and weekly_pct is not None and weekly_pct >= 20.0:
        if wk_sec <= 86400:  # <= 24h
            bonus += 0.25
            note = f"周剩余 {weekly_pct:.0f}% · {format_countdown(wk_sec)} 后重置"
        elif wk_sec <= 259200 and weekly_pct >= 25.0:  # <= 72h
            bonus += 0.10
            if note is None:
                note = f"周剩余 {weekly_pct:.0f}% · {format_countdown(wk_sec)} 后重置"

    return round(min(bonus, 1.35), 3), note


def recommend_agent(
    *,
    task: str,
    task_type: str = "auto",
    target_os: str = "linux",
    snapshots: list[dict[str, Any]] | None = None,
    os_platforms: dict[str, set[str]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Rank Codex / Antigravity / Claude by task fitness, remaining quota, reset urgency, and per-OS CLI availability."""
    ref_now = now or datetime.now(timezone.utc)
    resolved_os = normalize_os(target_os)
    resolved_type = infer_task_type(task, task_type)
    fitness_map = TASK_FITNESS.get(resolved_type, TASK_FITNESS["general"])
    if resolved_os is None:
        allowed_on_os = set()
    elif os_platforms is None:
        # Preserve the original Linux and Windows behavior for existing installs.
        allowed_on_os = set(PLATFORMS) if resolved_os in {"linux", "win"} else set()
    else:
        allowed_on_os = os_platforms.get(resolved_os, set())

    by_platform: dict[str, dict[str, Any]] = {}
    for item in snapshots or []:
        norm = _normalize_external_snapshot(item) if "effective_pct" not in item else item
        if norm and norm.get("platform") in PLATFORMS:
            by_platform[norm["platform"]] = norm

    has_quota_data = bool(by_platform)
    candidates: list[dict[str, Any]] = []

    for plat in PLATFORMS:
        snap = by_platform.get(plat)
        fitness = float(fitness_map.get(plat, 0.75))
        flags: list[str] = []
        cli_available_on_os = plat in allowed_on_os

        if snap is None:
            eligible = (not has_quota_data) and cli_available_on_os
            health_factor = 0.85 if not has_quota_data else 0.0
            reset_bonus = 1.0
            reset_note = None
            eff_pct = None
            fh_pct = None
            wk_pct = None
            fh_reset = None
            wk_reset = None
            avail = 0
            total = 0
            svc_ok = False
            if has_quota_data:
                flags.append("no_snapshot")
            else:
                flags.append("fitness_only")
        else:
            avail = int(snap.get("available_accounts") or 0)
            total = int(snap.get("total_accounts") or 0)
            svc_ok = bool(snap.get("service_running", True))
            fh_pct = snap.get("five_hour_pct")
            wk_pct = snap.get("weekly_pct")
            fh_reset = snap.get("five_hour_reset_at")
            wk_reset = snap.get("weekly_reset_at")
            eff_pct = snap.get("effective_pct")

            eligible = svc_ok and avail > 0 and cli_available_on_os and (eff_pct is None or eff_pct > 0)
            if not svc_ok:
                flags.append("service_down")
            if avail <= 0:
                flags.append("no_available_account")

            if eff_pct is None:
                health_factor = 0.82
                flags.append("quota_unknown")
            elif eff_pct < LOW_QUOTA_THRESHOLD_PCT:
                health_factor = 0.25
                flags.append("low_quota")
            elif eff_pct < 25.0:
                health_factor = 0.62
                flags.append("tight_quota")
            else:
                # Smooth scale: 25% -> 0.78, 100% -> 1.05
                health_factor = round(0.78 + ((eff_pct - 25.0) / 75.0) * 0.27, 3)

            reset_bonus, reset_note = _score_reset_bonus(
                five_hour_pct=fh_pct,
                five_hour_reset_at=fh_reset,
                weekly_pct=wk_pct,
                weekly_reset_at=wk_reset,
                now=ref_now,
            )
            if reset_bonus > 1.0:
                flags.append("burn_before_reset")

        if not cli_available_on_os:
            flags.append("cli_unavailable_on_os")

        raw_score = fitness * health_factor * reset_bonus
        final_score = round(raw_score, 3) if eligible else 0.0

        fh_cd = format_countdown(_seconds_until(fh_reset, ref_now)) if fh_reset else None
        wk_cd = format_countdown(_seconds_until(wk_reset, ref_now)) if wk_reset else None

        candidates.append(
            {
                "platform": plat,
                "label": PLATFORM_LABELS[plat],
                "sender": sender_for_platform(plat, resolved_os),
                "execution_mode": EXECUTION_MODES[plat],
                "eligible": eligible,
                "score": final_score,
                "fitness": round(fitness, 2),
                "health_factor": round(health_factor, 3),
                "reset_bonus": round(reset_bonus, 3),
                "reset_note": reset_note,
                "effective_pct": eff_pct,
                "five_hour_pct": fh_pct,
                "five_hour_reset_at": fh_reset,
                "five_hour_countdown": fh_cd,
                "weekly_pct": wk_pct,
                "weekly_reset_at": wk_reset,
                "weekly_countdown": wk_cd,
                "available_accounts": avail,
                "total_accounts": total,
                "service_running": svc_ok,
                "flags": flags,
            }
        )

    candidates.sort(
        key=lambda c: (
            1 if c["eligible"] else 0,
            c["score"],
            c["fitness"],
        ),
        reverse=True,
    )

    winner = candidates[0] if candidates[0]["eligible"] else None
    type_label = TASK_TYPE_LABELS.get(resolved_type, resolved_type)
    if winner is None:
        if resolved_os is None:
            reason_parts = ["未识别目标系统"]
        elif not allowed_on_os:
            reason_parts = ["目标系统未接入可用 CLI"]
        else:
            reason_parts = ["目标系统当前无可用账号"]
    else:
        reason_parts = [f"{type_label}适配 {int(round(winner['fitness'] * 100))}%"]
        if not has_quota_data:
            reason_parts.append("未配置额度源，按任务适配优先")
        elif winner["reset_note"]:
            reason_parts.append(winner["reset_note"])
        elif winner["effective_pct"] is not None:
            reason_parts.append(f"有效剩余 {winner['effective_pct']:.0f}%")
        else:
            reason_parts.append("额度未知（服务在线）")

    return {
        "task_type": resolved_type,
        "task_type_label": type_label,
        "target_os": resolved_os or target_os,
        "quota_configured": has_quota_data,
        "recommended_platform": winner["platform"] if winner else None,
        "recommended_label": winner["label"] if winner else None,
        "recommended_sender": winner["sender"] if winner else None,
        "execution_mode": winner["execution_mode"] if winner else None,
        "eligible": winner is not None,
        "score": winner["score"] if winner else 0.0,
        "reason": " · ".join(reason_parts),
        "candidates": candidates,
        "evaluated_at": ref_now.isoformat(timespec="milliseconds"),
    }


class QuotaProvider:
    """Thread-safe, non-blocking cached quota reader with pluggable local sources."""

    def __init__(
        self,
        *,
        hub_path: str | None = None,
        hub_url: str | None = None,
        json_path: str | None = None,
        os_platforms: dict[str, set[str]] | None = None,
        readiness_path: str | None = None,
        ttl_sec: float = 60.0,
    ) -> None:
        self.hub_path = (hub_path or "").strip() or None
        self.hub_url = (hub_url or "").strip() or None
        self.json_path = (json_path or "").strip() or None
        self.os_platforms = dict(os_platforms) if os_platforms is not None else None
        self.readiness_path = (readiness_path or "").strip() or None
        self.ttl_sec = max(10.0, float(ttl_sec))
        self._lock = threading.Lock()
        self._platforms: list[dict[str, Any]] = []
        self._updated_at: str | None = None
        self._updated_mono: float = 0.0
        self._refreshing = False
        self._last_error: str | None = None

    @classmethod
    def from_env(cls) -> "QuotaProvider":
        hub_path = os.environ.get("BRIDGE_AI_HUB_PATH")
        hub_url = os.environ.get("BRIDGE_AI_HUB_URL")
        if hub_url is None and hub_path:
            hub_url = "http://127.0.0.1:47890"
        return cls(
            hub_path=hub_path,
            hub_url=hub_url,
            json_path=os.environ.get("BRIDGE_QUOTA_JSON"),
            readiness_path=os.environ.get("BRIDGE_HOST_READINESS"),
            os_platforms=parse_os_platforms(os.environ.get("BRIDGE_OS_PLATFORMS")),
            ttl_sec=float(os.environ.get("BRIDGE_QUOTA_TTL_SEC", "30")),
        )

    @property
    def configured(self) -> bool:
        return bool(self.json_path or self.hub_path or self.hub_url)

    def _load_from_hub_http(self) -> list[dict[str, Any]] | None:
        """Fast-path read from local loopback ai-account-hub cached /api/snapshot (avoids duplicate CLI polling)."""
        if not self.hub_url:
            return None
        parsed = urlparse(self.hub_url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "http" or host not in ("127.0.0.1", "localhost", "::1"):
            return None
        port = parsed.port or 47890
        conn = http.client.HTTPConnection(host, port, timeout=2.5)
        try:
            conn.request("GET", "/api/snapshot", headers={"Accept": "application/json", "Host": f"{host}:{port}"})
            resp = conn.getresponse()
            raw = resp.read(4 * 1024 * 1024)
            if resp.status != 200:
                return None
            snap = json.loads(raw.decode("utf-8"))
        except (OSError, ValueError, http.client.HTTPException):
            return None
        finally:
            conn.close()
        platforms = snap.get("platforms") if isinstance(snap, dict) else None
        if not isinstance(platforms, dict):
            return None
        result: list[dict[str, Any]] = []
        for hub_key, plat in (("gpt", "codex"), ("antigravity", "antigravity"), ("claude", "claude")):
            pdata = platforms.get(hub_key)
            if isinstance(pdata, dict):
                result.append(_aggregate_hub_snapshot(plat, pdata))
        return result or None

    def _load_from_json(self) -> list[dict[str, Any]]:
        assert self.json_path is not None
        raw = json.loads(Path(self.json_path).read_text(encoding="utf-8"))
        items = raw.get("platforms", raw) if isinstance(raw, dict) else raw
        result: list[dict[str, Any]] = []
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict):
                norm = _normalize_external_snapshot(item)
                if norm:
                    result.append(norm)
        return result

    def _load_from_hub(self) -> list[dict[str, Any]]:
        assert self.hub_path is not None
        hub_dir = Path(self.hub_path).expanduser().resolve()
        if not hub_dir.is_dir():
            raise FileNotFoundError(f"AI hub directory not found: {hub_dir}")
        if str(hub_dir) not in sys.path:
            sys.path.insert(0, str(hub_dir))

        from hub.adapters import AntigravityAdapter, ClaudeAdapter, GptAdapter  # type: ignore[import-not-found]
        from hub.store import HubStore  # type: ignore[import-not-found]

        store = HubStore()
        result: list[dict[str, Any]] = []
        for cls, plat in (
            (GptAdapter, "codex"),
            (AntigravityAdapter, "antigravity"),
            (ClaudeAdapter, "claude"),
        ):
            try:
                adapter = cls(store)
                raw = adapter.get_snapshot(force_refresh=False, mask_emails=True)
                result.append(_aggregate_hub_snapshot(plat, raw))
            except Exception as exc:
                result.append(
                    {
                        "platform": plat,
                        "label": PLATFORM_LABELS[plat],
                        "service_running": False,
                        "available_accounts": 0,
                        "total_accounts": 0,
                        "five_hour_pct": None,
                        "five_hour_reset_at": None,
                        "weekly_pct": None,
                        "weekly_reset_at": None,
                        "effective_pct": None,
                        "quota_known": False,
                        "error": f"{type(exc).__name__}",
                    }
                )
        return result

    def _refresh_sync(self) -> None:
        err: str | None = None
        loaded: list[dict[str, Any]] = []
        try:
            if self.json_path:
                loaded = self._load_from_json()
            else:
                loaded = self._load_from_hub_http() or []
                if not loaded and self.hub_path:
                    loaded = self._load_from_hub()
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"[:160]
        with self._lock:
            if loaded or self.readiness_path:
                self._platforms = loaded
            self._updated_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            self._updated_mono = time.monotonic()
            self._last_error = err
            self._refreshing = False

    def _maybe_start_refresh(self, force: bool = False) -> None:
        if not self.configured:
            return
        with self._lock:
            stale = (time.monotonic() - self._updated_mono) >= self.ttl_sec or not self._platforms
            if self._refreshing or (not force and not stale):
                return
            self._refreshing = True
        t = threading.Thread(target=self._refresh_sync, daemon=True, name="bridge-quota-refresh")
        t.start()

    def _host_state(self, watchers: tuple[str, ...] | list[str]) -> dict[str, Any]:
        policy = {k: sorted(v) for k, v in (self.os_platforms or {}).items()}
        if not self.readiness_path:
            return {"os_platforms": policy}
        if self.os_platforms is None:
            # Remote devices always require an explicit allowlist.
            policy["linux"] = list(PLATFORMS)
        # The probe writes atomically. Never accept a stale login after a host
        # sleeps, a tunnel drops, or the probe timer stops.
        data = {}
        try:
            with Path(self.readiness_path).open(encoding="utf-8") as stream:
                age = time.time() - os.fstat(stream.fileno()).st_mtime
                if 0 <= age <= 180:
                    data = json.load(stream)
        except (OSError, ValueError):
            pass
        hosts = {}
        desktops = {}
        for os_name in ("win", "mac"):
            entry = data.get(os_name) if isinstance(data, dict) else None
            status = {}
            for name in PLATFORMS:
                value = entry.get(name) if isinstance(entry, dict) else None
                status[name] = value if value in ("signed_in", "signed_out", "missing", "unknown") else "unknown"
            hosts[os_name] = status
            apps = entry.get("desktop") if isinstance(entry, dict) else None
            desktop = {}
            for name in ("codex", "antigravity"):
                state = apps.get(name) if isinstance(apps, dict) else None
                if name == "antigravity" and state == "watching":
                    state = "connected" if os_name in watchers else "running"
                elif state not in ("installed", "running", "missing"):
                    state = "unknown"
                desktop[name] = state
            desktops[os_name] = desktop
            policy[os_name] = [
                p for p in policy.get(os_name, [])
                if status[p] == "signed_in" or desktop.get(p) == "connected"
            ]
        return {"os_platforms": policy, "host_readiness": hosts, "host_desktop": desktops, "pool_os": "linux"}

    def route(self, snapshot: dict[str, Any], *, task: str, target_os: str, task_type: str = "auto") -> dict[str, Any]:
        allowed = self.os_platforms
        items = snapshot["platforms"]
        local = False
        if self.readiness_path:
            allowed = {k: set(v) for k, v in snapshot["os_platforms"].items()}
            local = normalize_os(target_os) in ("win", "mac")
            if local:
                # A successful CLI login is evidence of identity only. Linux
                # account counts and remaining quota do not apply on this host.
                items = []
            else:
                updated = _parse_iso_utc(snapshot.get("updated_at"))
                age = (datetime.now(timezone.utc) - updated).total_seconds() if updated else None
                if not items or snapshot.get("error") or age is None or not 0 <= age <= 180:
                    allowed = {}
        result = recommend_agent(task=task, task_type=task_type, target_os=target_os,
                                 snapshots=items, os_platforms=allowed)
        if local:
            host = normalize_os(target_os)
            app = snapshot["host_desktop"][host].get(result["recommended_platform"])
            # Prefer a verified room listener when both desktop and CLI exist.
            if result["eligible"] and app == "connected":
                result["recipient_kind"] = "desktop"
                result["reason"] = "Antigravity 桌面 App 正在接单 · 额度未知"
                result["recommended_label"] = "Antigravity 桌面 App"
            elif result["eligible"]:
                result["recipient_kind"] = "cli"
                result["reason"] = "目标电脑的本机 CLI 已登录 · 额度未知"
            else:
                result["reason"] = "目标电脑暂无可接单的桌面 App 或 CLI"
        elif self.readiness_path and normalize_os(target_os) == "linux" and not allowed:
            result["reason"] = "Linux 账号池暂时无法确认"
        return result

    def get_snapshot(self, *, force: bool = False, wait_if_empty: bool = False,
                     watchers: tuple[str, ...] | list[str] = ()) -> dict[str, Any]:
        host_state = self._host_state(watchers)
        if not self.configured:
            return {
                "configured": False,
                "source": None,
                "updated_at": None,
                "refreshing": False,
                "error": None,
                **host_state,
                "platforms": [],
            }
        with self._lock:
            expired = self.readiness_path and time.monotonic() - self._updated_mono > 180
            if expired:
                self._platforms = []
            sync = wait_if_empty and not self._platforms and not self._refreshing
            if sync:
                self._refreshing = True
        if sync:
            self._refresh_sync()
        else:
            self._maybe_start_refresh(force=force)

        now = datetime.now(timezone.utc)
        with self._lock:
            items = []
            for p in self._platforms:
                copy = dict(p)
                copy["five_hour_countdown"] = (
                    format_countdown(_seconds_until(copy.get("five_hour_reset_at"), now))
                    if copy.get("five_hour_reset_at")
                    else None
                )
                copy["weekly_countdown"] = (
                    format_countdown(_seconds_until(copy.get("weekly_reset_at"), now))
                    if copy.get("weekly_reset_at")
                    else None
                )
                raw_accounts = copy.get("accounts")
                if isinstance(raw_accounts, list):
                    enriched_accounts = []
                    for acc in raw_accounts:
                        ac = dict(acc)
                        ac["five_hour_countdown"] = (
                            format_countdown(_seconds_until(ac.get("five_hour_reset_at"), now))
                            if ac.get("five_hour_reset_at")
                            else None
                        )
                        ac["weekly_countdown"] = (
                            format_countdown(_seconds_until(ac.get("weekly_reset_at"), now))
                            if ac.get("weekly_reset_at")
                            else None
                        )
                        enriched_accounts.append(ac)
                    copy["accounts"] = enriched_accounts
                items.append(copy)
            # Keep consistent order: codex, antigravity, claude
            order = {p: i for i, p in enumerate(PLATFORMS)}
            items.sort(key=lambda x: order.get(x["platform"], 99))
            return {
                "configured": True,
                "source": "json" if self.json_path else "ai-account-hub",
                "updated_at": self._updated_at,
                "refreshing": self._refreshing,
                "error": self._last_error,
                **host_state,
                "platforms": items,
            }


def _cli_main() -> int:
    parser = argparse.ArgumentParser(description="Recommend or dispatch a task across Codex, Antigravity, and Claude.")
    parser.add_argument("--task", required=True, help="Task summary to score and route.")
    parser.add_argument("--type", dest="task_type", default="auto", choices=["auto", *TASK_FITNESS.keys()])
    parser.add_argument("--os", dest="target_os", default="linux", choices=["linux", "win", "mac"])
    parser.add_argument("--hub-path", default=os.environ.get("BRIDGE_AI_HUB_PATH"), help="Optional ai-account-hub path.")
    parser.add_argument("--quota-json", default=os.environ.get("BRIDGE_QUOTA_JSON"), help="Optional sanitized quota JSON.")
    parser.add_argument("--os-platforms", default=os.environ.get("BRIDGE_OS_PLATFORMS"), help="Optional per-OS CLI allowlist.")
    parser.add_argument("--exec", dest="do_exec", action="store_true", help="Execute codex/claude locally when selected.")
    args = parser.parse_args()
    if args.do_exec and args.target_os != normalize_os(platform.system()):
        parser.error("--exec requires --os to match the local system")

    provider = QuotaProvider(
        hub_path=args.hub_path,
        json_path=args.quota_json,
        hub_url=os.environ.get("BRIDGE_AI_HUB_URL"),
        readiness_path=os.environ.get("BRIDGE_HOST_READINESS"),
        os_platforms=parse_os_platforms(args.os_platforms),
    )
    snap = provider.get_snapshot(wait_if_empty=True)
    rec = provider.route(
        snap, task=args.task,
        task_type=args.task_type,
        target_os=args.target_os,
    )
    print(json.dumps(rec, ensure_ascii=False, indent=2))
    if args.do_exec:
        if not rec["eligible"]:
            return 1
        mode = rec["execution_mode"]
        if mode == "codex_exec":
            return subprocess.call(["codex", "exec", args.task])
        if mode == "claude_cli":
            return subprocess.call(["claude", "-p", args.task])
        print("Antigravity selected: dispatch into agent-bridge room to wake the active watcher.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main())
