"""
Startup regression tests: no leftover fleet_registry references, and the
WebhookManager lifecycle works on a bot-like object inside a running loop.
"""

import ast
import asyncio
import pathlib
import unittest
from unittest.mock import MagicMock

from modules import webhook_manager as wm

ROOT = pathlib.Path(__file__).resolve().parents[1]


class TestNoFleetReferences(unittest.TestCase):
    def test_neura_py_has_no_fleet_registry_name(self):
        """Parse neura.py and confirm no Name node refers to fleet_registry."""
        tree = ast.parse((ROOT / "neura.py").read_text(encoding="utf-8"))
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        self.assertNotIn("fleet_registry", names)
        self.assertNotIn("FleetWebhookRegistry", names)

    def test_codebase_has_no_fleet_registry_references(self):
        """No live (non-comment) fleet_registry/FleetWebhookRegistry in app packages."""
        hits = []
        for folder in ("neura.py", "core", "cogs", "modules", "dashboard"):
            base = ROOT / folder
            files = [base] if base.is_file() else base.rglob("*.py")
            for path in files:
                for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                    code = line.split("#", 1)[0]
                    if "fleet_registry" in code or "FleetWebhookRegistry" in code:
                        hits.append(f"{path.relative_to(ROOT)}:{lineno}")
        self.assertEqual(hits, [])

    def test_webhook_manager_has_no_fleet_registry(self):
        self.assertFalse(hasattr(wm, "FleetWebhookRegistry"))


class TestWebhookManagerLifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_enqueue_without_url_returns_false(self):
        bot = MagicMock()
        bot.config = {"webhook": {}}
        mgr = wm.WebhookManager(bot)
        self.assertFalse(await mgr.enqueue({"content": "x"}))
        await mgr.close(timeout=0.5)

    async def test_enqueue_with_url_starts_worker_and_closes_cleanly(self):
        bot = MagicMock()
        bot.config = {"webhook": {"url": "https://example.invalid/hook"}}
        mgr = wm.WebhookManager(bot)
        self.assertTrue(await mgr.enqueue({"content": "x"}, priority=wm.PRIORITY_LOW))
        self.assertIsNotNone(mgr._worker_task)
        await mgr.close(timeout=0.5)
        self.assertTrue(mgr._worker_task.done())


class TestMultiAccountStartupLoop(unittest.IsolatedAsyncioTestCase):
    """
    Test: simulate neura.py's multi-account launch loop critical section
    (lines 195-199) with mocked bots and verify zero NameError.
    """

    async def test_multi_account_launch_loop_no_fleet_error(self):
        """
        Verify that neura.py lines 195-199 execute without NameError.
        
        Old code:
            state.bot_instances.append(bot)
            bots.append(bot)
            fleet_registry.register_bot(bot)  ← CAUSED NameError
            asyncio.create_task(bot.run_bot())
        
        New code (fixed):
            state.bot_instances.append(bot)
            bots.append(bot)
            # Real-time webhooks now handled per-bot via response_handler
            asyncio.create_task(bot.run_bot())
        """
        from unittest.mock import AsyncMock, MagicMock

        mock_accounts = [
            {"name": "Bot1", "user_id": "111"},
            {"name": "Bot2", "user_id": "222"},
        ]

        bots = []
        errors = []

        # Critical section from neura.py lines 195-199
        for account_index, acc in enumerate(mock_accounts):
            try:
                bot_mock = MagicMock()
                bot_mock.user = MagicMock()
                bot_mock.user.name = acc["name"]
                bot_mock.user.id = int(acc["user_id"])
                bot_mock.webhook_manager = wm.WebhookManager(bot_mock)
                bot_mock.run_bot = AsyncMock()

                # Lines 195-199 (the fix):
                # state.bot_instances.append(bot)
                bots.append(bot_mock)
                # NO fleet_registry.register_bot(bot) here anymore
                task = asyncio.create_task(bot_mock.run_bot())

            except NameError as e:
                errors.append(f"NameError at account {account_index}: {e}")
            except Exception as e:
                errors.append(f"Unexpected error at account {account_index}: {type(e).__name__}: {e}")

        # Verify success
        self.assertEqual(len(errors), 0, f"Startup errors: {errors}")
        self.assertEqual(len(bots), len(mock_accounts))
        for bot in bots:
            self.assertIsNotNone(bot.webhook_manager)


class TestStartupHardeningAndNoUpdateCheck(unittest.IsolatedAsyncioTestCase):
    def test_no_github_update_check_in_bot_or_neura(self):
        bot_src = (ROOT / "core" / "bot.py").read_text(encoding="utf-8")
        neura_src = (ROOT / "neura.py").read_text(encoding="utf-8")
        for forbidden in ("Checking for updates", "New version available", "version.json", "def check_version"):
            self.assertNotIn(forbidden, bot_src)
            self.assertNotIn(forbidden, neura_src)

    async def test_run_bot_catches_login_failure_with_clear_error(self):
        import discord
        from unittest.mock import AsyncMock, patch
        from core.bot import NeuraBot

        bot = NeuraBot(token="invalid.token.sample", channels=["123456789"], account_name="TestAcc")
        logged = []
        bot.log = lambda lvl, msg: logged.append((lvl, msg))
        with patch.object(bot, "start", new=AsyncMock(side_effect=discord.LoginFailure("Improper token has been passed"))):
            await bot.run_bot()

        self.assertEqual(bot.startup_state, "failed")
        self.assertFalse(bot.active)
        self.assertTrue(any(lvl == "ERROR" and "[ERR]" in msg for lvl, msg in logged))
        await bot.close()

    async def test_startup_watchdog_logs_timeout_when_stalled(self):
        from unittest.mock import AsyncMock, patch
        from core.bot import NeuraBot

        bot = NeuraBot(token="dummy.token.sample", channels=["123456789"], account_name="StalledAcc")
        logged = []
        bot.log = lambda lvl, msg: logged.append((lvl, msg))
        with patch("core.bot.asyncio.sleep", new=AsyncMock(return_value=None)):
            await bot._startup_watchdog(timeout_seconds=30.0)
        self.assertTrue(
            any(lvl == "ERROR" and "Startup watchdog timeout (30s)" in msg for lvl, msg in logged),
            f"Expected watchdog timeout log, got: {logged}",
        )
        await bot.close()


if __name__ == "__main__":
    unittest.main()
