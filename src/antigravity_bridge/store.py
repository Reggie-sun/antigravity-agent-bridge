"""SQLite-backed room message bus with peer presence and real-time asyncio wakeups."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


VALID_KINDS = {"msg", "ask", "reply", "result", "handoff", "blocker", "done"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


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
        self._global_condition: asyncio.Condition | None = None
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

    def _get_global_condition(self) -> asyncio.Condition:
        with self._cond_lock:
            if self._global_condition is None:
                self._global_condition = asyncio.Condition()
            return self._global_condition

    async def _notify_room(self, room: str) -> None:
        cond = self._get_condition(room)
        async with cond:
            cond.notify_all()
        gcond = self._get_global_condition()
        async with gcond:
            gcond.notify_all()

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

    def list_rooms(
        self,
        status: str = "open",
        repo: str | None = None,
        branch: str | None = None,
    ) -> list[dict[str, Any]]:
        status_filter = status.strip().lower()
        if status_filter not in {"open", "closed", "all"}:
            raise ValueError("status must be 'open', 'closed', or 'all'")
        repo_filter = (repo or "").strip().lower()
        branch_filter = (branch or "").strip().lower()

        with self._lock:
            if status_filter == "all":
                rows = self._conn.execute(
                    "SELECT * FROM rooms ORDER BY updated_at DESC"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM rooms WHERE status = ? ORDER BY updated_at DESC",
                    (status_filter,),
                ).fetchall()
            result: list[dict[str, Any]] = []
            for r in rows:
                if r["name"] == "__any__":
                    continue
                if repo_filter and repo_filter not in r["repo"].lower() and repo_filter not in r["name"].lower():
                    continue
                if branch_filter and branch_filter not in r["branch"].lower() and branch_filter not in r["name"].lower():
                    continue
                last = self._conn.execute(
                    """
                    SELECT seq, sender, kind, body, created_at
                    FROM messages
                    WHERE room = ?
                    ORDER BY seq DESC
                    LIMIT 1
                    """,
                    (r["name"],),
                ).fetchone()
                count_row = self._conn.execute(
                    "SELECT COUNT(*) AS cnt FROM messages WHERE room = ?",
                    (r["name"],),
                ).fetchone()
                peer_rows = self._conn.execute(
                    """
                    SELECT peer, os, repo, branch, cwd, task, state, last_seen
                    FROM peers
                    WHERE room = ?
                    ORDER BY last_seen DESC
                    """,
                    (r["name"],),
                ).fetchall()
                peers = _enrich_peers(peer_rows)
                waiting_peers = [p["peer"] for p in peers if p["live_waiting"]]
                preview = last["body"][:160] if last is not None else ""
                result.append(
                    {
                        "room": r["name"],
                        "status": r["status"],
                        "repo": r["repo"],
                        "branch": r["branch"],
                        "task": r["task"] or r["description"],
                        "summary": r["summary"],
                        "peers": peers,
                        "waiting_peers": waiting_peers,
                        "message_count": count_row["cnt"] if count_row else 0,
                        "latest_seq": last["seq"] if last else 0,
                        "last_sender": last["sender"] if last else None,
                        "last_kind": last["kind"] if last else None,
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
    ) -> dict[str, Any]:
        clean_room = _clean_room(room)
        clean_sender = _clean_sender(sender)
        clean_kind = kind.strip().lower() or "msg"
        if clean_kind not in VALID_KINDS:
            raise ValueError(f"kind must be one of {sorted(VALID_KINDS)}")
        if not body or not body.strip():
            raise ValueError("body must be non-empty")
        meta_str = json.dumps(meta or {}, ensure_ascii=False)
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
                    self._conn.execute(
                        """
                        INSERT INTO rooms (name, status, repo, branch, task, description, summary, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            clean_room,
                            room_status or "open",
                            (repo or "").strip(),
                            (branch or "").strip(),
                            effective_task,
                            (description or effective_task).strip(),
                            (room_summary or "").strip(),
                            now,
                            now,
                        ),
                    )
                else:
                    new_status = room_status or (
                        "open" if existing["status"] == "closed" and clean_kind != "done" else existing["status"]
                    )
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
                        else existing["summary"]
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
        )
        await self._notify_room(res["room"])
        return res

    def read_messages(
        self,
        room: str,
        after_seq: int = 0,
        limit: int = 50,
        exclude_sender: str | None = None,
    ) -> dict[str, Any]:
        clean_room = _clean_room(room)
        safe_after = max(0, int(after_seq))
        safe_limit = max(1, min(200, int(limit)))
        clean_exclude = exclude_sender.strip() if exclude_sender else None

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

            if clean_exclude:
                rows = self._conn.execute(
                    """
                    SELECT room, seq, sender, kind, body, meta_json, created_at
                    FROM messages
                    WHERE room = ? AND seq > ? AND sender != ?
                    ORDER BY seq ASC
                    LIMIT ?
                    """,
                    (clean_room, safe_after, clean_exclude, safe_limit),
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
                    (clean_room, safe_after, safe_limit),
                ).fetchall()

        messages = [self._row_to_message(row) for row in rows]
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
    ) -> dict[str, Any]:
        clean_room = _clean_room(room)
        clean_me = _clean_sender(me)
        safe_after = max(0, int(after_seq))
        safe_timeout = max(1, min(240, int(timeout_sec)))
        exclude = None if include_self else clean_me

        self._touch_peer_sync(
            room=clean_room,
            peer=clean_me,
            state="waiting",
            repo=repo,
            branch=branch,
            cwd=cwd,
            task=task,
        )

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
        clean_summary = summary.strip()
        body = f"Room closed. Summary: {clean_summary}" if clean_summary else "Room closed."
        res = self._post_sync(
            room=room,
            sender=sender,
            body=body,
            kind="done",
            meta={"room_closed": True},
            room_status="closed",
            room_summary=clean_summary,
            peer_state="done",
        )
        await self._notify_room(res["room"])
        res["room_status"] = "closed"
        res["summary"] = clean_summary
        return res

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
