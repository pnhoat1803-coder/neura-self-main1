"""
Comprehensive test suite for the Neura-Self Webhook Overhaul (1 mandatory + 6 toggleable events).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import core.state as state
from cogs.auto_vote import AutoVote
from cogs.boss import Boss
from cogs.channelswitch import ChannelSwitch
from cogs.huntbot import HuntBot
from cogs.response_handler import ResponseHandler
from cogs.security import Security
from core.bot import NeuraBot
from core.defaults import get_default_settings
from modules.topgg_client import TopGGVoteResult
from modules.webhook_manager import (
    WEBHOOK_AVATAR_URL,
    WEBHOOK_CRIMSON_COLOR,
    WEBHOOK_USERNAME,
    emit_system_startup_webhook,
)
from utils import history_tracker as ht

_RAW_PLACEHOLDER_RE = re.compile(r"\{[a-zA-Z0-9_]+\}")


def _make_real_bot(uid: str = "9001", name: str = "NeuraTester") -> NeuraBot:
    bot = NeuraBot(token=f"tok.{uid}.fake", channels=[555123], account_name=name)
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
    bot.identifiers = [name.lower(), f"<@{uid}>", f"<@!{uid}>"]
    bot.is_ready = True
    bot.active = True
    bot.config = get_default_settings()
    bot.config["webhook"]["url"] = "https://discord.com/api/webhooks/123456/fake_token"
    bot.log = MagicMock()
    return bot


def _make_owo_msg(
    *,
    msg_id: int = 1,
    channel_id: int = 555123,
    content: str = "",
    embeds: list | None = None,
    attachments: list | None = None,
    guild: object | None = None,
):
    msg = MagicMock()
    msg.id = msg_id
    msg.author = SimpleNamespace(id=408785106942164992, name="OwO")
    msg.channel = SimpleNamespace(id=channel_id)
    msg.guild = guild
    msg.content = content
    msg.embeds = embeds or []
    msg.attachments = attachments or []
    msg.components = []
    msg._raw_components = None
    return msg


class TestNeuraSelfWebhookOverhaul(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from modules.webhook_manager import rate_limiter

        self._orig_rate = rate_limiter.rate_per_second
        rate_limiter.set_rate(200.0)

    def tearDown(self):
        from modules.webhook_manager import rate_limiter

        rate_limiter.set_rate(self._orig_rate)

    def test_templates_and_global_settings_match_canonical_7_event_design(self):
        template_path = os.path.join(state.CONFIG_DIR, "webhook_templates.json")
        with open(template_path, "r", encoding="utf-8") as f:
            templates = json.load(f)["templates"]

        expected_ids = {"system_startup", "rare_pet", "captcha", "daily", "boss", "rare_boxes", "vote"}
        self.assertEqual(set(templates.keys()), expected_ids)
        for tid, tpl in templates.items():
            self.assertEqual(tpl["color"], "#DC2626", f"{tid} must use Crimson Red #DC2626")
            self.assertIn("Neura-Self", tpl["footer"])

        settings_path = os.path.join(state.CONFIG_DIR, "global_settings.json")
        with open(settings_path, "r", encoding="utf-8") as f:
            gcfg = json.load(f)
        self.assertIn("webhook", gcfg)
        self.assertNotIn("webhook_url", gcfg.get("security", {}))
        self.assertNotIn("streams", gcfg["webhook"])
        self.assertEqual(gcfg["webhook"]["username"], WEBHOOK_USERNAME)
        self.assertEqual(gcfg["webhook"]["avatar_url"], WEBHOOK_AVATAR_URL)

    async def test_identity_color_and_independent_6_event_gating(self):
        bot = _make_real_bot()
        captured: list[tuple[dict, bytes | None]] = []

        async def _fake_enqueue(payload, **kwargs):
            captured.append((payload, kwargs.get("image_bytes")))
            return True

        bot.webhook_manager = MagicMock()
        bot.webhook_manager.enqueue = AsyncMock(side_effect=_fake_enqueue)

        # Turn off all 6 optional events -> system_startup MUST still fire (mandatory)
        for ev in bot.config["webhook"]["events"]:
            bot.config["webhook"]["events"][ev] = False

        await emit_system_startup_webhook([bot], bot.config)
        self.assertEqual(len(captured), 1)
        startup_payload, _ = captured[0]
        self.assertEqual(startup_payload["username"], WEBHOOK_USERNAME)
        self.assertEqual(startup_payload["avatar_url"], WEBHOOK_AVATAR_URL)
        self.assertEqual(startup_payload["embeds"][0]["color"], WEBHOOK_CRIMSON_COLOR)
        self.assertIn("`1` tài khoản", startup_payload["embeds"][0]["description"])
        self.assertIn("NeuraTester", startup_payload["embeds"][0]["description"])
        self.assertEqual(_RAW_PLACEHOLDER_RE.findall(json.dumps(startup_payload)), [])

        # Each of the 6 events is gated independently when False, and fires when True
        for ev_id in ("rare_pet", "captcha", "daily", "boss", "rare_boxes", "vote"):
            captured.clear()
            bot.config["webhook"]["events"][ev_id] = False
            await bot.send_webhook(ev_id)
            self.assertEqual(len(captured), 0, f"{ev_id} should be gated when False")

            bot.config["webhook"]["events"][ev_id] = True
            await bot.send_webhook(ev_id)
            self.assertEqual(len(captured), 1, f"{ev_id} should fire when True")
            payload = captured[0][0]
            self.assertEqual(payload["username"], WEBHOOK_USERNAME)
            self.assertEqual(payload["avatar_url"], WEBHOOK_AVATAR_URL)
            self.assertEqual(payload["embeds"][0]["color"], WEBHOOK_CRIMSON_COLOR)
            self.assertEqual(_RAW_PLACEHOLDER_RE.findall(json.dumps(payload)), [])

        # Legacy events are completely purged / ignored
        for legacy_ev in (
            "on_channel_switch",
            "giveaway_joined",
            "huntbot_ready",
            "quest_completed",
            "on_captcha_solve",
            "on_captcha_solve_fail",
            "on_captcha_ban",
            "on_account_stopped",
            "on_command_send",
        ):
            captured.clear()
            await bot.send_webhook(legacy_ev)
            self.assertEqual(len(captured), 0, f"Legacy event {legacy_ev} must not fire")

    async def test_rare_pet_ranks_filtering_emojis_thumbnail_and_inv_rejection(self):
        bot = _make_real_bot(uid="9002", name="PetHunter")
        captured: list[dict] = []

        async def _fake_enqueue(payload, **kwargs):
            captured.append(payload)
            return True

        bot.webhook_manager = MagicMock()
        bot.webhook_manager.enqueue = AsyncMock(side_effect=_fake_enqueue)
        cog = ResponseHandler(bot)

        # 1. Verify all 6 rare ranks (S, L, F, H, d, B)
        cases = [
            (10, "PetHunter spent 5 cowoncy and caught a <:special:111> **Phoenix**!", "S", "🌟", "Phoenix"),
            (11, "PetHunter spent 5 cowoncy and caught a <:legendary:222> **Dragon**!", "L", "🐉", "Dragon"),
            (12, "PetHunter spent 5 cowoncy and caught a <:fabled:333> **Griffin**!", "F", "🔥", "Griffin"),
            (13, "PetHunter spent 5 cowoncy and caught a <:hidden:444> **Shadow**!", "H", "👁️", "Shadow"),
            (14, "PetHunter spent 5 cowoncy and caught a <:distorted:555> **Glitch**!", "d", "🌀", "Glitch"),
            (15, "PetHunter spent 5 cowoncy and caught a <:botrank:666> **Mecha**!", "B", "🤖", "Mecha"),
        ]
        for msg_id, content, exp_code, exp_emoji, exp_name in cases:
            captured.clear()
            thumb = SimpleNamespace(url="https://cdn.discordapp.com/emojis/999.png")
            em = SimpleNamespace(thumbnail=thumb, image=None, title=None, description=None, author=None, fields=[], footer=None)
            msg = _make_owo_msg(msg_id=msg_id, content=content, embeds=[em])
            await cog._detect_rare_pet_webhook(content, msg)
            self.assertEqual(len(captured), 1, f"Failed for rank {exp_code}")
            embed = captured[0]["embeds"][0]
            self.assertIn(f"[{exp_code}]", embed["title"])
            self.assertIn(exp_emoji, embed["title"])
            self.assertIn(exp_name, embed["description"])
            self.assertEqual(embed["thumbnail"]["url"], "https://cdn.discordapp.com/emojis/999.png")

        # 2. pet_ranks filtering (including uppercase "D" normalized to "d")
        bot.config["webhook"]["pet_ranks"] = ["D"]
        captured.clear()
        await cog._detect_rare_pet_webhook(
            "PetHunter spent 5 cowoncy and caught a <:legendary:222> **Dragon**!",
            _make_owo_msg(msg_id=16, content="PetHunter spent 5 cowoncy and caught a <:legendary:222> **Dragon**!"),
        )
        self.assertEqual(len(captured), 0, "Legendary should be filtered out when pet_ranks=['D']")

        await cog._detect_rare_pet_webhook(
            "PetHunter spent 5 cowoncy and caught a <:distorted:555> **Glitch**!",
            _make_owo_msg(msg_id=17, content="PetHunter spent 5 cowoncy and caught a <:distorted:555> **Glitch**!"),
        )
        self.assertEqual(len(captured), 1, "Distorted should match normalized 'D' -> 'd'")

        # 3. 4-layer owo inv & owo zoo rejection
        bot.config["webhook"]["pet_ranks"] = ["S", "L", "F", "H", "d", "B"]
        captured.clear()
        inv_msg = _make_owo_msg(
            msg_id=18,
            content="PetHunter's inventory | **Inventory** | Hgem1 Lgem3 Blank | <:legendary:222> Dragon",
        )
        await cog._detect_rare_pet_webhook(inv_msg.content, inv_msg)
        self.assertEqual(len(captured), 0, "owo inv must NEVER trigger rare_pet")

    async def test_captcha_ping_and_image_attachment(self):
        bot = _make_real_bot(uid="9003", name="CapTester")
        bot.config["webhook"]["ping_user_id"] = "777888999000111222"
        captured: list[tuple[dict, bytes | None]] = []

        async def _fake_enqueue(payload, **kwargs):
            captured.append((payload, kwargs.get("image_bytes")))
            return True

        bot.webhook_manager = MagicMock()
        bot.webhook_manager.enqueue = AsyncMock(side_effect=_fake_enqueue)

        # ping_on_captcha = False -> no ping
        bot.config["webhook"]["ping_on_captcha"] = False
        await bot.send_webhook(
            "captcha",
            captcha_type="Image Captcha",
            action_detail="Đang giải Image Captcha",
            image_bytes=b"\x89PNG\r\n\x1a\nfakepng",
        )
        self.assertEqual(len(captured), 1)
        payload, img_bytes = captured[0]
        self.assertEqual(payload["content"], "")
        self.assertEqual(payload["embeds"][0]["image"]["url"], "attachment://captcha.png")
        self.assertEqual(img_bytes, b"\x89PNG\r\n\x1a\nfakepng")

        # ping_on_captcha = True -> includes <@ping_user_id>, web hCaptcha omits attachment
        captured.clear()
        bot.config["webhook"]["ping_on_captcha"] = True
        await bot.send_webhook(
            "captcha",
            captcha_type="Web hCaptcha",
            action_detail="[Mở liên kết xác minh](https://owobot.com/captcha)",
        )
        self.assertEqual(len(captured), 1)
        payload2, img_bytes2 = captured[0]
        self.assertEqual(payload2["content"], "<@777888999000111222>")
        self.assertNotIn("image", payload2["embeds"][0])
        self.assertIsNone(img_bytes2)

        # Security cog does NOT emit on_captcha_solve or on_captcha_ban
        bot.send_webhook = AsyncMock()
        sec = Security(bot)
        await sec._send_rich_webhook("verified", title="Verified", legacy_message="ok")
        await sec._send_rich_webhook("ban", title="Ban", legacy_message="banned")
        bot.send_webhook.assert_not_awaited()

    async def test_rare_boxes_classification_and_inv_exclusion(self):
        bot = _make_real_bot(uid="9004", name="BoxHunter")
        captured: list[dict] = []

        async def _fake_enqueue(payload, **kwargs):
            captured.append(payload)
            return True

        bot.webhook_manager = MagicMock()
        bot.webhook_manager.enqueue = AsyncMock(side_effect=_fake_enqueue)
        cog = ResponseHandler(bot)

        box_cases = [
            (20, "BoxHunter found a Fabled Lootbox!", "💎", "Fabled Lootbox"),
            (21, "BoxHunter received a Boss Crate from boss!", "👑", "Boss Crate"),
            (22, "BoxHunter found a Weapon Crate!", "🧰", "Crate"),
            (23, "BoxHunter completed quest and earned a Lootbox reward!", "🎁", "Lootbox"),
        ]
        for mid, txt, exp_emoji, exp_name in box_cases:
            captured.clear()
            await cog._detect_rare_boxes_webhook(txt, _make_owo_msg(msg_id=mid, content=txt))
            self.assertEqual(len(captured), 1, f"Failed for {exp_name}")
            embed = captured[0]["embeds"][0]
            self.assertIn(exp_emoji, embed["title"])
            self.assertIn(exp_name, embed["description"])

        # Strict exclusion: owo inv and box opening must NOT trigger rare_boxes
        for ignored_id, ignored_txt in [
            (24, "BoxHunter's inventory | 1x Fabled Lootbox | 2x Boss Crate | 3x Lootbox"),
            (25, "BoxHunter, you opened a Lootbox and found 500 cowoncy!"),
        ]:
            captured.clear()
            await cog._detect_rare_boxes_webhook(ignored_txt, _make_owo_msg(msg_id=ignored_id, content=ignored_txt))
            self.assertEqual(len(captured), 0, f"Must ignore: {ignored_txt}")

    async def test_boss_only_fires_on_confirmed_join(self):
        bot = _make_real_bot(uid="9005", name="BossHunter")
        bot.send_webhook = AsyncMock()
        bot.paused = False
        bot.interactions = MagicMock()

        with tempfile.TemporaryDirectory() as tmpdir:
            cog = Boss(bot)
            cog.state_file = os.path.join(tmpdir, "boss_state.json")

            raw_msg = {
                "t": "MESSAGE_CREATE",
                "d": {
                    "id": "111222333",
                    "channel_id": "555123",
                    "guild_id": "444555",
                    "author": {"id": bot.owo_bot_id},
                    "content": "A Guild Boss appears!",
                    "components": [
                        {
                            "type": 1,
                            "components": [
                                {"type": 2, "style": 1, "label": "Fight", "custom_id": "guildboss_fight"}
                            ],
                        }
                    ],
                },
            }

            # HTTP 400 failure -> must NOT fire boss webhook
            bot.interactions.click_button_raw = AsyncMock(return_value=(False, 400, 50035, {}))
            with patch("cogs.boss.asyncio.sleep", new=AsyncMock()):
                await cog.on_socket_raw_receive(json.dumps(raw_msg))
            bot.send_webhook.assert_not_awaited()

            # Fresh message with confirmed join -> fires boss webhook
            raw_msg["d"]["id"] = "111222444"
            bot.interactions.click_button_raw = AsyncMock(return_value=(True, 204, None, {}))
            with patch("cogs.boss.asyncio.sleep", new=AsyncMock()):
                await cog.on_socket_raw_receive(json.dumps(raw_msg))
            bot.send_webhook.assert_awaited_once()
            self.assertEqual(bot.send_webhook.call_args.args[0], "boss")

            # No boss tickets rejection -> sets cooldown and must NOT fire boss webhook
            bot.send_webhook.reset_mock()
            no_ticket_msg = {
                "t": "MESSAGE_CREATE",
                "d": {
                    "id": "111222555",
                    "channel_id": "555123",
                    "guild_id": "444555",
                    "author": {"id": bot.owo_bot_id},
                    "mentions": [{"id": "9005"}],
                    "content": "<@9005> You don't have any boss tickets!",
                    "components": [],
                },
            }
            await cog.on_socket_raw_receive(json.dumps(no_ticket_msg))
            raw_msg["d"]["id"] = "111222666"
            with patch("cogs.boss.asyncio.sleep", new=AsyncMock()):
                await cog.on_socket_raw_receive(json.dumps(raw_msg))
            bot.send_webhook.assert_not_awaited()

    async def test_vote_webhook_includes_cumulative_count_and_timestamp(self):
        bot = _make_real_bot(uid="9006", name="VoteTester")
        captured: list[dict] = []

        async def _fake_enqueue(payload, **kwargs):
            captured.append(payload)
            return True

        bot.webhook_manager = MagicMock()
        bot.webhook_manager.enqueue = AsyncMock(side_effect=_fake_enqueue)

        class _FakeVoteClient:
            def __init__(self, token, proxy=None, bot_config=None):
                pass

            async def open(self):
                pass

            async def close(self):
                pass

            def get_session_token(self):
                return "tok"

            def export_cookies(self):
                return {}

            async def vote(self, cached_cookies=None):
                return TopGGVoteResult(success=True, new_vote_count=100)

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "vote.db")
            ht.init_db(db_path=db_path)
            cog = AutoVote(bot, db_path=db_path, client_cls=_FakeVoteClient)
            await cog._vote_once({"cooldown_hours": [12, 12], "jitter_seconds": [0, 0]})

            self.assertEqual(len(captured), 1)
            embed = captured[0]["embeds"][0]
            self.assertEqual(embed["title"], "🗳️ Đã Vote Thành Công")
            self.assertIn("`#1`", embed["description"])
            self.assertIn("<t:", embed["description"])
            self.assertEqual(_RAW_PLACEHOLDER_RE.findall(json.dumps(captured[0])), [])

            row = ht.get_topgg_vote("9006", db_path=db_path)
            self.assertEqual(row["vote_count"], 1)

    async def test_daily_claim_dedup_and_cooldown_ignore(self):
        bot = _make_real_bot(uid="9008", name="DailyTester")
        captured: list[dict] = []

        async def _fake_enqueue(payload, **kwargs):
            captured.append(payload)
            return True

        bot.webhook_manager = MagicMock()
        bot.webhook_manager.enqueue = AsyncMock(side_effect=_fake_enqueue)
        cog = ResponseHandler(bot)

        # Cooldown wait message must NOT trigger daily webhook
        wait_msg = _make_owo_msg(msg_id=40, content="Wait 12h 30m! You already claimed your daily reward.")
        await cog._detect_daily_webhook(wait_msg.content, wait_msg)
        self.assertEqual(len(captured), 0)

        # Successful daily claim fires once and deduplicates repeat edits
        ok_msg = _make_owo_msg(msg_id=41, content="DailyTester collected your daily reward of 2,500 cowoncy!")
        await cog._detect_daily_webhook(ok_msg.content, ok_msg)
        await cog._detect_daily_webhook(ok_msg.content, ok_msg)
        self.assertEqual(len(captured), 1)
        embed = captured[0]["embeds"][0]
        self.assertEqual(embed["title"], "📅 Đã Nhận Daily Thành Công")
        self.assertIn("2,500 Cowoncy", embed["description"])
        self.assertEqual(_RAW_PLACEHOLDER_RE.findall(json.dumps(captured[0])), [])

    async def test_legacy_cogs_do_not_call_send_webhook(self):
        bot = _make_real_bot(uid="9007", name="PurgeTester")
        bot.send_webhook = AsyncMock()
        bot.is_busy = False
        bot.channels = [111, 222]
        bot.channel_id = 111
        bot.cmd_states = {}

        # ChannelSwitch must not emit webhook
        cs = ChannelSwitch(bot)
        cs.trigger_switch()
        bot.send_webhook.assert_not_awaited()

        # HuntBot return must not emit webhook
        hb = HuntBot(bot)
        msg = _make_owo_msg(msg_id=30, channel_id=111, content="Beep boop. I am back with 1000 cowoncy!")
        await hb.on_message(msg)
        bot.send_webhook.assert_not_awaited()

        # stop_account must not emit webhook
        await bot.stop_account("Manual halt")
        bot.send_webhook.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
