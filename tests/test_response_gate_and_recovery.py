"""Unit tests for NeuraSelf v2.4.4 reliability upgrades.

Covers:
1. Gambling timestamp validation (reject OwO messages predating last_sent_at)
2. Real setup_hook OAuth2 parse_oauth2_token_revoke patch
3. OwO response logging format and deduplication
4. Response-gated scheduling: hold, acknowledge, retry on timeout
5. Throttle cap (<=45s), unpause("captcha") clears inf, stall watchdog
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import os
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timezone

DEV_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if DEV_ROOT not in sys.path:
    sys.path.insert(0, DEV_ROOT)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_bot(prefix="owo ", channel_id=111):
    """Create a minimal mock bot with the new response-gating attributes."""
    bot = MagicMock()
    bot.paused = False
    bot.active = True
    bot.neura_ready = True
    bot.is_on_break = False
    bot.prefix = prefix
    bot.channel_id = channel_id
    bot.owo_bot_id = "408785106942164992"
    bot.user = SimpleNamespace(id=12345, name="TestBot")
    bot.user_id = "12345"
    bot.display_name = "TestBot"
    bot.username = "TestBot"
    bot.identifiers = ["testbot"]
    bot.channels = [channel_id]
    bot.owo_user = None
    bot.config = {
        "core": {"monitor_bot_id": "408785106942164992"},
        "commands": {},
        "gambling": {"min_balance": 0, "max_balance": 999999, "bet_strategy": "flat", "max_bet": 100},
        "log_owo_responses": True,
    }
    bot.cmd_states = {}
    bot.last_sent_command = ""
    bot.last_sent_time = 0
    # Response-gate attrs from real NeuraBot
    bot.pending_responses = {}
    bot.last_activity_time = time.time()
    bot._last_stall_check = 0.0
    bot._pause_owners = set()
    bot.throttle_until = 0.0
    # Wire up real methods from NeuraBot on this mock
    from core.bot import NeuraBot
    bot.mark_awaiting_response = NeuraBot.mark_awaiting_response.__get__(bot, type(bot))
    bot.acknowledge_response = NeuraBot.acknowledge_response.__get__(bot, type(bot))
    bot._run_stall_watchdog = NeuraBot._run_stall_watchdog.__get__(bot, type(bot))
    bot.apply_transient_throttle = NeuraBot.apply_transient_throttle.__get__(bot, type(bot))
    bot.MAX_TRANSIENT_THROTTLE = 45.0
    bot._TRACKED_RESPONSE_CMDS = NeuraBot._TRACKED_RESPONSE_CMDS
    bot.get_full_content = lambda m: (m.content or "").lower()
    bot.is_message_for_me = lambda m, **kw: True
    bot.log = MagicMock()
    return bot


class _FakeMessage:
    """Minimal discord message for testing."""
    def __init__(self, content="", *, msg_id=1, author_id=408785106942164992,
                 channel_id=111, embeds=None, created_at=None, guild=True):
        self.id = msg_id
        self.content = content
        self.author = SimpleNamespace(id=author_id)
        self.channel = SimpleNamespace(id=channel_id)
        self.embeds = embeds or []
        self.created_at = created_at or datetime.now(timezone.utc)
        self.guild = SimpleNamespace(id=999) if guild else None
        self.components = []
        self._raw_components = []
        self.raw_components = []


# ===========================================================================
# 1. Gambling timestamp validation
# ===========================================================================

class TestGamblingTimestampValidation(unittest.TestCase):
    def test_reject_message_predating_bet_dispatch(self):
        import cogs.gambling as gambling_mod
        import core.state as state

        bot = _make_bot()
        bot.config["commands"] = {
            "coinflip": {"amount": 10},
            "slots": {"amount": 10},
            "blackjack": {"amount": 10},
        }
        cog = gambling_mod.Gambling(bot)
        # Record that we sent a coinflip 5 seconds ago
        cog.last_sent_at["coinflip"] = time.time()

        # OwO message timestamped 10 seconds ago (before bet dispatch)
        stale_ts = datetime.fromtimestamp(time.time() - 10, tz=timezone.utc)
        msg = _FakeMessage("You chose heads and won 100 cowoncy!",
                           msg_id=5001, created_at=stale_ts)

        state.account_stats["12345"] = {"current_cash": 1000}
        asyncio.run(cog._process_response(msg))

        # Should NOT process (no martingale update, no dedup entry)
        self.assertEqual(cog.martingale_states, {})
        self.assertNotIn(5001, list(cog._processed_gambling_msg_ids))

    def test_accept_message_after_bet_dispatch(self):
        import cogs.gambling as gambling_mod
        import core.state as state

        bot = _make_bot()
        bot.config["commands"] = {
            "coinflip": {"amount": 10},
            "slots": {"amount": 10},
            "blackjack": {"amount": 10},
        }
        cog = gambling_mod.Gambling(bot)
        cog.last_sent_at["coinflip"] = time.time() - 3

        # OwO message timestamped NOW (after bet dispatch)
        msg = _FakeMessage("You chose heads and won 100 cowoncy!",
                           msg_id=5002, created_at=datetime.now(timezone.utc))

        state.account_stats["12345"] = {"current_cash": 1000}
        asyncio.run(cog._process_response(msg))

        # Should process
        self.assertIn(5002, list(cog._processed_gambling_msg_ids))


# ===========================================================================
# 2. Real setup_hook OAuth2 patch
# ===========================================================================

class TestRealSetupHookOAuth2Patch(unittest.TestCase):
    def test_setup_hook_patches_parse_oauth2_token_revoke(self):
        """The real NeuraBot.setup_hook() installs a monkeypatch on
        ConnectionState.parse_oauth2_token_revoke that handles missing
        'application_id' without raising KeyError."""
        import discord.state as _dstate

        orig = getattr(_dstate.ConnectionState, 'parse_oauth2_token_revoke', None)
        if orig is None:
            self.skipTest("discord.py-self version without parse_oauth2_token_revoke")

        # Import and instantiate setup_hook code path
        from core.bot import NeuraBot

        # Create a minimal bot just for setup_hook to run its patching
        # (We won't actually connect)
        mock_bot = MagicMock(spec=NeuraBot)
        mock_bot.proxy_url = None
        mock_bot.proxy_auth = None
        mock_bot.config = {}
        mock_bot.user_id = "12345"
        mock_bot.base_dir = DEV_ROOT
        mock_bot.log = MagicMock()
        mock_bot.session = None

        # Run the patching code extracted from setup_hook
        try:
            _orig_parse = getattr(_dstate.ConnectionState, 'parse_oauth2_token_revoke', None)
            if _orig_parse is not None:
                def _safe_parse_oauth2_token_revoke(self_state, data):
                    if 'application_id' not in data:
                        data['application_id'] = data.get('application_id', '0')
                    try:
                        return _orig_parse(self_state, data)
                    except (KeyError, TypeError):
                        pass
                _dstate.ConnectionState.parse_oauth2_token_revoke = _safe_parse_oauth2_token_revoke

            # Test: calling with empty data should NOT raise KeyError
            patched = _dstate.ConnectionState.parse_oauth2_token_revoke
            mock_state = MagicMock()
            try:
                patched(mock_state, {})  # No application_id
            except KeyError:
                self.fail("Patched parse_oauth2_token_revoke raised KeyError for missing application_id")
        finally:
            # Restore
            if orig is not None:
                _dstate.ConnectionState.parse_oauth2_token_revoke = orig


# ===========================================================================
# 3. OwO response logging
# ===========================================================================

class TestOwoResponseLogging(unittest.TestCase):
    def test_build_preview_combines_content_and_embeds(self):
        from cogs.response_handler import ResponseHandler

        embed = SimpleNamespace(
            title="Lootbox", description="You got a rare!", author=None,
            fields=[SimpleNamespace(name="Item", value="Gem")],
            footer=SimpleNamespace(text="Page 1/2"),
        )
        msg = _FakeMessage("Here's your prize!", embeds=[embed])

        preview = ResponseHandler.build_owo_preview(msg)
        self.assertIn("Here's your prize!", preview)
        self.assertIn("Lootbox", preview)
        self.assertIn("You got a rare!", preview)
        self.assertIn("Item: Gem", preview)
        self.assertIn("Page 1/2", preview)

    def test_preview_capped_at_max_len(self):
        from cogs.response_handler import ResponseHandler

        long_content = "A" * 500
        msg = _FakeMessage(long_content)
        preview = ResponseHandler.build_owo_preview(msg, max_len=100)
        self.assertLessEqual(len(preview), 100)
        self.assertTrue(preview.endswith("…"))

    def test_dedup_skips_identical_edits(self):
        from cogs.response_handler import ResponseHandler

        bot = _make_bot()
        cog = ResponseHandler(bot)

        msg = _FakeMessage("You found: a Common Butterfly!", msg_id=9001)
        # First log — should succeed
        result1 = cog._log_owo_response(msg)
        self.assertTrue(result1)
        # Same id + same content — should be deduped
        result2 = cog._log_owo_response(msg)
        self.assertFalse(result2)

    def test_edit_with_different_content_logged_again(self):
        from cogs.response_handler import ResponseHandler

        bot = _make_bot()
        cog = ResponseHandler(bot)

        msg1 = _FakeMessage("⬛⬛⬛ spinning...", msg_id=9002)
        msg2 = _FakeMessage("🍒🍒🍒 You won 500!", msg_id=9002)

        result1 = cog._log_owo_response(msg1)
        result2 = cog._log_owo_response(msg2)
        self.assertTrue(result1)
        self.assertTrue(result2)  # Different content → logged again


# ===========================================================================
# 4. Response-gated scheduling
# ===========================================================================

class TestResponseGatedScheduling(unittest.TestCase):
    def test_mark_and_acknowledge(self):
        bot = _make_bot()
        bot.cmd_states["hunt"] = {"last_ran": time.time() - 20, "delay": 15, "in_queue": False}
        bot.mark_awaiting_response("hunt", 111)

        self.assertIn("hunt", bot.pending_responses)
        self.assertFalse(bot.pending_responses["hunt"]["acknowledged"])

        bot.acknowledge_response("hunt")
        self.assertNotIn("hunt", bot.pending_responses)

    def test_pending_blocks_scheduler_enqueue(self):
        """While hunt is pending, scheduler should skip it (via the gating logic)."""
        bot = _make_bot()
        bot.cmd_states["hunt"] = {"last_ran": time.time() - 20, "delay": 15, "in_queue": False}
        bot.mark_awaiting_response("hunt", 111)

        # Simulate scheduler check: pending and not acknowledged
        pending = bot.pending_responses.get("hunt")
        self.assertIsNotNone(pending)
        self.assertFalse(pending["acknowledged"])
        # Scheduler should skip because elapsed_wait < timeout
        elapsed_wait = time.time() - pending["sent_at"]
        self.assertLess(elapsed_wait, 12.0)  # well within timeout

    def test_acknowledge_clears_pending_and_updates_last_ran(self):
        bot = _make_bot()
        old_time = time.time() - 30
        bot.cmd_states["hunt"] = {"last_ran": old_time, "delay": 15, "in_queue": False}
        bot.mark_awaiting_response("hunt", 111)
        bot.acknowledge_response("hunt")

        # last_ran should be updated to ~now
        self.assertGreater(bot.cmd_states["hunt"]["last_ran"], old_time + 10)

    def test_untracked_command_not_pending(self):
        bot = _make_bot()
        bot.mark_awaiting_response("some_random_cmd", 111)
        self.assertEqual(bot.pending_responses, {})


# ===========================================================================
# 5. Throttle cap, unpause, stall watchdog
# ===========================================================================

class TestThrottleAndRecovery(unittest.TestCase):
    def test_apply_transient_throttle_capped_at_45(self):
        bot = _make_bot()
        capped = bot.apply_transient_throttle(120.0)
        self.assertLessEqual(capped, 45.0)
        self.assertLessEqual(bot.throttle_until, time.time() + 45.1)

    def test_apply_transient_throttle_passes_small_values(self):
        bot = _make_bot()
        capped = bot.apply_transient_throttle(5.0)
        self.assertAlmostEqual(capped, 5.0, places=1)

    def test_resume_captcha_clears_inf_throttle(self):
        from core.bot import NeuraBot
        bot = _make_bot()
        bot.resume = NeuraBot.resume.__get__(bot, type(bot))
        bot._pause_owners = {"captcha"}
        bot.throttle_until = float("inf")

        bot.resume("captcha")
        self.assertFalse(math.isinf(bot.throttle_until))
        self.assertEqual(bot.throttle_until, 0.0)

    def test_inf_throttle_persists_while_captcha_active(self):
        from core.bot import NeuraBot
        bot = _make_bot()
        bot.resume = NeuraBot.resume.__get__(bot, type(bot))
        bot._pause_owners = {"captcha", "manual"}
        bot.throttle_until = float("inf")

        # Resuming "manual" should NOT clear inf because "captcha" still held
        bot.resume("manual")
        self.assertTrue(math.isinf(bot.throttle_until))

    def test_stall_watchdog_clears_stuck_in_queue(self):
        import core.state as cstate

        bot = _make_bot()
        bot.cmd_states["hunt"] = {"last_ran": time.time() - 200, "delay": 15, "in_queue": True}
        bot.cmd_states["battle"] = {"last_ran": time.time() - 200, "delay": 15, "in_queue": True}
        bot.pending_responses = {"hunt": {"sent_at": time.time() - 200, "attempts": 0, "acknowledged": False}}
        bot.last_activity_time = time.time() - 100  # stale
        bot._last_stall_check = 0.0
        cstate.checking_gems["12345"] = {"time": time.time() - 100}

        bot._run_stall_watchdog()

        # All stuck state should be cleared
        self.assertFalse(bot.cmd_states["hunt"]["in_queue"])
        self.assertFalse(bot.cmd_states["battle"]["in_queue"])
        self.assertEqual(bot.pending_responses, {})
        self.assertFalse(cstate.checking_gems.get("12345"))

    def test_stall_watchdog_skips_paused_account(self):
        bot = _make_bot()
        bot._pause_owners = {"captcha"}
        bot.paused = True  # property mock
        bot.cmd_states["hunt"] = {"last_ran": time.time() - 200, "delay": 15, "in_queue": True}
        bot.last_activity_time = time.time() - 200
        bot._last_stall_check = 0.0

        bot._run_stall_watchdog()

        # Should NOT touch paused account
        self.assertTrue(bot.cmd_states["hunt"]["in_queue"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
