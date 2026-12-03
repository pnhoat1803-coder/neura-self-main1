"""Regression tests for Issue 1 (Check Balance), Issue 2 (Webhook Placeholders), and Issue 3 (Multi-Account AutoVote)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import core.state as state
from cogs.auto_vote import AutoVote, _reset_fleet_pacer, reset_egress_cooldowns
from utils.vote_pacer import reset_global_pacer
from cogs.response_handler import ResponseHandler
from core.bot import NeuraBot
from core.defaults import build_effective_config, get_default_settings
from dashboard.app import app as flask_app
from modules.topgg_client import TopGGVoteResult
from modules.webhook_manager import WebhookManager, sanitize_webhook_payload
from utils import history_tracker as ht
from utils.config_migrator import is_legacy_config, migrate_and_compact_account_override

_RAW_PLACEHOLDER_RE = re.compile(r"\{[a-zA-Z0-9_]+\}")


def _make_fake_bot(uid: str = "1001", name: str = "TesterOne", prefix: str = "owo ") -> NeuraBot:
    bot = NeuraBot(token=f"tok.{uid}.fake", channels=[5550001], account_name=name)
    user_obj = SimpleNamespace(
        id=int(uid),
        name=name,
        display_name=name,
        mentioned_in=lambda msg: False,
        display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/embed/avatars/0.png"),
    )
    bot._connection.user = user_obj
    bot.user_id = uid
    bot.username = name
    bot.display_name = name
    bot.identifiers = [name.lower(), f"<@{uid}>", f"<@!{uid}>"]
    bot.prefix = prefix
    bot.neura_ready = True
    bot.active = True
    bot.log = MagicMock()
    return bot


def _make_owo_message(
    *,
    msg_id: int = 1,
    channel_id: int = 5550001,
    content: str = "",
    embeds: list | None = None,
    raw_components: list | None = None,
):
    msg = MagicMock()
    msg.id = msg_id
    msg.author = SimpleNamespace(id=408785106942164992, name="OwO")
    msg.channel = SimpleNamespace(id=channel_id)
    msg.guild = None
    msg.content = content
    msg.embeds = embeds or []
    msg.components = []
    msg._raw_components = raw_components
    return msg


class TestCashBalanceEndToEnd(unittest.IsolatedAsyncioTestCase):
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

    async def test_cash_parsing_content_embed_and_v2(self):
        bot = _make_fake_bot(uid="2001", name="CashTester")
        state.account_stats["2001"] = state.get_empty_stats()
        cog = ResponseHandler(bot)

        with patch.object(state, "save_account_stats") as mock_save, patch.object(state, "record_snapshot"):
            # 1. Plain content with custom cowoncy emoji snowflake ID (must NOT capture snowflake)
            msg_content = _make_owo_message(
                msg_id=101,
                content="<:cowoncy:416043450337853441> | **CashTester**, you currently have **__42,500__** cowoncy!",
            )
            await cog._process_response(msg_content)
            self.assertEqual(state.account_stats["2001"]["cash"], 42500)
            self.assertEqual(state.account_stats["2001"]["current_cash"], 42500)
            self.assertEqual(state.account_stats["2001"]["balance"], 42500)
            self.assertTrue(state.account_stats["2001"]["cash_synced"])
            self.assertGreaterEqual(mock_save.call_count, 1)

            # 2. Embed format (content empty)
            em = SimpleNamespace(
                title="CashTester's Balance",
                description="You currently have <:cowoncy:416043450337853441> **250,000** cowoncy!",
                author=None,
                fields=[],
                footer=None,
                thumbnail=None,
                image=None,
            )
            msg_embed = _make_owo_message(msg_id=102, content="", embeds=[em])
            await cog._process_response(msg_embed)
            self.assertEqual(state.account_stats["2001"]["cash"], 250000)
            self.assertEqual(state.account_stats["2001"]["balance"], 250000)

            # 3. Components V2 format (content empty, embeds empty)
            v2_raw = [
                {
                    "type": 17,
                    "components": [
                        {
                            "type": 10,
                            "content": "**CashTester**, you currently have **__1,234,567__** <:cowoncy:416043450337853441>!",
                        }
                    ],
                }
            ]
            msg_v2 = _make_owo_message(msg_id=103, content="", embeds=[], raw_components=v2_raw)
            self.assertTrue(bot.is_message_for_me(msg_v2))
            await cog._process_response(msg_v2)
            self.assertEqual(state.account_stats["2001"]["cash"], 1234567)
            self.assertEqual(state.account_stats["2001"]["current_cash"], 1234567)
            self.assertEqual(state.account_stats["2001"]["balance"], 1234567)

    def test_dashboard_account_action_and_fleet_sync_cash_dispatch(self):
        bot1 = _make_fake_bot(uid="3001", name="Alpha", prefix="owo ")
        bot2 = _make_fake_bot(uid="3002", name="Beta", prefix="o ")
        state.bot_instances.extend([bot1, bot2])
        state.account_stats["3001"] = state.get_empty_stats()
        state.account_stats["3001"]["cash"] = 77777
        state.account_stats["3001"]["current_cash"] = 77777

        client = flask_app.test_client()
        with client.session_transaction() as sess:
            sess["logged_in"] = True

        # Single-account action: "cash"
        resp = client.post("/api/accounts/3001/action", json={"action": "cash"})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(data["command"], "owo cash")

        priority, _ts, cmd, opts = bot1.neura_queue.get_nowait()
        self.assertEqual(priority, 1)
        self.assertEqual(cmd, "owo cash")
        self.assertTrue(opts["skip_typing"])

        # Single-account action: "checkcash" alias with custom prefix "o "
        resp2 = client.post("/api/accounts/3002/action", json={"action": "checkcash"})
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.get_json()["command"], "o cash")
        priority2, _ts2, cmd2, _opts2 = bot2.neura_queue.get_nowait()
        self.assertEqual(priority2, 1)
        self.assertEqual(cmd2, "o cash")

        # Fleet sync-cash
        resp_fleet = client.post("/api/fleet/sync-cash", json={})
        self.assertEqual(resp_fleet.status_code, 200)
        self.assertEqual(resp_fleet.get_json()["affected"], 2)
        self.assertEqual(bot1.neura_queue.get_nowait()[2], "owo cash")
        self.assertEqual(bot2.neura_queue.get_nowait()[2], "o cash")

        # Stats endpoint exposes cash & balance
        stats_resp = client.get("/api/stats?id=3001")
        self.assertEqual(stats_resp.status_code, 200)
        st_json = stats_resp.get_json()
        self.assertEqual(st_json["cash"], 77777)
        self.assertEqual(st_json["balance"], 77777)


class TestWebhookPlaceholderInterpolation(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from modules.webhook_manager import rate_limiter
        self._orig_rate = rate_limiter.rate_per_second
        rate_limiter.set_rate(200.0)

    def tearDown(self):
        from modules.webhook_manager import rate_limiter
        rate_limiter.set_rate(self._orig_rate)

    async def test_all_7_webhook_templates_render_zero_raw_placeholders(self):
        from modules.webhook_manager import WEBHOOK_AVATAR_URL, WEBHOOK_CRIMSON_COLOR, WEBHOOK_USERNAME

        template_path = os.path.join(state.CONFIG_DIR, "webhook_templates.json")
        with open(template_path, "r", encoding="utf-8") as f:
            templates = json.load(f)["templates"]
        self.assertEqual(
            set(templates.keys()),
            {"system_startup", "rare_pet", "captcha", "daily", "boss", "rare_boxes", "vote"},
        )

        bot = _make_fake_bot(uid="4001", name="WebhookBot")
        bot.config["webhook"]["url"] = "https://discord.com/api/webhooks/111/fake_token"

        captured: list[tuple[str, dict]] = []

        async def _fake_enqueue(payload, **kwargs):
            captured.append((kwargs.get("url", ""), payload))
            return True

        bot.webhook_manager = MagicMock()
        bot.webhook_manager.enqueue = AsyncMock(side_effect=_fake_enqueue)

        per_event_kwargs = {
            "system_startup": {
                "active_count": 2,
                "account_names": "AccA, AccB",
                "start_time": "21:30:00 • 01/12/2026",
                "start_epoch": 1796135400,
            },
            "rare_pet": {
                "user_id": "4001",
                "rank_code": "S",
                "rank_emoji": "🌟",
                "rank_label": "Special",
                "pet_name": "Phoenix",
                "animal_image_url": "https://cdn.discordapp.com/emojis/123.gif",
            },
            "captcha": {
                "captcha_type": "Web hCaptcha",
                "action_detail": "https://owobot.com/captcha",
            },
            "daily": {
                "daily_reward": "**2,500 Cowoncy**",
            },
            "boss": {},
            "rare_boxes": {
                "item_name": "Fabled Lootbox",
                "item_emoji": "💎",
                "drop_source": "Hunt / Sự kiện",
            },
            "vote": {
                "vote_number": 7,
                "vote_time": "21:35:00 • 01/12/2026",
                "vote_epoch": 1796135700,
            },
        }

        for event_id in templates:
            captured.clear()
            await bot.send_webhook(event_id, **per_event_kwargs.get(event_id, {}))
            self.assertEqual(len(captured), 1, f"{event_id} did not enqueue")
            payload = captured[0][1]
            self.assertEqual(payload["username"], WEBHOOK_USERNAME)
            self.assertEqual(payload["avatar_url"], WEBHOOK_AVATAR_URL)
            self.assertEqual(payload["embeds"][0]["color"], WEBHOOK_CRIMSON_COLOR)
            serialized = json.dumps(payload)
            self.assertEqual(
                _RAW_PLACEHOLDER_RE.findall(serialized),
                [],
                f"{event_id} leaked raw placeholders: {serialized}",
            )

            # Also verify zero-kwarg call leaks NO raw placeholders
            captured.clear()
            await bot.send_webhook(event_id)
            self.assertEqual(len(captured), 1)
            serialized_min = json.dumps(captured[0][1])
            self.assertEqual(
                _RAW_PLACEHOLDER_RE.findall(serialized_min),
                [],
                f"{event_id} (minimal kwargs) leaked raw placeholders: {serialized_min}",
            )

    def test_webhook_manager_sanitize_guardrail(self):
        dirty = {
            "content": "Alert {unexpanded_one}",
            "embeds": [
                {
                    "title": "Catch {count}",
                    "description": "User <@{userid}> caught {unknown_var}",
                    "thumbnail": {"url": "{missing_url}"},
                    "footer": {"text": "At {missing_time}"},
                }
            ],
        }
        clean = sanitize_webhook_payload(dirty)
        serialized = json.dumps(clean)
        self.assertEqual(_RAW_PLACEHOLDER_RE.findall(serialized), [])
        self.assertIn("N/A", clean["embeds"][0]["title"])
        self.assertNotIn("thumbnail", clean["embeds"][0])

    async def test_rare_pet_filters_by_selected_ranks_and_ignores_common(self):
        bot = _make_fake_bot(uid="4002", name="RankBot")
        bot.config = get_default_settings()
        bot.config["webhook"]["url"] = "https://discord.com/api/webhooks/111/fake_token"
        bot.send_webhook = AsyncMock()
        cog = ResponseHandler(bot)

        # Common hunt -> ignored (only S, L, F, H, d, B are rare pets)
        msg_common = _make_owo_message(msg_id=201, content="RankBot spent 5 cowoncy and caught a common Dog!")
        await cog._detect_rare_pet_webhook(msg_common.content, msg_common)
        bot.send_webhook.assert_not_awaited()

        # Legendary multi-hunt -> passes and emits rare_pet with L rank
        msg_leg = _make_owo_message(
            msg_id=202,
            content="RankBot spent 5 cowoncy and caught a <:legendary:123> **Dragon** and a common Fox!",
        )
        await cog._detect_rare_pet_webhook(msg_leg.content, msg_leg)
        bot.send_webhook.assert_awaited_once()
        call_args = bot.send_webhook.call_args
        self.assertEqual(call_args.args[0], "rare_pet")
        self.assertEqual(call_args.kwargs["rank_code"], "L")
        self.assertEqual(call_args.kwargs["pet_name"], "Dragon")


class TestMultiAccountAutoVote(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _reset_fleet_pacer()
        reset_global_pacer()
        reset_egress_cooldowns()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "multi_vote.db")
        ht.init_db(db_path=self.db_path)

    def tearDown(self):
        _reset_fleet_pacer()
        reset_global_pacer()
        reset_egress_cooldowns()
        self.tmpdir.cleanup()

    async def test_two_accounts_vote_independently_with_isolated_12h_cooldowns(self):
        voted_tokens: list[str] = []

        class _MultiAccountFakeClient:
            def __init__(self, token, proxy=None, bot_config=None):
                self._token = token

            async def open(self):
                pass

            async def close(self):
                pass

            def get_session_token(self):
                return f"jwt_{self._token}"

            def export_cookies(self):
                return {"__Secure-authjs.session-token": f"jwt_{self._token}"}

            async def vote(self, cached_cookies=None):
                voted_tokens.append(self._token)
                # Account 1001 already voted (12h cooldown); Account 1002 succeeds freshly
                if "1001" in self._token:
                    return TopGGVoteResult(
                        status="ALREADY_SUCCESS",
                        already_voted=True,
                        on_cooldown=True,
                        cooldown_remaining_ms=12 * 3600 * 1000,
                    )
                return TopGGVoteResult(success=True, new_vote_count=999)

        bot1 = _make_fake_bot(uid="1001", name="AccOne")
        bot2 = _make_fake_bot(uid="1002", name="AccTwo")

        for b in (bot1, bot2):
            b.config["auto_vote"] = {
                "enabled": True,
                "cooldown_hours": [12, 12],
                "jitter_seconds": [0, 0],
                "fleet_stagger_seconds": [0.05, 0.05],
                "use_account_proxy": False,
                "proxy": "",
                "webhook_notify": False,
            }

        cog1 = AutoVote(bot1, db_path=self.db_path, client_cls=_MultiAccountFakeClient)
        cog2 = AutoVote(bot2, db_path=self.db_path, client_cls=_MultiAccountFakeClient)

        # Simulate concurrent fleet vote loops (skipping initial random sleep via patch)
        t0 = time.monotonic()
        with patch("cogs.auto_vote.random.uniform", side_effect=lambda a, b: 0.01 if (a == 5.0 and b == 15.0) else a):
            task1 = asyncio.create_task(cog1._vote_loop())
            task2 = asyncio.create_task(cog2._vote_loop())
            # Wait briefly until both accounts finish their first vote pass
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                r1 = ht.get_topgg_vote("1001", db_path=self.db_path)
                r2 = ht.get_topgg_vote("1002", db_path=self.db_path)
                if len(voted_tokens) >= 2 and r1 and r2 and r2["total_votes"] >= 1:
                    break
                await asyncio.sleep(0.05)
            bot1.active = False
            bot2.active = False
            task1.cancel()
            task2.cancel()
            await asyncio.gather(task1, task2, return_exceptions=True)

        elapsed = time.monotonic() - t0
        # Must NOT wait 12h — both accounts ran within seconds
        self.assertLess(elapsed, 3.0)
        self.assertIn(bot1.token, voted_tokens)
        self.assertIn(bot2.token, voted_tokens)

        row1 = ht.get_topgg_vote("1001", db_path=self.db_path)
        row2 = ht.get_topgg_vote("1002", db_path=self.db_path)
        self.assertIsNotNone(row1)
        self.assertIsNotNone(row2)
        self.assertEqual(row1["total_votes"], 0)
        self.assertEqual(row2["total_votes"], 1)
        self.assertGreater(row1["next_vote_at"], time.time() + 11.5 * 3600)
        self.assertGreater(row2["next_vote_at"], time.time() + 11.5 * 3600)

    async def test_ready_gate_waits_for_user_id_before_querying_db(self):
        bot = _make_fake_bot(uid="1003", name="DelayedBot")
        bot._connection.user = None
        bot.user_id = None
        bot.neura_ready = False

        ready_event = asyncio.Event()
        bot._ready = ready_event
        bot.wait_until_ready = ready_event.wait

        cog = AutoVote(bot, db_path=self.db_path)
        wait_task = asyncio.create_task(cog._wait_for_bot_ready())
        await asyncio.sleep(0.05)
        self.assertFalse(wait_task.done())

        # Now mark ready and populate user_id
        bot.user_id = "1003"
        bot.neura_ready = True
        ready_event.set()
        self.assertTrue(await asyncio.wait_for(wait_task, timeout=2.0))

    def test_sparse_per_account_override_preserves_global_auto_vote_enabled(self):
        global_cfg = get_default_settings()
        global_cfg["auto_vote"]["enabled"] = True

        # Sparse override touching only commands.hunt must NOT be treated as legacy or disable auto_vote
        sparse_override = {"commands": {"hunt": {"enabled": False}}}
        self.assertFalse(is_legacy_config(sparse_override))
        compacted = migrate_and_compact_account_override(global_cfg, sparse_override)
        effective = build_effective_config(global_cfg, compacted)
        self.assertTrue(effective["auto_vote"]["enabled"])
        self.assertFalse(effective["commands"]["hunt"]["enabled"])

        # Also verify commands.auto_vote.enabled is honored by AutoVote._get_cfg()
        bot = _make_fake_bot(uid="1004", name="CmdAutoVoteBot")
        bot.config = get_default_settings()
        bot.config["auto_vote"]["enabled"] = False
        bot.config["commands"]["auto_vote"] = {"enabled": True}
        cog = AutoVote(bot, db_path=self.db_path)
        self.assertTrue(cog._get_cfg()["enabled"])


if __name__ == "__main__":
    unittest.main()
