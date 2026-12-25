"""Unit and end-to-end tests for antigravity-agent-bridge."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from antigravity_bridge.server import build_app, is_allowed_client_ip, parse_allowed_networks
from antigravity_bridge.store import BridgeStore


class TestIpAllowlist(unittest.TestCase):
    def test_allowed_ips(self) -> None:
        self.assertTrue(is_allowed_client_ip("127.0.0.1"))
        self.assertTrue(is_allowed_client_ip("::1"))
        self.assertTrue(is_allowed_client_ip("100.64.0.10"))
        self.assertTrue(is_allowed_client_ip("100.120.42.7"))
        self.assertTrue(is_allowed_client_ip("::ffff:100.64.0.10"))
        self.assertTrue(is_allowed_client_ip("fd7a:115c:a1e0::1234:5678"))

    def test_blocked_ips(self) -> None:
        self.assertFalse(is_allowed_client_ip(None))
        self.assertFalse(is_allowed_client_ip(""))
        self.assertFalse(is_allowed_client_ip("192.168.1.50"))
        self.assertFalse(is_allowed_client_ip("8.8.8.8"))
        self.assertFalse(is_allowed_client_ip("10.0.0.5"))

    def test_custom_lan_network_override(self) -> None:
        nets = parse_allowed_networks("127.0.0.0/8,192.168.0.0/16")
        self.assertTrue(is_allowed_client_ip("192.168.1.50", nets))
        self.assertFalse(is_allowed_client_ip("10.0.0.5", nets))


class TestBridgeStoreConcurrency(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "bridge.db"
        self.store = BridgeStore(self.db_path)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    async def test_room_isolation_concurrent_waiters(self) -> None:
        wait_a = asyncio.create_task(
            self.store.wait_for_messages("task-a", me="win", after_seq=0, timeout_sec=5)
        )
        wait_b = asyncio.create_task(
            self.store.wait_for_messages("task-b", me="win", after_seq=0, timeout_sec=1)
        )
        await asyncio.sleep(0.05)

        await self.store.post_message("task-a", sender="linux", body="hello task A", kind="ask")
        res_a = await wait_a
        self.assertEqual(res_a["status"], "messages")
        self.assertEqual(len(res_a["messages"]), 1)
        self.assertEqual(res_a["messages"][0]["body"], "hello task A")

        res_b = await wait_b
        self.assertEqual(res_b["status"], "timeout")
        self.assertEqual(res_b["messages"], [])

    async def test_send_and_wait_roundtrip(self) -> None:
        async def win_peer() -> None:
            incoming = await self.store.wait_for_messages("sync-1", me="win", after_seq=0, timeout_sec=5)
            self.assertEqual(incoming["status"], "messages")
            last_seq = incoming["latest_seq"]
            await self.store.post_message(
                "sync-1",
                sender="win",
                body=f"tested after seq {last_seq}: PASS",
                kind="result",
                meta={"exit_code": 0},
            )

        peer_task = asyncio.create_task(win_peer())
        await asyncio.sleep(0.05)
        reply = await self.store.send_and_wait(
            "sync-1",
            sender="linux",
            body="please test commit abc123",
            kind="ask",
            timeout_sec=5,
        )
        await peer_task
        self.assertEqual(reply["status"], "messages")
        self.assertEqual(reply["sent_seq"], 1)
        self.assertEqual(reply["messages"][0]["sender"], "win")
        self.assertIn("PASS", reply["messages"][0]["body"])
        self.assertEqual(reply["messages"][0]["meta"]["exit_code"], 0)

    async def test_close_room_wakes_waiter(self) -> None:
        waiter = asyncio.create_task(
            self.store.wait_for_messages("close-test", me="win", after_seq=0, timeout_sec=5)
        )
        await asyncio.sleep(0.05)
        closed = await self.store.close_room("close-test", sender="linux", summary="All green")
        self.assertEqual(closed["room_status"], "closed")
        res = await waiter
        self.assertEqual(res["status"], "messages")
        self.assertEqual(res["messages"][0]["kind"], "done")
        self.assertIn("All green", res["messages"][0]["body"])

    async def test_room_auto_discovery_metadata_and_peers(self) -> None:
        wait_task = asyncio.create_task(
            self.store.wait_for_messages(
                "myrepo:feat-win",
                me="win",
                after_seq=0,
                timeout_sec=3,
                repo="myrepo",
                branch="feat-win",
                task="Adapt Windows installer",
            )
        )
        await asyncio.sleep(0.05)

        rooms = self.store.list_rooms(status="open", repo="myrepo", branch="feat-win")
        self.assertEqual(len(rooms), 1)
        self.assertEqual(rooms[0]["room"], "myrepo:feat-win")
        self.assertEqual(rooms[0]["task"], "Adapt Windows installer")
        self.assertEqual(len(rooms[0]["peers"]), 1)
        self.assertEqual(rooms[0]["peers"][0]["peer"], "win")
        self.assertEqual(rooms[0]["peers"][0]["state"], "waiting")
        self.assertTrue(rooms[0]["peers"][0]["live_waiting"])
        self.assertEqual(rooms[0]["waiting_peers"], ["win"])

        post_res = await self.store.post_message(
            "myrepo:feat-win",
            sender="linux",
            body="ready",
            repo="myrepo",
            branch="feat-win",
            task="Adapt Windows installer",
        )
        self.assertEqual(post_res["waiting_peers"], ["win"])
        self.assertEqual(post_res["other_peers"][0]["peer"], "win")
        self.assertTrue(post_res["other_peers"][0]["live_waiting"])
        res = await wait_task
        self.assertEqual(res["status"], "messages")
        rooms_after = self.store.list_rooms(status="open", repo="myrepo")
        peer_names = {p["peer"] for p in rooms_after[0]["peers"]}
        self.assertEqual(peer_names, {"linux", "win"})

    async def test_wait_any_room_wakes_on_new_room_and_tracks_global_watchers(self) -> None:
        # Existing historical message must be skipped when after_id=-1
        await self.store.post_message("old-room", sender="win", body="historical msg")

        any_task = asyncio.create_task(
            self.store.wait_any_room(me="linux", after_id=-1, timeout_sec=5)
        )
        await asyncio.sleep(0.05)

        self.assertEqual(self.store.get_global_watchers(), ["linux"])
        # Posting as self must not wake self
        await self.store.post_message("self-room", sender="linux", body="my own note")
        await asyncio.sleep(0.05)
        self.assertFalse(any_task.done())

        # Peer posting to a brand-new room wakes global watcher immediately
        post_res = await self.store.post_message("brand-new-room", sender="win", body="need linux help", kind="ask")
        self.assertEqual(post_res["global_watchers"], ["linux"])

        res = await any_task
        self.assertEqual(res["status"], "messages")
        self.assertEqual(len(res["messages"]), 1)
        self.assertEqual(res["messages"][0]["room"], "brand-new-room")
        self.assertEqual(res["messages"][0]["body"], "need linux help")
        self.assertGreater(res["latest_id"], res["after_id"])
        # Internal __any__ room must never be created in rooms table or leak into list_rooms
        all_room_names = [r["room"] for r in self.store.list_rooms(status="all")]
        self.assertNotIn("__any__", all_room_names)
        raw_rooms = [
            row["name"]
            for row in self.store._conn.execute("SELECT name FROM rooms").fetchall()
        ]
        self.assertNotIn("__any__", raw_rooms)

    async def test_wait_timeout_preserves_waiting_state_without_flicker(self) -> None:
        res = await self.store.wait_for_messages("steady-room", me="win", after_seq=0, timeout_sec=1)
        self.assertEqual(res["status"], "timeout")
        rooms = self.store.list_rooms(status="open")
        target = next(r for r in rooms if r["room"] == "steady-room")
        self.assertEqual(target["waiting_peers"], ["win"])
        self.assertEqual(target["peers"][0]["state"], "waiting")
        self.assertTrue(target["peers"][0]["live_waiting"])

    def test_room_health_busy_vs_idle_states(self) -> None:
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        ts = lambda sec_ago: (now - timedelta(seconds=sec_ago)).isoformat(timespec="milliseconds")

        # 1) Peer active 11m ago (<20m) and handoff sent 5m ago without watcher -> peer_busy (info, not warn)
        h_busy = self.store._compute_room_health(
            status="open",
            peers=[
                {"peer": "win", "os": "windows", "idle_sec": 30, "live_waiting": True},
                {"peer": "linux", "os": "linux", "idle_sec": 660, "live_waiting": False},
            ],
            waiting_peers=["win"],
            global_watchers=["win"],
            last_sender="win",
            last_kind="handoff",
            last_created_at=ts(300),
        )
        self.assertEqual(h_busy["code"], "peer_busy")
        self.assertEqual(h_busy["severity"], "info")
        self.assertEqual(h_busy["label"], "可能执行中")

        # 2) Peer silent >= 20m (1500s) -> peer_idle (warn)
        h_stale = self.store._compute_room_health(
            status="open",
            peers=[
                {"peer": "win", "os": "windows", "idle_sec": 30, "live_waiting": True},
                {"peer": "linux", "os": "linux", "idle_sec": 1500, "live_waiting": False},
            ],
            waiting_peers=["win"],
            global_watchers=["win"],
            last_sender="win",
            last_kind="handoff",
            last_created_at=ts(300),
        )
        self.assertEqual(h_stale["code"], "peer_idle")
        self.assertEqual(h_stale["severity"], "warn")
        self.assertIn("无心跳", h_stale["detail"])

        # 3) Peer never joined room >= 3m -> peer_idle (warn)
        h_unjoined = self.store._compute_room_health(
            status="open",
            peers=[{"peer": "win", "os": "windows", "idle_sec": 20, "live_waiting": True}],
            waiting_peers=["win"],
            global_watchers=["win"],
            last_sender="win",
            last_kind="ask",
            last_created_at=ts(240),
        )
        self.assertEqual(h_unjoined["code"], "peer_idle")
        self.assertEqual(h_unjoined["severity"], "warn")
        self.assertIn("尚未加入", h_unjoined["detail"])

        # 4) Global watcher covers non-sender peer -> flowing (ok)
        h_global = self.store._compute_room_health(
            status="open",
            peers=[
                {"peer": "win", "os": "windows", "idle_sec": 30, "live_waiting": False},
                {"peer": "linux", "os": "linux", "idle_sec": 660, "live_waiting": False},
            ],
            waiting_peers=[],
            global_watchers=["win", "linux"],
            last_sender="win",
            last_kind="handoff",
            last_created_at=ts(300),
        )
        self.assertEqual(h_global["code"], "flowing")
        self.assertEqual(h_global["severity"], "ok")
        self.assertIn("全局守望", h_global["detail"])

        # 5) Both waiting after a closing ack reply or result -> calm standby (info), NOT mutual_wait warning
        h_standby_ack = self.store._compute_room_health(
            status="open",
            peers=[
                {"peer": "win", "os": "windows", "idle_sec": 5, "live_waiting": True},
                {"peer": "linux", "os": "linux", "idle_sec": 5, "live_waiting": True},
            ],
            waiting_peers=["win", "linux"],
            global_watchers=["win", "linux"],
            last_sender="win",
            last_kind="reply",
            last_body="收到！太棒了，双端实测全过，需要复核随时通知我。",
            last_created_at=ts(300),
        )
        self.assertEqual(h_standby_ack["code"], "standby")
        self.assertEqual(h_standby_ack["severity"], "info")
        self.assertEqual(h_standby_ack["label"], "即将自动归档")

        h_standby_result = self.store._compute_room_health(
            status="open",
            peers=[
                {"peer": "win", "os": "windows", "idle_sec": 5, "live_waiting": True},
                {"peer": "linux", "os": "linux", "idle_sec": 5, "live_waiting": True},
            ],
            waiting_peers=["win", "linux"],
            global_watchers=["win", "linux"],
            last_sender="linux",
            last_kind="result",
            last_body="已完成本轮构建。",
            last_created_at=ts(300),
        )
        self.assertEqual(h_standby_result["code"], "standby")
        self.assertEqual(h_standby_result["severity"], "info")

        # 6) Both waiting with unresolved ask -> still real mutual_wait warning
        h_deadlock = self.store._compute_room_health(
            status="open",
            peers=[
                {"peer": "win", "os": "windows", "idle_sec": 5, "live_waiting": True},
                {"peer": "linux", "os": "linux", "idle_sec": 5, "live_waiting": True},
            ],
            waiting_peers=["win", "linux"],
            global_watchers=["win", "linux"],
            last_sender="linux",
            last_kind="ask",
            last_body="请帮我核对这个接口参数？",
            last_created_at=ts(300),
        )
        self.assertEqual(h_deadlock["code"], "mutual_wait")
        self.assertEqual(h_deadlock["severity"], "warn")
        self.assertEqual(h_deadlock["label"], "双端互等")

    async def test_auto_archive_completed_standby_and_reopen(self) -> None:
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        ts = lambda sec_ago: (now - timedelta(seconds=sec_ago)).isoformat(timespec="milliseconds")

        # 1) Posting kind="done" closes the room immediately without human confirmation
        await self.store.post_message(room="auto-done:main", sender="linux", body="全部验证通过并收口", kind="done")
        r_done = next(r for r in self.store.list_rooms(status="all") if r["room"] == "auto-done:main")
        self.assertEqual(r_done["status"], "closed")

        # 2) Dual-waiting completed room auto-archives silently after grace window (no extra message)
        await self.store.post_message(room="auto-ack:main", sender="linux", body="双端开发与验收已完成。", kind="result")
        await self.store.post_message(
            room="auto-ack:main",
            sender="win",
            body="收到！太棒了，双端实测全过，后续随时通知我。",
            kind="reply",
        )
        # Simulate both sides actively waiting in zero-token standby and last message 180s old
        with self.store._lock:
            self.store._conn.execute("UPDATE peers SET state='waiting', last_seen=? WHERE room='auto-ack:main'", (ts(5),))
            self.store._conn.execute("UPDATE messages SET created_at=? WHERE room='auto-ack:main' AND seq=2", (ts(180),))
            self.store._conn.commit()

        # Also create a real deadlock room (ask + question mark) that must NOT auto-archive
        await self.store.post_message(room="real-deadlock:main", sender="linux", body="请复验这个接口？", kind="ask")
        await self.store.post_message(room="real-deadlock:main", sender="win", body="请帮我确认参数？", kind="reply")
        with self.store._lock:
            self.store._conn.execute("UPDATE peers SET state='waiting', last_seen=? WHERE room='real-deadlock:main'", (ts(5),))
            self.store._conn.execute("UPDATE messages SET created_at=? WHERE room='real-deadlock:main' AND seq=2", (ts(180),))
            self.store._conn.commit()

        archived = self.store.auto_archive_standby_rooms(grace_sec=120)
        self.assertEqual(archived, ["auto-ack:main"])

        rooms_by_name = {r["room"]: r for r in self.store.list_rooms(status="all")}
        self.assertEqual(rooms_by_name["auto-ack:main"]["status"], "closed")
        # Must NOT append a noisy 3rd message (which would wake sleeping watchers and burn tokens)
        self.assertEqual(rooms_by_name["auto-ack:main"]["latest_seq"], 2)
        self.assertEqual(rooms_by_name["real-deadlock:main"]["status"], "open")

        # 3) Future message automatically reopens the auto-archived room
        await self.store.post_message(room="auto-ack:main", sender="linux", body="顺手补一个小优化", kind="ask")
        reopened = next(r for r in self.store.list_rooms(status="open") if r["room"] == "auto-ack:main")
        self.assertEqual(reopened["status"], "open")
        self.assertEqual(reopened["latest_seq"], 3)

    async def test_post_close_trailing_reply_and_stale_abandoned_rooms(self) -> None:
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        ts = lambda sec_ago: (now - timedelta(seconds=sec_ago)).isoformat(timespec="milliseconds")

        # 1) Trailing cleanup/ack reply to a closed room must NOT zombie-reopen it (still saves message)
        await self.store.close_room(room="cleanup-tail:main", sender="system", summary="双端验收通过")
        await self.store.post_message(
            room="cleanup-tail:main",
            sender="win",
            body="@linux-codex 清理完成，未动任何用户数据",
            kind="reply",
        )
        r_tail = next(r for r in self.store.list_rooms(status="all") if r["room"] == "cleanup-tail:main")
        self.assertEqual(r_tail["status"], "closed")
        self.assertEqual(r_tail["latest_seq"], 2)

        # A real new ask DOES reopen it
        await self.store.post_message(room="cleanup-tail:main", sender="linux", body="请补测一个新边界", kind="ask")
        r_tail_open = next(r for r in self.store.list_rooms(status="all") if r["room"] == "cleanup-tail:main")
        self.assertEqual(r_tail_open["status"], "open")

        # 2) Stale silent room (25m old, 0 room waiters) must NOT show fake green active/flowing
        #    even if an unrelated global --any-room watcher is online
        await self.store.post_message(room="codex-silent:main", sender="linux-codex", body="请做隔离验收", kind="ask")
        await self.store.post_message(room="codex-silent:main", sender="win", body="隔离验收已完成，详见报告。", kind="result")
        with self.store._lock:
            self.store._conn.execute("UPDATE peers SET state='active', last_seen=? WHERE room='codex-silent:main'", (ts(1500),))
            self.store._conn.execute("UPDATE messages SET created_at=? WHERE room='codex-silent:main' AND seq=2", (ts(1500),))
            self.store._conn.commit()
        self.store._touch_peer_sync(room="__any__", peer="linux", state="waiting", create_room=False)

        ov_mid = self.store.get_dashboard_overview(status="open")
        r_mid = next(r for r in ov_mid["rooms"] if r["room"] == "codex-silent:main")
        self.assertEqual(r_mid["health"]["code"], "idle_completed")
        self.assertEqual(r_mid["health"]["label"], "静默待归档")

        # 3) Once >= 30m silent with 0 waiters after a completed result, silently auto-archives
        with self.store._lock:
            self.store._conn.execute("UPDATE peers SET state='active', last_seen=? WHERE room='codex-silent:main'", (ts(2100),))
            self.store._conn.execute("UPDATE messages SET created_at=? WHERE room='codex-silent:main' AND seq=2", (ts(2100),))
            self.store._conn.commit()
        archived = self.store.auto_archive_standby_rooms()
        self.assertIn("codex-silent:main", archived)
        r_after = next(r for r in self.store.list_rooms(status="all") if r["room"] == "codex-silent:main")
        self.assertEqual(r_after["status"], "closed")

        # 4) Completely abandoned non-blocker room (3h silent, 0 waiters) auto-archives; blocker does NOT
        await self.store.post_message(room="abandoned-ask:main", sender="linux-codex", body="看下这个问题", kind="ask")
        await self.store.post_message(room="open-blocker:main", sender="win", body="环境报错阻塞", kind="blocker")
        with self.store._lock:
            for rn in ("abandoned-ask:main", "open-blocker:main"):
                self.store._conn.execute("UPDATE peers SET state='active', last_seen=? WHERE room=?", (ts(10800), rn))
                self.store._conn.execute("UPDATE messages SET created_at=? WHERE room=?", (ts(10800), rn))
            self.store._conn.commit()
        archived2 = self.store.auto_archive_standby_rooms()
        self.assertIn("abandoned-ask:main", archived2)
        self.assertNotIn("open-blocker:main", archived2)

    async def test_self_takeover_and_same_os_global_watcher_filtering(self) -> None:
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        ts = lambda sec_ago: (now - timedelta(seconds=sec_ago)).isoformat(timespec="milliseconds")

        # Register a Linux global watcher (--any-room) while another Linux peer posts a message
        self.store._touch_peer_sync(room="__any__", peer="linux", state="waiting", create_room=False)

        # Case 1: Linux peer asks Windows, Windows has been idle 40m -> Linux global watcher must NOT suppress peer_idle
        await self.store.post_message(room="same-os-gw:main", sender="win", body="旧任务完成", kind="reply")
        await self.store.post_message(room="same-os-gw:main", sender="linux-codex", body="请帮我跑 Windows 验证", kind="ask")
        with self.store._lock:
            self.store._conn.execute("UPDATE peers SET state='active', last_seen=? WHERE room='same-os-gw:main' AND peer='win'", (ts(2400),))
            self.store._conn.execute("UPDATE messages SET created_at=? WHERE room='same-os-gw:main' AND seq=2", (ts(300),))
            self.store._conn.commit()
        ov1 = self.store.get_dashboard_overview(status="open")
        r1 = next(r for r in ov1["rooms"] if r["room"] == "same-os-gw:main")
        self.assertTrue(r1["last_expects_reply"])
        self.assertEqual(r1["health"]["code"], "peer_idle")

        # Case 2: Linux peer posts SSH takeover notice -> expects_reply is False, health is self_takeover (no false peer_idle!)
        await self.store.post_message(
            room="same-os-gw:main",
            sender="linux-codex",
            body="@win 由我接手 SSH 实机复测，请勿再启动或发送，避免重复。",
            kind="msg",
        )
        ov2 = self.store.get_dashboard_overview(status="open")
        r2 = next(r for r in ov2["rooms"] if r["room"] == "same-os-gw:main")
        self.assertFalse(r2["last_expects_reply"])
        self.assertTrue(r2["last_takeover"])
        self.assertEqual(r2["health"]["code"], "self_takeover")
        self.assertEqual(r2["health"]["label"], "本端接管中")

        detail2 = self.store.get_room_detail(room="same-os-gw:main")
        self.assertFalse(detail2["last_expects_reply"])
        self.assertTrue(detail2["last_takeover"])

    async def test_three_os_target_health_and_prose_mention_isolation(self) -> None:
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        ts = lambda sec_ago: (now - timedelta(seconds=sec_ago)).isoformat(timespec="milliseconds")

        # Only win is watching globally across all rooms
        self.store._touch_peer_sync(room="__any__", peer="win", state="waiting", create_room=False)

        # 1) linux asks @mac with @win/@linux mentioned later in prose -> win must NOT satisfy @mac room health
        await self.store.post_message(
            room="demo-app:mac-parity-sync",
            sender="linux",
            kind="ask",
            body="@mac Please verify macOS build.\nNote: ignore @win/@linux alerts.",
            task="Verify macOS parity build",
        )
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE messages SET created_at=? WHERE room='demo-app:mac-parity-sync' AND seq=1",
                (ts(240),),
            )
            self.store._conn.commit()
        ov1 = self.store.get_dashboard_overview(status="open")
        r1 = next(r for r in ov1["rooms"] if r["room"] == "demo-app:mac-parity-sync")
        self.assertEqual(r1["health"]["code"], "peer_idle")
        self.assertEqual(r1["health"]["severity"], "warn")
        self.assertEqual(r1["health"]["label"], "对端未在监听")

        # 2) Once mac joins global watchers, detail shows ONLY mac (not win)
        self.store._touch_peer_sync(room="__any__", peer="mac", state="waiting", create_room=False)
        ov2 = self.store.get_dashboard_overview(status="open")
        r2 = next(r for r in ov2["rooms"] if r["room"] == "demo-app:mac-parity-sync")
        self.assertEqual(r2["health"]["code"], "flowing")
        self.assertEqual(r2["health"]["severity"], "ok")
        self.assertEqual(r2["health"]["detail"], "全局守望：mac")

        # 3) mac replies @linux Done while only win is global watcher -> must NOT report 全局守望：win
        with self.store._lock:
            self.store._conn.execute("DELETE FROM peers WHERE room='__any__' AND peer='mac'")
            self.store._conn.commit()
        await self.store.post_message(
            room="demo-app:mac-parity-sync",
            sender="mac",
            kind="ask",
            body="@linux Please double check signature result.",
        )
        d3 = self.store.get_room_detail(room="demo-app:mac-parity-sync")
        self.assertNotIn("win", d3["health"]["detail"])

        # 4) Backward compat: generic room with no OS hints / leading @mention still accepts remote win global watcher
        await self.store.post_message(
            room="demo-app:generic-sync",
            sender="linux",
            kind="ask",
            body="Please check the latest build artifact.",
            task="Check build artifact",
        )
        ov4 = self.store.get_dashboard_overview(status="open")
        r4 = next(r for r in ov4["rooms"] if r["room"] == "demo-app:generic-sync")
        self.assertEqual(r4["health"]["code"], "flowing")
        self.assertEqual(r4["health"]["detail"], "全局守望：win")

    async def test_fifo_resource_locks_queue_expiry_and_blocking_wait(self) -> None:
        from datetime import datetime, timedelta, timezone

        # 1) Acquire + renew + FIFO queue ordering
        r_a = await self.store.acquire_lock(
            resource="win-desktop",
            holder="linux-codex-a",
            room="demo:release",
            task="MSI install click test",
            ttl_sec=300,
        )
        self.assertEqual(r_a["status"], "acquired")
        self.assertFalse(r_a["renewed"])
        self.assertEqual(r_a["holder"], "linux-codex-a")

        r_renew = await self.store.renew_lock(resource="win-desktop", holder="linux-codex-a", ttl_sec=600)
        self.assertTrue(r_renew["ok"])
        self.assertEqual(r_renew["status"], "renewed")

        r_b = await self.store.acquire_lock(
            resource="win-desktop",
            holder="linux-codex-b",
            room="demo:workbuddy",
            task="WorkBuddy GUI check",
            ttl_sec=300,
            wait_sec=0,
        )
        self.assertEqual(r_b["status"], "queued")
        self.assertEqual(r_b["position"], 1)
        self.assertEqual(r_b["current_holder"], "linux-codex-a")

        r_c = await self.store.acquire_lock(
            resource="win-desktop",
            holder="linux-codex-c",
            room="demo:other",
            task="Third in queue",
            ttl_sec=300,
            wait_sec=0,
        )
        self.assertEqual(r_c["status"], "queued")
        self.assertEqual(r_c["position"], 2)

        # Dequeue C cleanly without affecting A or B
        r_deq = await self.store.release_lock(resource="win-desktop", holder="linux-codex-c")
        self.assertEqual(r_deq["status"], "dequeued")
        self.assertEqual(len(r_deq["queue"]), 1)

        # 2) Blocking acquire_lock wakes up immediately when A releases
        async def release_soon() -> None:
            await asyncio.sleep(0.1)
            await self.store.release_lock(resource="win-desktop", holder="linux-codex-a", summary="done")

        releaser = asyncio.create_task(release_soon())
        r_b_wait = await self.store.acquire_lock(
            resource="win-desktop",
            holder="linux-codex-b",
            room="demo:workbuddy",
            task="WorkBuddy GUI check",
            ttl_sec=300,
            wait_sec=5,
        )
        await releaser
        self.assertEqual(r_b_wait["status"], "acquired")
        self.assertEqual(r_b_wait["holder"], "linux-codex-b")

        # 3) Expired lease automatically promotes next queued waiter
        await self.store.acquire_lock(resource="win-desktop", holder="linux-codex-d", room="demo:d", task="D")
        past_iso = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat(timespec="milliseconds")
        with self.store._lock:
            self.store._conn.execute("UPDATE resource_locks SET expires_at = ? WHERE resource = 'win-desktop'", (past_iso,))
            self.store._conn.commit()
        locks_after_gc = self.store.list_locks(resource="win-desktop")
        self.assertEqual(len(locks_after_gc), 1)
        self.assertEqual(locks_after_gc[0]["holder"], "linux-codex-d")
        self.assertEqual(locks_after_gc[0]["queue_length"], 0)

        # 4) Force release clears everything
        r_force = await self.store.release_lock(resource="win-desktop", force=True, clear_queue=True)
        self.assertEqual(r_force["status"], "force_released")
        self.assertEqual(self.store.list_locks(resource="win-desktop"), [])

    async def test_idempotent_close_tail_read_and_mention_filtering(self) -> None:
        # 1) Idempotent close_room must not append duplicate 'done' messages
        c1 = await self.store.close_room(room="idem-close:main", sender="linux", summary="done v1")
        self.assertFalse(c1["already_closed"])
        self.assertEqual(c1["seq"], 1)
        c2 = await self.store.close_room(room="idem-close:main", sender="win", summary="done v2")
        self.assertTrue(c2["already_closed"])
        self.assertEqual(c2["seq"], 1)
        self.assertEqual(self.store.read_messages(room="idem-close:main")["latest_seq"], 1)

        # 2) bridge_read(tail=3, max_body_chars=80) returns only latest 3 in seq ASC order with clean truncation
        for idx in range(1, 12):
            body = f"msg-{idx} " + ("x" * 200 if idx == 11 else "short")
            await self.store.post_message(room="long-room:main", sender="linux", body=body, kind="msg")
        tail_snap = self.store.read_messages(room="long-room:main", tail=3, max_body_chars=80)
        self.assertEqual([m["seq"] for m in tail_snap["messages"]], [9, 10, 11])
        self.assertTrue(tail_snap["messages"][-1]["body_truncated"])
        self.assertIn("[truncated", tail_snap["messages"][-1]["body"])

        # 3) Targeted @mention filtering with only_for_me=True
        await self.store.post_message(room="multi-agent:main", sender="win", body="@linux-a only for A", kind="ask")
        await self.store.post_message(room="multi-agent:main", sender="win", body="@linux-b now for B", kind="ask")
        await self.store.post_message(room="multi-agent:main", sender="win", body="broadcast to all peers", kind="msg")

        for_b = self.store.read_messages(room="multi-agent:main", for_peer="linux-b")
        self.assertEqual([m["seq"] for m in for_b["messages"]], [2, 3])
        for_a = self.store.read_messages(room="multi-agent:main", for_peer="linux-a")
        self.assertEqual([m["seq"] for m in for_a["messages"]], [1, 3])


class TestHttpMcpEndpoint(unittest.TestCase):
    def test_streamable_http_mcp_and_health(self) -> None:
        token = "testtoken_0123456789abcdef"
        with tempfile.TemporaryDirectory() as tmpdir:
            app, store = build_app(
                db_path=Path(tmpdir) / "bridge.db",
                token=token,
                allowed_hosts=["testserver", "testserver:*", "127.0.0.1:*"],
            )
            try:
                with TestClient(app, client=("127.0.0.1", 50000)) as client:
                    r_health = client.get("/health")
                    self.assertEqual(r_health.status_code, 200)
                    self.assertTrue(r_health.json()["ok"])

                    r_bad = client.post(
                        "/mcp/wrongtoken",
                        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                        headers={"Accept": "application/json, text/event-stream"},
                    )
                    self.assertEqual(r_bad.status_code, 404)

                    url = f"/mcp/{token}"
                    headers = {
                        "Accept": "application/json, text/event-stream",
                        "Content-Type": "application/json",
                    }
                    r_init = client.post(
                        url,
                        headers=headers,
                        json={
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "initialize",
                            "params": {
                                "protocolVersion": "2025-03-26",
                                "capabilities": {},
                                "clientInfo": {"name": "test", "version": "1.0"},
                            },
                        },
                    )
                    self.assertEqual(r_init.status_code, 200, r_init.text)
                    self.assertEqual(r_init.json()["result"]["serverInfo"]["name"], "agent-bridge")

                    r_tools = client.post(
                        url,
                        headers=headers,
                        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                    )
                    self.assertEqual(r_tools.status_code, 200, r_tools.text)
                    tool_names = {t["name"] for t in r_tools.json()["result"]["tools"]}
                    self.assertTrue(
                        {
                            "bridge_list_rooms",
                            "bridge_post",
                            "bridge_read",
                            "bridge_wait",
                            "bridge_wait_any",
                            "bridge_send_and_wait",
                            "bridge_close_room",
                        }.issubset(tool_names)
                    )

                    r_post = client.post(
                        url,
                        headers=headers,
                        json={
                            "jsonrpc": "2.0",
                            "id": 3,
                            "method": "tools/call",
                            "params": {
                                "name": "bridge_post",
                                "arguments": {
                                    "room": "http-e2e",
                                    "sender": "linux",
                                    "body": "ping from linux",
                                    "kind": "ask",
                                    "repo": "demo-repo",
                                    "branch": "main",
                                    "task": "E2E test",
                                },
                            },
                        },
                    )
                    self.assertEqual(r_post.status_code, 200, r_post.text)
                    r_read = client.post(
                        url,
                        headers=headers,
                        json={
                            "jsonrpc": "2.0",
                            "id": 4,
                            "method": "tools/call",
                            "params": {
                                "name": "bridge_read",
                                "arguments": {"room": "http-e2e", "after_seq": 0},
                            },
                        },
                    )
                    self.assertEqual(r_read.status_code, 200, r_read.text)
                    parsed = json.loads(r_read.json()["result"]["content"][0]["text"])
                    self.assertEqual(parsed["latest_seq"], 1)
                    self.assertEqual(parsed["repo"], "demo-repo")
                    self.assertEqual(parsed["messages"][0]["body"], "ping from linux")
            finally:
                store.close()

    def test_non_allowlisted_client_is_blocked(self) -> None:
        token = "testtoken_0123456789abcdef"
        with tempfile.TemporaryDirectory() as tmpdir:
            app, store = build_app(
                db_path=Path(tmpdir) / "bridge.db",
                token=token,
                allowed_hosts=["testserver", "testserver:*", "127.0.0.1:*"],
            )
            try:
                with TestClient(app, client=("192.168.1.50", 50000)) as blocked_client:
                    r_blocked = blocked_client.get("/health")
                    self.assertEqual(r_blocked.status_code, 403)
                    r_ui_blocked = blocked_client.get("/ui/")
                    self.assertEqual(r_ui_blocked.status_code, 403)
            finally:
                store.close()

    def test_dynamic_tailscale_host_allowlist_and_dns_rebinding_defense(self) -> None:
        from antigravity_bridge.server import is_allowed_host_header

        # Unit checks: dynamic Tailscale IPv4 & IPv6 allowed even without static host entry; attacker domains rejected
        static_hosts = ["localhost:*", "127.0.0.1:*", "[::1]:*"]
        self.assertTrue(is_allowed_host_header("100.64.0.10:28765", static_hosts))
        self.assertTrue(is_allowed_host_header("[fd7a:115c:a1e0::42]:28765", static_hosts))
        self.assertTrue(is_allowed_host_header("localhost:28765", static_hosts))
        self.assertFalse(is_allowed_host_header("evil.example.com:28765", static_hosts))
        self.assertFalse(is_allowed_host_header("8.8.8.8:28765", static_hosts))
        self.assertFalse(is_allowed_host_header("bad host/path", static_hosts))

        token = "testtoken_0123456789abcdef"
        with tempfile.TemporaryDirectory() as tmpdir:
            # Simulate boot-order race: server starts BEFORE Tailscale has an IP, so allowed_hosts has NO 100.x entry
            app, store = build_app(
                db_path=Path(tmpdir) / "bridge.db",
                token=token,
                allowed_hosts=["localhost:*", "127.0.0.1:*"],
                host_network_probe=lambda: {
                    "tailscale_installed": True,
                    "tailscale_online": False,
                    "checked_at": "2026-12-21T00:00:00.000+00:00",
                },
            )
            try:
                # 1. Tailscale peer connecting via 100.64.x.y Host succeeds dynamically (no 421!)
                with TestClient(app, base_url="http://100.64.0.10:28765", client=("100.64.0.20", 50000)) as ts_client:
                    r_health = ts_client.get("/health")
                    self.assertEqual(r_health.status_code, 200, r_health.text)
                    self.assertFalse(r_health.json()["host_network"]["tailscale_online"])
                    self.assertTrue(r_health.json()["host_network"]["tailscale_installed"])

                    r_ov = ts_client.get("/api/overview?status=all")
                    self.assertEqual(r_ov.status_code, 200)
                    self.assertFalse(r_ov.json()["host_network"]["tailscale_online"])

                    r_mcp = ts_client.post(
                        f"/mcp/{token}",
                        headers={"Accept": "application/json, text/event-stream"},
                        json={
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "initialize",
                            "params": {
                                "protocolVersion": "2025-03-26",
                                "capabilities": {},
                                "clientInfo": {"name": "ts-peer", "version": "1.0"},
                            },
                        },
                    )
                    self.assertEqual(r_mcp.status_code, 200, r_mcp.text)

                    # 2. DNS-rebinding attacker domain is strictly blocked with 421
                    r_evil_health = ts_client.get("/health", headers={"Host": "evil.example.com:28765"})
                    self.assertEqual(r_evil_health.status_code, 421)
                    r_evil_mcp = ts_client.post(
                        f"/mcp/{token}",
                        headers={"Host": "evil.example.com:28765", "Accept": "application/json"},
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                    )
                    self.assertEqual(r_evil_mcp.status_code, 421)
            finally:
                store.close()

    def test_lock_mcp_tools_and_http_api_endpoints(self) -> None:
        token = "testtoken_0123456789abcdef"
        with tempfile.TemporaryDirectory() as tmpdir:
            app, store = build_app(
                db_path=Path(tmpdir) / "bridge.db",
                token=token,
                allowed_hosts=["testserver", "testserver:*", "127.0.0.1:*"],
            )
            try:
                with TestClient(app, client=("127.0.0.1", 50000)) as client:
                    # UI HTML includes lockStrip and stagePeerChips
                    html = client.get("/ui/").text
                    self.assertIn("lockStrip", html)
                    self.assertIn("stagePeerChips", html)

                    # Acquire lock via MCP tool
                    r_acq = client.post(
                        f"/mcp/{token}",
                        headers={"Accept": "application/json, text/event-stream"},
                        json={
                            "jsonrpc": "2.0",
                            "id": 10,
                            "method": "tools/call",
                            "params": {
                                "name": "bridge_lock_acquire",
                                "arguments": {
                                    "resource": "win-desktop",
                                    "holder": "linux-codex-1",
                                    "room": "demo:rel",
                                    "task": "GUI click QA",
                                    "ttl_sec": 300,
                                },
                            },
                        },
                    )
                    self.assertEqual(r_acq.status_code, 200, r_acq.text)
                    acq_data = json.loads(r_acq.json()["result"]["content"][0]["text"])
                    self.assertEqual(acq_data["status"], "acquired")

                    # Overview and /api/locks both expose active lock
                    r_locks = client.get("/api/locks")
                    self.assertEqual(r_locks.status_code, 200)
                    self.assertEqual(r_locks.json()["locks"][0]["holder"], "linux-codex-1")

                    r_ov = client.get("/api/overview?status=all")
                    self.assertEqual(r_ov.status_code, 200)
                    self.assertEqual(len(r_ov.json()["locks"]), 1)

                    # CSRF enforced on /api/lock/release
                    self.assertEqual(
                        client.post("/api/lock/release", json={"resource": "win-desktop", "force": True}).status_code,
                        403,
                    )
                    r_rel = client.post(
                        "/api/lock/release",
                        headers={"X-Bridge-UI": "1"},
                        json={"resource": "win-desktop", "force": True},
                    )
                    self.assertEqual(r_rel.status_code, 200)
                    self.assertEqual(r_rel.json()["status"], "force_released")
                    self.assertEqual(client.get("/api/locks").json()["locks"], [])
            finally:
                store.close()

    def test_dashboard_ui_and_api_endpoints(self) -> None:
        token = "testtoken_0123456789abcdef"
        with tempfile.TemporaryDirectory() as tmpdir:
            app, store = build_app(
                db_path=Path(tmpdir) / "bridge.db",
                token=token,
                allowed_hosts=["testserver", "testserver:*", "127.0.0.1:*"],
            )
            try:
                with TestClient(app, client=("127.0.0.1", 50000)) as client:
                    # Static UI assets served cleanly without leaking MCP token
                    r_root = client.get("/", follow_redirects=False)
                    self.assertEqual(r_root.status_code, 302)
                    r_html = client.get("/ui/")
                    self.assertEqual(r_html.status_code, 200)
                    self.assertNotIn(token, r_html.text)
                    for marker in ("overviewView", "missionSections", "backToOverviewBtn", "quickRoomSelect", "stageView", "tailscaleAlertBanner", "hostFleetStrip", "osChipRight", '<option value="mac">mac</option>'):
                        self.assertIn(marker, r_html.text)
                    self.assertEqual(client.get("/ui/app.css").status_code, 200)
                    self.assertEqual(client.get("/ui/app.js").status_code, 200)

                    # CSRF header required for write endpoints
                    r_no_csrf = client.post(
                        "/api/room/messages",
                        json={"room": "demo:main", "sender": "user", "body": "hi"},
                    )
                    self.assertEqual(r_no_csrf.status_code, 403)

                    # Post message via UI API
                    r_post = client.post(
                        "/api/room/messages",
                        headers={"X-Bridge-UI": "1"},
                        json={
                            "room": "demo:feat/ui",
                            "sender": "linux",
                            "kind": "ask",
                            "body": "Please verify MSI build",
                        },
                    )
                    self.assertEqual(r_post.status_code, 200, r_post.text)
                    self.assertEqual(r_post.json()["seq"], 1)

                    r_reply = client.post(
                        "/api/room/messages",
                        headers={"X-Bridge-UI": "1"},
                        json={
                            "room": "demo:feat/ui",
                            "sender": "win",
                            "kind": "reply",
                            "body": "MSI verified OK",
                        },
                    )
                    self.assertEqual(r_reply.status_code, 200)

                    # Overview & room detail
                    r_ov = client.get("/api/overview?status=all")
                    self.assertEqual(r_ov.status_code, 200)
                    ov = r_ov.json()
                    self.assertEqual(ov["open_count"], 1)
                    self.assertEqual(ov["total_messages"], 2)
                    self.assertEqual(ov["rooms"][0]["health"]["severity"], "ok")

                    r_detail = client.get("/api/room?name=demo:feat/ui")
                    self.assertEqual(r_detail.status_code, 200)
                    detail = r_detail.json()
                    self.assertEqual(len(detail["messages"]), 2)
                    self.assertIsNotNone(detail["avg_turn_sec"])
                    self.assertEqual(detail["messages"][0]["summary"]["action"], "build")
                    self.assertIn("MSI", detail["messages"][1]["summary"]["headline"])
                    self.assertIsNotNone(detail["messages"][1]["turn_sec"])
                    self.assertEqual(len(ov["rooms"][0]["recent_steps"]), 2)

                    # Verify action classifier precedence: lead sentence beats trailing peer ask, test/deploy beat .msi
                    from antigravity_bridge.store import summarize_message
                    self.assertEqual(
                        summarize_message(
                            "已通过 wixl 构建候选 App-Setup.msi 并推送至候选目录。\n请 Windows 侧执行 Defender 门禁实扫并验收。",
                            "ask",
                        )["action"],
                        "build",
                    )
                    self.assertEqual(
                        summarize_message("MpCmdRun.exe 扫描 App-Setup.msi: THREATS=0 RESULT=PASS", "reply")["action"],
                        "test",
                    )
                    self.assertEqual(
                        summarize_message("已将 App-Setup.msi 原子发布到公网下载入口 (HTTP 200)", "msg")["action"],
                        "deploy",
                    )
                    # Checklist mentioning 杀软拦截隐患 or SHA-256 containing 401/503 must NOT falsely trigger alert
                    self.assertEqual(
                        summarize_message(
                            "请同步实测安装包（sha256: 43f1401503abc），检查是否有杀软拦截隐患。",
                            "ask",
                        )["action"],
                        "test",
                    )
                    self.assertEqual(
                        summarize_message("MpCmdRun 检出误报阻塞发版（RESULT=FAIL）", "reply")["action"],
                        "alert",
                    )

                    # macOS @mention room exposes last_mentions in overview & detail
                    r_mac = client.post(
                        "/api/room/messages",
                        headers={"X-Bridge-UI": "1"},
                        json={
                            "room": "demo-app:feat/macos-arm64",
                            "sender": "linux",
                            "kind": "ask",
                            "body": "@mac Please run arm64 smoke check",
                        },
                    )
                    self.assertEqual(r_mac.status_code, 200, r_mac.text)
                    r_ov_mac = client.get("/api/overview?status=all")
                    mac_rooms = [r for r in r_ov_mac.json()["rooms"] if r["room"] == "demo-app:feat/macos-arm64"]
                    self.assertEqual(len(mac_rooms), 1)
                    self.assertEqual(mac_rooms[0]["last_mentions"], ["mac"])
                    r_mac_detail = client.get("/api/room?name=demo-app:feat/macos-arm64")
                    self.assertEqual(r_mac_detail.status_code, 200)
                    self.assertEqual(r_mac_detail.json()["last_mentions"], ["mac"])

                    # Close room via UI API
                    r_close = client.post(
                        "/api/room/close",
                        headers={"X-Bridge-UI": "1"},
                        json={"room": "demo:feat/ui", "summary": "Shipped"},
                    )
                    self.assertEqual(r_close.status_code, 200)
                    self.assertEqual(r_close.json()["room_status"], "closed")
            finally:
                store.close()


class TestSmartRouter(unittest.TestCase):
    def test_os_allowlist_preserves_disabled_and_unknown_targets(self) -> None:
        from antigravity_bridge.router import QuotaProvider, parse_os_platforms, recommend_agent

        declared = parse_os_platforms("linux=codex;windows=;macs=claude")
        self.assertEqual(declared, {"linux": {"codex"}, "win": set()})

        for target, allowed in (
            ("mac", declared),
            ("windows", declared),
            ("macs", declared),
            ("linux", parse_os_platforms("linx=codex")),
            ("mac", QuotaProvider().os_platforms),
        ):
            with self.subTest(target=target, allowed=allowed):
                rec = recommend_agent(task="实现后端接口", target_os=target, os_platforms=allowed)
                self.assertFalse(rec["eligible"])
                self.assertIsNone(rec["recommended_sender"])
                self.assertTrue(all("cli_unavailable_on_os" in c["flags"] for c in rec["candidates"]))

        declared = parse_os_platforms("linux=codex;macOS=codex,antigravity,claude")
        for task_type, sender in (("backend", "mac-codex"), ("frontend", "mac"), ("review", "mac-claude")):
            with self.subTest(task_type=task_type):
                rec = recommend_agent(task="测试", task_type=task_type, target_os="darwin", os_platforms=declared)
                self.assertTrue(rec["eligible"])
                self.assertEqual(rec["target_os"], "mac")
                self.assertEqual(rec["recommended_sender"], sender)

    def test_execute_cli_rejects_a_different_host_os(self) -> None:
        from contextlib import redirect_stderr
        from io import StringIO
        from unittest.mock import patch
        from antigravity_bridge.router import _cli_main

        argv = ["router", "--task", "test fixture", "--os", "mac", "--os-platforms", "mac=codex", "--exec"]
        with patch("sys.argv", argv), patch("platform.system", return_value="Linux"), patch("subprocess.call") as launch:
            stderr = StringIO()
            with redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
                _cli_main()
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("requires --os to match the local system", stderr.getvalue())
        launch.assert_not_called()

    def test_infer_and_fitness_routing(self) -> None:
        from datetime import datetime, timedelta, timezone
        from antigravity_bridge.router import infer_task_type, recommend_agent

        self.assertEqual(infer_task_type("重构后端 SQLite 锁并补接口"), "refactor")
        self.assertEqual(infer_task_type("实现后端 SQLite 锁并补接口"), "backend")
        self.assertEqual(infer_task_type("优化前端卡片视觉排版"), "ui")
        self.assertEqual(infer_task_type("浏览器端 E2E 截图验收"), "browser")
        self.assertEqual(infer_task_type("对本次 PR diff 做代码审查"), "review")

        now = datetime.now(timezone.utc)
        far_reset = (now + timedelta(days=5)).isoformat()
        equal_snaps = [
            {
                "platform": p,
                "service_running": True,
                "available_accounts": 1,
                "total_accounts": 2,
                "five_hour_pct": 80.0,
                "five_hour_reset_at": (now + timedelta(hours=4)).isoformat(),
                "weekly_pct": 80.0,
                "weekly_reset_at": far_reset,
            }
            for p in ("codex", "antigravity", "claude")
        ]

        rec_be = recommend_agent(task="重构后端 SQLite 接口", target_os="win", snapshots=equal_snaps, now=now)
        self.assertEqual(rec_be["recommended_platform"], "codex")
        self.assertEqual(rec_be["recommended_sender"], "win-codex")

        rec_fe = recommend_agent(task="优化前端页面组件与交互", target_os="linux", snapshots=equal_snaps, now=now)
        self.assertEqual(rec_fe["recommended_platform"], "antigravity")
        self.assertEqual(rec_fe["recommended_sender"], "linux")

        rec_rev = recommend_agent(task="代码审查与安全审计", target_os="linux", snapshots=equal_snaps, now=now)
        self.assertEqual(rec_rev["recommended_platform"], "claude")
        self.assertEqual(rec_rev["recommended_sender"], "linux-claude")

    def test_burn_before_reset_and_low_quota_circuit_breaker(self) -> None:
        from datetime import datetime, timedelta, timezone
        from antigravity_bridge.router import recommend_agent

        now = datetime.now(timezone.utc)
        # Case 1: Backend task where Codex is low (<10%) -> Antigravity beats Codex
        low_codex = [
            {"platform": "codex", "service_running": True, "available_accounts": 1, "total_accounts": 2, "weekly_pct": 5.0, "weekly_reset_at": (now + timedelta(days=3)).isoformat()},
            {"platform": "antigravity", "service_running": True, "available_accounts": 1, "total_accounts": 2, "weekly_pct": 70.0, "weekly_reset_at": (now + timedelta(days=5)).isoformat()},
            {"platform": "claude", "service_running": True, "available_accounts": 0, "total_accounts": 2, "weekly_pct": None, "weekly_reset_at": None},
        ]
        rec_cb = recommend_agent(task="实现后端接口", snapshots=low_codex, now=now)
        self.assertEqual(rec_cb["recommended_platform"], "antigravity")

        # Case 2: General task where Claude resets in 12h with 70% weekly left -> burn_before_reset wins!
        burn_snaps = [
            {"platform": "codex", "service_running": True, "available_accounts": 1, "total_accounts": 1, "weekly_pct": 75.0, "weekly_reset_at": (now + timedelta(days=6)).isoformat()},
            {"platform": "antigravity", "service_running": True, "available_accounts": 1, "total_accounts": 1, "weekly_pct": 75.0, "weekly_reset_at": (now + timedelta(days=6)).isoformat()},
            {"platform": "claude", "service_running": True, "available_accounts": 1, "total_accounts": 1, "weekly_pct": 70.0, "weekly_reset_at": (now + timedelta(hours=12)).isoformat()},
        ]
        rec_burn = recommend_agent(task="整理下周计划", task_type="general", snapshots=burn_snaps, now=now)
        self.assertEqual(rec_burn["recommended_platform"], "claude")
        self.assertIn("burn_before_reset", rec_burn["candidates"][0]["flags"])

    def test_pii_stripping_and_dispatch_http_endpoints(self) -> None:
        import json
        from datetime import datetime, timedelta, timezone
        from antigravity_bridge.router import QuotaProvider, _aggregate_hub_snapshot

        agg = _aggregate_hub_snapshot(
            "codex",
            {
                "summary": {"service_running": True},
                "accounts": [
                    {
                        "id": "secret-id",
                        "email": "user@example.com",
                        "masked_email": "u***@example.com",
                        "alias": "private-alias",
                        "name": "Private Name",
                        "status": "available",
                        "enabled": True,
                        "paused": False,
                        "five_hour": {"remaining_percent": 65.0, "resets_at": "2026-12-20T00:00:00Z"},
                        "weekly": {"remaining_percent": 40.0, "resets_at": "2026-12-23T00:00:00Z"},
                    }
                ],
            },
        )
        dumped = json.dumps(agg)
        for forbidden in ("example.com", "secret-id", "private-alias", "Private Name"):
            self.assertNotIn(forbidden, dumped)
        self.assertEqual(agg["best_seat"], "#1")
        self.assertEqual(len(agg["accounts"]), 1)
        self.assertEqual(agg["accounts"][0]["label"], "#1")

        multi = _aggregate_hub_snapshot(
            "antigravity",
            {
                "summary": {"service_running": True},
                "accounts": [
                    {
                        "id": "personal",
                        "slot": 1,
                        "email": "p@example.com",
                        "alias": "personal",
                        "status": "warning",
                        "enabled": True,
                        "paused": False,
                        "five_hour": {"remaining_percent": 78.0, "resets_at": "2026-12-22T18:30:00Z"},
                        "weekly": {"remaining_percent": 26.0, "resets_at": "2026-12-24T17:00:00Z"},
                    },
                    {
                        "id": "agy02",
                        "slot": 2,
                        "email": "e@example.com",
                        "status": "exhausted",
                        "enabled": True,
                        "paused": False,
                        "weekly": {"remaining_percent": 0.0, "resets_at": "2026-12-25T00:00:00Z"},
                    },
                    {
                        "id": "agy07",
                        "slot": 7,
                        "email": "fresh@example.com",
                        "alias": "agy07",
                        "status": "available",
                        "enabled": True,
                        "paused": False,
                        "five_hour": {"remaining_percent": 99.7, "resets_at": "2026-12-22T22:48:00Z"},
                        "weekly": {"remaining_percent": 99.9, "resets_at": "2026-12-29T17:48:00Z"},
                    },
                ],
            },
        )
        self.assertEqual(multi["available_accounts"], 2)
        self.assertEqual(multi["total_accounts"], 3)
        self.assertEqual(multi["best_seat"], "#7")
        self.assertEqual([a["label"] for a in multi["accounts"]], ["#7", "#1", "#2"])
        multi_dump = json.dumps(multi)
        for forbidden in ("example.com", "personal", "agy07", "agy02"):
            self.assertNotIn(forbidden, multi_dump)

        # Verify QuotaProvider fast-path reads local loopback Hub /api/snapshot and populates per-seat countdowns
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading as _th

        now_iso_5h = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        now_iso_wk = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
        fake_hub_payload = {
            "platforms": {
                "antigravity": {
                    "summary": {"service_running": True},
                    "accounts": [
                        {"slot": 1, "email": "a@secret.test", "status": "available", "five_hour": {"remaining_percent": 78.0, "resets_at": now_iso_5h}, "weekly": {"remaining_percent": 26.0, "resets_at": now_iso_wk}},
                        {"slot": 7, "email": "b@secret.test", "status": "available", "five_hour": {"remaining_percent": 100.0, "resets_at": now_iso_5h}, "weekly": {"remaining_percent": 100.0, "resets_at": now_iso_wk}},
                    ],
                }
            }
        }

        class _HubMock(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: object) -> None:
                return

            def do_GET(self) -> None:  # noqa: N802
                body = json.dumps(fake_hub_payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _HubMock)
        port = srv.server_address[1]
        th = _th.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            qp_http = QuotaProvider(hub_url=f"http://127.0.0.1:{port}", ttl_sec=30)
            snap_http = qp_http.get_snapshot(wait_if_empty=True)
            self.assertEqual(len(snap_http["platforms"]), 1)
            ag_http = snap_http["platforms"][0]
            self.assertEqual(ag_http["available_accounts"], 2)
            self.assertEqual([a["label"] for a in ag_http["accounts"]], ["#7", "#1"])
            self.assertIsNotNone(ag_http["accounts"][0]["five_hour_countdown"])
            self.assertNotIn("secret.test", json.dumps(snap_http))
        finally:
            srv.shutdown()
            srv.server_close()

        token = "testtoken_0123456789abcdef"
        with tempfile.TemporaryDirectory() as tmpdir:
            qfile = Path(tmpdir) / "quota.json"
            now = datetime.now(timezone.utc)
            qfile.write_text(
                json.dumps(
                    {
                        "platforms": [
                            {"platform": "codex", "service_running": True, "available_accounts": 1, "total_accounts": 2, "weekly_pct": 85.0, "weekly_reset_at": (now + timedelta(days=2)).isoformat()},
                            {"platform": "antigravity", "service_running": True, "available_accounts": 1, "total_accounts": 3, "five_hour_pct": 60.0, "five_hour_reset_at": (now + timedelta(minutes=25)).isoformat(), "weekly_pct": 55.0, "weekly_reset_at": (now + timedelta(days=4)).isoformat()},
                            {"platform": "claude", "service_running": True, "available_accounts": 1, "total_accounts": 2, "five_hour_pct": 95.0, "five_hour_reset_at": (now + timedelta(hours=3)).isoformat(), "weekly_pct": 90.0, "weekly_reset_at": (now + timedelta(days=5)).isoformat()},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            qp = QuotaProvider(json_path=str(qfile), ttl_sec=60)
            qp.get_snapshot(wait_if_empty=True)
            app, store = build_app(
                db_path=Path(tmpdir) / "bridge.db",
                token=token,
                allowed_hosts=["testserver", "testserver:*", "127.0.0.1:*"],
                quota_provider=qp,
            )
            try:
                with TestClient(app, client=("127.0.0.1", 50000)) as client:
                    r_q = client.get("/api/quota")
                    self.assertEqual(r_q.status_code, 200)
                    self.assertTrue(r_q.json()["configured"])
                    self.assertEqual(len(r_q.json()["platforms"]), 3)

                    r_nocsrf = client.post("/api/dispatch/recommend", json={"task": "build API"})
                    self.assertEqual(r_nocsrf.status_code, 403)

                    r_rec = client.post(
                        "/api/dispatch/recommend",
                        headers={"X-Bridge-UI": "1"},
                        json={"task": "重构后端 SQLite 锁", "target_os": "linux"},
                    )
                    self.assertEqual(r_rec.status_code, 200)
                    self.assertEqual(r_rec.json()["recommended_platform"], "codex")

                    r_send = client.post(
                        "/api/dispatch/send",
                        headers={"X-Bridge-UI": "1"},
                        json={"task": "重构后端 SQLite 锁", "room": "demo:feat/router", "target_os": "linux"},
                    )
                    self.assertEqual(r_send.status_code, 200)
                    self.assertEqual(r_send.json()["routing"]["recommended_sender"], "linux-codex")
                    detail = client.get("/api/room?name=demo:feat/router").json()
                    self.assertEqual(detail["messages"][0]["meta"]["routing"]["platform"], "codex")
            finally:
                store.close()

    def test_per_os_available_cli_filtering(self) -> None:
        import json
        from datetime import datetime, timedelta, timezone
        from antigravity_bridge.router import QuotaProvider, parse_os_platforms, recommend_agent

        parsed = parse_os_platforms("linux=codex,antigravity,claude;windows=gpt,antigravity")
        self.assertEqual(parsed["linux"], {"codex", "antigravity", "claude"})
        self.assertEqual(parsed["win"], {"codex", "antigravity"})

        now = datetime.now(timezone.utc)
        snaps = [
            {"platform": "codex", "service_running": True, "available_accounts": 1, "total_accounts": 2, "five_hour_pct": 80.0, "weekly_pct": 80.0, "weekly_reset_at": (now + timedelta(days=5)).isoformat()},
            {"platform": "antigravity", "service_running": True, "available_accounts": 1, "total_accounts": 2, "five_hour_pct": 80.0, "weekly_pct": 80.0, "weekly_reset_at": (now + timedelta(days=5)).isoformat()},
            {"platform": "claude", "service_running": True, "available_accounts": 1, "total_accounts": 2, "five_hour_pct": 100.0, "weekly_pct": 100.0, "weekly_reset_at": (now + timedelta(days=5)).isoformat()},
        ]

        # Same code-review task on Linux picks Claude; on Windows skips Claude (cli_unavailable_on_os)
        rec_linux = recommend_agent(task="代码审查与安全审计", target_os="linux", snapshots=snaps, os_platforms=parsed, now=now)
        self.assertEqual(rec_linux["recommended_platform"], "claude")
        self.assertEqual(rec_linux["recommended_sender"], "linux-claude")

        rec_win = recommend_agent(task="代码审查与安全审计", target_os="win", snapshots=snaps, os_platforms=parsed, now=now)
        self.assertNotEqual(rec_win["recommended_platform"], "claude")
        self.assertIn(rec_win["recommended_sender"], {"win-codex", "win"})
        claude_cand = next(c for c in rec_win["candidates"] if c["platform"] == "claude")
        self.assertFalse(claude_cand["eligible"])
        self.assertEqual(claude_cand["score"], 0.0)
        self.assertIn("cli_unavailable_on_os", claude_cand["flags"])

        # End-to-end HTTP endpoint check with os_platforms
        token = "testtoken_0123456789abcdef"
        with tempfile.TemporaryDirectory() as tmpdir:
            qfile = Path(tmpdir) / "quota.json"
            qfile.write_text(json.dumps({"platforms": snaps}), encoding="utf-8")
            qp = QuotaProvider(json_path=str(qfile), os_platforms=parsed, ttl_sec=60)
            qp.get_snapshot(wait_if_empty=True)
            app, store = build_app(
                db_path=Path(tmpdir) / "bridge.db",
                token=token,
                allowed_hosts=["testserver", "testserver:*", "127.0.0.1:*"],
                quota_provider=qp,
            )
            try:
                with TestClient(app, client=("127.0.0.1", 50000)) as client:
                    q_resp = client.get("/api/quota").json()
                    self.assertEqual(q_resp["os_platforms"]["win"], ["antigravity", "codex"])
                    self.assertEqual(q_resp["os_platforms"]["linux"], ["antigravity", "claude", "codex"])

                    r_linux = client.post(
                        "/api/dispatch/recommend",
                        headers={"X-Bridge-UI": "1"},
                        json={"task": "对 PR diff 做架构审查", "target_os": "linux"},
                    )
                    self.assertEqual(r_linux.status_code, 200)
                    self.assertEqual(r_linux.json()["recommended_sender"], "linux-claude")

                    r_win = client.post(
                        "/api/dispatch/recommend",
                        headers={"X-Bridge-UI": "1"},
                        json={"task": "对 PR diff 做架构审查", "target_os": "win"},
                    )
                    self.assertEqual(r_win.status_code, 200)
                    self.assertNotEqual(r_win.json()["recommended_platform"], "claude")
                    win_claude = next(c for c in r_win.json()["candidates"] if c["platform"] == "claude")
                    self.assertIn("cli_unavailable_on_os", win_claude["flags"])

                    headers = {"X-Bridge-UI": "1"}
                    task = "对 PR diff 做架构审查"
                    for system in ("mac", "macs", ""):
                        room = "demo:blocked"
                        data = {"room": room, "task": task, "target_os": system}
                        rec = client.post("/api/dispatch/recommend", headers=headers, json=data)
                        self.assertEqual(rec.status_code, 200)
                        self.assertIsNone(rec.json()["recommended_sender"])
                        blocked = client.post("/api/dispatch/send", headers=headers, json=data)
                        self.assertEqual(blocked.status_code, 409)
                        self.assertFalse(blocked.json()["routing"]["eligible"])
                        self.assertEqual(store.read_messages(room=room)["messages"], [])

                    mcp = client.post(
                        f"/mcp/{token}",
                        headers={"Accept": "application/json, text/event-stream"},
                        json={
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "tools/call",
                            "params": {"name": "bridge_recommend_agent", "arguments": {"task": task, "target_os": "mac"}},
                        },
                    )
                    self.assertEqual(mcp.status_code, 200, mcp.text)
                    recommendation = mcp.json()["result"]["structuredContent"]
                    self.assertFalse(recommendation["eligible"])
                    self.assertIsNone(recommendation["recommended_sender"])

                    changed = client.post(
                        "/api/dispatch/send", headers=headers,
                        json={"room": "demo:blocked", "task": task, "target_os": "win",
                              "expected_sender": "win-claude"},
                    )
                    self.assertEqual(changed.status_code, 409)
                    self.assertEqual(store.read_messages(room="demo:blocked")["messages"], [])

                    # macOS becomes eligible through its own declared CLI.
                    qp.os_platforms["mac"] = {"codex"}
                    allowed = client.post(
                        "/api/dispatch/send",
                        headers=headers,
                        json={"room": "demo:mac", "task": task, "target_os": "darwin"},
                    )
                    self.assertEqual(allowed.status_code, 200)
                    self.assertEqual(allowed.json()["routing"]["recommended_sender"], "mac-codex")
                    detail = store.read_messages(room="demo:mac", for_peer="mac-codex")
                    self.assertEqual(len(detail["messages"]), 1)
                    self.assertEqual(store.read_messages(room="demo:mac", for_peer="linux-codex")["messages"], [])
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
