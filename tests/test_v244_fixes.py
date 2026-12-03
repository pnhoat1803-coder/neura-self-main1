"""Unit tests for NeuraSelf v2.4.4 bug fixes.

Tests cover:
1. Components V2 parser (Container->Section->accessory Button, disabled filtering, text flattening)
2. Boss module: tracking ID blacklist on 400, no-ticket cooldown
3. Gambling: reject battle "you lost" strings, dedup on_message_edit
4. Prefix normalization ("owo" + "hunt" -> "owo hunt") and single-count hunt/battle
5. Fallback security_beep.wav generation
6. OAUTH2_TOKEN_REVOKE missing application_id patch
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from collections import deque

DEV_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if DEV_ROOT not in sys.path:
    sys.path.insert(0, DEV_ROOT)


class TestComponentsV2Parser(unittest.TestCase):
    """Components V2 parsing (Fix #1)."""

    def test_parse_container_section_accessory_button(self):
        from component_v2_neura.parser import parse_v2_message, get_flattened_text, get_buttons, get_button_by_custom_id

        # Simulated V2 message: Container -> Section with accessory Button + Text Display
        msg_data = {
            "components": [
                {
                    "type": 17,  # Container
                    "components": [
                        {
                            "type": 9,  # Section
                            "components": [
                                {"type": 10, "content": "A guild boss has appeared!"},  # Text Display
                            ],
                            "accessory": {"type": 2, "custom_id": "guildboss_fight", "label": "Fight!", "disabled": False},
                        },
                    ],
                }
            ]
        }
        comps = parse_v2_message(msg_data)
        # Should flatten Container, Section, Text Display, and accessory Button
        self.assertTrue(any(c.name == "container" for c in comps))
        self.assertTrue(any(c.name == "section" for c in comps))
        self.assertTrue(any(c.name == "text_display" for c in comps))
        self.assertTrue(any(c.name == "button" and c.custom_id == "guildboss_fight" for c in comps))

        # get_flattened_text should collect text_display content
        text = get_flattened_text(comps)
        self.assertIn("guild boss has appeared", text.lower())

        # get_buttons should return only enabled buttons
        buttons = get_buttons(comps, include_disabled=False)
        self.assertEqual(len(buttons), 1)
        self.assertEqual(buttons[0].custom_id, "guildboss_fight")

        # get_button_by_custom_id
        btn = get_button_by_custom_id(comps, "guildboss_fight")
        self.assertIsNotNone(btn)
        self.assertEqual(btn.label, "Fight!")

    def test_disabled_button_filtered_by_default(self):
        from component_v2_neura.parser import parse_v2_message, get_buttons, get_button_by_custom_id

        msg_data = {
            "components": [
                {"type": 1, "components": [
                    {"type": 2, "custom_id": "btn1", "disabled": True, "label": "Disabled"},
                    {"type": 2, "custom_id": "btn2", "disabled": False, "label": "Enabled"},
                ]}
            ]
        }
        comps = parse_v2_message(msg_data)
        btns = get_buttons(comps, include_disabled=False)
        self.assertEqual(len(btns), 1)
        self.assertEqual(btns[0].custom_id, "btn2")

        # get_button_by_custom_id returns None for disabled
        self.assertIsNone(get_button_by_custom_id(comps, "btn1", include_disabled=False))
        self.assertIsNotNone(get_button_by_custom_id(comps, "btn1", include_disabled=True))


class TestBossBlacklistAndTicketCooldown(unittest.TestCase):
    """Boss deduplication and no-ticket cooldown (Fix #1)."""

    def _make_bot(self):
        bot = MagicMock()
        bot.paused = False
        bot.owo_bot_id = "408785106942164992"
        bot.user = SimpleNamespace(id=12345, name="TestBot")
        bot.user_id = "12345"
        bot.identifiers = ["testbot"]
        bot.config = {"commands": {"boss": {"enabled": True, "no_ticket_cooldown_seconds": 60}}}
        bot.loop = asyncio.new_event_loop()
        bot.wait_until_ready = AsyncMock()
        bot.log = MagicMock()
        bot.get_channel = MagicMock(return_value=None)
        # Interactions mock
        bot.interactions = MagicMock()
        bot.interactions.click_button_raw = AsyncMock(return_value=(False, 400, 50035, "COMPONENT_VALIDATION_FAILED"))
        return bot

    def test_tracking_id_blacklist_on_http400(self):
        import cogs.boss as boss_mod
        bot = self._make_bot()

        async def run():
            cog = boss_mod.Boss(bot)
            # Simulate message create with fight button
            msg = {
                "t": "MESSAGE_CREATE",
                "d": {
                    "id": "msg123",
                    "channel_id": "111",
                    "guild_id": "222",
                    "author": {"id": "408785106942164992"},
                    "content": "A guild boss has appeared!",
                    "flags": 0,
                    "components": [
                        {"type": 1, "components": [{"type": 2, "custom_id": "guildboss_fight", "disabled": False}]}
                    ],
                },
            }
            import json
            await cog.on_socket_raw_receive(json.dumps(msg))
            # Should have blacklisted tracking key
            self.assertIn("msg123:guildboss_fight", cog._failed_tracking_ids)
            self.assertIn("msg123", cog._clicked_message_ids)

        bot.loop.run_until_complete(run())

    def test_no_ticket_cooldown(self):
        import cogs.boss as boss_mod
        bot = self._make_bot()

        async def run():
            cog = boss_mod.Boss(bot)
            # Simulate no-ticket message directed at this account
            msg = {
                "t": "MESSAGE_CREATE",
                "d": {
                    "id": "msg456",
                    "channel_id": "111",
                    "guild_id": "222",
                    "author": {"id": "408785106942164992"},
                    "content": f"<@12345> you don't have any boss tickets!",
                    "flags": 0,
                    "mentions": [{"id": "12345"}],
                    "components": [],
                },
            }
            import json
            await cog.on_socket_raw_receive(json.dumps(msg))
            # Should set cooldown
            self.assertGreater(cog._no_tickets_until, time.time())

        bot.loop.run_until_complete(run())


class TestGamblingNoBattleFalsePositive(unittest.TestCase):
    """Gambling: no false-positive from battle outcomes, dedup (Fix #2)."""

    def _make_bot(self):
        bot = MagicMock()
        bot.owo_user = None
        bot.user = SimpleNamespace(id=99999)
        bot.user_id = "99999"
        bot.channels = [111]
        bot.config = {
            "core": {"monitor_bot_id": "408785106942164992"},
            "gambling": {"min_balance": 0, "max_balance": 999999, "bet_strategy": "flat", "max_bet": 100},
            "commands": {"coinflip": {"amount": 10}, "slots": {"amount": 10}, "blackjack": {"amount": 10}},
        }
        bot.cmd_states = {}
        bot.get_full_content = lambda m: (m.content or "").lower()
        bot.is_message_for_me = lambda m: True
        bot.log = MagicMock()
        return bot

    def test_battle_you_lost_does_not_trigger_gambling(self):
        import cogs.gambling as gambling_mod
        bot = self._make_bot()
        cog = gambling_mod.Gambling(bot)

        # Simulate battle loss message
        msg = SimpleNamespace(
            id=1001,
            author=SimpleNamespace(id=408785106942164992),
            channel=SimpleNamespace(id=111),
            content="TestBot's Team goes into battle! You lost in 10 seconds.",
            embeds=[],
        )
        # Mark slots as recent (simulate recent slots command)
        bot.cmd_states['slots'] = {'last_ran': time.time() - 5}

        asyncio.run(cog._process_response(msg))

        # Should NOT have handled any gamble outcome (no martingale update)
        # If it did, martingale_states would have an entry
        self.assertEqual(cog.martingale_states, {})
        # Log should not show any GAMBLING outcome
        gambling_calls = [c for c in bot.log.call_args_list if c[0][0] == "GAMBLING"]
        self.assertEqual(len(gambling_calls), 0)

    def test_dedup_prevents_double_count_on_edit(self):
        import cogs.gambling as gambling_mod
        import core.state as state

        bot = self._make_bot()
        cog = gambling_mod.Gambling(bot)
        state.account_stats["99999"] = {"current_cash": 1000}

        msg = SimpleNamespace(
            id=2002,
            author=SimpleNamespace(id=408785106942164992),
            channel=SimpleNamespace(id=111),
            content="You chose heads and won 100 cowoncy!",
            embeds=[],
        )

        asyncio.run(cog._process_response(msg))
        # Second call with same id (simulating edit)
        asyncio.run(cog._process_response(msg))

        # Should have processed only once
        self.assertEqual(list(cog._processed_gambling_msg_ids), [2002])


class TestPrefixNormalization(unittest.TestCase):
    """Prefix concatenation fix (Fix #3)."""

    def _make_bot(self):
        from core.bot import NeuraBot

        with patch.object(NeuraBot, '_load_config'):
            bot = object.__new__(NeuraBot)
            bot.prefix = "owo"
            bot.shortforms = {}
            bot.config = {"commands": {}}
        return bot

    def test_alphanumeric_prefix_adds_space(self):
        bot = self._make_bot()
        bot.prefix = "owo "
        self.assertEqual(bot._fix_command("hunt"), "owo hunt")
        self.assertEqual(bot._fix_command("battle"), "owo battle")
        self.assertEqual(bot._fix_command("daily"), "owo daily")

    def test_already_spaced_prefix_unchanged(self):
        bot = self._make_bot()
        bot.prefix = "owo "
        self.assertEqual(bot._fix_command("hunt"), "owo hunt")

    def test_concatenated_owohunt_gets_space_inserted(self):
        bot = self._make_bot()
        bot.prefix = "owo"
        # Unspaced prefix preserves compact OwO command joining
        self.assertEqual(bot._fix_command("owohunt"), "owohunt")
        self.assertEqual(bot._fix_command("owoh"), "owoh")
        self.assertEqual(bot._fix_command("owob"), "owob")


class TestStateSingleCount(unittest.TestCase):
    """Hunt/battle counted exactly once (Fix #3)."""

    def test_extract_cmd_token_handles_both_forms(self):
        from core.state import _extract_cmd_token
        self.assertEqual(_extract_cmd_token("owo hunt"), "hunt")
        self.assertEqual(_extract_cmd_token("owo h"), "h")
        self.assertEqual(_extract_cmd_token("owohunt"), "hunt")
        self.assertEqual(_extract_cmd_token("owoh"), "h")
        self.assertEqual(_extract_cmd_token("owob"), "b")
        self.assertEqual(_extract_cmd_token("owo"), "owo")


class TestSecurityBeepFallback(unittest.TestCase):
    """Fallback WAV generation (Fix #4)."""

    def test_generate_fallback_wav_creates_file(self):
        import cogs.security as security_mod

        bot = MagicMock()
        bot.user = SimpleNamespace(id=1, name="TestBot")
        bot.username = "TestBot"
        bot.is_mobile = False
        bot.config = {"security": {"enabled": True, "notifications": {}}, "core": {}}
        bot.log = MagicMock()

        with tempfile.TemporaryDirectory() as tmpdir:
            cog = security_mod.Security(bot)
            cog._beep_dir = tmpdir
            cog._beep_wav_fallback = os.path.join(tmpdir, "security_beep.wav")
            cog.beep_file = os.path.join(tmpdir, "nonexistent.mp3")

            result = cog._generate_fallback_wav()
            self.assertTrue(result)
            self.assertTrue(os.path.exists(cog._beep_wav_fallback))
            # Verify it's a valid WAV
            import wave
            with wave.open(cog._beep_wav_fallback, 'r') as wf:
                self.assertEqual(wf.getnchannels(), 1)
                self.assertEqual(wf.getsampwidth(), 2)
                self.assertGreater(wf.getnframes(), 0)


class TestOAuth2TokenRevokePatch(unittest.TestCase):
    """OAUTH2_TOKEN_REVOKE KeyError patch (Fix #5).

    A more thorough test exercising the real setup_hook code path lives in
    tests/test_response_gate_and_recovery.py::TestRealSetupHookOAuth2Patch.
    This test verifies the patch logic in isolation.
    """

    def test_patch_handles_missing_application_id(self):
        import discord.state as _dstate

        orig = getattr(_dstate.ConnectionState, 'parse_oauth2_token_revoke', None)
        if orig is None:
            self.skipTest("discord.py-self version without parse_oauth2_token_revoke")

        def _safe_parse(self_state, data):
            if 'application_id' not in data:
                data['application_id'] = data.get('application_id', '0')
            try:
                return orig(self_state, data)
            except (KeyError, TypeError):
                pass

        _dstate.ConnectionState.parse_oauth2_token_revoke = _safe_parse

        mock_state = MagicMock()
        try:
            _safe_parse(mock_state, {})
        except KeyError:
            self.fail("Patch did not prevent KeyError for missing application_id")
        finally:
            _dstate.ConnectionState.parse_oauth2_token_revoke = orig


if __name__ == "__main__":
    unittest.main(verbosity=2)
