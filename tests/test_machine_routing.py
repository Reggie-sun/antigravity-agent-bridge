import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from antigravity_bridge.router import QuotaProvider, parse_os_platforms, _aggregate_hub_snapshot


class MachineRouting(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "hosts.json"
        self.provider = QuotaProvider(
            readiness_path=str(self.path),
            os_platforms=parse_os_platforms("linux=codex,antigravity;win=codex,antigravity;mac=codex"),
        )
        self.path.write_text(json.dumps({
            "win": {"codex": "signed_in", "antigravity": "signed_out", "claude": "signed_in"},
            "mac": {"codex": "missing", "antigravity": "missing"},
        }))

    def test_host_login_intersects_policy_and_never_borrows_linux_quota(self):
        snap = self.provider.get_snapshot()
        self.assertEqual(snap["os_platforms"]["win"], ["codex"])
        self.assertEqual(snap["os_platforms"]["mac"], [])
        snap["updated_at"] = datetime.now(timezone.utc).isoformat()
        for remaining in (0, 95):
            snap["platforms"] = [{"platform":"codex", "available_accounts":int(remaining > 0),
                                  "total_accounts":2, "effective_pct":remaining}]
            rec = self.provider.route(snap, task="backend", target_os="windows")
            self.assertEqual(rec["recommended_sender"], "win-codex")
            self.assertIsNone(rec["candidates"][0]["effective_pct"])
            self.assertIn("本机", rec["reason"])
            self.assertFalse(self.provider.route(snap, task="backend", target_os="mac")["eligible"])
            self.assertEqual(self.provider.route(snap, task="backend", target_os="linux")["eligible"], remaining > 0)

    def test_stale_missing_and_malformed_fail_closed(self):
        os.utime(self.path, (1,1))
        for value in ("stale", "{}", "[]", "{", '{"win":{"codex":true}}', None):
            if value is None:
                self.path.unlink()
            elif value != "stale":
                self.path.write_text(value)
            snap = self.provider.get_snapshot()
            self.assertFalse(self.provider.route(snap, task="test", target_os="win")["eligible"])
            self.assertFalse(self.provider.route(snap, task="test", target_os="mac")["eligible"])

    def test_no_pool_data_no_linux_dispatch(self):
        snap = self.provider.get_snapshot()
        self.assertFalse(self.provider.route(snap, task="backend", target_os="linux")["eligible"])
        snap.update(error="offline", platforms=[{"platform":"codex", "available_accounts":1, "effective_pct":60}])
        self.assertFalse(self.provider.route(snap, task="backend", target_os="linux")["eligible"])

    def test_zero_window_is_not_an_available_seat(self):
        source = {"summary": {"service_running": True}, "accounts": [
            {"slot": 1, "status": "available", "weekly": {"remaining_percent": 35}},
            {"slot": 2, "status": "warning", "weekly": {"remaining_percent": 0}},
        ]}
        result = _aggregate_hub_snapshot("codex", source)
        self.assertEqual(result["best_seat"], "#1")
        self.assertEqual(result["available_accounts"], 1)
        self.assertEqual(result["accounts"][1]["status"], "exhausted")

    def test_expired_pool_and_default_policy(self):
        provider = QuotaProvider(readiness_path=str(self.path))
        snap = provider.get_snapshot()
        snap["platforms"] = [{"platform": "codex", "available_accounts": 1, "effective_pct": 55}]
        for stamp in (None, "invalid", "2000-01-01T12:00:00Z", "2999-12-31T12:00:00Z"):
            snap["updated_at"] = stamp
            self.assertFalse(provider.route(snap, task="test", target_os="linux")["eligible"])
        snap["updated_at"] = datetime.now(timezone.utc).isoformat()
        self.assertTrue(provider.route(snap, task="test", target_os="linux")["eligible"])
        self.assertFalse(provider.route(snap, task="test", target_os="win")["eligible"])
        self.assertIsNone(QuotaProvider(readiness_path="  ").readiness_path)

    def test_desktop_needs_proven_watcher_and_live_host(self):
        for host in ("win", "mac"):
            for app, peers, eligible in [
                ("installed", [host], False), ("running", [host], False),
                ("watching", [], False), ("watching", [host + "-codex"], False),
                ("watching", [host], True), ("signed_in", [host], False),
            ]:
                with self.subTest(host=host, app=app, peers=peers):
                    self.provider.os_platforms[host] = {"antigravity"}
                    self.path.write_text(json.dumps({host: {"antigravity": "signed_out",
                                                            "desktop": {"antigravity": app}}}))
                    snapshot = self.provider.get_snapshot(watchers=peers)
                    rec = self.provider.route(snapshot, task="前端", target_os=host)
                    self.assertEqual(rec["eligible"], eligible)
                    self.assertEqual(snapshot["host_readiness"][host]["antigravity"], "signed_out")
                    if eligible:
                        self.assertEqual(rec["recommended_sender"], host)
                        self.assertEqual(rec["execution_mode"], "bridge_watch")
                        self.assertIn("桌面", rec["reason"])
                        self.assertNotIn("已登录", rec["reason"])
                        self.assertIsNone(rec["candidates"][0]["effective_pct"])
        self.provider.os_platforms["mac"] = set()
        self.path.write_text(json.dumps({"mac": {"desktop": {"antigravity": "watching"}}}))
        self.assertFalse(self.provider.get_snapshot(watchers=["mac"])["os_platforms"]["mac"])
        self.provider.os_platforms["mac"] = {"antigravity"}
        os.utime(self.path, (1, 1))
        self.assertFalse(self.provider.get_snapshot(watchers=["mac"])["os_platforms"]["mac"])

    def test_offline_between_preview_and_send(self):
        from unittest.mock import patch
        from starlette.testclient import TestClient
        from antigravity_bridge.server import build_app

        self.path.write_text(json.dumps({"win": {"antigravity": "signed_out", "codex": "signed_in",
                                                 "desktop": {"antigravity": "watching"}}}))
        app, store = build_app(self.path.parent / "isolated.db", "local-fixture-for-test",
                               allowed_hosts=["testserver"], quota_provider=self.provider)
        self.addCleanup(store.close)
        headers = {"X-Bridge-UI": "1"}
        data = {"room": "isolated:app", "task": "前端布局", "target_os": "win"}
        with TestClient(app, client=("127.0.0.1", 50000)) as client:
            with patch.object(store, "get_global_watchers", return_value=["win"]):
                snapshot = client.get("/api/quota").json()
                self.assertEqual(snapshot["host_desktop"]["win"]["antigravity"], "connected")
                self.assertEqual(snapshot["host_readiness"]["win"]["antigravity"], "signed_out")
                rec = client.post("/api/dispatch/recommend", headers=headers, json=data).json()
                self.assertEqual(rec["recommended_sender"], "win")
                data["expected_sender"] = rec["recommended_sender"]
                self.assertEqual(rec["recipient_kind"], "desktop")
                data["expected_kind"] = "desktop"
            result = client.post("/api/dispatch/send", headers=headers, json=data)
            self.assertEqual(result.status_code, 409)
            # A CLI sign-in on the same sender must not mask a lost App listener.
            self.path.write_text(json.dumps({"win": {"antigravity": "signed_in",
                                                     "desktop": {"antigravity": "watching"}}}))
            self.assertEqual(client.post("/api/dispatch/send", headers=headers, json=data).status_code, 409)
            self.assertFalse(store.read_messages(room=data["room"])["messages"])
            with patch.object(store, "get_global_watchers", return_value=["win"]):
                sent = client.post("/api/dispatch/send", headers=headers, json=data)
                self.assertEqual(sent.status_code, 200)
                self.assertEqual(sent.json()["routing"]["recommended_sender"], "win")
