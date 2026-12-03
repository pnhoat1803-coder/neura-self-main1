import asyncio
import os
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import core.state as state
from cogs import gambling as gambling_mod
from cogs import gems as gems_mod
from cogs import reactionbot as reactionbot_mod
from cogs import rpp as rpp_mod
from cogs import security as security_mod
from neura_engines.setup_engine import NeuraSetupEngine


def _make_fake_bot(user_id=123456789, channel_id=987654321, config=None):
    bot = MagicMock()
    bot.user = SimpleNamespace(id=user_id, name="TestUser", display_name="TestUser")
    bot.user_id = str(user_id)
    bot.username = "TestUser"
    bot.channel_id = channel_id
    bot.channels = [channel_id]
    bot.owo_bot_id = 408785106942164992
    bot.owo_user = None
    bot.is_mobile = False
    bot.config = config if config is not None else {}
    bot.cmd_states = {}
    bot.last_sent_time = 0
    bot.last_sent_command = ""
    bot.logs = []
    bot.log = lambda level, msg: bot.logs.append((level, msg))
    bot.get_full_content = lambda msg: (getattr(msg, "content", "") or "").lower()
    bot.is_message_for_me = lambda msg, role="any", keyword=None: True
    bot.get_cmd_priority = lambda cmd_id, default=3: default

    async def _register(cmd_id, content, priority, delay, initial_offset=0):
        bot.cmd_states[cmd_id] = {
            "content": content,
            "priority": priority,
            "delay": delay,
            "last_ran": 0,
            "in_queue": False,
        }

    bot.neura_register_command = AsyncMock(side_effect=_register)
    return bot


class TestMinorFixes(unittest.TestCase):
    def test_gems_setup_does_not_register_duplicate_listener(self):
        bot = MagicMock()
        bot.add_cog = AsyncMock()
        bot.add_listener = MagicMock()

        asyncio.run(gems_mod.setup(bot))

        bot.add_cog.assert_awaited_once()
        bot.add_listener.assert_not_called()

    def test_rpp_reads_nested_core_monitor_bot_id_and_falls_back(self):
        # Explicit core.monitor_bot_id should match author.id
        bot = _make_fake_bot(config={"core": {"monitor_bot_id": 555000111}})
        cog = rpp_mod.RPP(bot)
        msg = SimpleNamespace(
            author=SimpleNamespace(id=555000111),
            channel=SimpleNamespace(id=bot.channel_id),
            content="You are too tired to run!",
        )
        asyncio.run(cog.on_message(msg))
        self.assertGreater(cog.command_availability["run"], time.time())

        # Fallback to bot.owo_bot_id when core.monitor_bot_id is missing
        bot_fallback = _make_fake_bot(config={})
        bot_fallback.owo_bot_id = 777888999
        cog_fallback = rpp_mod.RPP(bot_fallback)
        msg_fallback = SimpleNamespace(
            author=SimpleNamespace(id=777888999),
            channel=SimpleNamespace(id=bot_fallback.channel_id),
            content="Your garden is out of carrots!",
        )
        asyncio.run(cog_fallback.on_message(msg_fallback))
        self.assertGreater(cog_fallback.command_availability["piku"], time.time())

    def test_reactionbot_pray_curse_uses_cursepray_scheduler_key(self):
        scheduled = []

        class FakeLoop:
            def call_later(self, delay, fn, *args):
                scheduled.append((delay, fn, args))

        bot = _make_fake_bot(
            config={
                "reactionBot": {
                    "enabled": True,
                    "pray_and_curse": True,
                    "cooldown": [0.1, 0.1],
                },
                "commands": {
                    "pray": {"enabled": True},
                    "curse": {"enabled": False},
                },
            }
        )
        bot.loop = FakeLoop()
        bot.cmd_states["cursepray"] = {"last_ran": 12345.0}
        cog = reactionbot_mod.ReactionBot(bot)

        msg = SimpleNamespace(
            author=SimpleNamespace(id=cog.reaction_bot_id),
            channel=SimpleNamespace(id=bot.channel_id),
            content=f"<@{bot.user.id}> Your **pray/curse** is ready!",
        )
        asyncio.run(cog.on_message(msg))

        self.assertEqual(len(scheduled), 1)
        _, fn, args = scheduled[0]
        self.assertEqual(args, ("cursepray",))

        # Verify 5s dedup guard blocks when last_sent_command was pray/curse
        bot.last_sent_time = time.time()
        bot.last_sent_command = "owo pray"
        fn(*args)
        self.assertEqual(bot.cmd_states["cursepray"]["last_ran"], 12345.0)

        # Verify force_run resets last_ran when outside 5s window
        bot.last_sent_time = time.time() - 10
        fn(*args)
        self.assertEqual(bot.cmd_states["cursepray"]["last_ran"], 0)

    def test_security_webhook_resolution_and_missing_beep_safety(self):
        # Nested security.webhook.url takes priority
        nested_cfg = {
            "security": {
                "webhook": {"enabled": True, "url": "https://discord.com/api/webhooks/nested"},
                "webhook_url": "https://discord.com/api/webhooks/flat",
            }
        }
        bot_nested = _make_fake_bot(config=nested_cfg)
        sec_nested = security_mod.Security(bot_nested)
        self.assertEqual(sec_nested.webhook_url, "https://discord.com/api/webhooks/nested")

        with patch("cogs.security.requests.post") as mock_post:
            sec_nested._send_webhook("Title", "Msg")
            mock_post.assert_called_once()
            self.assertEqual(mock_post.call_args.args[0], "https://discord.com/api/webhooks/nested")

        # Fallback to flat security.webhook_url
        flat_cfg = {
            "security": {
                "webhook_url": "https://discord.com/api/webhooks/flat-only",
            }
        }
        bot_flat = _make_fake_bot(config=flat_cfg)
        sec_flat = security_mod.Security(bot_flat)
        self.assertEqual(sec_flat.webhook_url, "https://discord.com/api/webhooks/flat-only")

        with patch("cogs.security.requests.post") as mock_post:
            sec_flat._send_webhook("Title", "Msg")
            mock_post.assert_called_once()
            self.assertEqual(mock_post.call_args.args[0], "https://discord.com/api/webhooks/flat-only")

        # Disabled nested webhook suppresses sending even if fallback exists
        disabled_cfg = {
            "security": {
                "webhook": {"enabled": False, "url": "https://discord.com/api/webhooks/nested"},
                "webhook_url": "https://discord.com/api/webhooks/flat",
            }
        }
        sec_disabled = security_mod.Security(_make_fake_bot(config=disabled_cfg))
        with patch("cogs.security.requests.post") as mock_post:
            sec_disabled._send_webhook("Title", "Msg")
            mock_post.assert_not_called()

        # Missing mp3 -> fallback WAV is generated, no missing-file warning
        with tempfile.TemporaryDirectory() as tmpdir, \
                patch("cogs.security.threading.Thread") as mock_thread:
            sec_flat.beep_file = os.path.join(tmpdir, "nonexistent_beep.mp3")
            sec_flat._beep_dir = tmpdir
            sec_flat._beep_wav_fallback = os.path.join(tmpdir, "security_beep.wav")
            sec_flat._wav_generated = False
            asyncio.run(sec_flat.play_beep())
            self.assertTrue(os.path.exists(sec_flat._beep_wav_fallback))
            warn_logs = [m for lvl, m in bot_flat.logs if lvl == "WARN" and "beep" in m.lower()]
            self.assertEqual(len(warn_logs), 0)
            mock_thread.assert_called_once()

        # If fallback generation is impossible, skip safely and warn only once
        with tempfile.TemporaryDirectory() as tmpdir, \
                patch("cogs.security.threading.Thread"), \
                patch.object(sec_flat, "_generate_fallback_wav", return_value=False):
            sec_flat.beep_file = os.path.join(tmpdir, "nonexistent_beep.mp3")
            sec_flat._beep_wav_fallback = os.path.join(tmpdir, "missing.wav")
            asyncio.run(sec_flat.play_beep())
            asyncio.run(sec_flat.play_beep())
            warn_logs = [m for lvl, m in bot_flat.logs if lvl == "WARN" and "beep" in m.lower()]
            self.assertEqual(len(warn_logs), 1)

    def test_gambling_safeguard_blocks_scheduler_and_outcome_rearm(self):
        uid = "999888777"
        prev_stats = state.account_stats.get(uid)
        try:
            state.account_stats[uid] = {"current_cash": 100}  # below min_balance=500
            cfg = {
                "gambling": {"min_balance": 500, "max_balance": 10000, "bet_strategy": "flat", "max_bet": 1000},
                "commands": {
                    "coinflip": {"enabled": True, "amount": 50, "side": "h"},
                    "slots": {"enabled": True, "amount": 25},
                    "blackjack": {"enabled": True, "amount": 100},
                },
            }
            bot = _make_fake_bot(user_id=int(uid), config=cfg)
            cog = gambling_mod.Gambling(bot)

            asyncio.run(cog.register_actions())

            # Registered scheduler entries use dynamic callables that return None when safeguard fails
            for cmd in ("coinflip", "slots", "blackjack"):
                content_fn = bot.cmd_states[cmd]["content"]
                self.assertTrue(callable(content_fn))
                self.assertIsNone(content_fn())

            # If cash recovers within [min_balance, max_balance], callable yields bet payload
            state.account_stats[uid]["current_cash"] = 2000
            self.assertEqual(bot.cmd_states["coinflip"]["content"](), "cf h 50")
            self.assertEqual(bot.cmd_states["slots"]["content"](), "slots 25")
            self.assertEqual(bot.cmd_states["blackjack"]["content"](), "bj 100")

            # Direct trigger_* on static cmd_states clears stale payload when safeguard fails
            bot.cmd_states["coinflip"]["content"] = "cf h 50"
            state.account_stats[uid]["current_cash"] = 100
            self.assertIsNone(cog.trigger_coinflip())
            self.assertIsNone(bot.cmd_states["coinflip"]["content"])

            # _handle_gamble_outcome syncs cash BEFORE checking safeguards to re-arm static entry
            bot.cmd_states["slots"]["content"] = "slots 25"
            state.account_stats[uid]["current_cash"] = 2000
            with patch("core.state.save_account_stats"):
                cog._handle_gamble_outcome("slots", False, "you lost, balance: 300 cowoncy")
            self.assertEqual(state.account_stats[uid]["current_cash"], 300)
            self.assertIsNone(bot.cmd_states["slots"]["content"])
        finally:
            if prev_stats is None:
                state.account_stats.pop(uid, None)
            else:
                state.account_stats[uid] = prev_stats

    def test_setup_engine_requirements_and_verify_imports(self):
        engine = NeuraSetupEngine()
        needed = engine._read_requirements()
        names = [pkg.lower() for pkg, _ in needed]
        expected = [
            "discord.py-self",
            "aiohttp",
            "aiohttp-socks",
            "flask",
            "rich",
            "requests",
            "plyer",
            "playsound3",
            "numpy",
            "pillow",
            "onnxruntime",
            "curl_cffi",
        ]
        self.assertEqual(names, expected)
        self.assertNotIn("python-dotenv", names)
        self.assertNotIn("nopecha", names)
        self.assertTrue(engine.verify_imports())


if __name__ == "__main__":
    unittest.main()
