"""Multi-account AutoVote startup: Account 1 (account_index=0) must run its vote check.

Regression guard for "AutoVote never runs on Account 1". Simulates a fleet where
Account 1 and Account 2 both have AutoVote enabled and no prior topgg_votes row,
then asserts Account 1 actually performs a vote attempt and emits [AUTOVOTE] status.
"""

import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from cogs.auto_vote import AutoVote, _reset_fleet_pacer, reset_egress_cooldowns
from core.bot import NeuraBot
from modules.topgg_client import TopGGVoteResult
from utils import history_tracker as ht
from utils.vote_pacer import reset_global_pacer

ACC1_UID = "111222333444555666"
ACC2_UID = "222333444555666777"
ACC1_TOKEN = "tok-account-one"
ACC2_TOKEN = "tok-account-two"


class _RecordingClient:
    """Fake TopGGClient; records vote attempts keyed by Discord token."""

    attempts: list[str] = []

    def __init__(self, token, proxy=None, bot_config=None):
        self._token = token

    async def open(self):
        pass

    async def close(self):
        pass

    def get_session_token(self):
        return None

    def export_cookies(self):
        return {}

    async def vote(self, cached_cookies=None):
        _RecordingClient.attempts.append(self._token)
        return TopGGVoteResult(success=True, new_vote_count=1)


def _make_bot(uid: str, token: str, account_index: int, name: str):
    bot = NeuraBot(token=token, channels=[123456], account_index=account_index, account_name=name)
    bot._connection.user = SimpleNamespace(id=int(uid), name=name, display_name=name)
    bot.user_id = uid
    bot.username = name
    bot.neura_ready = True
    bot.paused = False
    bot.active = True
    bot.config["auto_vote"] = {
        "enabled": True,
        "cooldown_hours": [12, 14],
        "jitter_seconds": [0, 0],
        "fleet_stagger_seconds": [0.01, 0.01],
        "use_account_proxy": False,
        "proxy": "",
        "webhook_notify": False,
    }
    bot.log_lines: list[str] = []

    def _capture(level, message, *args, **kwargs):
        bot.log_lines.append(f"{level} {message}")

    bot.log = _capture
    return bot


def _fast_uniform(a, b):
    # Collapse the 5-15s initial stagger so the loop reaches the vote check quickly.
    if (a, b) == (5.0, 15.0):
        return 0.01
    return a


class TestAutoVoteAccount1MultiAccount(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _reset_fleet_pacer()
        reset_global_pacer()
        reset_egress_cooldowns()
        _RecordingClient.attempts = []
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "autovote_acc1.db")
        ht.init_db(db_path=self.db_path)

    def tearDown(self):
        _reset_fleet_pacer()
        reset_global_pacer()
        reset_egress_cooldowns()
        self.tmpdir.cleanup()

    async def test_account1_and_account2_both_run_vote_check(self):
        bot1 = _make_bot(ACC1_UID, ACC1_TOKEN, account_index=0, name="Account1")
        bot2 = _make_bot(ACC2_UID, ACC2_TOKEN, account_index=1, name="Account2")
        cog1 = AutoVote(bot1, db_path=self.db_path, client_cls=_RecordingClient)
        cog2 = AutoVote(bot2, db_path=self.db_path, client_cls=_RecordingClient)

        self.assertTrue(cog1._get_cfg().get("enabled"))
        self.assertTrue(cog2._get_cfg().get("enabled"))

        with patch("cogs.auto_vote.random.uniform", side_effect=_fast_uniform):
            await cog1.register_actions()
            await cog2.register_actions()
            self.assertIsNotNone(cog1._vote_task)
            self.assertIsNotNone(cog2._vote_task)

            # Poll until both accounts have finished persisting their vote (bounded wait).
            for _ in range(200):
                r1 = ht.get_topgg_vote(ACC1_UID, db_path=self.db_path)
                r2 = ht.get_topgg_vote(ACC2_UID, db_path=self.db_path)
                if (
                    ACC1_TOKEN in _RecordingClient.attempts
                    and ACC2_TOKEN in _RecordingClient.attempts
                    and r1 and r1["total_votes"] >= 1
                    and r2 and r2["total_votes"] >= 1
                ):
                    break
                await asyncio.sleep(0.02)

        for cog in (cog1, cog2):
            cog._vote_task.cancel()
            try:
                await cog._vote_task
            except asyncio.CancelledError:
                pass

        self.assertIn(ACC1_TOKEN, _RecordingClient.attempts, "Account 1 never executed a vote check")
        self.assertIn(ACC2_TOKEN, _RecordingClient.attempts, "Account 2 never executed a vote check")

        acc1_logs = [l for l in bot1.log_lines if "[AUTOVOTE]" in l or l.startswith("AUTOVOTE")]
        self.assertTrue(
            any("Starting vote check" in l for l in bot1.log_lines),
            f"Account 1 missing 'Starting vote check' status; logs={bot1.log_lines}",
        )
        self.assertTrue(any("Account1" in l and "AutoVote" in l for l in bot1.log_lines))
        self.assertTrue(acc1_logs, "Account 1 emitted no AUTOVOTE diagnostics")

    async def test_account1_disabled_logs_explicit_reason(self):
        bot1 = _make_bot(ACC1_UID, ACC1_TOKEN, account_index=0, name="Account1")
        bot1.config["auto_vote"]["enabled"] = False
        cog1 = AutoVote(bot1, db_path=self.db_path, client_cls=_RecordingClient)
        await cog1.register_actions()
        self.assertIsNone(cog1._vote_task)
        self.assertTrue(any("Disabled in config" in l for l in bot1.log_lines))


if __name__ == "__main__":
    unittest.main()
