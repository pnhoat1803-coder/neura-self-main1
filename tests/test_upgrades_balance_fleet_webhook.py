"""Unit tests for Upgrade 1 (commands.check_balance), Upgrade 2 (Fleet Overview), and Upgrade 3 (Rebuilt Webhook System)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import core.state as state
from cogs.shop import Shop
from core.bot import NeuraBot
from core.defaults import get_default_settings
from dashboard.app import app as flask_app
from modules.webhook_manager import (
    GlobalRateLimiter,
    WebhookManager,
    WebhookSender,
    all_ready_event,
    begin_fleet_startup,
    is_valid_webhook_url,
    mark_fleet_ready,
)
from utils.config_migrator import migrate_to_v245_schema

_RAW_PLACEHOLDER_RE = re.compile(r"\{[a-zA-Z0-9_]+\}")


def _make_bot(uid: str, name: str, prefix: str = "owo ") -> NeuraBot:
    bot = NeuraBot(token=f"tok.{uid}.fake", channels=[888001], account_name=name)
    bot._connection.user = SimpleNamespace(
        id=int(uid),
        name=name,
        display_name=name,
        mentioned_in=lambda m: False,
        display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/embed/avatars/0.png"),
    )
    bot.user_id = uid
    bot.username = name
    bot.display_name = name
    bot.prefix = prefix
    bot.neura_ready = True
    bot.active = True
    bot.warmup_until = 0.0
    bot.log = MagicMock()
    return bot


class TestCheckBalanceConfigAndScheduler(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._orig_stats = dict(state.account_stats)
        state.account_stats.clear()

    def tearDown(self):
        state.account_stats.clear()
        state.account_stats.update(self._orig_stats)

    def test_defaults_and_migrator_populate_check_balance(self):
        defaults = get_default_settings()
        cb = defaults["commands"]["check_balance"]
        self.assertEqual(cb, {"enabled": True, "sync_on_startup": True, "cooldown": [600, 900]})

        legacy = {"core": {"prefix": "o "}, "security": {"webhook": {"url": ""}}}
        migrated = migrate_to_v245_schema(legacy)
        self.assertEqual(migrated["commands"]["check_balance"], cb)

    async def test_shop_registers_and_prunes_check_balance(self):
        bot = _make_bot("5001", "BalBot")
        bot.config = get_default_settings()
        bot.config["commands"]["check_balance"] = {
            "enabled": True,
            "sync_on_startup": True,
            "cooldown": [300, 400],
        }
        shop = Shop(bot)
        await shop.register_actions()
        self.assertIn("check_balance", bot.cmd_states)
        self.assertGreaterEqual(bot.cmd_states["check_balance"]["delay"], 300.0)
        self.assertLessEqual(bot.cmd_states["check_balance"]["delay"], 400.0)
        self.assertEqual(bot.cmd_states["check_balance"]["priority"], 4)

        # Executing scheduled callback returns normalized cash command
        out_cmd = await shop._run_check_balance()
        self.assertEqual(out_cmd, "owo cash")

        # Disabling live removes check_balance from scheduler
        bot.config["commands"]["check_balance"]["enabled"] = False
        bot._prune_disabled_scheduler_cmds()
        self.assertNotIn("check_balance", bot.cmd_states)

    async def test_initial_cash_sync_respects_config_toggles(self):
        # 1) sync_on_startup = False -> nothing queued
        bot_off = _make_bot("5002", "NoStartSync")
        bot_off.config = get_default_settings()
        bot_off.config["commands"]["check_balance"]["sync_on_startup"] = False
        await bot_off._initial_cash_sync()
        self.assertTrue(bot_off.neura_queue.empty())

        # 2) enabled = False -> nothing queued
        bot_dis = _make_bot("5003", "DisabledSync")
        bot_dis.config = get_default_settings()
        bot_dis.config["commands"]["check_balance"]["enabled"] = False
        await bot_dis._initial_cash_sync()
        self.assertTrue(bot_dis.neura_queue.empty())

        # 3) enabled = True and sync_on_startup = True -> queues owo cash
        bot_on = _make_bot("5004", "EnabledSync")
        bot_on.config = get_default_settings()
        state.account_stats["5004"] = state.get_empty_stats()
        with patch("core.bot.asyncio.sleep", new=AsyncMock()):
            await bot_on._initial_cash_sync()
        self.assertFalse(bot_on.neura_queue.empty())
        prio, _ts, cmd, _opts = bot_on.neura_queue.get_nowait()
        self.assertEqual(prio, 1)
        self.assertEqual(cmd, "owo cash")


class TestFleetOverviewAggregation(unittest.TestCase):
    def setUp(self):
        self._orig_stats = dict(state.account_stats)
        self._orig_bots = list(state.bot_instances)
        state.account_stats.clear()
        state.bot_instances.clear()

    def tearDown(self):
        state.account_stats.clear()
        state.account_stats.update(self._orig_stats)
        state.bot_instances.clear()
        state.bot_instances.extend(self._orig_bots)

    def test_fleet_wide_stats_and_overview_aggregation(self):
        b1 = _make_bot("6001", "NodeOne")
        b2 = _make_bot("6002", "NodeTwo")
        b3 = _make_bot("6003", "NodeThree")
        b2.pause("manual")
        b3.pause("captcha")
        state.bot_instances.extend([b1, b2, b3])

        s1 = state.get_empty_stats()
        s1.update({"username": "NodeOne", "cash": 10000, "current_cash": 10000, "start_cash": 8000, "hunt_count": 20, "battle_count": 10, "owo_count": 5, "total_cmd_count": 35, "quest_data": [{"description": "Q1", "completed": True}, {"description": "Q2", "completed": False}]})
        s2 = state.get_empty_stats()
        s2.update({"username": "NodeTwo", "cash": 25000, "current_cash": 25000, "start_cash": 20000, "hunt_count": 15, "battle_count": 5, "owo_count": 4, "total_cmd_count": 24})
        s3 = state.get_empty_stats()
        s3.update({"username": "NodeThree", "cash": 5000, "current_cash": 5000, "start_cash": 5000, "captchas_solved": 2, "warnings_detected": 1})

        state.account_stats["6001"] = s1
        state.account_stats["6002"] = s2
        state.account_stats["6003"] = s3

        client = flask_app.test_client()
        with client.session_transaction() as sess:
            sess["logged_in"] = True

        for path in ("/api/stats", "/api/fleet/overview"):
            resp = client.get(path)
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
            fleet = data["fleet"]
            self.assertEqual(fleet["total_accounts"], 3)
            self.assertEqual(fleet["active_accounts"], 1)
            self.assertEqual(fleet["paused_accounts"], 2)
            self.assertEqual(fleet["captcha_accounts"], 1)
            self.assertEqual(fleet["total_cash"], 40000)
            self.assertEqual(fleet["total_session_profit"], 7000)
            self.assertEqual(fleet["total_hunts"], 35)
            self.assertEqual(fleet["total_battles"], 15)
            self.assertEqual(fleet["total_owos"], 9)
            self.assertEqual(fleet["total_quests_done"], 1)
            self.assertEqual(fleet["total_quests"], 2)
            self.assertEqual(fleet["total_captchas"], 2)
            self.assertEqual(fleet["total_warnings"], 1)

            rows = {a["id"]: a for a in data["accounts"]}
            self.assertEqual(rows["6001"]["status"], "Farming")
            self.assertEqual(rows["6002"]["status"], "Paused")
            self.assertEqual(rows["6003"]["status"], "Captcha")
            self.assertEqual(rows["6001"]["quest_summary"], "1/2")


class TestRebuiltWebhookArchitecture(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from modules.webhook_manager import rate_limiter
        self._orig_rate = rate_limiter.rate_per_second
        rate_limiter.set_rate(200.0)

    def tearDown(self):
        from modules.webhook_manager import rate_limiter
        rate_limiter.set_rate(self._orig_rate)
        mark_fleet_ready()

    async def test_global_rate_limiter_token_bucket(self):
        limiter = GlobalRateLimiter(20.0)
        self.assertTrue(limiter.try_acquire())
        self.assertFalse(limiter.try_acquire())
        t0 = time.monotonic()
        await limiter.acquire()
        self.assertGreaterEqual(time.monotonic() - t0, 0.03)

    async def test_webhook_sender_url_validation_and_429_retry(self):
        self.assertTrue(is_valid_webhook_url("https://discord.com/api/webhooks/123/abc"))
        self.assertFalse(is_valid_webhook_url("http://discord.com/api/webhooks/123/abc"))
        self.assertFalse(is_valid_webhook_url(""))

        sender = WebhookSender("https://discord.com/api/webhooks/123/abc", limiter=GlobalRateLimiter(100.0), start_worker=False)
        calls = []

        class _FakeResp:
            def __init__(self, status, headers=None, body=None):
                self.status = status
                self.headers = headers or {}
                self._body = body or {}

            async def json(self, content_type=None):
                return self._body

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

        class _FakeSession:
            def post(self, url, **kwargs):
                calls.append(url)
                if len(calls) == 1:
                    return _FakeResp(429, headers={"Retry-After": "0.01"})
                return _FakeResp(204, headers={"X-RateLimit-Remaining": "4"})

        st, _ra, rem, _res = await sender.post_direct(
            "https://discord.com/api/webhooks/123/abc",
            {"content": "ok {missing_tok}"},
            session=_FakeSession(),
        )
        self.assertEqual(st, 204)
        self.assertEqual(rem, 4)
        self.assertEqual(len(calls), 2)

    async def test_send_webhook_security_url_ping_and_readiness_gate(self):
        from modules.webhook_manager import WEBHOOK_AVATAR_URL, WEBHOOK_CRIMSON_COLOR, WEBHOOK_USERNAME

        template_path = os.path.join(state.CONFIG_DIR, "webhook_templates.json")
        with open(template_path, "r", encoding="utf-8") as f:
            all_ids = list(json.load(f)["templates"].keys())
        self.assertEqual(
            set(all_ids),
            {"system_startup", "rare_pet", "captcha", "daily", "boss", "rare_boxes", "vote"},
        )

        bot = _make_bot("7001", "HookNode")
        bot.config = get_default_settings()
        bot.config["webhook"]["url"] = "https://discord.com/api/webhooks/100/main"
        bot.config["webhook"]["ping_on_captcha"] = True
        bot.config["webhook"]["ping_user_id"] = "987654321098765432"

        captured: list[tuple[str, dict]] = []

        async def _fake_enqueue(payload, **kwargs):
            captured.append((kwargs.get("url", ""), payload))
            return True

        bot.webhook_manager = WebhookManager(bot)
        bot.webhook_manager.enqueue = AsyncMock(side_effect=_fake_enqueue)

        # Verify all 7 templates render cleanly with Neura-Self identity, Crimson Red, ISO timestamp & zero raw {tokens}
        for event_id in all_ids:
            captured.clear()
            await bot.send_webhook(event_id)
            self.assertEqual(len(captured), 1)
            url, payload = captured[0]
            serialized = json.dumps(payload)
            self.assertEqual(_RAW_PLACEHOLDER_RE.findall(serialized), [], f"{event_id} leaked placeholder")
            self.assertEqual(url, "https://discord.com/api/webhooks/100/main")
            self.assertEqual(payload["username"], WEBHOOK_USERNAME)
            self.assertEqual(payload["avatar_url"], WEBHOOK_AVATAR_URL)
            self.assertEqual(payload["embeds"][0]["color"], WEBHOOK_CRIMSON_COLOR)
            self.assertIn("timestamp", payload["embeds"][0])
            if event_id == "captcha":
                self.assertIn("<@987654321098765432>", payload["content"])
            else:
                self.assertEqual(payload["content"], "")

        # Verify ping_on_captcha = False suppresses mention
        captured.clear()
        bot.config["webhook"]["ping_on_captcha"] = False
        await bot.send_webhook("captcha")
        self.assertEqual(captured[0][1]["content"], "")

        # Verify startup readiness gate holds non-critical webhooks until mark_fleet_ready()
        captured.clear()
        begin_fleet_startup()
        await bot.send_webhook("daily")
        await asyncio.sleep(0.05)
        self.assertEqual(len(captured), 0)
        mark_fleet_ready()
        await asyncio.sleep(0.15)
        self.assertEqual(len(captured), 1)


if __name__ == "__main__":
    unittest.main()
