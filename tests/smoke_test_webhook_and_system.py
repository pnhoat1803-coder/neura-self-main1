"""
Comprehensive Smoke Test Suite & Runner for Neura-Self (Offline-Safe + Live Config Mode).

Covers:
  1. Webhook Identity ("Neura-Self"), Pinterest Avatar, Crimson Red (#DC2626 / 14427686),
     zero raw placeholders, zero legacy templates, and mandatory `system_startup`.
  2. All 6 independent event toggles (rare_pet, captcha, daily, boss, rare_boxes, vote)
     and their exact trigger/exclusion behaviors.
  3. Core system & dashboard offline smoke checks:
     - py_compile across all .py files in neura-self_DEV (to temp dir)
     - JSON validity across config/*.json (secrets never printed)
     - All cogs import/setup + core subsystem instantiation
     - Flask test_client routes (/login, /api/stats, /api/settings, /api/webhook/test)
       with mocked HTTP POST in offline mode
  4. Optional Live Mode (`--live` or `NEURA_LIVE_SMOKE=1`):
     - Automatically resolves existing webhook URL from `config/global_settings.json`
       (fallback `config/settings.json`) without printing any URL, token, or user ID.
     - Sends UTF-8 payloads through real `NeuraBot.send_webhook()` -> `WebhookManager` -> `WebhookSender`
       across `system_startup` and active event templates with gentle rate-limit pacing.

Usage:
  Offline pytest : python -B -m pytest tests/smoke_test_webhook_and_system.py -q
  Offline CLI    : python -B tests/smoke_test_webhook_and_system.py
  Live CLI       : python -B tests/smoke_test_webhook_and_system.py --live
  Live-only CLI  : python -B tests/smoke_test_webhook_and_system.py --live --live-only
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import os
import py_compile
import re
import sys
import tempfile
import time
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

if sys.stdout and getattr(sys.stdout, "encoding", None) != "utf-8":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if sys.stderr and getattr(sys.stderr, "encoding", None) != "utf-8":
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

DEV_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if DEV_ROOT not in sys.path:
    sys.path.insert(0, DEV_ROOT)

import core.state as state
from cogs.auto_open import AutoOpen
from cogs.auto_vote import AutoVote
from cogs.boss import Boss
from cogs.response_handler import ResponseHandler
from cogs.security import Security
from core.bot import NeuraBot
from core.defaults import get_default_settings
from dashboard.app import app as flask_app
from modules.topgg_client import TopGGVoteResult
from modules.webhook_manager import (
    ALL_WEBHOOK_EVENTS,
    RARE_BOX_EMOJIS,
    RARE_PET_RANKS,
    RARE_PET_RANK_META,
    WEBHOOK_AVATAR_URL,
    WEBHOOK_CRIMSON_COLOR,
    WEBHOOK_EVENT_IDS,
    WEBHOOK_USERNAME,
    WebhookManager,
    WebhookSender,
    emit_system_startup_webhook,
    is_valid_webhook_url,
    normalize_pet_ranks,
    resolve_webhook_config,
    shutdown_shared_webhook_senders,
)
from utils import history_tracker as ht

_RAW_PLACEHOLDER_RE = re.compile(r"\{[a-zA-Z0-9_]+\}")
_FAKE_WEBHOOK_URL = "https://discord.com/api/webhooks/000000000000000000/smoke_test_token_redacted"
_DISCORD_WEBHOOK_PREFIXES = (
    "https://discord.com/api/webhooks/",
    "https://discordapp.com/api/webhooks/",
)
# Valid 1x1 Crimson Red PNG for offline-safe/live captcha attachment tests
_TINY_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _is_live_mode() -> bool:
    return (
        os.environ.get("NEURA_LIVE_SMOKE") == "1"
        or os.environ.get("NEURA_SMOKE_LIVE_WEBHOOK") == "1"
    )


def _is_valid_discord_webhook(url: str) -> bool:
    return bool(url) and is_valid_webhook_url(url) and url.startswith(_DISCORD_WEBHOOK_PREFIXES)


def resolve_live_webhook_from_config(config_dir: str | None = None) -> tuple[str, dict, str]:
    """Resolve existing configured Discord webhook URL from global_settings.json or settings.json.

    Never returns or logs unmasked secrets in error strings.
    """
    cfg_dir = config_dir or os.path.join(DEV_ROOT, "config")
    for filename in ("global_settings.json", "settings.json"):
        path = os.path.join(cfg_dir, filename)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw_cfg = json.load(f)
        except Exception:
            continue
        if not isinstance(raw_cfg, dict):
            continue
        wh_cfg = resolve_webhook_config(raw_cfg)
        candidate = str(wh_cfg.get("url") or "").strip()
        if _is_valid_discord_webhook(candidate):
            return candidate, wh_cfg, filename
    return "", {}, ""


def _make_smoke_bot(uid: str = "100000000000000001", name: str = "SmokeAcc") -> NeuraBot:
    bot = NeuraBot(token=f"smoke.{uid}.fake_token", channels=[555000111], account_name=name)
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
    bot.paused = False
    bot._pause_owners = set()
    bot.config = get_default_settings()
    bot.config["webhook"]["url"] = _FAKE_WEBHOOK_URL
    bot.log = MagicMock()
    return bot


def _make_owo_msg(
    *,
    msg_id: int = 1,
    channel_id: int = 555000111,
    content: str = "",
    embeds: list | None = None,
    attachments: list | None = None,
    raw_components: list | None = None,
):
    msg = MagicMock()
    msg.id = msg_id
    msg.author = SimpleNamespace(id=408785106942164992, name="OwO")
    msg.channel = SimpleNamespace(id=channel_id)
    msg.guild = None
    msg.content = content
    msg.embeds = embeds or []
    msg.attachments = attachments or []
    msg.components = []
    msg._raw_components = raw_components
    return msg


class TestWebhookIdentityAndStartupSmoke(unittest.IsolatedAsyncioTestCase):
    """Pillar 1: Identity, Crimson Red theme, template cleanliness, and system_startup."""

    def setUp(self):
        from modules.webhook_manager import rate_limiter

        self._orig_rate = rate_limiter.rate_per_second
        rate_limiter.set_rate(200.0)

    def tearDown(self):
        from modules.webhook_manager import rate_limiter

        rate_limiter.set_rate(self._orig_rate)

    def test_templates_and_defaults_enforce_only_1_plus_6_events(self):
        tpl_path = os.path.join(DEV_ROOT, "config", "webhook_templates.json")
        with open(tpl_path, "r", encoding="utf-8") as f:
            tpl_data = json.load(f)

        templates = tpl_data.get("templates", {})
        self.assertEqual(set(templates.keys()), set(ALL_WEBHOOK_EVENTS))
        self.assertEqual(len(templates), 7)

        for eid, tpl in templates.items():
            self.assertEqual(tpl.get("color"), "#DC2626", f"{eid} color mismatch")
            self.assertIn("Neura-Self", tpl.get("footer", ""), f"{eid} footer mismatch")

        defaults = get_default_settings()
        wh = defaults["webhook"]
        self.assertEqual(wh["username"], "Neura-Self")
        self.assertEqual(
            wh["avatar_url"],
            "https://i.pinimg.com/736x/83/8c/82/838c82f5f0020a98490053c34a6548f4.jpg",
        )
        self.assertEqual(wh["pet_ranks"], ["S", "L", "F", "H", "d", "B"])
        self.assertEqual(set(wh["events"].keys()), set(WEBHOOK_EVENT_IDS))

    async def test_system_startup_mandatory_and_all_payloads_enforce_identity_and_color(self):
        bot1 = _make_smoke_bot(uid="100000000000000011", name="AlphaNode")
        bot2 = _make_smoke_bot(uid="100000000000000012", name="BetaNode")
        captured: list[dict] = []

        async def _fake_enqueue(payload, **kwargs):
            captured.append(payload)
            return True

        bot1.webhook_manager = MagicMock()
        bot1.webhook_manager.enqueue = AsyncMock(side_effect=_fake_enqueue)

        for eid in WEBHOOK_EVENT_IDS:
            bot1.config["webhook"]["events"][eid] = False

        ok = await emit_system_startup_webhook([bot1, bot2], bot1.config)
        self.assertTrue(ok)
        self.assertEqual(len(captured), 1)
        p = captured[0]
        self.assertEqual(p["username"], WEBHOOK_USERNAME)
        self.assertEqual(p["avatar_url"], WEBHOOK_AVATAR_URL)
        self.assertEqual(p["embeds"][0]["color"], 14427686)
        self.assertEqual(p["embeds"][0]["color"], WEBHOOK_CRIMSON_COLOR)
        desc = p["embeds"][0]["description"]
        self.assertIn("`2` tài khoản", desc)
        self.assertIn("AlphaNode, BetaNode", desc)
        self.assertIn("<t:", desc)
        self.assertEqual(_RAW_PLACEHOLDER_RE.findall(json.dumps(p)), [])


class TestSixWebhookEventsSmoke(unittest.IsolatedAsyncioTestCase):
    """Pillar 2: Independent toggles and exact behaviors for all 6 events."""

    def setUp(self):
        from modules.webhook_manager import rate_limiter

        self._orig_rate = rate_limiter.rate_per_second
        rate_limiter.set_rate(200.0)

    def tearDown(self):
        from modules.webhook_manager import rate_limiter

        rate_limiter.set_rate(self._orig_rate)

    async def test_independent_toggles_gate_each_of_6_events(self):
        bot = _make_smoke_bot()
        captured: list[dict] = []

        async def _fake_enqueue(payload, **kwargs):
            captured.append(payload)
            return True

        bot.webhook_manager = MagicMock()
        bot.webhook_manager.enqueue = AsyncMock(side_effect=_fake_enqueue)

        for target_ev in WEBHOOK_EVENT_IDS:
            for ev in WEBHOOK_EVENT_IDS:
                bot.config["webhook"]["events"][ev] = ev != target_ev

            captured.clear()
            await bot.send_webhook(target_ev)
            self.assertEqual(len(captured), 0, f"{target_ev} must be suppressed when False")

            other_ev = next(e for e in WEBHOOK_EVENT_IDS if e != target_ev)
            await bot.send_webhook(other_ev)
            self.assertEqual(len(captured), 1, f"{other_ev} must remain unaffected")
            self.assertEqual(captured[0]["username"], WEBHOOK_USERNAME)
            self.assertEqual(captured[0]["avatar_url"], WEBHOOK_AVATAR_URL)
            self.assertEqual(captured[0]["embeds"][0]["color"], WEBHOOK_CRIMSON_COLOR)
            self.assertEqual(_RAW_PLACEHOLDER_RE.findall(json.dumps(captured[0])), [])

    async def test_rare_pet_ranks_select_all_normalization_emojis_and_inv_guard(self):
        self.assertEqual(normalize_pet_ranks(["s", "l", "f", "h", "D", "b"]), ["S", "L", "F", "H", "d", "B"])

        bot = _make_smoke_bot(uid="100000000000000021", name="PetSmoke")
        captured: list[dict] = []

        async def _fake_enqueue(payload, **kwargs):
            captured.append(payload)
            return True

        bot.webhook_manager = MagicMock()
        bot.webhook_manager.enqueue = AsyncMock(side_effect=_fake_enqueue)
        cog = ResponseHandler(bot)

        bot.config["webhook"]["pet_ranks"] = list(RARE_PET_RANKS)
        samples = [
            (101, "PetSmoke spent 5 cowoncy and caught a <:special:1> **Phoenix**!", "S"),
            (102, "PetSmoke spent 5 cowoncy and caught a <:legendary:2> **Dragon**!", "L"),
            (103, "PetSmoke spent 5 cowoncy and caught a <:fabled:3> **Griffin**!", "F"),
            (104, "PetSmoke spent 5 cowoncy and caught a <:hidden:4> **Phantom**!", "H"),
            (105, "PetSmoke spent 5 cowoncy and caught a <:distorted:5> **Glitch**!", "d"),
            (106, "PetSmoke spent 5 cowoncy and caught a <:botrank:6> **Mecha**!", "B"),
        ]
        for mid, txt, rank_code in samples:
            captured.clear()
            await cog._detect_rare_pet_webhook(txt, _make_owo_msg(msg_id=mid, content=txt))
            self.assertEqual(len(captured), 1)
            emoji, label = RARE_PET_RANK_META[rank_code]
            emb = captured[0]["embeds"][0]
            self.assertIn(emoji, emb["title"])
            self.assertIn(f"[{rank_code}]", emb["title"])
            self.assertIn(f"Dòng {rank_code} - {label}", emb["description"])

        bot.config["webhook"]["pet_ranks"] = ["D"]
        captured.clear()
        await cog._detect_rare_pet_webhook(
            "PetSmoke spent 5 cowoncy and caught a <:fabled:3> **Griffin**!",
            _make_owo_msg(msg_id=107, content="PetSmoke spent 5 cowoncy and caught a <:fabled:3> **Griffin**!"),
        )
        self.assertEqual(len(captured), 0)
        await cog._detect_rare_pet_webhook(
            "PetSmoke spent 5 cowoncy and caught a <:distorted:5> **Glitch**!",
            _make_owo_msg(msg_id=108, content="PetSmoke spent 5 cowoncy and caught a <:distorted:5> **Glitch**!"),
        )
        self.assertEqual(len(captured), 1)

        bot.config["webhook"]["pet_ranks"] = list(RARE_PET_RANKS)
        captured.clear()
        inv_msg = _make_owo_msg(
            msg_id=109,
            content="PetSmoke's inventory | **Inventory** | Hgem2 Lgem4 Blank | <:special:1> Phoenix",
        )
        await cog._detect_rare_pet_webhook(inv_msg.content, inv_msg)
        self.assertEqual(len(captured), 0)

    async def test_captcha_ping_attachment_and_web_link(self):
        bot = _make_smoke_bot(uid="100000000000000031", name="CapSmoke")
        bot.config["webhook"]["ping_user_id"] = "123456789012345678"
        captured: list[tuple[dict, bytes | None, str]] = []

        async def _fake_enqueue(payload, **kwargs):
            captured.append((payload, kwargs.get("image_bytes"), kwargs.get("filename", "")))
            return True

        bot.webhook_manager = MagicMock()
        bot.webhook_manager.enqueue = AsyncMock(side_effect=_fake_enqueue)

        bot.config["webhook"]["ping_on_captcha"] = False
        sec = Security(bot)
        await sec._send_rich_webhook(
            "image",
            title="IMG",
            legacy_message="msg",
            status="Solving...",
            letter_count=5,
            image_bytes=_TINY_PNG_BYTES,
        )
        self.assertEqual(len(captured), 1)
        p1, img1, fn1 = captured[0]
        self.assertEqual(p1["content"], "")
        self.assertEqual(p1["embeds"][0]["image"]["url"], "attachment://captcha.png")
        self.assertEqual(img1, _TINY_PNG_BYTES)
        self.assertEqual(fn1, "captcha.png")

        captured.clear()
        bot.config["webhook"]["ping_on_captcha"] = True
        await sec._send_rich_webhook(
            "hcaptcha",
            title="WEB",
            legacy_message="msg",
            captcha_url="https://owobot.com/captcha?smoke=1",
        )
        self.assertEqual(len(captured), 1)
        p2, img2, _ = captured[0]
        self.assertEqual(p2["content"], "<@123456789012345678>")
        self.assertIn("https://owobot.com/captcha?smoke=1", p2["embeds"][0]["description"])
        self.assertNotIn("image", p2["embeds"][0])
        self.assertIsNone(img2)

    async def test_daily_and_boss_behaviors(self):
        bot = _make_smoke_bot(uid="100000000000000041", name="DailyBossSmoke")
        captured: list[dict] = []

        async def _fake_enqueue(payload, **kwargs):
            captured.append(payload)
            return True

        bot.webhook_manager = MagicMock()
        bot.webhook_manager.enqueue = AsyncMock(side_effect=_fake_enqueue)
        rh = ResponseHandler(bot)

        await rh._detect_daily_webhook(
            "Wait 10h! You already claimed your daily reward.",
            _make_owo_msg(msg_id=201, content="Wait 10h! You already claimed your daily reward."),
        )
        self.assertEqual(len(captured), 0)

        claim_txt = "DailyBossSmoke collected your daily reward of 3,200 cowoncy!"
        await rh._detect_daily_webhook(claim_txt, _make_owo_msg(msg_id=202, content=claim_txt))
        await rh._detect_daily_webhook(claim_txt, _make_owo_msg(msg_id=202, content=claim_txt))
        self.assertEqual(len(captured), 1)
        self.assertIn("DailyBossSmoke", captured[0]["embeds"][0]["description"])
        self.assertIn("3,200 Cowoncy", captured[0]["embeds"][0]["description"])

        captured.clear()
        with tempfile.TemporaryDirectory() as tmpdir:
            boss_cog = Boss(bot)
            boss_cog.state_file = os.path.join(tmpdir, "boss_state.json")
            bot.interactions = MagicMock()
            raw_boss = {
                "t": "MESSAGE_CREATE",
                "d": {
                    "id": "90001",
                    "channel_id": "555000111",
                    "guild_id": "777888",
                    "author": {"id": bot.owo_bot_id},
                    "content": "A Guild Boss appears!",
                    "components": [
                        {
                            "type": 1,
                            "components": [{"type": 2, "style": 1, "label": "Fight", "custom_id": "guildboss_fight"}],
                        }
                    ],
                },
            }

            bot.interactions.click_button_raw = AsyncMock(return_value=(False, 400, 50035, {}))
            with patch("cogs.boss.asyncio.sleep", new=AsyncMock()):
                await boss_cog.on_socket_raw_receive(json.dumps(raw_boss))
            self.assertEqual(len(captured), 0)

            raw_boss["d"]["id"] = "90002"
            bot.interactions.click_button_raw = AsyncMock(return_value=(True, 204, None, {}))
            with patch("cogs.boss.asyncio.sleep", new=AsyncMock()):
                await boss_cog.on_socket_raw_receive(json.dumps(raw_boss))
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0]["embeds"][0]["title"], "⚔️ Đã Nhận Đánh Boss")

            captured.clear()
            no_tkt = {
                "t": "MESSAGE_CREATE",
                "d": {
                    "id": "90003",
                    "channel_id": "555000111",
                    "guild_id": "777888",
                    "author": {"id": bot.owo_bot_id},
                    "mentions": [{"id": bot.user_id}],
                    "content": f"<@{bot.user_id}> You don't have any boss tickets!",
                    "components": [],
                },
            }
            await boss_cog.on_socket_raw_receive(json.dumps(no_tkt))
            raw_boss["d"]["id"] = "90004"
            with patch("cogs.boss.asyncio.sleep", new=AsyncMock()):
                await boss_cog.on_socket_raw_receive(json.dumps(raw_boss))
            self.assertEqual(len(captured), 0)

    async def test_rare_boxes_drops_and_inv_auto_open_exclusion(self):
        bot = _make_smoke_bot(uid="100000000000000051", name="BoxSmoke")
        captured: list[dict] = []

        async def _fake_enqueue(payload, **kwargs):
            captured.append(payload)
            return True

        bot.webhook_manager = MagicMock()
        bot.webhook_manager.enqueue = AsyncMock(side_effect=_fake_enqueue)
        rh = ResponseHandler(bot)

        expected = [
            (301, "BoxSmoke found a Fabled Lootbox during hunt!", "Fabled Lootbox", RARE_BOX_EMOJIS["Fabled Lootbox"]),
            (302, "BoxSmoke received a Boss Crate from guild boss!", "Boss Crate", RARE_BOX_EMOJIS["Boss Crate"]),
            (303, "BoxSmoke found a Weapon Crate!", "Crate", RARE_BOX_EMOJIS["Crate"]),
            (304, "BoxSmoke completed quest and earned a Lootbox reward!", "Lootbox", RARE_BOX_EMOJIS["Lootbox"]),
        ]
        for mid, txt, item_name, emoji in expected:
            captured.clear()
            await rh._detect_rare_boxes_webhook(txt, _make_owo_msg(msg_id=mid, content=txt))
            self.assertEqual(len(captured), 1)
            emb = captured[0]["embeds"][0]
            self.assertIn(emoji, emb["title"])
            self.assertIn(item_name, emb["description"])

        for mid, bad_txt in [
            (305, "BoxSmoke's inventory | 2x Fabled Lootbox | 1x Boss Crate | 4x Crate | 5x Lootbox"),
            (306, "BoxSmoke, you opened a Lootbox and received 500 cowoncy!"),
            (307, "BoxSmoke, you opened a Weapon Crate and found a Spear!"),
        ]:
            captured.clear()
            await rh._detect_rare_boxes_webhook(bad_txt, _make_owo_msg(msg_id=mid, content=bad_txt))
            self.assertEqual(len(captured), 0, f"Must exclude: {bad_txt}")

        bot.send_webhook = AsyncMock()
        bot.neura_enqueue = AsyncMock()
        bot.config["commands"]["open"] = {
            "enabled": True,
            "crate": {"enabled": True, "type": "all"},
            "lootbox": {"enabled": True, "type": "all"},
        }
        ao = AutoOpen(bot)
        with patch("cogs.auto_open.asyncio.sleep", new=AsyncMock()):
            await ao.on_message(_make_owo_msg(msg_id=308, content="BoxSmoke received a lootbox!"))
        bot.send_webhook.assert_not_awaited()

    async def test_vote_webhook_cumulative_count_and_timestamp(self):
        bot = _make_smoke_bot(uid="100000000000000061", name="VoteSmoke")
        captured: list[dict] = []

        async def _fake_enqueue(payload, **kwargs):
            captured.append(payload)
            return True

        bot.webhook_manager = MagicMock()
        bot.webhook_manager.enqueue = AsyncMock(side_effect=_fake_enqueue)

        class _MockVoteClient:
            def __init__(self, *a, **k):
                pass

            async def open(self):
                pass

            async def close(self):
                pass

            def get_session_token(self):
                return "smoke_sess"

            def export_cookies(self):
                return {}

            async def vote(self, cached_cookies=None):
                return TopGGVoteResult(success=True, new_vote_count=42)

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "smoke_votes.db")
            ht.init_db(db_path=db_path)
            cog = AutoVote(bot, db_path=db_path, client_cls=_MockVoteClient)

            await cog._vote_once({"cooldown_hours": [12, 12], "jitter_seconds": [0, 0]})
            self.assertEqual(len(captured), 1)
            emb = captured[0]["embeds"][0]
            self.assertIn("VoteSmoke", emb["description"])
            self.assertIn("`#1`", emb["description"])
            self.assertIn("<t:", emb["description"])

            ht.record_topgg_vote(bot.user_id, time.time() - 50000, time.time() - 10, 1, db_path=db_path)
            captured.clear()
            await cog._vote_once({"cooldown_hours": [12, 12], "jitter_seconds": [0, 0]})
            self.assertEqual(len(captured), 1)
            self.assertIn("`#2`", captured[0]["embeds"][0]["description"])


class TestCoreSystemAndDashboardSmoke(unittest.TestCase):
    """Pillar 3: Syntax compile, config JSON validity, cogs load, and Flask dashboard offline checks."""

    def test_python_syntax_compile_all_files(self):
        excluded = {".venv", "venv", "env", "__pycache__", ".git"}
        py_files: list[str] = []
        for dirpath, dirnames, filenames in os.walk(DEV_ROOT):
            dirnames[:] = [d for d in dirnames if d not in excluded]
            for fn in sorted(filenames):
                if fn.endswith(".py"):
                    py_files.append(os.path.join(dirpath, fn))

        self.assertGreater(len(py_files), 10)
        with tempfile.TemporaryDirectory() as tmpdir:
            for idx, fp in enumerate(py_files):
                py_compile.compile(fp, cfile=os.path.join(tmpdir, f"s_{idx}.pyc"), doraise=True)

    def test_all_config_json_files_valid(self):
        cfg_dir = os.path.join(DEV_ROOT, "config")
        json_files = [fn for fn in sorted(os.listdir(cfg_dir)) if fn.endswith(".json")]
        self.assertIn("webhook_templates.json", json_files)
        self.assertIn("global_settings.json", json_files)
        for fn in json_files:
            with open(os.path.join(cfg_dir, fn), "r", encoding="utf-8") as f:
                data = json.load(f)
            self.assertIsInstance(data, dict, f"{fn} must parse to JSON object")

    def test_all_cogs_import_and_subsystems_instantiate(self):
        cogs_dir = os.path.join(DEV_ROOT, "cogs")
        cog_files = sorted(fn for fn in os.listdir(cogs_dir) if fn.endswith(".py") and fn != "__init__.py")
        self.assertGreater(len(cog_files), 5)

        async def _load_all():
            from modules.captcha_solver import CaptchaSolver
            from neura_engines.quest_engine import NeuraQuestEngine

            bot = _make_smoke_bot(uid="100000000000000071", name="CogSmoke")
            bot._cogs = {}
            bot.add_cog = AsyncMock(side_effect=lambda c: bot._cogs.__setitem__(type(c).__name__, c))
            bot.add_listener = MagicMock()
            bot.neura_register_command = AsyncMock()
            bot.get_cmd_priority = MagicMock(return_value=3)

            setup_count = 0
            for fn in cog_files:
                mod = importlib.import_module(f"cogs.{fn[:-3]}")
                await mod.setup(bot)
                setup_count += 1

            mgr = WebhookManager(bot)
            qe = NeuraQuestEngine(bot)
            solver = CaptchaSolver(bot)
            self.assertIsNotNone(mgr)
            self.assertIsNotNone(qe)
            self.assertIsNotNone(solver)
            await mgr.close(timeout=0.5)
            return setup_count, len(bot._cogs), bot.add_listener.call_count

        setup_count, cog_count, listener_count = asyncio.run(_load_all())
        self.assertEqual(setup_count, len(cog_files))
        self.assertEqual(cog_count + listener_count, len(cog_files))

    def test_dashboard_routes_and_webhook_test_endpoint_offline(self):
        orig_bots = list(state.bot_instances)
        orig_cfg_dir = state.CONFIG_DIR
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                state.CONFIG_DIR = tmpdir
                gcfg = get_default_settings()
                gcfg["webhook"]["url"] = _FAKE_WEBHOOK_URL
                with open(os.path.join(tmpdir, "global_settings.json"), "w", encoding="utf-8") as f:
                    json.dump(gcfg, f)
                with open(
                    os.path.join(DEV_ROOT, "config", "webhook_templates.json"),
                    "r",
                    encoding="utf-8",
                ) as src, open(os.path.join(tmpdir, "webhook_templates.json"), "w", encoding="utf-8") as dst:
                    dst.write(src.read())

                state.bot_instances = []
                client = flask_app.test_client()

                r_login = client.get("/login")
                self.assertEqual(r_login.status_code, 200)

                with client.session_transaction() as sess:
                    sess["logged_in"] = True

                r_stats = client.get("/api/stats")
                self.assertEqual(r_stats.status_code, 200)
                self.assertIn("fleet", r_stats.get_json())

                r_settings = client.get("/api/settings")
                self.assertEqual(r_settings.status_code, 200)
                settings_json = r_settings.get_json()
                self.assertIn("webhook", settings_json)
                self.assertEqual(
                    set(settings_json["webhook"]["events"].keys()),
                    set(WEBHOOK_EVENT_IDS),
                )

                captured_payloads: list[tuple[str, dict]] = []

                async def _mock_post_direct(self_sender, url, payload, image_bytes=None, filename="captcha.png", **kw):
                    captured_payloads.append((url, payload))
                    return 204, None, 4, None

                with patch.object(WebhookSender, "post_direct", new=_mock_post_direct):
                    r_wh = client.post("/api/webhook/test", json={"webhook_url": _FAKE_WEBHOOK_URL})
                self.assertEqual(r_wh.status_code, 200)
                body = r_wh.get_json()
                self.assertTrue(body["success"])
                self.assertEqual(body["status"], 204)
                self.assertEqual(len(captured_payloads), 1)
                sent_payload = captured_payloads[0][1]
                self.assertEqual(sent_payload["username"], WEBHOOK_USERNAME)
                self.assertEqual(sent_payload["avatar_url"], WEBHOOK_AVATAR_URL)
                self.assertEqual(sent_payload["embeds"][0]["color"], WEBHOOK_CRIMSON_COLOR)
                self.assertEqual(_RAW_PLACEHOLDER_RE.findall(json.dumps(sent_payload)), [])
        finally:
            state.bot_instances = orig_bots
            state.CONFIG_DIR = orig_cfg_dir


@unittest.skipUnless(_is_live_mode(), "Offline mode active (pass --live or set NEURA_LIVE_SMOKE=1 for live dispatch)")
class TestLiveWebhookDispatch(unittest.IsolatedAsyncioTestCase):
    """Pillar 4 (Opt-In Live Mode): Dispatch real UTF-8 payloads to existing configured Discord webhook."""

    async def test_live_webhook_dispatch_using_existing_config(self):
        resolved_url, resolved_wh_cfg, source_file = resolve_live_webhook_from_config()
        if not resolved_url:
            self.fail(
                "[LIVE] No valid Discord webhook URL found in config/global_settings.json or config/settings.json "
                "(expected https://discord.com/api/webhooks/... or https://discordapp.com/api/webhooks/...)."
            )

        print(f"\n[LIVE] Webhook URL resolved from config/{source_file} (redacted)")

        tpl_path = os.path.join(DEV_ROOT, "config", "webhook_templates.json")
        with open(tpl_path, "r", encoding="utf-8") as f:
            templates = json.load(f).get("templates", {})
        self.assertTrue(templates, "[LIVE] No templates found in config/webhook_templates.json")

        bot = _make_smoke_bot(uid="100000000000000099", name="Neura-Self Smoke")
        bot.config = get_default_settings()
        bot.config["webhook"]["enabled"] = True
        bot.config["webhook"]["url"] = resolved_url
        bot.config["webhook"]["ping_on_captcha"] = bool(resolved_wh_cfg.get("ping_on_captcha", False))
        bot.config["webhook"]["ping_user_id"] = str(resolved_wh_cfg.get("ping_user_id") or "").strip()
        bot.config["webhook"]["pet_ranks"] = list(resolved_wh_cfg.get("pet_ranks") or RARE_PET_RANKS)

        configured_events = resolved_wh_cfg.get("events", {})
        for eid in templates:
            if eid != "system_startup":
                bot.config["webhook"]["events"][eid] = bool(configured_events.get(eid, True))

        sender = WebhookSender(resolved_url, start_worker=False)
        mgr = WebhookManager(bot, sender=sender)
        bot.webhook_manager = mgr

        dispatched_records: list[tuple[int, dict, bool]] = []
        orig_post_direct = sender.post_direct

        async def _spied_post_direct(url, payload, image_bytes=None, filename="captcha.png", *, session=None):
            status, retry_after, rem, reset_after = await orig_post_direct(
                url,
                payload,
                image_bytes=image_bytes,
                filename=filename,
                session=session,
            )
            dispatched_records.append((status, payload, bool(image_bytes)))
            return status, retry_after, rem, reset_after

        sender.post_direct = _spied_post_direct  # type: ignore[method-assign]

        now_dt = datetime.now()
        now_epoch = int(time.time())
        now_str = now_dt.strftime("%H:%M:%S • %d/%m/%Y")

        sample_kwargs_by_event: dict[str, dict] = {
            "system_startup": {
                "active_count": 2,
                "account_names": "Neura-Alpha, Neura-Beta",
                "start_time": now_str,
                "start_epoch": now_epoch,
            },
            "rare_pet": {
                "rank_code": "S",
                "rank_emoji": "🌟",
                "rank_label": "Special",
                "pet_name": "Phượng Hoàng Lửa (Smoke Test)",
                "animal_image_url": "",
                "current_time": now_str,
            },
            "captcha": {
                "captcha_type": "Image Captcha (Smoke Test)",
                "action_detail": "Kiểm tra đính kèm ảnh captcha.png (UTF-8)",
                "image_bytes": _TINY_PNG_BYTES,
                "current_time": now_str,
            },
            "daily": {
                "daily_reward": "**2,500 Cowoncy** (Smoke Test)",
                "current_time": now_str,
            },
            "boss": {
                "current_time": now_str,
            },
            "rare_boxes": {
                "item_name": "Fabled Lootbox",
                "item_emoji": "💎",
                "drop_source": "Hoàn thành Quest (Smoke Test)",
                "current_time": now_str,
            },
            "vote": {
                "vote_number": 99,
                "vote_time": now_str,
                "vote_epoch": now_epoch,
            },
        }

        events_to_send: list[str] = []
        if "system_startup" in templates:
            events_to_send.append("system_startup")
        for eid in templates:
            if eid == "system_startup":
                continue
            if bot.config["webhook"]["events"].get(eid, True):
                events_to_send.append(eid)

        try:
            for idx, eid in enumerate(events_to_send):
                if idx > 0:
                    await asyncio.sleep(1.7)
                if eid == "system_startup":
                    await emit_system_startup_webhook(
                        [bot, _make_smoke_bot(uid="100000000000000098", name="Neura-Beta")],
                        bot.config,
                    )
                else:
                    await bot.send_webhook(eid, **sample_kwargs_by_event.get(eid, {"current_time": now_str}))
                print(f"[LIVE] Queued event '{eid}' (redacted)")

            await mgr.flush(timeout=20.0)
            self.assertEqual(
                len(dispatched_records),
                len(events_to_send),
                f"Expected {len(events_to_send)} live webhook deliveries, got {len(dispatched_records)}",
            )

            for idx, (status, payload, _had_img) in enumerate(dispatched_records):
                eid = events_to_send[idx]
                self.assertTrue(200 <= status < 300, f"[LIVE] Event '{eid}' failed with HTTP {status}")
                self.assertEqual(payload.get("username"), WEBHOOK_USERNAME)
                self.assertEqual(payload.get("avatar_url"), WEBHOOK_AVATAR_URL)
                self.assertEqual(payload["embeds"][0]["color"], WEBHOOK_CRIMSON_COLOR)
                self.assertEqual(_RAW_PLACEHOLDER_RE.findall(json.dumps(payload)), [])
                print(f"[LIVE] Verified event '{eid}' -> HTTP {status}")

            # Verify Dashboard /api/webhook/test end-to-end against real configured URL
            await asyncio.sleep(1.7)
            orig_bots = list(state.bot_instances)
            try:
                state.bot_instances = []
                client = flask_app.test_client()
                with client.session_transaction() as sess:
                    sess["logged_in"] = True
                r_wh = client.post("/api/webhook/test", json={})
                self.assertEqual(r_wh.status_code, 200)
                body = r_wh.get_json()
                self.assertTrue(body.get("success"), f"[LIVE] /api/webhook/test failed: HTTP {body.get('status')}")
                print(f"[LIVE] Verified /api/webhook/test -> HTTP {body.get('status')}")
            finally:
                state.bot_instances = orig_bots
        finally:
            await mgr.close(timeout=8.0)
            shutdown_shared_webhook_senders(timeout=8.0)


def main() -> int:
    parser = argparse.ArgumentParser(description="Neura-Self Webhook & System Smoke Test Runner")
    parser.add_argument(
        "--live",
        "--live-webhook",
        dest="live",
        action="store_true",
        help="Send live UTF-8 webhook test payloads using existing webhook URL in config (redacted).",
    )
    parser.add_argument(
        "--live-only",
        action="store_true",
        help="Run only live webhook dispatch test (implies --live).",
    )
    args = parser.parse_args()

    if args.live or args.live_only:
        os.environ["NEURA_LIVE_SMOKE"] = "1"
        resolved_url, _, source_file = resolve_live_webhook_from_config()
        if not resolved_url:
            print(
                "[LIVE][FAIL] No valid Discord webhook URL configured in config/global_settings.json "
                "or config/settings.json (redacted)."
            )
            return 1
        print(f"[LIVE] Pre-flight check passed: webhook URL loaded from config/{source_file} (redacted)")

    os.chdir(DEV_ROOT)
    loader = unittest.defaultTestLoader
    if args.live_only:
        suite = loader.loadTestsFromTestCase(TestLiveWebhookDispatch)
    else:
        suite = loader.loadTestsFromModule(sys.modules[__name__])

    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
