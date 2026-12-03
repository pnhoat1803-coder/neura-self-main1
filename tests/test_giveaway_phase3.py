import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace

import discord

from cogs.giveaway import Giveaway
from core.bot import NeuraBot
from utils import history_tracker as ht


class _FakeButton:
    def __init__(self, *, disabled: bool = False, url: str | None = None, on_click=None):
        self.disabled = disabled
        self.url = url
        self._on_click = on_click
        self.clicks = 0

    async def click(self):
        if self._on_click is not None:
            return await self._on_click(self)
        self.clicks += 1
        return None


class _FakeActionRow:
    def __init__(self, children):
        self.children = list(children)


def _make_giveaway_message(
    msg_id: int,
    channel_id: int,
    *,
    author_id: int = 408785106942164992,
    embed_author_name: str | None = "OwO — A New Giveaway Appeared!",
    buttons: list[_FakeButton] | None = None,
    channel_name: str = "owo-giveaways",
):
    embeds = []
    if embed_author_name is not None:
        embeds.append(SimpleNamespace(author=SimpleNamespace(name=embed_author_name)))
    components = [_FakeActionRow(buttons)] if buttons is not None else []
    return SimpleNamespace(
        id=msg_id,
        channel=SimpleNamespace(id=channel_id, name=channel_name),
        author=SimpleNamespace(id=author_id, name="OwO"),
        embeds=embeds,
        components=components,
    )


class _FakeChannel:
    def __init__(self, channel_id: int, messages: list, name: str = "owo-giveaways"):
        self.id = channel_id
        self.name = name
        self._messages = list(messages)
        self.guild = None

    async def history(self, limit: int = 6):
        for msg in self._messages[:limit]:
            yield msg


class TestGiveawayPhase3(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_giveaway.db")
        ht.init_db(db_path=self.db_path)

    def tearDown(self):
        self.tmpdir.cleanup()

    def _make_bot(
        self,
        uid: str = "111222333444555666",
        *,
        channels=None,
        join_delay=None,
        enabled: bool = True,
    ) -> NeuraBot:
        bot = NeuraBot(token="tok.abc.def", channels=[999999])
        bot._connection.user = SimpleNamespace(
            id=int(uid), name=f"Tester_{uid[-3:]}", display_name="Tester"
        )
        bot.user_id = uid
        bot.username = f"Tester_{uid[-3:]}"
        bot.is_ready = True
        bot.config["core"] = {"monitor_bot_id": 408785106942164992, "prefix": "owo"}
        bot.config["commands"]["giveaway"] = {
            "enabled": enabled,
            "channels": channels if channels is not None else [1001, "1002"],
            "cooldown": 2,
            "join_delay": join_delay if join_delay is not None else [0.0, 0.0],
            "backfill_limit": 6,
        }
        return bot

    async def test_detection_and_channel_filtering(self):
        bot = self._make_bot(channels=[1001, "1002"])
        cog = Giveaway(
            bot,
            db_path=self.db_path,
            startup_stagger=(0.0, 0.0),
            backfill_spacing=(0.0, 0.0),
        )

        btn_1 = _FakeButton()
        btn_2 = _FakeButton()
        btn_other_ch = _FakeButton()
        btn_non_ga = _FakeButton()
        btn_spoof = _FakeButton()

        await cog.on_message(_make_giveaway_message(101, 1001, buttons=[btn_1]))
        await cog.on_message(_make_giveaway_message(102, 1002, buttons=[btn_2]))
        await cog.on_message(_make_giveaway_message(103, 9999, buttons=[btn_other_ch]))
        await cog.on_message(
            _make_giveaway_message(
                104,
                1001,
                embed_author_name="OwO — Hunt Results",
                buttons=[btn_non_ga],
            )
        )
        await cog.on_message(
            _make_giveaway_message(105, 1001, author_id=777777, buttons=[btn_spoof])
        )

        pending = list(cog._pending_tasks.values())
        if pending:
            await asyncio.gather(*pending)

        self.assertEqual(btn_1.clicks, 1)
        self.assertEqual(btn_2.clicks, 1)
        self.assertEqual(btn_other_ch.clicks, 0)
        self.assertEqual(btn_non_ga.clicks, 0)
        self.assertEqual(btn_spoof.clicks, 0)
        self.assertTrue(ht.has_joined_giveaway(bot.user_id, "101", db_path=self.db_path))
        self.assertTrue(ht.has_joined_giveaway(bot.user_id, "102", db_path=self.db_path))
        self.assertFalse(ht.has_joined_giveaway(bot.user_id, "103", db_path=self.db_path))

        # Verify channels_to_join alias normalization
        bot.config["commands"]["giveaway"].pop("channels", None)
        bot.config["commands"]["giveaway"]["channels_to_join"] = ["2001", 2002, "bad", 2001]
        self.assertEqual(cog._get_target_channels(), [2001, 2002])

    async def test_sqlite_deduplication_and_multi_account_isolation(self):
        bot_a = self._make_bot(uid="111000111000111001", channels=[1001])
        bot_b = self._make_bot(uid="222000222000222002", channels=[1001])

        btn_a = _FakeButton()
        msg_a = _make_giveaway_message(501, 1001, buttons=[btn_a])
        bot_a.get_channel = lambda cid: _FakeChannel(1001, [msg_a]) if cid == 1001 else None

        cog_a = Giveaway(
            bot_a,
            db_path=self.db_path,
            startup_stagger=(0.0, 0.0),
            backfill_spacing=(0.0, 0.0),
        )
        await cog_a.on_message(msg_a)
        if cog_a._pending_tasks:
            await asyncio.gather(*cog_a._pending_tasks.values())
        self.assertEqual(btn_a.clicks, 1)

        # Re-firing on_message and running backfill on Account A must NOT click again.
        await cog_a.on_message(msg_a)
        if cog_a._pending_tasks:
            await asyncio.gather(*cog_a._pending_tasks.values())
        await cog_a._backfill_recent_giveaways(stagger=False)
        self.assertEqual(btn_a.clicks, 1)

        # Account B shares the same SQLite DB and must join msg 501 independently.
        btn_b = _FakeButton()
        msg_b = _make_giveaway_message(501, 1001, buttons=[btn_b])
        bot_b.get_channel = lambda cid: _FakeChannel(1001, [msg_b]) if cid == 1001 else None
        cog_b = Giveaway(
            bot_b,
            db_path=self.db_path,
            startup_stagger=(0.0, 0.0),
            backfill_spacing=(0.0, 0.0),
        )
        await cog_b._backfill_recent_giveaways(stagger=False)
        self.assertEqual(btn_b.clicks, 1)
        self.assertTrue(ht.has_joined_giveaway(bot_a.user_id, "501", db_path=self.db_path))
        self.assertTrue(ht.has_joined_giveaway(bot_b.user_id, "501", db_path=self.db_path))

    async def test_captcha_pause_guard_before_and_after_jitter(self):
        bot = self._make_bot(channels=[1001], join_delay=[0.08, 0.08])
        cog = Giveaway(
            bot,
            db_path=self.db_path,
            startup_stagger=(0.0, 0.0),
            backfill_spacing=(0.0, 0.0),
        )

        # Guard 1: captcha pause active BEFORE detection.
        bot.pause("captcha")
        btn_pre = _FakeButton()
        await cog.on_message(_make_giveaway_message(601, 1001, buttons=[btn_pre]))
        self.assertEqual(len(cog._pending_tasks), 0)
        self.assertEqual(btn_pre.clicks, 0)
        self.assertFalse(ht.has_joined_giveaway(bot.user_id, "601", db_path=self.db_path))

        # Guard 2: captcha pause fires DURING jitter sleep.
        bot.resume("captcha")
        btn_mid = _FakeButton()
        await cog.on_message(_make_giveaway_message(602, 1001, buttons=[btn_mid]))
        self.assertIn("602", cog._pending_tasks)
        task = cog._pending_tasks["602"]
        await asyncio.sleep(0.02)
        bot.pause("captcha")
        result = await task
        self.assertFalse(result)
        self.assertEqual(btn_mid.clicks, 0)
        self.assertFalse(ht.has_joined_giveaway(bot.user_id, "602", db_path=self.db_path))

    async def test_disabled_button_and_http_exception_resilience(self):
        bot = self._make_bot(channels=[1001], join_delay=[0.0, 0.0])
        cog = Giveaway(
            bot,
            db_path=self.db_path,
            startup_stagger=(0.0, 0.0),
            backfill_spacing=(0.0, 0.0),
        )

        # Disabled button only -> skipped and marked ended.
        btn_disabled_only = _FakeButton(disabled=True)
        await cog.on_message(_make_giveaway_message(701, 1001, buttons=[btn_disabled_only]))
        self.assertEqual(btn_disabled_only.clicks, 0)
        self.assertIn("701", cog._ended_ids)

        # Mixed row -> skips disabled button, clicks enabled button.
        btn_disabled = _FakeButton(disabled=True)
        btn_enabled = _FakeButton(disabled=False)
        await cog.on_message(
            _make_giveaway_message(702, 1001, buttons=[btn_disabled, btn_enabled])
        )
        if cog._pending_tasks:
            await asyncio.gather(*cog._pending_tasks.values())
        self.assertEqual(btn_disabled.clicks, 0)
        self.assertEqual(btn_enabled.clicks, 1)

        # HTTPException (404 / 10008 ended/deleted giveaway) -> caught cleanly, not recorded.
        async def _raise_404(_btn):
            raise discord.HTTPException(
                SimpleNamespace(status=404, reason="Not Found"),
                {"code": 10008, "message": "Unknown Message"},
            )

        btn_404 = _FakeButton(on_click=_raise_404)
        msg_404 = _make_giveaway_message(703, 1001, buttons=[btn_404])
        await cog.on_message(msg_404)
        pending = list(cog._pending_tasks.values())
        results = await asyncio.gather(*pending) if pending else []
        self.assertEqual(results, [False])
        self.assertFalse(ht.has_joined_giveaway(bot.user_id, "703", db_path=self.db_path))
        self.assertIn("703", cog._ended_ids)

    async def test_lifecycle_cancellation_and_live_reload(self):
        bot = self._make_bot(channels=[1001], join_delay=[5.0, 5.0])
        self.assertIn("Giveaway", bot._cogs_for_config_changes({"commands.giveaway.enabled"}))

        cog = Giveaway(
            bot,
            db_path=self.db_path,
            startup_stagger=(0.0, 0.0),
            backfill_spacing=(0.0, 0.0),
        )

        btn_1 = _FakeButton()
        await cog.on_message(_make_giveaway_message(801, 1001, buttons=[btn_1]))
        task_1 = cog._pending_tasks["801"]
        self.assertFalse(task_1.done())

        # Disabling via live config reload cancels pending jitter tasks cleanly.
        bot.config["commands"]["giveaway"]["enabled"] = False
        await cog.register_actions()
        self.assertTrue(task_1.cancelled())
        self.assertEqual(cog._pending_tasks, {})
        self.assertEqual(btn_1.clicks, 0)

        # Re-enable and verify cog_unload cancels pending tasks cleanly.
        bot.config["commands"]["giveaway"]["enabled"] = True
        btn_2 = _FakeButton()
        await cog.on_message(_make_giveaway_message(802, 1001, buttons=[btn_2]))
        task_2 = cog._pending_tasks["802"]
        await cog.cog_unload()
        self.assertTrue(task_2.cancelled())
        self.assertEqual(cog._pending_tasks, {})
        self.assertEqual(btn_2.clicks, 0)


if __name__ == "__main__":
    unittest.main()
