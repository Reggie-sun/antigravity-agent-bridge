"""SQLite-backed room message bus with peer presence and real-time asyncio wakeups."""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


VALID_KINDS = {"msg", "ask", "reply", "result", "handoff", "blocker", "done"}
PEER_IDLE_WARN_SEC = 180
ACTIVE_WORK_WINDOW_SEC = 1200
AUTO_ARCHIVE_GRACE_SEC = 120
COMPLETED_SILENT_ARCHIVE_SEC = 1800
STALE_ROOM_ARCHIVE_SEC = 7200
LOCK_DEFAULT_TTL_SEC = 600
LOCK_MIN_TTL_SEC = 30
LOCK_MAX_TTL_SEC = 3600
LOCK_QUEUE_STALE_SEC = 1800
LOCK_PROMOTED_MAX_TTL_SEC = 300
_RESOURCE_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,63}$")
_MENTION_RE = re.compile(r"(?:^|[\s(`\"'\[，。；：])@([A-Za-z0-9][A-Za-z0-9._-]{0,63})")
_LEADING_MENTION_PREFIX_RE = re.compile(
    r"^\s*(?:[>*\-•`]\s*)*((?:@[A-Za-z0-9][A-Za-z0-9._-]{0,63}[\s,，、:：;；]*)+)"
)
_ROOM_MAC_HINT_RE = re.compile(
    r"(?:\b(?:macos|darwin)\b|mac-(?:arm64|parity|setup|build|gui|sync)|mac\s*mini)",
    re.IGNORECASE,
)
_ROOM_WIN_HINT_RE = re.compile(
    r"(?:\b(?:windows|win11|win10)\b|win-(?:setup|build|gui|qa))",
    re.IGNORECASE,
)
_ROOM_LINUX_HINT_RE = re.compile(
    r"\b(?:linux|ubuntu|debian)\b",
    re.IGNORECASE,
)

_CLOSING_ACK_RE = re.compile(
    r"(实测全过|全部通过|验收通过|验收完成|全部完成|清理完成|已清理|已彻底删除|已完成清理|已闭环|已收口|随时通知|随时叫我|all\s+pass|all\s+green|lgtm|looks\s+good|ready\s+to\s+close|cleanup\s+(?:done|complete))",
    re.IGNORECASE,
)
_PENDING_ACTION_RE = re.compile(
    r"([?？]|请帮忙|请排查|请修复|请处理|请回复|请确认|请验收|请复验|请实测|请测试|请检查|请核对|please\s+(?:check|verify|fix|run|confirm|reply))",
    re.IGNORECASE,
)
_SELF_TAKEOVER_RE = re.compile(
    r"(由我接手|我来接手|我已接手|自行接手|通过\s*SSH\s*自行|请勿再启动|请勿启动|不要再启动|无需再操作|不用再操作|无需回复|不用回复|仅同步|仅通知|仅告知|taking\s+over|takeover|no\s+action\s+needed|\bfyi\b)",
    re.IGNORECASE,
)


def _is_self_takeover(body: str | None) -> bool:
    return bool(_SELF_TAKEOVER_RE.search(body or ""))


def _expects_peer_reply(kind: str | None, body: str | None) -> bool:
    k = (kind or "").strip().lower()
    if k in {"done", "reply", "result"}:
        return False
    if k == "blocker":
        return True
    if _is_self_takeover(body):
        return False
    return k in {"ask", "handoff", "msg"}


def _is_completed_handoff(kind: str | None, body: str | None) -> bool:
    k = (kind or "").strip().lower()
    text = body or ""
    if k == "done":
        return True
    if _PENDING_ACTION_RE.search(text):
        return False
    if k == "result":
        return True
    if k == "reply" and _CLOSING_ACK_RE.search(text):
        return True
    return False


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _utc_after(seconds: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=float(seconds))).isoformat(timespec="milliseconds")


def _remaining_seconds(iso_ts: str | None) -> int:
    if not iso_ts:
        return 0
    try:
        dt = datetime.fromisoformat(iso_ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        return max(0, int(round(delta)))
    except ValueError:
        return 0


def _clean_resource(resource: str) -> str:
    cleaned = (resource or "").strip().lower()
    if not cleaned or not _RESOURCE_RE.match(cleaned):
        raise ValueError("resource must match ^[a-z0-9][a-z0-9._:-]{0,63}$ (e.g. 'win-desktop', 'linux-desktop')")
    return cleaned


def _extract_leading_mentions(body: str | None) -> list[str]:
    """Extract @tokens only from the leading addressing prefix of a message."""
    m = _LEADING_MENTION_PREFIX_RE.match(body or "")
    if not m:
        return []
    seen: list[str] = []
    for tok in re.findall(r"@([A-Za-z0-9][A-Za-z0-9._-]{0,63})", m.group(1)):
        clean = tok.strip()
        if clean and clean not in seen:
            seen.append(clean)
    return seen


def _infer_target_oses(
    *,
    room: str = "",
    branch: str = "",
    task: str = "",
    peers: list[dict[str, Any]] | None = None,
    last_sender: str | None = None,
    last_body: str = "",
    last_meta: dict[str, Any] | None = None,
) -> set[str]:
    sender_os = _infer_os(last_sender) if last_sender else "unknown"

    # Priority 1: explicit meta["to"] or leading @mention prefix
    meta_to = last_meta.get("to") if isinstance(last_meta, dict) else None
    explicit_tokens: list[str] = []
    if meta_to:
        raw_items = [meta_to] if isinstance(meta_to, str) else list(meta_to)
        explicit_tokens = [str(item or "").strip().lstrip("@") for item in raw_items if item]
    else:
        explicit_tokens = _extract_leading_mentions(last_body)
    if explicit_tokens:
        explicit_oses = {
            os_name
            for tok in explicit_tokens
            if (os_name := _infer_os(tok)) != "unknown" and os_name != sender_os
        }
        if explicit_oses:
            return explicit_oses

    # Priority 2: already-joined remote peers with known OS
    peer_oses = {
        p.get("os")
        for p in (peers or [])
        if p.get("os") not in {None, "", "unknown", sender_os}
    }
    if peer_oses:
        return peer_oses

    # Priority 3: explicit OS hints in room/branch/task metadata
    hint_text = f"{room} {branch} {task}"
    hint_oses: set[str] = set()
    if _ROOM_MAC_HINT_RE.search(hint_text):
        hint_oses.add("macos")
    if _ROOM_WIN_HINT_RE.search(hint_text):
        hint_oses.add("windows")
    if _ROOM_LINUX_HINT_RE.search(hint_text):
        hint_oses.add("linux")
    hint_oses.discard(sender_os)
    if hint_oses:
        return hint_oses

    # Priority 4: unconstrained fallback (any OS != sender_os)
    return set()


def _extract_mentions(body: str | None, extra_to: list[str] | str | None = None) -> list[str]:
    seen: list[str] = []
    if extra_to:
        raw_items = [extra_to] if isinstance(extra_to, str) else list(extra_to)
        for item in raw_items:
            tok = str(item or "").strip().lstrip("@")
            if tok and tok not in seen:
                seen.append(tok)
    for m in _MENTION_RE.finditer(body or ""):
        tok = m.group(1).strip()
        if tok and tok not in seen:
            seen.append(tok)
    return seen


def _message_targets_peer(msg: dict[str, Any], peer: str) -> bool:
    if msg.get("kind") in {"done", "blocker"}:
        return True
    meta = msg.get("meta") if isinstance(msg.get("meta"), dict) else {}
    mentions = meta.get("mentions") if isinstance(meta.get("mentions"), list) else None
    if mentions is None:
        mentions = _extract_mentions(msg.get("body"))
    if not mentions:
        return True  # Broadcast message with no explicit @mentions
    peer_low = peer.strip().lower()
    peer_os = _infer_os(peer_low)
    os_aliases = {"windows": {"win", "windows"}, "linux": {"linux"}, "macos": {"mac", "macos"}}.get(peer_os, set())
    for m in mentions:
        ml = str(m).strip().lower()
        if ml == "all" or ml == peer_low or ml in os_aliases:
            return True
    return False


def _idle_seconds(iso_ts: str | None) -> int | None:
    if not iso_ts:
        return None
    try:
        dt = datetime.fromisoformat(iso_ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (datetime.now(timezone.utc) - dt).total_seconds()
        return max(0, int(delta))
    except ValueError:
        return None


def _enrich_peers(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    peers: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        idle = _idle_seconds(item.get("last_seen"))
        item["idle_sec"] = idle
        item["live_waiting"] = bool(item.get("state") == "waiting" and idle is not None and idle <= 180)
        peers.append(item)
    return peers


_COMMIT_RE = re.compile(r"(?:^|[\s`@(/])([0-9a-f]{7,40})(?=$|[\s`.,):/])")
_ARTIFACT_RE = re.compile(r"\b([A-Za-z0-9_.-]+\.(?:msi|exe|deb|pyz|ps1|sh|mjs))\b", re.IGNORECASE)
_HTTP_STATUS_RE = re.compile(r"\b(?:HTTP\s+|status[=:\s]+)([245]\d{2})\b", re.IGNORECASE)
_GREETING_PREFIX_RE = re.compile(
    r"^(?:你好\s*(?:Linux|Windows)?\s*Agent[，,！!\s]*|Hi\s+(?:Linux|Windows)\s+Agent[，,!\s]*)",
    re.IGNORECASE,
)


def _match_primary_action(text: str) -> str | None:
    if any(k in text for k in ("原子发布", "原子替换", "正式发布", "公网下载入口", "发布到", "已上线", "deploy", "release")):
        return "deploy"
    if any(
        k in text
        for k in (
            "门禁",
            "实扫",
            "mpcmdrun",
            "self-test",
            "selftest",
            "threats=0",
            "result=pass",
            "回归",
            "验收",
            "全部通过",
            "校验通过",
            "真机",
        )
    ):
        return "test"
    if any(k in text for k in ("构建", "打包", "wixl", "build", "编译")):
        return "build"
    if any(k in text for k in ("修复", "排查", "根因", "fix", "诊断", "bug")):
        return "fix"
    return None


_REAL_ALERT_RE = re.compile(
    r"(?:error_virus|result\s*=\s*fail|threats\s*=\s*[1-9]\d*|http\s+(?:401|403|500|502|503|504)\b|"
    r"被拦截|拦截了|检出病毒|检出误报|触发拦截|阻塞告警|报告阻塞|阻塞发版)",
    re.IGNORECASE,
)


def _infer_action_type(kind: str, body: str) -> str:
    low = body.lower()
    if kind == "done" or "room closed" in low or "闭环完成" in low or "全部完成" in low:
        return "done"
    if kind == "blocker":
        return "alert"

    lead = _extract_headline(body, kind).lower()
    if _REAL_ALERT_RE.search(lead) or (kind != "ask" and _REAL_ALERT_RE.search(body)):
        return "alert"

    lead_action = _match_primary_action(lead)
    if lead_action is not None:
        return lead_action

    body_action = _match_primary_action(low)
    if body_action is not None:
        return body_action

    if any(k in low for k in (".msi", ".exe")):
        return "build"
    if any(k in low for k in ("发布", "上线", "推送", "push")):
        return "deploy"
    if any(k in low for k in ("验证", "实测", "test", "pass")):
        return "test"
    return "sync"


def _truncate_clean(text: str, max_len: int = 44) -> str:
    if len(text) <= max_len:
        return text
    cut = text[: max_len - 1]
    # Avoid splitting an ASCII word mid-token
    if cut and cut[-1].isascii() and cut[-1].isalnum() and text[max_len - 1].isascii() and text[max_len - 1].isalnum():
        trimmed = re.sub(r"[A-Za-z0-9_.-]+$", "", cut).rstrip()
        if len(trimmed) >= 12:
            cut = trimmed
    return cut.rstrip(" ，,、:：;；") + "…"


def _extract_headline(body: str, kind: str) -> str:
    text = str(body or "").strip()
    if not text:
        return "空消息"
    if text.startswith("Room closed. Summary:"):
        text = text[len("Room closed. Summary:") :].strip()
    elif text == "Room closed.":
        return "任务已归档关闭"

    first_line = ""
    for raw_line in text.splitlines():
        cleaned = raw_line.strip()
        if not cleaned or cleaned.startswith("```"):
            continue
        cleaned = re.sub(r"^[#>*\-+\d.)\s]+", "", cleaned).strip()
        cleaned = _GREETING_PREFIX_RE.sub("", cleaned).strip()
        cleaned = re.sub(r"[`*]", "", cleaned)
        if len(cleaned) >= 4:
            first_line = cleaned
            break
    if not first_line:
        first_line = re.sub(r"\s+", " ", text)
    for sep in ("。", "；", "：", "\n"):
        idx = first_line.find(sep)
        if 12 <= idx <= 42:
            first_line = first_line[:idx]
            break
    return _truncate_clean(first_line, 44)


def _extract_badges(body: str, kind: str, meta: dict[str, Any] | None = None) -> list[dict[str, str]]:
    badges: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(label: str, tone: str = "neutral") -> None:
        key = label.lower()
        if key in seen or len(badges) >= 4:
            return
        seen.add(key)
        badges.append({"label": label, "tone": tone})

    low = body.lower()
    if "threats=0" in low:
        add("THREATS=0", "ok")
    if "result=pass" in low or re.search(r"\bpass\b", low) or "全部通过" in body or "校验通过" in body:
        add("PASS", "ok")
    elif kind == "blocker" or (kind != "ask" and bool(_REAL_ALERT_RE.search(body))):
        add("ALERT", "danger")
    elif kind == "done":
        add("DONE", "ok")

    for m in _ARTIFACT_RE.finditer(body):
        add(m.group(1), "artifact")
        if len(badges) >= 3:
            break

    # Pull commit hash from meta first, then body
    meta_dict = meta if isinstance(meta, dict) else {}
    for k, v in meta_dict.items():
        if "commit" in str(k).lower() and isinstance(v, str) and len(v) >= 7:
            add(f"@{v[:7]}", "commit")
            break
    else:
        for m in _COMMIT_RE.finditer(body):
            cand = m.group(1)
            # Skip pure digits or obvious hex-like words
            if cand.isdigit():
                continue
            if any(c.isdigit() for c in cand) and any(c in "abcdef" for c in cand):
                add(f"@{cand[:7]}", "commit")
                break

    if len(badges) < 4:
        http_m = _HTTP_STATUS_RE.search(body)
        if http_m and http_m.group(1) in {"200", "401", "403", "404", "500", "502", "503"}:
            code = http_m.group(1)
            add(f"HTTP {code}", "ok" if code == "200" else "danger")

    return badges


def summarize_message(
    body: str,
    kind: str,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "headline": _extract_headline(body, kind),
        "action": _infer_action_type(kind, body),
        "badges": _extract_badges(body, kind, meta),
    }


def _clean_room(room: str) -> str:
    cleaned = room.strip()
    if not cleaned:
        raise ValueError("room must be a non-empty string")
    if len(cleaned) > 128:
        raise ValueError("room name must be <= 128 characters")
    return cleaned


def _clean_sender(sender: str) -> str:
    cleaned = sender.strip()
    if not cleaned:
        raise ValueError("sender must be a non-empty string")
    if len(cleaned) > 64:
        raise ValueError("sender must be <= 64 characters")
    return cleaned


def _infer_os(sender: str) -> str:
    low = sender.lower()
    if low.startswith("win"):
        return "windows"
    if low.startswith("linux"):
        return "linux"
    if low.startswith("mac") or low.startswith("darwin"):
        return "macos"
    return "unknown"


class BridgeStore:
    """Thread-safe SQLite store with room metadata, peer presence, and asyncio wakeups."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._cond_lock = threading.Lock()
        self._room_conditions: dict[str, asyncio.Condition] = {}
        self._lock_conditions: dict[str, asyncio.Condition] = {}
        self._global_condition: asyncio.Condition | None = None
        self._event_version = 1
        self._conn = sqlite3.connect(
            str(self.db_path),
            check_same_thread=False,
            timeout=15.0,
            isolation_level=None,
        )
        self._conn.row_factory = sqlite3.Row
        self._init_db()

    def _init_db(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA busy_timeout=10000;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS rooms (
                    name TEXT PRIMARY KEY,
                    status TEXT NOT NULL DEFAULT 'open',
                    repo TEXT NOT NULL DEFAULT '',
                    branch TEXT NOT NULL DEFAULT '',
                    task TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            existing_cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(rooms)").fetchall()
            }
            for col in ("repo", "branch", "task"):
                if col not in existing_cols:
                    self._conn.execute(
                        f"ALTER TABLE rooms ADD COLUMN {col} TEXT NOT NULL DEFAULT ''"
                    )

            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS peers (
                    room TEXT NOT NULL,
                    peer TEXT NOT NULL,
                    os TEXT NOT NULL DEFAULT 'unknown',
                    repo TEXT NOT NULL DEFAULT '',
                    branch TEXT NOT NULL DEFAULT '',
                    cwd TEXT NOT NULL DEFAULT '',
                    task TEXT NOT NULL DEFAULT '',
                    state TEXT NOT NULL DEFAULT 'active',
                    last_seen TEXT NOT NULL,
                    PRIMARY KEY (room, peer)
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    room TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    sender TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'msg',
                    body TEXT NOT NULL,
                    meta_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    UNIQUE(room, seq)
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_messages_room_seq ON messages(room, seq)"
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS resource_locks (
                    resource TEXT PRIMARY KEY,
                    holder TEXT NOT NULL,
                    room TEXT NOT NULL DEFAULT '',
                    task TEXT NOT NULL DEFAULT '',
                    acquired_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS resource_lock_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    resource TEXT NOT NULL,
                    requester TEXT NOT NULL,
                    room TEXT NOT NULL DEFAULT '',
                    task TEXT NOT NULL DEFAULT '',
                    ttl_sec INTEGER NOT NULL DEFAULT 600,
                    enqueued_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(resource, requester)
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_lock_queue_res_id ON resource_lock_queue(resource, id)"
            )
            # Clean up any legacy internal __any__ sentinel row from rooms table.
            self._conn.execute("DELETE FROM rooms WHERE name = '__any__'")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _get_condition(self, room: str) -> asyncio.Condition:
        with self._cond_lock:
            cond = self._room_conditions.get(room)
            if cond is None:
                cond = asyncio.Condition()
                self._room_conditions[room] = cond
            return cond

    def _get_lock_condition(self, resource: str) -> asyncio.Condition:
        with self._cond_lock:
            cond = self._lock_conditions.get(resource)
            if cond is None:
                cond = asyncio.Condition()
                self._lock_conditions[resource] = cond
            return cond

    def _get_global_condition(self) -> asyncio.Condition:
        with self._cond_lock:
            if self._global_condition is None:
                self._global_condition = asyncio.Condition()
            return self._global_condition

    def get_event_version(self) -> int:
        return self._event_version

    def _bump_event_version(self) -> int:
        self._event_version += 1
        return self._event_version

    async def _notify_global(self) -> None:
        self._bump_event_version()
        gcond = self._get_global_condition()
        async with gcond:
            gcond.notify_all()

    async def _notify_room(self, room: str) -> None:
        self._bump_event_version()
        cond = self._get_condition(room)
        async with cond:
            cond.notify_all()
        gcond = self._get_global_condition()
        async with gcond:
            gcond.notify_all()

    async def _notify_lock(self, resource: str) -> None:
        self._bump_event_version()
        lcond = self._get_lock_condition(resource)
        async with lcond:
            lcond.notify_all()
        gcond = self._get_global_condition()
        async with gcond:
            gcond.notify_all()

    async def wait_for_change(self, after_version: int, timeout_sec: float = 15.0) -> int:
        self.auto_archive_standby_rooms()
        changed_locks = self._gc_expired_locks_sync()
        for res in changed_locks:
            lcond = self._get_lock_condition(res)
            async with lcond:
                lcond.notify_all()
        if self._event_version > after_version:
            return self._event_version
        gcond = self._get_global_condition()
        try:
            async with gcond:
                if self._event_version > after_version:
                    return self._event_version
                await asyncio.wait_for(gcond.wait(), timeout=max(0.5, float(timeout_sec)))
        except asyncio.TimeoutError:
            self.auto_archive_standby_rooms()
            changed_after = self._gc_expired_locks_sync()
            for res in changed_after:
                lcond = self._get_lock_condition(res)
                async with lcond:
                    lcond.notify_all()
        return self._event_version

    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> dict[str, Any]:
        try:
            meta = json.loads(row["meta_json"]) if row["meta_json"] else {}
        except json.JSONDecodeError:
            meta = {}
        item: dict[str, Any] = {
            "seq": row["seq"],
            "room": row["room"],
            "sender": row["sender"],
            "kind": row["kind"],
            "body": row["body"],
            "meta": meta,
            "created_at": row["created_at"],
        }
        if "id" in row.keys():
            item["id"] = row["id"]
        return item

    def _upsert_peer_in_tx(
        self,
        room: str,
        peer: str,
        state: str,
        now: str,
        repo: str | None = None,
        branch: str | None = None,
        cwd: str | None = None,
        task: str | None = None,
    ) -> None:
        existing = self._conn.execute(
            "SELECT os, repo, branch, cwd, task FROM peers WHERE room = ? AND peer = ?",
            (room, peer),
        ).fetchone()
        os_name = _infer_os(peer)
        if existing is None:
            self._conn.execute(
                """
                INSERT INTO peers (room, peer, os, repo, branch, cwd, task, state, last_seen)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    room,
                    peer,
                    os_name,
                    (repo or "").strip(),
                    (branch or "").strip(),
                    (cwd or "").strip(),
                    (task or "").strip(),
                    state,
                    now,
                ),
            )
        else:
            self._conn.execute(
                """
                UPDATE peers
                SET os = ?, repo = ?, branch = ?, cwd = ?, task = ?, state = ?, last_seen = ?
                WHERE room = ? AND peer = ?
                """,
                (
                    os_name if os_name != "unknown" else existing["os"],
                    repo.strip() if repo and repo.strip() else existing["repo"],
                    branch.strip() if branch and branch.strip() else existing["branch"],
                    cwd.strip() if cwd and cwd.strip() else existing["cwd"],
                    task.strip() if task and task.strip() else existing["task"],
                    state,
                    now,
                    room,
                    peer,
                ),
            )

    def _touch_peer_sync(
        self,
        room: str,
        peer: str,
        state: str,
        repo: str | None = None,
        branch: str | None = None,
        cwd: str | None = None,
        task: str | None = None,
        create_room: bool = True,
    ) -> None:
        clean_room = _clean_room(room)
        clean_peer = _clean_sender(peer)
        now = _utc_now()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                if create_room:
                    existing_room = self._conn.execute(
                        "SELECT repo, branch, task FROM rooms WHERE name = ?",
                        (clean_room,),
                    ).fetchone()
                    if existing_room is None:
                        self._conn.execute(
                            """
                            INSERT INTO rooms (name, status, repo, branch, task, description, summary, created_at, updated_at)
                            VALUES (?, 'open', ?, ?, ?, '', '', ?, ?)
                            """,
                            (
                                clean_room,
                                (repo or "").strip(),
                                (branch or "").strip(),
                                (task or "").strip(),
                                now,
                                now,
                            ),
                        )
                    else:
                        self._conn.execute(
                            """
                            UPDATE rooms
                            SET repo = ?, branch = ?, task = ?, updated_at = ?
                            WHERE name = ?
                            """,
                            (
                                repo.strip() if repo and repo.strip() else existing_room["repo"],
                                branch.strip() if branch and branch.strip() else existing_room["branch"],
                                task.strip() if task and task.strip() else existing_room["task"],
                                now,
                                clean_room,
                            ),
                        )
                self._upsert_peer_in_tx(
                    room=clean_room,
                    peer=clean_peer,
                    state=state,
                    now=now,
                    repo=repo,
                    branch=branch,
                    cwd=cwd,
                    task=task,
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def auto_archive_standby_rooms(
        self,
        grace_sec: int = AUTO_ARCHIVE_GRACE_SEC,
        completed_silent_sec: int = COMPLETED_SILENT_ARCHIVE_SEC,
        stale_sec: int = STALE_ROOM_ARCHIVE_SEC,
    ) -> list[str]:
        """Silently archive open rooms that are finished or abandoned.

        Triggers silently (without inserting a noisy message or waking sleeping watchers) when:
        1. Both OS peers are actively waiting after a completed handoff for >= ``grace_sec`` (2m);
        2. No peer is live-waiting, the room previously had a ``done`` close message, and only a
           trailing non-request reply/result arrived >= ``grace_sec`` ago;
        3. No peer is live-waiting after a completed handoff (``result`` or closing ``reply``)
           for >= ``completed_silent_sec`` (30m);
        4. No peer is live-waiting, the latest message is not a ``blocker``, and all peers and
           messages have been completely silent for >= ``stale_sec`` (2h).

        Any future new request (``ask``/``handoff``/``msg``/``blocker``) automatically reopens the room.
        """
        archived: list[str] = []
        now = _utc_now()
        safe_grace = max(0, int(grace_sec))
        safe_completed = max(0, int(completed_silent_sec))
        safe_stale = max(0, int(stale_sec))
        with self._lock:
            open_rows = self._conn.execute(
                "SELECT name, summary, updated_at FROM rooms WHERE status = 'open' AND name != '__any__'"
            ).fetchall()
            if not open_rows:
                return archived

            for r in open_rows:
                room_name = r["name"]
                peer_rows = self._conn.execute(
                    "SELECT peer, os, state, last_seen FROM peers WHERE room = ?",
                    (room_name,),
                ).fetchall()
                peers = _enrich_peers(peer_rows)
                waiting_peers = [p for p in peers if p["live_waiting"]]
                waiting_os = {p["os"] for p in waiting_peers if p["os"] != "unknown"}

                last_msg = self._conn.execute(
                    "SELECT seq, kind, body, created_at FROM messages WHERE room = ? ORDER BY seq DESC LIMIT 1",
                    (room_name,),
                ).fetchone()
                if last_msg is None:
                    continue
                age = _idle_seconds(last_msg["created_at"])
                if age is None:
                    continue

                completed = _is_completed_handoff(last_msg["kind"], last_msg["body"])
                should_archive = False

                if len(waiting_os) >= 2:
                    should_archive = completed and age >= safe_grace
                elif not waiting_peers:
                    freshest_peer_idle = min(
                        (p["idle_sec"] for p in peers if p["idle_sec"] is not None),
                        default=age,
                    )
                    effective_idle = min(age, freshest_peer_idle)
                    had_prior_done = (
                        self._conn.execute(
                            "SELECT 1 FROM messages WHERE room = ? AND kind = 'done' LIMIT 1",
                            (room_name,),
                        ).fetchone()
                        is not None
                    )
                    if (
                        had_prior_done
                        and last_msg["kind"] in {"reply", "result", "done"}
                        and effective_idle >= safe_grace
                    ):
                        should_archive = True
                    elif completed and effective_idle >= safe_completed:
                        should_archive = True
                    elif last_msg["kind"] != "blocker" and effective_idle >= safe_stale:
                        should_archive = True

                if not should_archive:
                    continue

                summary = (r["summary"] or "").strip() or _extract_headline(last_msg["body"], last_msg["kind"])
                self._conn.execute(
                    "UPDATE rooms SET status = 'closed', summary = ?, updated_at = ? WHERE name = ?",
                    (summary, now, room_name),
                )
                archived.append(room_name)

            if archived:
                self._conn.commit()
                self._event_version += 1
        return archived

    def list_rooms(
        self,
        status: str = "open",
        repo: str | None = None,
        branch: str | None = None,
    ) -> list[dict[str, Any]]:
        self.auto_archive_standby_rooms()
        status_filter = status.strip().lower()
        if status_filter not in {"open", "closed", "all"}:
            raise ValueError("status must be 'open', 'closed', or 'all'")
        repo_filter = (repo or "").strip().lower()
        branch_filter = (branch or "").strip().lower()

        with self._lock:
            if status_filter == "all":
                rows = self._conn.execute(
                    "SELECT * FROM rooms WHERE name != '__any__' ORDER BY updated_at DESC"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM rooms WHERE status = ? AND name != '__any__' ORDER BY updated_at DESC",
                    (status_filter,),
                ).fetchall()

            matched_rows = [
                r
                for r in rows
                if (not repo_filter or repo_filter in r["repo"].lower() or repo_filter in r["name"].lower())
                and (not branch_filter or branch_filter in r["branch"].lower() or branch_filter in r["name"].lower())
            ]
            if not matched_rows:
                return []

            room_names = [r["name"] for r in matched_rows]
            placeholders = ",".join("?" for _ in room_names)

            count_rows = self._conn.execute(
                f"SELECT room, COUNT(*) AS cnt FROM messages WHERE room IN ({placeholders}) GROUP BY room",
                room_names,
            ).fetchall()
            counts_by_room = {row["room"]: int(row["cnt"]) for row in count_rows}

            latest_rows = self._conn.execute(
                f"""
                SELECT room, seq, sender, kind, body, created_at
                FROM (
                    SELECT room, seq, sender, kind, body, created_at,
                           ROW_NUMBER() OVER (PARTITION BY room ORDER BY seq DESC) AS rn
                    FROM messages
                    WHERE room IN ({placeholders})
                )
                WHERE rn = 1
                """,
                room_names,
            ).fetchall()
            latest_by_room = {row["room"]: row for row in latest_rows}

            peer_all_rows = self._conn.execute(
                f"""
                SELECT room, peer, os, repo, branch, cwd, task, state, last_seen
                FROM peers
                WHERE room IN ({placeholders})
                ORDER BY last_seen DESC
                """,
                room_names,
            ).fetchall()
            peers_by_room: dict[str, list[sqlite3.Row]] = {}
            for prow in peer_all_rows:
                peers_by_room.setdefault(prow["room"], []).append(prow)

            result: list[dict[str, Any]] = []
            for r in matched_rows:
                rn = r["name"]
                last = latest_by_room.get(rn)
                peers = _enrich_peers(peers_by_room.get(rn, []))
                waiting_peers = [p["peer"] for p in peers if p["live_waiting"]]
                preview = last["body"][:160] if last is not None else ""
                result.append(
                    {
                        "room": rn,
                        "status": r["status"],
                        "repo": r["repo"],
                        "branch": r["branch"],
                        "task": r["task"] or r["description"],
                        "summary": r["summary"],
                        "peers": peers,
                        "waiting_peers": waiting_peers,
                        "message_count": counts_by_room.get(rn, 0),
                        "latest_seq": last["seq"] if last else 0,
                        "last_sender": last["sender"] if last else None,
                        "last_kind": last["kind"] if last else None,
                        "last_mentions": _extract_mentions(last["body"]) if last else [],
                        "last_expects_reply": _expects_peer_reply(last["kind"], last["body"]) if last else False,
                        "last_takeover": _is_self_takeover(last["body"]) if last else False,
                        "last_preview": preview,
                        "updated_at": r["updated_at"],
                    }
                )
            return result

    def _post_sync(
        self,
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
        room_status: str | None = None,
        room_summary: str | None = None,
        peer_state: str = "active",
        to: list[str] | str | None = None,
    ) -> dict[str, Any]:
        clean_room = _clean_room(room)
        clean_sender = _clean_sender(sender)
        clean_kind = kind.strip().lower() or "msg"
        if clean_kind not in VALID_KINDS:
            raise ValueError(f"kind must be one of {sorted(VALID_KINDS)}")
        if not body or not body.strip():
            raise ValueError("body must be non-empty")
        merged_meta: dict[str, Any] = dict(meta or {})
        mentions = _extract_mentions(body, extra_to=to)
        if mentions and "mentions" not in merged_meta:
            merged_meta["mentions"] = mentions
        meta_str = json.dumps(merged_meta, ensure_ascii=False)
        now = _utc_now()
        effective_task = (task or description or "").strip()

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                existing = self._conn.execute(
                    "SELECT status, repo, branch, task, description, summary FROM rooms WHERE name = ?",
                    (clean_room,),
                ).fetchone()
                if existing is None:
                    initial_status = room_status or ("closed" if clean_kind == "done" else "open")
                    initial_summary = (
                        room_summary.strip()
                        if room_summary is not None
                        else (_extract_headline(body, clean_kind) if clean_kind == "done" else "")
                    )
                    self._conn.execute(
                        """
                        INSERT INTO rooms (name, status, repo, branch, task, description, summary, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            clean_room,
                            initial_status,
                            (repo or "").strip(),
                            (branch or "").strip(),
                            effective_task,
                            (description or effective_task).strip(),
                            initial_summary,
                            now,
                            now,
                        ),
                    )
                else:
                    if room_status is not None:
                        new_status = room_status
                    elif clean_kind == "done":
                        new_status = "closed"
                    elif existing["status"] == "closed":
                        # Do not zombie-reopen a closed room on a trailing cleanup/ack reply.
                        if clean_kind in {"reply", "result"} and _is_completed_handoff(clean_kind, body):
                            new_status = "closed"
                        else:
                            new_status = "open"
                    else:
                        new_status = existing["status"]
                    new_repo = repo.strip() if repo and repo.strip() else existing["repo"]
                    new_branch = branch.strip() if branch and branch.strip() else existing["branch"]
                    new_task = effective_task if effective_task else existing["task"]
                    new_desc = (
                        description.strip()
                        if description is not None and description.strip()
                        else existing["description"]
                    )
                    new_summary = (
                        room_summary.strip()
                        if room_summary is not None
                        else (
                            existing["summary"]
                            or (_extract_headline(body, clean_kind) if clean_kind == "done" else "")
                        )
                    )
                    self._conn.execute(
                        """
                        UPDATE rooms
                        SET status = ?, repo = ?, branch = ?, task = ?, description = ?, summary = ?, updated_at = ?
                        WHERE name = ?
                        """,
                        (new_status, new_repo, new_branch, new_task, new_desc, new_summary, now, clean_room),
                    )

                self._upsert_peer_in_tx(
                    room=clean_room,
                    peer=clean_sender,
                    state=peer_state,
                    now=now,
                    repo=repo,
                    branch=branch,
                    cwd=cwd,
                    task=effective_task or None,
                )

                seq_row = self._conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM messages WHERE room = ?",
                    (clean_room,),
                ).fetchone()
                next_seq = int(seq_row["max_seq"]) + 1
                self._conn.execute(
                    """
                    INSERT INTO messages (room, seq, sender, kind, body, meta_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (clean_room, next_seq, clean_sender, clean_kind, body, meta_str, now),
                )
                other_peer_rows = self._conn.execute(
                    """
                    SELECT peer, os, repo, branch, cwd, task, state, last_seen
                    FROM peers
                    WHERE room = ? AND peer != ?
                    ORDER BY last_seen DESC
                    """,
                    (clean_room, clean_sender),
                ).fetchall()
                global_watcher_rows = self._conn.execute(
                    """
                    SELECT peer, os, repo, branch, cwd, task, state, last_seen
                    FROM peers
                    WHERE room = '__any__' AND peer != ?
                    ORDER BY last_seen DESC
                    """,
                    (clean_sender,),
                ).fetchall()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

        other_peers = _enrich_peers(other_peer_rows)
        waiting_peers = [p["peer"] for p in other_peers if p["live_waiting"]]
        global_watchers = [p["peer"] for p in _enrich_peers(global_watcher_rows) if p["live_waiting"]]
        return {
            "ok": True,
            "room": clean_room,
            "seq": next_seq,
            "sender": clean_sender,
            "kind": clean_kind,
            "created_at": now,
            "waiting_peers": waiting_peers,
            "global_watchers": global_watchers,
            "other_peers": [
                {
                    "peer": p["peer"],
                    "state": p["state"],
                    "idle_sec": p["idle_sec"],
                    "live_waiting": p["live_waiting"],
                }
                for p in other_peers
            ],
        }

    async def post_message(
        self,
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
        res = self._post_sync(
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
        await self._notify_room(res["room"])
        return res

    def read_messages(
        self,
        room: str,
        after_seq: int = 0,
        limit: int = 50,
        exclude_sender: str | None = None,
        tail: int | None = None,
        max_body_chars: int | None = None,
        for_peer: str | None = None,
    ) -> dict[str, Any]:
        clean_room = _clean_room(room)
        safe_after = max(0, int(after_seq))
        safe_limit = max(1, min(200, int(limit)))
        safe_tail = max(1, min(200, int(tail))) if tail is not None else None
        safe_max_chars = max(64, int(max_body_chars)) if max_body_chars is not None else None
        clean_exclude = exclude_sender.strip() if exclude_sender else None
        clean_for_peer = for_peer.strip() if for_peer else None
        # When filtering by target peer in Python, over-fetch slightly so limit isn't starved by chatter.
        sql_limit = min(200, safe_limit * 3) if clean_for_peer else safe_limit

        with self._lock:
            room_row = self._conn.execute(
                "SELECT status, repo, branch, task, description, summary FROM rooms WHERE name = ?",
                (clean_room,),
            ).fetchone()
            latest_row = self._conn.execute(
                "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM messages WHERE room = ?",
                (clean_room,),
            ).fetchone()
            latest_seq = int(latest_row["max_seq"]) if latest_row else 0
            peer_rows = self._conn.execute(
                "SELECT peer, os, repo, branch, cwd, task, state, last_seen FROM peers WHERE room = ?",
                (clean_room,),
            ).fetchall()

            if safe_tail is not None:
                tail_fetch = min(200, safe_tail * 3) if clean_for_peer else safe_tail
                if clean_exclude:
                    rows = self._conn.execute(
                        """
                        SELECT room, seq, sender, kind, body, meta_json, created_at
                        FROM messages
                        WHERE room = ? AND seq > ? AND sender != ?
                        ORDER BY seq DESC
                        LIMIT ?
                        """,
                        (clean_room, safe_after, clean_exclude, tail_fetch),
                    ).fetchall()
                else:
                    rows = self._conn.execute(
                        """
                        SELECT room, seq, sender, kind, body, meta_json, created_at
                        FROM messages
                        WHERE room = ? AND seq > ?
                        ORDER BY seq DESC
                        LIMIT ?
                        """,
                        (clean_room, safe_after, tail_fetch),
                    ).fetchall()
                rows = list(reversed(rows))
            elif clean_exclude:
                rows = self._conn.execute(
                    """
                    SELECT room, seq, sender, kind, body, meta_json, created_at
                    FROM messages
                    WHERE room = ? AND seq > ? AND sender != ?
                    ORDER BY seq ASC
                    LIMIT ?
                    """,
                    (clean_room, safe_after, clean_exclude, sql_limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT room, seq, sender, kind, body, meta_json, created_at
                    FROM messages
                    WHERE room = ? AND seq > ?
                    ORDER BY seq ASC
                    LIMIT ?
                    """,
                    (clean_room, safe_after, sql_limit),
                ).fetchall()

        messages = [self._row_to_message(row) for row in rows]
        if clean_for_peer:
            messages = [m for m in messages if _message_targets_peer(m, clean_for_peer)]
        if safe_tail is not None:
            messages = messages[-safe_tail:]
        else:
            messages = messages[:safe_limit]

        if safe_max_chars is not None:
            for m in messages:
                raw_body = m["body"]
                if len(raw_body) > safe_max_chars:
                    dropped = len(raw_body) - safe_max_chars
                    m["body"] = raw_body[:safe_max_chars] + f"\n… [truncated {dropped} chars]"
                    m["body_truncated"] = True
                    m["original_length"] = len(raw_body)

        peers = _enrich_peers(peer_rows)
        return {
            "room": clean_room,
            "room_status": room_row["status"] if room_row else "new",
            "repo": room_row["repo"] if room_row else "",
            "branch": room_row["branch"] if room_row else "",
            "task": (room_row["task"] or room_row["description"]) if room_row else "",
            "peers": peers,
            "waiting_peers": [p["peer"] for p in peers if p["live_waiting"]],
            "after_seq": safe_after,
            "latest_seq": latest_seq,
            "messages": messages,
        }

    async def wait_for_messages(
        self,
        room: str,
        me: str,
        after_seq: int = 0,
        timeout_sec: int = 90,
        include_self: bool = False,
        limit: int = 50,
        repo: str | None = None,
        branch: str | None = None,
        task: str | None = None,
        cwd: str | None = None,
        only_for_me: bool = False,
        max_body_chars: int | None = None,
    ) -> dict[str, Any]:
        clean_room = _clean_room(room)
        clean_me = _clean_sender(me)
        safe_after = max(0, int(after_seq))
        safe_timeout = max(1, min(240, int(timeout_sec)))
        exclude = None if include_self else clean_me
        target_peer = clean_me if only_for_me else None

        self._touch_peer_sync(
            room=clean_room,
            peer=clean_me,
            state="waiting",
            repo=repo,
            branch=branch,
            cwd=cwd,
            task=task,
        )
        await self._notify_global()

        cond = self._get_condition(clean_room)
        deadline = time.monotonic() + safe_timeout
        got_messages = False

        try:
            while True:
                snapshot = self.read_messages(
                    room=clean_room,
                    after_seq=safe_after,
                    limit=limit,
                    exclude_sender=exclude,
                    for_peer=target_peer,
                    max_body_chars=max_body_chars,
                )
                if snapshot["messages"]:
                    got_messages = True
                    snapshot["status"] = "messages"
                    return snapshot

                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    snapshot["status"] = "timeout"
                    return snapshot

                try:
                    async with cond:
                        snapshot = self.read_messages(
                            room=clean_room,
                            after_seq=safe_after,
                            limit=limit,
                            exclude_sender=exclude,
                            for_peer=target_peer,
                            max_body_chars=max_body_chars,
                        )
                        if snapshot["messages"]:
                            got_messages = True
                            snapshot["status"] = "messages"
                            return snapshot
                        await asyncio.wait_for(cond.wait(), timeout=min(remaining, 30.0))
                except asyncio.TimeoutError:
                    continue
        finally:
            # Keep state="waiting" across normal poll-timeout renewals to prevent 60s heartbeat flicker.
            self._touch_peer_sync(
                room=clean_room,
                peer=clean_me,
                state="active" if got_messages else "waiting",
            )

    async def send_and_wait(
        self,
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
        posted = await self.post_message(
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
        )
        waited = await self.wait_for_messages(
            room=posted["room"],
            me=posted["sender"],
            after_seq=posted["seq"],
            timeout_sec=timeout_sec,
            include_self=False,
            repo=repo,
            branch=branch,
            task=task or description,
            cwd=cwd,
        )
        waited["sent_seq"] = posted["seq"]
        return waited

    async def close_room(
        self,
        room: str,
        sender: str = "system",
        summary: str = "",
    ) -> dict[str, Any]:
        clean_room = _clean_room(room)
        clean_sender = _clean_sender(sender)
        clean_summary = summary.strip()

        # Idempotent guard: if already closed and latest message is already 'done', avoid duplicate close spam.
        idempotent_hit: dict[str, Any] | None = None
        with self._lock:
            existing_room = self._conn.execute(
                "SELECT status, summary FROM rooms WHERE name = ?",
                (clean_room,),
            ).fetchone()
            if existing_room is not None and existing_room["status"] == "closed":
                last_row = self._conn.execute(
                    "SELECT seq, kind, created_at FROM messages WHERE room = ? ORDER BY seq DESC LIMIT 1",
                    (clean_room,),
                ).fetchone()
                if last_row is not None and last_row["kind"] == "done":
                    final_summary = (existing_room["summary"] or "").strip() or clean_summary
                    if clean_summary and not (existing_room["summary"] or "").strip():
                        self._conn.execute(
                            "UPDATE rooms SET summary = ?, updated_at = ? WHERE name = ?",
                            (final_summary, _utc_now(), clean_room),
                        )
                        self._conn.commit()
                    idempotent_hit = {
                        "ok": True,
                        "room": clean_room,
                        "seq": int(last_row["seq"]),
                        "sender": clean_sender,
                        "kind": "done",
                        "created_at": last_row["created_at"],
                        "room_status": "closed",
                        "already_closed": True,
                        "summary": final_summary,
                        "waiting_peers": [],
                        "other_peers": [],
                    }
        if idempotent_hit is not None:
            idempotent_hit["global_watchers"] = self.get_global_watchers()
            return idempotent_hit

        body = f"Room closed. Summary: {clean_summary}" if clean_summary else "Room closed."
        res = self._post_sync(
            room=clean_room,
            sender=clean_sender,
            body=body,
            kind="done",
            meta={"room_closed": True},
            room_status="closed",
            room_summary=clean_summary,
            peer_state="done",
        )
        await self._notify_room(res["room"])
        res["room_status"] = "closed"
        res["already_closed"] = False
        res["summary"] = clean_summary
        return res

    # ---- Atomic FIFO Resource Locks & Lease Queue ----

    def _gc_expired_locks_in_tx(self, now_iso: str) -> list[str]:
        """Expire elapsed leases, prune stale queue entries, and FIFO-promote queued waiters."""
        changed: list[str] = []
        expired_locks = self._conn.execute(
            "SELECT resource FROM resource_locks WHERE expires_at <= ?",
            (now_iso,),
        ).fetchall()
        for row in expired_locks:
            res = row["resource"]
            self._conn.execute("DELETE FROM resource_locks WHERE resource = ?", (res,))
            changed.append(res)

        stale_cutoff = _utc_after(-LOCK_QUEUE_STALE_SEC)
        stale_q = self._conn.execute(
            "SELECT DISTINCT resource FROM resource_lock_queue WHERE updated_at <= ?",
            (stale_cutoff,),
        ).fetchall()
        if stale_q:
            self._conn.execute(
                "DELETE FROM resource_lock_queue WHERE updated_at <= ?",
                (stale_cutoff,),
            )
            for row in stale_q:
                if row["resource"] not in changed:
                    changed.append(row["resource"])

        # Promote head of queue for any queued resource that currently has no active holder.
        orphaned = self._conn.execute(
            """
            SELECT DISTINCT q.resource
            FROM resource_lock_queue q
            LEFT JOIN resource_locks l ON l.resource = q.resource
            WHERE l.resource IS NULL
            """
        ).fetchall()
        for row in orphaned:
            res = row["resource"]
            nxt = self._conn.execute(
                "SELECT * FROM resource_lock_queue WHERE resource = ? ORDER BY id ASC LIMIT 1",
                (res,),
            ).fetchone()
            if nxt is None:
                continue
            promo_ttl = max(LOCK_MIN_TTL_SEC, min(int(nxt["ttl_sec"]), LOCK_PROMOTED_MAX_TTL_SEC))
            self._conn.execute(
                """
                INSERT INTO resource_locks (resource, holder, room, task, acquired_at, expires_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (res, nxt["requester"], nxt["room"], nxt["task"], now_iso, _utc_after(promo_ttl), now_iso),
            )
            self._conn.execute("DELETE FROM resource_lock_queue WHERE id = ?", (nxt["id"],))
            if res not in changed:
                changed.append(res)
        return changed

    def _gc_expired_locks_sync(self) -> list[str]:
        now_iso = _utc_now()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                changed = self._gc_expired_locks_in_tx(now_iso)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
            if changed:
                self._event_version += 1
        return changed

    def _lock_snapshot_in_tx(self, resource: str) -> dict[str, Any] | None:
        lock_row = self._conn.execute(
            "SELECT * FROM resource_locks WHERE resource = ?",
            (resource,),
        ).fetchone()
        q_rows = self._conn.execute(
            "SELECT * FROM resource_lock_queue WHERE resource = ? ORDER BY id ASC",
            (resource,),
        ).fetchall()
        if lock_row is None and not q_rows:
            return None
        queue = [
            {
                "position": idx + 1,
                "requester": q["requester"],
                "room": q["room"],
                "task": q["task"],
                "ttl_sec": int(q["ttl_sec"]),
                "enqueued_at": q["enqueued_at"],
                "waited_sec": _idle_seconds(q["enqueued_at"]) or 0,
            }
            for idx, q in enumerate(q_rows)
        ]
        return {
            "resource": resource,
            "holder": lock_row["holder"] if lock_row else None,
            "holder_os": _infer_os(lock_row["holder"]) if lock_row else "unknown",
            "room": lock_row["room"] if lock_row else "",
            "task": lock_row["task"] if lock_row else "",
            "acquired_at": lock_row["acquired_at"] if lock_row else None,
            "expires_at": lock_row["expires_at"] if lock_row else None,
            "held_sec": _idle_seconds(lock_row["acquired_at"]) if lock_row else 0,
            "remaining_sec": _remaining_seconds(lock_row["expires_at"]) if lock_row else 0,
            "queue_length": len(queue),
            "queue": queue,
        }

    def list_locks(self, resource: str | None = None) -> list[dict[str, Any]]:
        clean_res = _clean_resource(resource) if resource else None
        now_iso = _utc_now()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                changed = self._gc_expired_locks_in_tx(now_iso)
                if clean_res:
                    snap = self._lock_snapshot_in_tx(clean_res)
                    result = [snap] if snap else []
                else:
                    names = [
                        r["resource"]
                        for r in self._conn.execute(
                            """
                            SELECT resource FROM resource_locks
                            UNION
                            SELECT resource FROM resource_lock_queue
                            ORDER BY resource ASC
                            """
                        ).fetchall()
                    ]
                    result = []
                    for name in names:
                        snap = self._lock_snapshot_in_tx(name)
                        if snap:
                            result.append(snap)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
            if changed:
                self._event_version += 1
        return result

    def _try_acquire_lock_sync(
        self,
        *,
        resource: str,
        holder: str,
        room: str,
        task: str,
        ttl_sec: int,
    ) -> tuple[dict[str, Any], bool]:
        now_iso = _utc_now()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                changed = bool(self._gc_expired_locks_in_tx(now_iso))
                current = self._conn.execute(
                    "SELECT * FROM resource_locks WHERE resource = ?",
                    (resource,),
                ).fetchone()
                if current is None:
                    self._conn.execute(
                        """
                        INSERT INTO resource_locks (resource, holder, room, task, acquired_at, expires_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (resource, holder, room, task, now_iso, _utc_after(ttl_sec), now_iso),
                    )
                    self._conn.execute(
                        "DELETE FROM resource_lock_queue WHERE resource = ? AND requester = ?",
                        (resource, holder),
                    )
                    snap = self._lock_snapshot_in_tx(resource)
                    self._conn.execute("COMMIT")
                    return (
                        {
                            "ok": True,
                            "status": "acquired",
                            "renewed": False,
                            **(snap or {"resource": resource, "holder": holder}),
                        },
                        True,
                    )

                if current["holder"] == holder:
                    new_room = room or current["room"]
                    new_task = task or current["task"]
                    self._conn.execute(
                        """
                        UPDATE resource_locks
                        SET room = ?, task = ?, expires_at = ?, updated_at = ?
                        WHERE resource = ?
                        """,
                        (new_room, new_task, _utc_after(ttl_sec), now_iso, resource),
                    )
                    snap = self._lock_snapshot_in_tx(resource)
                    self._conn.execute("COMMIT")
                    return (
                        {
                            "ok": True,
                            "status": "acquired",
                            "renewed": True,
                            **(snap or {"resource": resource, "holder": holder}),
                        },
                        True,
                    )

                existing_q = self._conn.execute(
                    "SELECT id FROM resource_lock_queue WHERE resource = ? AND requester = ?",
                    (resource, holder),
                ).fetchone()
                if existing_q is None:
                    self._conn.execute(
                        """
                        INSERT INTO resource_lock_queue (resource, requester, room, task, ttl_sec, enqueued_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (resource, holder, room, task, ttl_sec, now_iso, now_iso),
                    )
                    changed = True
                else:
                    self._conn.execute(
                        """
                        UPDATE resource_lock_queue
                        SET room = CASE WHEN ? != '' THEN ? ELSE room END,
                            task = CASE WHEN ? != '' THEN ? ELSE task END,
                            ttl_sec = ?,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (room, room, task, task, ttl_sec, now_iso, existing_q["id"]),
                    )
                snap = self._lock_snapshot_in_tx(resource)
                self._conn.execute("COMMIT")
                pos = next(
                    (q["position"] for q in (snap["queue"] if snap else []) if q["requester"] == holder),
                    1,
                )
                return (
                    {
                        "ok": True,
                        "status": "queued",
                        "resource": resource,
                        "requester": holder,
                        "position": pos,
                        "current_holder": snap["holder"] if snap else current["holder"],
                        "holder_room": snap["room"] if snap else current["room"],
                        "holder_task": snap["task"] if snap else current["task"],
                        "holder_remaining_sec": snap["remaining_sec"] if snap else 0,
                        "queue_length": snap["queue_length"] if snap else 1,
                        "queue": snap["queue"] if snap else [],
                    },
                    changed,
                )
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    async def acquire_lock(
        self,
        resource: str,
        holder: str,
        room: str = "",
        task: str = "",
        ttl_sec: int = LOCK_DEFAULT_TTL_SEC,
        wait_sec: int = 0,
    ) -> dict[str, Any]:
        clean_res = _clean_resource(resource)
        clean_holder = _clean_sender(holder)
        clean_room = room.strip()[:128]
        clean_task = task.strip()[:200]
        safe_ttl = max(LOCK_MIN_TTL_SEC, min(LOCK_MAX_TTL_SEC, int(ttl_sec)))
        safe_wait = max(0, min(240, int(wait_sec)))

        res, changed = self._try_acquire_lock_sync(
            resource=clean_res,
            holder=clean_holder,
            room=clean_room,
            task=clean_task,
            ttl_sec=safe_ttl,
        )
        if changed:
            await self._notify_lock(clean_res)
        if res["status"] == "acquired" or safe_wait <= 0:
            return res

        lcond = self._get_lock_condition(clean_res)
        deadline = time.monotonic() + safe_wait
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return res
            holder_rem = max(0.5, float(res.get("holder_remaining_sec") or 10))
            step = min(remaining, holder_rem + 0.25, 15.0)
            try:
                async with lcond:
                    res, changed = self._try_acquire_lock_sync(
                        resource=clean_res,
                        holder=clean_holder,
                        room=clean_room,
                        task=clean_task,
                        ttl_sec=safe_ttl,
                    )
                    if res["status"] == "acquired":
                        break
                    await asyncio.wait_for(lcond.wait(), timeout=step)
            except asyncio.TimeoutError:
                pass
            res, changed = self._try_acquire_lock_sync(
                resource=clean_res,
                holder=clean_holder,
                room=clean_room,
                task=clean_task,
                ttl_sec=safe_ttl,
            )
            if changed:
                await self._notify_lock(clean_res)
            if res["status"] == "acquired":
                return res
        if changed:
            await self._notify_lock(clean_res)
        return res

    async def renew_lock(
        self,
        resource: str,
        holder: str,
        ttl_sec: int = LOCK_DEFAULT_TTL_SEC,
        task: str | None = None,
    ) -> dict[str, Any]:
        clean_res = _clean_resource(resource)
        clean_holder = _clean_sender(holder)
        safe_ttl = max(LOCK_MIN_TTL_SEC, min(LOCK_MAX_TTL_SEC, int(ttl_sec)))
        now_iso = _utc_now()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._gc_expired_locks_in_tx(now_iso)
                current = self._conn.execute(
                    "SELECT * FROM resource_locks WHERE resource = ?",
                    (clean_res,),
                ).fetchone()
                if current is None or current["holder"] != clean_holder:
                    snap = self._lock_snapshot_in_tx(clean_res)
                    self._conn.execute("COMMIT")
                    return {
                        "ok": False,
                        "status": "not_holder",
                        "resource": clean_res,
                        "current_holder": snap["holder"] if snap else None,
                        "remaining_sec": snap["remaining_sec"] if snap else 0,
                    }
                new_task = task.strip()[:200] if task is not None and task.strip() else current["task"]
                self._conn.execute(
                    "UPDATE resource_locks SET task = ?, expires_at = ?, updated_at = ? WHERE resource = ?",
                    (new_task, _utc_after(safe_ttl), now_iso, clean_res),
                )
                snap = self._lock_snapshot_in_tx(clean_res)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        await self._notify_lock(clean_res)
        return {"ok": True, "status": "renewed", **(snap or {"resource": clean_res, "holder": clean_holder})}

    async def release_lock(
        self,
        resource: str,
        holder: str | None = None,
        force: bool = False,
        clear_queue: bool = False,
        summary: str = "",
    ) -> dict[str, Any]:
        clean_res = _clean_resource(resource)
        clean_holder = holder.strip() if holder else None
        now_iso = _utc_now()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._gc_expired_locks_in_tx(now_iso)
                current = self._conn.execute(
                    "SELECT * FROM resource_locks WHERE resource = ?",
                    (clean_res,),
                ).fetchone()

                if not force:
                    if not clean_holder:
                        self._conn.execute("COMMIT")
                        raise ValueError("holder is required unless force=True")
                    if current is None or current["holder"] != clean_holder:
                        # Allow a queued requester to cleanly cancel its own queue spot.
                        q_del = self._conn.execute(
                            "DELETE FROM resource_lock_queue WHERE resource = ? AND requester = ?",
                            (clean_res, clean_holder),
                        ).rowcount
                        snap = self._lock_snapshot_in_tx(clean_res)
                        self._conn.execute("COMMIT")
                        if q_del > 0:
                            status_out = {
                                "ok": True,
                                "status": "dequeued",
                                "resource": clean_res,
                                "requester": clean_holder,
                                "current_holder": snap["holder"] if snap else None,
                                "queue": snap["queue"] if snap else [],
                            }
                            did_change = True
                        else:
                            status_out = {
                                "ok": current is None,
                                "status": "already_free" if current is None else "not_holder",
                                "resource": clean_res,
                                "current_holder": current["holder"] if current else None,
                                "queue": snap["queue"] if snap else [],
                            }
                            did_change = False
                        if did_change:
                            pass
                        else:
                            return status_out
                    else:
                        prev_holder = current["holder"]
                        self._conn.execute("DELETE FROM resource_locks WHERE resource = ?", (clean_res,))
                        if clear_queue:
                            self._conn.execute("DELETE FROM resource_lock_queue WHERE resource = ?", (clean_res,))
                        self._gc_expired_locks_in_tx(now_iso)
                        snap = self._lock_snapshot_in_tx(clean_res)
                        self._conn.execute("COMMIT")
                        status_out = {
                            "ok": True,
                            "status": "released",
                            "resource": clean_res,
                            "previous_holder": prev_holder,
                            "promoted_holder": snap["holder"] if snap else None,
                            "summary": summary.strip(),
                            "queue": snap["queue"] if snap else [],
                        }
                else:
                    prev_holder = current["holder"] if current else None
                    self._conn.execute("DELETE FROM resource_locks WHERE resource = ?", (clean_res,))
                    if clear_queue:
                        self._conn.execute("DELETE FROM resource_lock_queue WHERE resource = ?", (clean_res,))
                    self._gc_expired_locks_in_tx(now_iso)
                    snap = self._lock_snapshot_in_tx(clean_res)
                    self._conn.execute("COMMIT")
                    status_out = {
                        "ok": True,
                        "status": "force_released",
                        "resource": clean_res,
                        "previous_holder": prev_holder,
                        "promoted_holder": snap["holder"] if snap else None,
                        "cleared_queue": clear_queue,
                        "summary": summary.strip(),
                        "queue": snap["queue"] if snap else [],
                    }
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

        await self._notify_lock(clean_res)
        return status_out

    def get_global_watchers(self) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT peer, os, repo, branch, cwd, task, state, last_seen
                FROM peers
                WHERE room = '__any__'
                ORDER BY last_seen DESC
                """
            ).fetchall()
        return [p["peer"] for p in _enrich_peers(rows) if p["live_waiting"]]

    def _read_any_sync(
        self,
        after_id: int,
        limit: int = 50,
        exclude_sender: str | None = None,
    ) -> dict[str, Any]:
        safe_limit = max(1, min(200, int(limit)))
        clean_exclude = exclude_sender.strip() if exclude_sender else None
        with self._lock:
            latest_row = self._conn.execute(
                "SELECT COALESCE(MAX(id), 0) AS max_id FROM messages"
            ).fetchone()
            latest_id = int(latest_row["max_id"]) if latest_row else 0
            effective_after = latest_id if after_id < 0 else after_id
            if clean_exclude:
                rows = self._conn.execute(
                    """
                    SELECT id, room, seq, sender, kind, body, meta_json, created_at
                    FROM messages
                    WHERE id > ? AND room != '__any__' AND sender != ?
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (effective_after, clean_exclude, safe_limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT id, room, seq, sender, kind, body, meta_json, created_at
                    FROM messages
                    WHERE id > ? AND room != '__any__'
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (effective_after, safe_limit),
                ).fetchall()
        return {
            "after_id": effective_after,
            "latest_id": latest_id,
            "messages": [self._row_to_message(r) for r in rows],
        }

    async def wait_any_room(
        self,
        me: str,
        after_id: int = -1,
        timeout_sec: int = 60,
        include_self: bool = False,
        limit: int = 50,
    ) -> dict[str, Any]:
        clean_me = _clean_sender(me)
        safe_timeout = max(1, min(240, int(timeout_sec)))
        exclude = None if include_self else clean_me

        self._touch_peer_sync(
            room="__any__",
            peer=clean_me,
            state="waiting",
            task="Global cross-room listener",
            create_room=False,
        )
        initial = self._read_any_sync(after_id=after_id, limit=limit, exclude_sender=exclude)
        cursor_id = initial["after_id"]
        if initial["messages"]:
            initial["status"] = "messages"
            self._touch_peer_sync(room="__any__", peer=clean_me, state="active", create_room=False)
            return initial

        gcond = self._get_global_condition()
        deadline = time.monotonic() + safe_timeout
        got_messages = False
        try:
            while True:
                snapshot = self._read_any_sync(after_id=cursor_id, limit=limit, exclude_sender=exclude)
                if snapshot["messages"]:
                    got_messages = True
                    snapshot["status"] = "messages"
                    return snapshot
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    snapshot["status"] = "timeout"
                    return snapshot
                try:
                    async with gcond:
                        snapshot = self._read_any_sync(after_id=cursor_id, limit=limit, exclude_sender=exclude)
                        if snapshot["messages"]:
                            got_messages = True
                            snapshot["status"] = "messages"
                            return snapshot
                        await asyncio.wait_for(gcond.wait(), timeout=min(remaining, 30.0))
                except asyncio.TimeoutError:
                    continue
        finally:
            self._touch_peer_sync(
                room="__any__",
                peer=clean_me,
                state="active" if got_messages else "waiting",
                create_room=False,
            )

    @staticmethod
    def _format_duration_short(seconds: int | None) -> str:
        if seconds is None:
            return "-"
        if seconds < 60:
            return f"{seconds}s"
        if seconds < 3600:
            return f"{seconds // 60}m {seconds % 60}s"
        return f"{seconds // 3600}h {(seconds % 3600) // 60}m"

    @staticmethod
    def _compute_avg_turn_sec(messages: list[dict[str, Any]]) -> int | None:
        deltas: list[float] = []
        prev_ts: datetime | None = None
        prev_sender: str | None = None
        for m in messages:
            sender = m.get("sender")
            raw_ts = m.get("created_at")
            if not sender or not raw_ts:
                continue
            try:
                cur_ts = datetime.fromisoformat(raw_ts)
                if cur_ts.tzinfo is None:
                    cur_ts = cur_ts.replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            if prev_ts is not None and prev_sender is not None and sender != prev_sender:
                diff = (cur_ts - prev_ts).total_seconds()
                if 0 <= diff <= 3600:
                    deltas.append(diff)
            prev_ts = cur_ts
            prev_sender = sender
        if not deltas:
            return None
        return max(1, int(round(sum(deltas) / len(deltas))))

    def _compute_room_health(
        self,
        *,
        status: str,
        peers: list[dict[str, Any]],
        waiting_peers: list[str],
        global_watchers: list[str],
        last_sender: str | None,
        last_kind: str | None,
        last_created_at: str | None,
        last_body: str = "",
        summary: str = "",
        room: str = "",
        branch: str = "",
        task: str = "",
        last_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        last_age = _idle_seconds(last_created_at)
        if status == "closed":
            return {
                "code": "closed",
                "severity": "muted",
                "label": "已归档",
                "detail": summary[:120] if summary else "任务已收口关闭",
                "last_age_sec": last_age,
            }
        if last_kind == "blocker":
            return {
                "code": "blocked",
                "severity": "danger",
                "label": "阻塞告警",
                "detail": f"{last_sender or 'peer'} 报告阻塞，需处理",
                "last_age_sec": last_age,
            }
        waiting_os = {p.get("os") for p in peers if p.get("live_waiting") and p.get("os") != "unknown"}
        if len(waiting_os) >= 2:
            if _is_completed_handoff(last_kind, last_body):
                return {
                    "code": "standby",
                    "severity": "info",
                    "label": "即将自动归档",
                    "detail": (
                        f"双端已回执并在线待命（{', '.join(waiting_peers)}），"
                        "静默 2 分钟后自动归档（有新消息自动重开）"
                    ),
                    "last_age_sec": last_age,
                }
            return {
                "code": "mutual_wait",
                "severity": "warn",
                "label": "双端互等",
                "detail": f"两端同时处于等待中（{', '.join(waiting_peers)}）",
                "last_age_sec": last_age,
            }
        sender_os = _infer_os(last_sender) if last_sender else "unknown"
        target_oses = _infer_target_oses(
            room=room,
            branch=branch,
            task=task,
            peers=peers,
            last_sender=last_sender,
            last_body=last_body,
            last_meta=last_meta,
        )

        def _is_remote_peer(peer_name: str) -> bool:
            if not peer_name or peer_name == last_sender:
                return False
            peer_os = _infer_os(peer_name)
            if target_oses:
                return peer_os in target_oses
            if sender_os == "unknown":
                return True
            return peer_os == "unknown" or peer_os != sender_os

        non_sender_waiting = [p for p in waiting_peers if _is_remote_peer(p)]
        is_recent_activity = last_age is None or last_age < ACTIVE_WORK_WINDOW_SEC
        non_sender_global = [p for p in global_watchers if _is_remote_peer(p)] if is_recent_activity else []
        expects_reply = _expects_peer_reply(last_kind, last_body)
        if (
            expects_reply
            and last_sender
            and not non_sender_waiting
            and not non_sender_global
            and last_age is not None
            and last_age >= PEER_IDLE_WARN_SEC
        ):
            other_peers = [
                p
                for p in peers
                if _is_remote_peer(p.get("peer", "")) and p.get("idle_sec") is not None
            ]
            freshest_peer = min(other_peers, key=lambda p: p["idle_sec"]) if other_peers else None
            freshest_idle = freshest_peer["idle_sec"] if freshest_peer else None
            if (
                freshest_peer is not None
                and freshest_idle is not None
                and freshest_idle < ACTIVE_WORK_WINDOW_SEC
                and last_age < ACTIVE_WORK_WINDOW_SEC
            ):
                return {
                    "code": "peer_busy",
                    "severity": "info",
                    "label": "可能执行中",
                    "detail": (
                        f"对端 {freshest_peer['peer']} {self._format_duration_short(freshest_idle)} 前活跃"
                        "（未挂守望，可能在跑任务）"
                    ),
                    "last_age_sec": last_age,
                }
            if freshest_peer is None:
                detail = f"{last_sender} 发出后已过 {self._format_duration_short(last_age)}，对端尚未加入"
            else:
                detail = (
                    f"{last_sender} 发出后已过 {self._format_duration_short(last_age)}，"
                    f"对端已 {self._format_duration_short(freshest_idle)} 无心跳"
                )
            return {
                "code": "peer_idle",
                "severity": "warn",
                "label": "对端未在监听",
                "detail": detail,
                "last_age_sec": last_age,
            }
        if waiting_peers:
            return {
                "code": "flowing",
                "severity": "ok",
                "label": "协同运行中",
                "detail": f"在线守望：{', '.join(waiting_peers)}",
                "last_age_sec": last_age,
            }
        if non_sender_global:
            return {
                "code": "flowing",
                "severity": "ok",
                "label": "协同运行中",
                "detail": f"全局守望：{', '.join(non_sender_global)}",
                "last_age_sec": last_age,
            }
        if not is_recent_activity:
            return {
                "code": "idle_completed",
                "severity": "info",
                "label": "静默待归档",
                "detail": (
                    f"最近消息来自 {last_sender or '-'}（{self._format_duration_short(last_age)}前），"
                    "双端已静默，无新消息将自动归档"
                ),
                "last_age_sec": last_age,
            }
        if _is_self_takeover(last_body):
            return {
                "code": "self_takeover",
                "severity": "ok",
                "label": "本端接管中",
                "detail": f"{last_sender or '-'} 已接手执行（{self._format_duration_short(last_age)}前），无需对端响应",
                "last_age_sec": last_age,
            }
        return {
            "code": "active",
            "severity": "ok",
            "label": "活跃中",
            "detail": f"最近消息来自 {last_sender or '-'}（{self._format_duration_short(last_age)}前）",
            "last_age_sec": last_age,
        }

    def get_dashboard_overview(self, status: str = "all") -> dict[str, Any]:
        rooms = self.list_rooms(status=status)
        global_watchers = self.get_global_watchers()
        locks = self.list_locks()

        with self._lock:
            msg_total_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM messages WHERE room != '__any__'"
            ).fetchone()
            total_messages = int(msg_total_row["cnt"]) if msg_total_row else 0

            # Fetch only the latest 6 messages per displayed room via indexed window query
            # instead of scanning the entire historical messages table on every refresh.
            recent_rows: list[sqlite3.Row] = []
            if rooms:
                room_names = [r["room"] for r in rooms]
                placeholders = ",".join("?" for _ in room_names)
                recent_rows = self._conn.execute(
                    f"""
                    SELECT room, seq, sender, kind, body, meta_json, created_at
                    FROM (
                        SELECT room, seq, sender, kind, body, meta_json, created_at,
                               ROW_NUMBER() OVER (PARTITION BY room ORDER BY seq DESC) AS rn
                        FROM messages
                        WHERE room IN ({placeholders})
                    )
                    WHERE rn <= 6
                    ORDER BY room ASC, seq ASC
                    """,
                    room_names,
                ).fetchall()

            status_counts = {
                row["status"]: int(row["cnt"])
                for row in self._conn.execute(
                    "SELECT status, COUNT(*) AS cnt FROM rooms WHERE name != '__any__' GROUP BY status"
                ).fetchall()
            }

        msgs_by_room: dict[str, list[dict[str, Any]]] = {}
        for row in recent_rows:
            msgs_by_room.setdefault(row["room"], []).append(self._row_to_message(row))

        enriched_rooms: list[dict[str, Any]] = []
        waiting_total = 0
        attention_count = 0

        for r in rooms:
            room_msgs = msgs_by_room.get(r["room"], [])
            last_msg = room_msgs[-1] if room_msgs else None
            last_ts = last_msg["created_at"] if last_msg else r.get("updated_at")
            health = self._compute_room_health(
                status=r["status"],
                peers=r["peers"],
                waiting_peers=r["waiting_peers"],
                global_watchers=global_watchers,
                last_sender=r["last_sender"],
                last_kind=r["last_kind"],
                last_created_at=last_ts,
                last_body=last_msg["body"] if last_msg else "",
                summary=r.get("summary", ""),
                room=r["room"],
                branch=r.get("branch", ""),
                task=r.get("task", ""),
                last_meta=last_msg.get("meta") if last_msg else None,
            )
            recent_steps = []
            for m in room_msgs[-6:]:
                s = summarize_message(m["body"], m["kind"], m["meta"])
                recent_steps.append(
                    {
                        "seq": m["seq"],
                        "sender": m["sender"],
                        "kind": m["kind"],
                        "headline": s["headline"],
                        "action": s["action"],
                        "badges": s["badges"][:2],
                        "created_at": m["created_at"],
                    }
                )
            last_summary = (
                summarize_message(last_msg["body"], last_msg["kind"], last_msg["meta"])
                if last_msg
                else {"headline": r.get("task") or "等待首条消息", "action": "sync", "badges": []}
            )

            item = dict(r)
            item["last_message_at"] = last_ts
            item["health"] = health
            item["avg_turn_sec"] = self._compute_avg_turn_sec(room_msgs)
            item["last_summary"] = last_summary
            item["recent_steps"] = recent_steps
            enriched_rooms.append(item)

            if r["status"] == "open":
                waiting_total += len(r["waiting_peers"])
                if health["severity"] in {"warn", "danger"}:
                    attention_count += 1

        open_count = status_counts.get("open", 0)
        closed_count = status_counts.get("closed", 0)

        return {
            "version": self._event_version,
            "server_time": _utc_now(),
            "status_filter": status,
            "open_count": open_count,
            "closed_count": closed_count,
            "waiting_count": waiting_total + len(global_watchers),
            "attention_count": attention_count,
            "total_messages": total_messages,
            "global_watchers": global_watchers,
            "locks": locks,
            "rooms": enriched_rooms,
        }

    def get_room_detail(self, room: str, limit: int = 200) -> dict[str, Any]:
        snapshot = self.read_messages(room=room, after_seq=0, limit=limit)
        global_watchers = self.get_global_watchers()
        with self._lock:
            room_row = self._conn.execute(
                "SELECT status, summary, created_at, updated_at FROM rooms WHERE name = ?",
                (snapshot["room"],),
            ).fetchone()
        raw_messages = snapshot["messages"]
        enriched_messages: list[dict[str, Any]] = []
        prev_ts: datetime | None = None
        for m in raw_messages:
            cur_ts: datetime | None = None
            try:
                cur_ts = datetime.fromisoformat(m["created_at"])
                if cur_ts.tzinfo is None:
                    cur_ts = cur_ts.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                cur_ts = None
            turn_sec: int | None = None
            if prev_ts is not None and cur_ts is not None:
                diff = int(round((cur_ts - prev_ts).total_seconds()))
                if diff >= 0:
                    turn_sec = diff
            prev_ts = cur_ts
            msg_item = dict(m)
            msg_item["summary"] = summarize_message(m["body"], m["kind"], m["meta"])
            msg_item["turn_sec"] = turn_sec
            enriched_messages.append(msg_item)

        last_msg = enriched_messages[-1] if enriched_messages else None
        summary = room_row["summary"] if room_row else ""
        health = self._compute_room_health(
            status=snapshot["room_status"],
            peers=snapshot["peers"],
            waiting_peers=snapshot["waiting_peers"],
            global_watchers=global_watchers,
            last_sender=last_msg["sender"] if last_msg else None,
            last_kind=last_msg["kind"] if last_msg else None,
            last_created_at=last_msg["created_at"] if last_msg else (room_row["updated_at"] if room_row else None),
            last_body=last_msg["body"] if last_msg else "",
            summary=summary,
            room=snapshot["room"],
            branch=snapshot.get("branch", ""),
            task=snapshot.get("task", ""),
            last_meta=last_msg.get("meta") if last_msg else None,
        )
        return {
            **snapshot,
            "messages": enriched_messages,
            "summary": summary,
            "created_at": room_row["created_at"] if room_row else None,
            "updated_at": room_row["updated_at"] if room_row else None,
            "global_watchers": global_watchers,
            "last_mentions": _extract_mentions(last_msg["body"]) if last_msg else [],
            "last_expects_reply": _expects_peer_reply(last_msg["kind"], last_msg["body"]) if last_msg else False,
            "last_takeover": _is_self_takeover(last_msg["body"]) if last_msg else False,
            "avg_turn_sec": self._compute_avg_turn_sec(enriched_messages),
            "health": health,
            "version": self._event_version,
        }
