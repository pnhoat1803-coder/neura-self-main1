import json
import os
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace

import core.state as state
import dashboard.app as dashboard_app
from core.bot import NeuraBot
from utils import history_tracker as ht
from utils import proxy_manager
from utils.atomic_io import atomic_update_json, atomic_write_json


class TestPauseOwnershipAndBotHelpers(unittest.TestCase):
    def test_pause_owners_isolation(self):
        bot = NeuraBot(token="dummy.token.value", channels=[123456789012345678], account_index=0)
        self.assertFalse(bot.paused)

        bot.pause("captcha")
        self.assertTrue(bot.paused)
        self.assertTrue(bot.is_paused_by("captcha"))

        # Manual resume and legacy setter must NOT clear a captcha pause
        self.assertFalse(bot.resume("manual"))
        self.assertTrue(bot.paused)
        self.assertTrue(bot.is_paused_by("captcha"))

        bot.paused = False
        self.assertTrue(bot.paused)
        self.assertTrue(bot.is_paused_by("captcha"))

        # Only explicit resume("captcha") or resume(force=True) clears captcha pause
        self.assertTrue(bot.resume("captcha"))
        self.assertFalse(bot.paused)
        self.assertFalse(bot.is_paused_by("captcha"))

        bot.pause("captcha")
        bot.pause("manual")
        self.assertTrue(bot.resume(force=True))
        self.assertFalse(bot.paused)

    def test_first_send_stagger_and_http_proxy_kwargs(self):
        b0 = NeuraBot(token="t0", channels=[111], proxy_url="http://1.2.3.4:8080", account_index=0)
        b3 = NeuraBot(token="t3", channels=[111], proxy_url="socks5://1.2.3.4:1080", account_index=3)

        # account_index=3 has additional stagger over account_index=0
        self.assertGreater(b3.warmup_until - b0.warmup_until, 5.0)
        self.assertEqual(b0.get_http_proxy_kwargs(), {"proxy": "http://1.2.3.4:8080"})
        self.assertEqual(b3.get_http_proxy_kwargs(), {})


class TestAtomicIO(unittest.TestCase):
    def test_atomic_write_and_update_creates_parent_dirs(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            target = os.path.join(tmpdir, "nested", "dir", "state.json")
            atomic_write_json(target, {"a": 1})
            with open(target, "r", encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"a": 1})

            atomic_update_json(target, lambda d: {**d, "b": 2})
            with open(target, "r", encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"a": 1, "b": 2})


class TestHistoryTrackerMigrationAndTables(unittest.TestCase):
    def test_idempotent_migration_and_phase2_phase3_crud(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "legacy_history.db")

            # Seed an old-schema DB without user_id on sessions/cash_history
            conn = sqlite3.connect(db_path)
            conn.execute(
                """CREATE TABLE sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    date TEXT, start_time TEXT, end_time TEXT,
                    hunts INTEGER DEFAULT 0, battles INTEGER DEFAULT 0,
                    commands INTEGER DEFAULT 0, captchas INTEGER DEFAULT 0
                )"""
            )
            conn.execute(
                "INSERT INTO sessions (date, start_time, hunts, commands) VALUES ('2026-01-01', '10:00:00', 5, 10)"
            )
            conn.execute(
                """CREATE TABLE cash_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT, amount INTEGER
                )"""
            )
            conn.execute("INSERT INTO cash_history (timestamp, amount) VALUES ('2026-01-01 10:00:00', 5000)")
            conn.commit()
            conn.close()

            # Migrate twice to verify idempotency and data preservation
            ht.init_db(db_path=db_path)
            ht.init_db(db_path=db_path)

            conn = sqlite3.connect(db_path)
            sess_cols = {r[1] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
            cash_cols = {r[1] for r in conn.execute("PRAGMA table_info(cash_history)").fetchall()}
            old_hunts = conn.execute("SELECT hunts FROM sessions").fetchone()[0]
            old_cash = conn.execute("SELECT amount FROM cash_history").fetchone()[0]
            conn.close()

            self.assertIn("user_id", sess_cols)
            self.assertIn("user_id", cash_cols)
            self.assertEqual(old_hunts, 5)
            self.assertEqual(old_cash, 5000)

            # Top.gg vote CRUD
            self.assertIsNone(ht.get_topgg_vote("111", db_path=db_path))
            ht.upsert_topgg_session("111", "tok123", '{"a":"b"}', 9999999999.0, db_path=db_path)
            ht.record_topgg_vote("111", 1000.0, 2000.0, 1, db_path=db_path)
            # Updating cooldown with last_vote_at=0 preserves prior last_vote_at
            ht.record_topgg_vote("111", 0.0, 3000.0, 1, db_path=db_path)
            row = ht.get_topgg_vote("111", db_path=db_path)
            self.assertIsNotNone(row)
            self.assertEqual(row["session_token"], "tok123")
            self.assertEqual(row["last_vote_at"], 1000.0)
            self.assertEqual(row["next_vote_at"], 3000.0)
            self.assertEqual(row["total_votes"], 1)

            # Joined giveaways CRUD + composite PK deduplication per (user_id, message_id)
            self.assertFalse(ht.has_joined_giveaway("111", "msg_1", db_path=db_path))
            self.assertTrue(ht.record_joined_giveaway("111", "msg_1", 123.0, db_path=db_path))
            self.assertFalse(ht.record_joined_giveaway("111", "msg_1", 124.0, db_path=db_path))
            self.assertTrue(ht.record_joined_giveaway("222", "msg_1", 125.0, db_path=db_path))
            self.assertTrue(ht.has_joined_giveaway("111", "msg_1", db_path=db_path))
            self.assertEqual(ht.list_joined_giveaways("111", db_path=db_path), ["msg_1"])


class TestProxyHelpers(unittest.TestCase):
    def test_with_new_session_and_mask_proxy_url(self):
        # Replaces existing -session-<id>
        u1 = "http://user-time-60-session-abcd1234:secret@proxy.example.com:8080"
        r1 = proxy_manager.with_new_session(u1)
        self.assertNotEqual(r1, u1)
        self.assertIn("-session-", r1)
        self.assertTrue(r1.endswith(":secret@proxy.example.com:8080"))
        self.assertEqual(proxy_manager.mask_proxy_url(r1), "http://***:***@proxy.example.com:8080")

        # Appends -session-<hex> when credentials exist without session tag
        u2 = "socks5://alice:pass@10.0.0.1:1080"
        r2 = proxy_manager.with_new_session(u2)
        self.assertRegex(r2, r"^socks5://alice-session-[0-9a-f]{8}:pass@10\.0\.0\.1:1080$")
        self.assertEqual(proxy_manager.mask_proxy_url(r2), "socks5://***:***@10.0.0.1:1080")

        # Unchanged when no credentials
        u3 = "http://10.0.0.1:8080"
        self.assertEqual(proxy_manager.with_new_session(u3), u3)
        self.assertEqual(proxy_manager.mask_proxy_url(u3), u3)


class TestDashboardGetBotIsolation(unittest.TestCase):
    def setUp(self):
        self._orig_bots = list(state.bot_instances)
        self.bot1 = SimpleNamespace(user=SimpleNamespace(id=100000000000000001))
        self.bot2 = SimpleNamespace(user=SimpleNamespace(id=200000000000000002))
        state.bot_instances[:] = [self.bot1, self.bot2]

    def tearDown(self):
        state.bot_instances[:] = self._orig_bots

    def test_get_bot_never_falls_back_for_explicit_nonexistent_id(self):
        self.assertIsNone(dashboard_app.get_bot("999999999999999999"))
        self.assertIs(dashboard_app.get_bot("200000000000000002"), self.bot2)
        self.assertIs(dashboard_app.get_bot(""), self.bot1)
        self.assertIs(dashboard_app.get_bot(None), self.bot1)


if __name__ == "__main__":
    unittest.main()
