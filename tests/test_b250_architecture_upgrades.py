"""Comprehensive tests for Phase 1 (Stealth/Anti-Captcha), Phase 2 (AutoVote), and Phase 3 (Gateway/I/O)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

DEV_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if DEV_ROOT not in sys.path:
    sys.path.insert(0, DEV_ROOT)


class _DummyChannel:
    def __init__(self, cid: int = 123456):
        self.id = cid
        self.sent: list[str] = []

    @asynccontextmanager
    async def typing(self):
        yield

    async def send(self, content: str):
        self.sent.append(content)
        return SimpleNamespace(id=999, content=content)


def _make_bot(uid: str = "111222333444555666", name: str = "TestBot"):
    from core.bot import NeuraBot
    from core.defaults import get_default_settings

    bot = NeuraBot(token=f"tok.{uid}.fake", channels=[123456], account_name=name)
    bot._connection.user = SimpleNamespace(id=int(uid), name=name, display_name=name)
    bot.user_id = uid
    bot.username = name
    bot.display_name = name
    bot.neura_ready = True
    bot.active = True
    bot.warmup_until = 0.0
    bot.throttle_until = 0.0
    bot.config = get_default_settings()
    bot.log_lines = []
    bot.log = lambda lvl, msg: bot.log_lines.append((lvl, msg))
    return bot


class TestPhase1StealthAndAntiCaptcha(unittest.IsolatedAsyncioTestCase):
    def test_normalize_time_preserves_seconds_over_two(self):
        from modules.neura_human import normalize_time, validate_pair

        self.assertEqual(normalize_time(2.2), 2.2)
        self.assertEqual(normalize_time(5.0), 5.0)
        self.assertEqual(validate_pair(1.0, 2.2), (1.0, 2.2))
        self.assertEqual(validate_pair(3.5, 2.0), (2.0, 3.5))

    def test_human_break_config_resolves_interval_min_and_duration_min(self):
        from core.defaults import get_human_breaks_cfg
        from modules.neura_human import _resolve_break_minutes

        cfg = {"stealth": {"human_break": {"enabled": True, "interval_min": 30, "duration_min": 7}}}
        hb = get_human_breaks_cfg(cfg)
        self.assertEqual(hb, {"enabled": True, "interval_min": 30, "duration_min": 7})
        enabled, interval_sec, duration_sec = _resolve_break_minutes(hb)
        self.assertTrue(enabled)
        self.assertEqual(interval_sec, 1800.0)
        self.assertEqual(duration_sec, 420.0)

        # Fallback to legacy keys
        hb_legacy = {"enabled": True, "every_minutes": 20, "duration_minutes": 5}
        self.assertEqual(_resolve_break_minutes(hb_legacy), (True, 1200.0, 300.0))

    async def test_human_break_runs_even_when_typing_disabled_or_skip_typing(self):
        bot = _make_bot()
        bot.config["stealth"]["typing_enabled"] = False
        bot.config["stealth"]["human_break"] = {"enabled": True, "interval_min": 1, "duration_min": 0.01}
        bot.config["advanced_overrides"] = {"between_commands": [0.0, 0.0]}
        bot.grind_active_time = 120.0
        bot.last_break_check = 0.0

        ch = _DummyChannel(123456)
        bot.get_channel = lambda cid: ch

        with patch("modules.neura_human.asyncio.sleep", new=AsyncMock()) as sleep_mock:
            ok = await bot._send_safe("owo hunt", skip_typing=True)
        self.assertTrue(ok)
        self.assertEqual(ch.sent, ["owo hunt"])
        self.assertEqual(bot.last_break_check, 120.0)
        self.assertTrue(any("Break started" in msg for _lvl, msg in bot.log_lines))
        self.assertGreaterEqual(sleep_mock.await_count, 1)

    async def test_mistake_rate_sends_typo_then_correction(self):
        from modules.neura_human import NeuraHuman

        bot = _make_bot()
        bot.config["stealth"]["typing_enabled"] = True
        bot.config["stealth"]["human_break"]["enabled"] = False
        bot.config["stealth"]["speed_custom"] = {
            "enabled": True,
            "reaction_min": 0.01,
            "reaction_max": 0.01,
            "key_delay_min": 0.0,
            "key_delay_max": 0.0,
            "enter_delay_min": 0.0,
            "enter_delay_max": 0.0,
            "mistake_rate": 1.0,
        }
        ch = _DummyChannel(123456)
        with patch("modules.neura_human.asyncio.sleep", new=AsyncMock()):
            ok = await NeuraHuman.neura_send(bot, ch, "owo hunt")
        self.assertTrue(ok)
        self.assertEqual(len(ch.sent), 2)
        self.assertNotEqual(ch.sent[0], "owo hunt")
        self.assertEqual(ch.sent[1], "owo hunt")

    async def test_send_safe_enforces_between_commands_when_typing_disabled(self):
        bot = _make_bot()
        bot.config["stealth"]["typing_enabled"] = False
        bot.config["stealth"]["human_break"]["enabled"] = False
        bot.config["advanced_overrides"] = {"between_commands": [0.08, 0.08]}
        ch = _DummyChannel(123456)
        bot.get_channel = lambda cid: ch

        self.assertTrue(await bot._send_safe("owo hunt"))
        t0 = time.monotonic()
        self.assertTrue(await bot._send_safe("owo battle"))
        elapsed = time.monotonic() - t0
        self.assertGreaterEqual(elapsed, 0.06)

    async def test_captcha_stats_paced_wait_multipliers(self):
        from core.captcha_stats import CaptchaStats, paced_wait

        with tempfile.TemporaryDirectory() as td:
            now = 10000.0
            stats = CaptchaStats(path=os.path.join(td, "cs.json"), clock=lambda: now)
            bot = _make_bot("9001", "PacedBot")

            self.assertEqual(await paced_wait(bot, 10.0, stats=stats), 10.0)
            stats.record_captcha("9001", ts=now - 60)
            stats.record_captcha("9001", ts=now - 30)
            self.assertEqual(await paced_wait(bot, 10.0, stats=stats), 12.5)
            stats.record_captcha("9001", ts=now - 20)
            self.assertEqual(await paced_wait(bot, 10.0, stats=stats), 15.0)
            stats.record_captcha("9001", ts=now - 10)
            self.assertEqual(await paced_wait(bot, 10.0, stats=stats), 17.5)

    def test_wave_shield_holds_siblings_and_releases(self):
        from core.captcha_wave import WaveShield

        timers: list[tuple[float, object, tuple]] = []

        class _FakeTimer:
            def __init__(self, delay, fn, args=()):
                self.delay = delay
                self.fn = fn
                self.args = args
                self.daemon = False

            def start(self):
                timers.append((self.delay, self.fn, self.args))

        b1 = _make_bot("101", "A")
        b2 = _make_bot("102", "B")
        b3 = _make_bot("103", "C")
        b4 = _make_bot("104", "Sibling")
        b1.pause("captcha")

        shield = WaveShield(
            clients_fn=lambda: [b1, b2, b3, b4],
            clock=lambda: 1000.0,
            wall_clock=lambda: 1000.0,
            timer=_FakeTimer,
            log=lambda _msg: None,
            deepsleep_holding_fn=lambda _c: False,
        )
        self.assertFalse(shield.note_captcha("101"))
        self.assertFalse(shield.note_captcha("102"))
        self.assertTrue(shield.note_captcha("103"))
        self.assertTrue(b4.is_paused_by("wave_hold"))
        self.assertFalse(b1.is_paused_by("wave_hold"))
        self.assertEqual(len(timers), 1)
        _delay, fn, args = timers[0]
        fn(*args)
        self.assertFalse(b4.is_paused_by("wave_hold"))

    async def test_deepsleep_manager_cycle_and_captcha_exemption(self):
        from core.deepsleep_manager import DeepSleepManager

        now = 1000.0
        with tempfile.TemporaryDirectory() as td:
            mgr = DeepSleepManager(
                settings={
                    "enabled": True,
                    "run_duration_minutes": [1, 1],
                    "sleep_duration_minutes": [2, 2],
                    "wake_up_jitter_seconds": [0, 0],
                },
                path=os.path.join(td, "ds.json"),
                clock=lambda: now,
            )
            mgr.restore()
            self.assertFalse(mgr.sleeping())

            now = 1061.0
            mgr.tick()
            self.assertTrue(mgr.sleeping())

            b_normal = _make_bot("201", "Normal")
            b_captcha = _make_bot("202", "Captcha")
            b_captcha.pause("captcha")

            self.assertTrue(mgr.holding(b_normal))
            self.assertFalse(mgr.holding(b_captcha))

            now = 1200.0
            mgr.tick()
            self.assertFalse(mgr.sleeping())
            self.assertFalse(mgr.holding(b_normal))


class TestPhase2AutoVoteFixes(unittest.IsolatedAsyncioTestCase):
    def test_get_api_keys_auto_vote_precedence_and_tiered_generic_key(self):
        from core.defaults import get_api_keys

        cfg = {
            "security": {
                "captcha_solver": {
                    "service": "tiered",
                    "api_key": "CAP-GENERIC-KEY",
                    "yescaptcha_api_key": "sec_yc",
                }
            },
            "auto_vote": {
                "yescaptcha_api_key": "vote_yc",
            },
        }
        sec_keys = get_api_keys(cfg, prefer_auto_vote=False)
        self.assertEqual(sec_keys["yescaptcha"], "sec_yc")
        self.assertEqual(sec_keys["capsolver"], "CAP-GENERIC-KEY")

        vote_keys = get_api_keys(cfg, prefer_auto_vote=True)
        self.assertEqual(vote_keys["yescaptcha"], "vote_yc")
        self.assertEqual(vote_keys["capsolver"], "CAP-GENERIC-KEY")

    def test_yescaptcha_proxy_fields_normalizes_socks5h(self):
        from modules.topgg_client import _yescaptcha_proxy_fields

        fields = _yescaptcha_proxy_fields("socks5h://user:pass@proxy.local:1080")
        self.assertEqual(fields["proxyType"], "socks5")
        self.assertEqual(fields["proxyAddress"], "proxy.local")
        self.assertEqual(fields["proxyPort"], 1080)

    async def test_topgg_429_and_egress_cooldown_breaker(self):
        from cogs.auto_vote import (
            AutoVote,
            egress_cooldown_remaining,
            normalize_egress_key,
            reset_egress_cooldowns,
        )
        from modules.topgg_client import TopGGClient, TopGGRateLimitError
        from utils import history_tracker as ht
        from utils.vote_pacer import VotePacer, reset_global_pacer

        reset_egress_cooldowns()
        reset_global_pacer()

        class _429Session:
            def __init__(self, **kwargs):
                self.cookies = SimpleNamespace(get=lambda *a, **k: None, set=lambda *a, **k: None, items=lambda: [])

            async def get(self, url, **kwargs):
                return SimpleNamespace(status_code=429, headers={"Retry-After": "120"}, text="rate limited")

            async def post(self, url, **kwargs):
                return SimpleNamespace(status_code=429, headers={"Retry-After": "120"}, text="rate limited")

            async def close(self):
                pass

        client = TopGGClient("tok.429.test", session_factory=_429Session)
        res = await client.vote()
        await client.close()
        self.assertTrue(res.rate_limited)
        self.assertEqual(res.retry_after_seconds, 120.0)

        with tempfile.TemporaryDirectory() as td:
            db_path = os.path.join(td, "v429.db")
            ht.init_db(db_path=db_path)
            bot = _make_bot("7771", "RLBot")
            bot.config["auto_vote"] = {"enabled": True, "use_account_proxy": False, "proxy": "http://u:p@1.2.3.4:8080"}

            class _429Client:
                calls = 0

                def __init__(self, *a, **k):
                    pass

                async def open(self):
                    pass

                async def close(self):
                    pass

                def get_session_token(self):
                    return None

                def export_cookies(self):
                    return {}

                async def vote(self, cached_cookies=None):
                    _429Client.calls += 1
                    from modules.topgg_client import TopGGVoteResult

                    return TopGGVoteResult(status="ERROR", error="HTTP 429 rate limited", rate_limited=True, retry_after_seconds=90.0)

            cog = AutoVote(bot, db_path=db_path, client_cls=_429Client)
            r1 = await cog._vote_once()
            self.assertTrue(r1.rate_limited)
            self.assertGreater(egress_cooldown_remaining("http://u:p@1.2.3.4:8080"), 3500.0)
            # Second account sharing the same egress short-circuits without hitting Top.gg
            bot2 = _make_bot("7772", "RLBot2")
            bot2.config["auto_vote"] = {"enabled": True, "use_account_proxy": False, "proxy": "http://u:p@1.2.3.4:8080"}
            cog2 = AutoVote(bot2, db_path=db_path, client_cls=_429Client)
            r2 = await cog2._vote_once()
            self.assertTrue(r2.rate_limited)
            self.assertEqual(_429Client.calls, 1)
            self.assertEqual(normalize_egress_key("http://u:p@1.2.3.4:8080/"), "http://u:p@1.2.3.4:8080")
            reset_egress_cooldowns()

        # Verify VotePacer bounds concurrency
        pacer = VotePacer(stack_size=2, stagger_min=0.0, stagger_max=0.0)
        peak = 0
        active = 0

        async def _worker():
            nonlocal peak, active
            async with pacer.slot():
                active += 1
                peak = max(peak, active)
                await asyncio.sleep(0.03)
                active -= 1

        await asyncio.gather(*[_worker() for _ in range(5)])
        self.assertLessEqual(peak, 2)


class TestPhase3GatewayAndIOEfficiency(unittest.IsolatedAsyncioTestCase):
    def test_gateway_options_and_target_filter(self):
        from core.gateway_options import gateway_options
        from core.target_filter import event_wanted, raw_message_wanted

        opts = gateway_options(
            {"lean": True, "guild_subscriptions": False, "chunk_guilds": False, "max_messages": 0},
            supported={"guild_subscriptions", "chunk_guilds_at_startup", "max_messages"},
        )
        self.assertEqual(
            opts,
            {"guild_subscriptions": False, "chunk_guilds_at_startup": False, "max_messages": None},
        )
        self.assertEqual(gateway_options({"lean": False}), {})

        bot = _make_bot("5555", "FilterBot")
        bot.channel_id = 111
        bot.channels = [111]
        bot.config["commands"]["boss"]["enabled"] = False
        bot.config["commands"]["giveaway"]["enabled"] = True
        bot.config["commands"]["giveaway"]["channels"] = [222]

        # Spam channel allowed, giveaway channel allowed, OwO DM allowed, unrelated guild dropped
        self.assertTrue(raw_message_wanted(bot, {"channel_id": "111", "guild_id": "99", "author": {"id": "1"}}))
        self.assertTrue(raw_message_wanted(bot, {"channel_id": "222", "guild_id": "99", "author": {"id": "408785106942164992"}}))
        self.assertTrue(raw_message_wanted(bot, {"channel_id": "333", "guild_id": None, "author": {"id": "408785106942164992"}}))
        self.assertFalse(raw_message_wanted(bot, {"channel_id": "999", "guild_id": "99", "author": {"id": "8888"}}))

        unrelated_msg = SimpleNamespace(
            channel=SimpleNamespace(id=999),
            guild=SimpleNamespace(id=99),
            author=SimpleNamespace(id=8888),
        )
        self.assertFalse(event_wanted(bot, "message", (unrelated_msg,)))

    async def test_reconcile_cogs_loads_and_unloads_dynamically(self):
        bot = _make_bot("6667", "CogReconcileBot")
        loaded_exts: set[str] = set()

        async def _fake_load(ext: str):
            loaded_exts.add(ext)

        async def _fake_unload(ext: str):
            loaded_exts.discard(ext)

        bot.load_extension = AsyncMock(side_effect=_fake_load)
        bot.unload_extension = AsyncMock(side_effect=_fake_unload)
        with patch.object(type(bot), "extensions", new_callable=lambda: property(lambda self: {k: None for k in loaded_exts})):
            await bot._load_cogs()
            self.assertIn("cogs.control", loaded_exts)
            self.assertIn("cogs.grinding", loaded_exts)
            self.assertNotIn("cogs.sell_sac", loaded_exts)
            self.assertNotIn("cogs.auto_vote", loaded_exts)

            # Enable auto_vote -> loaded; disable grinding -> unloaded
            bot.config["auto_vote"]["enabled"] = True
            bot.config["commands"]["hunt"]["enabled"] = False
            bot.config["commands"]["battle"]["enabled"] = False
            bot.config["commands"]["owo"]["enabled"] = False
            newly = await bot._reconcile_cogs()
            self.assertIn("auto_vote", newly)
            self.assertIn("cogs.auto_vote", loaded_exts)
            self.assertNotIn("cogs.grinding", loaded_exts)

    def test_is_ready_not_shadowed_and_conditional_cog_map(self):
        bot = _make_bot("6666", "ReadyBot")
        self.assertTrue(callable(bot.is_ready))
        self.assertTrue(bot.neura_ready)

        desired = bot._desired_cog_map()
        self.assertTrue(desired["control"])
        self.assertTrue(desired["security"])
        self.assertTrue(desired["grinding"])
        self.assertFalse(desired["sell_sac"])
        self.assertFalse(desired["gambling"])
        self.assertFalse(desired["auto_vote"])

    async def test_shared_json_cache_avoids_redundant_disk_reads(self):
        from core.defaults import clear_json_cache, get_cached_global_settings

        clear_json_cache()
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "global_settings.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"core": {"prefix": "owo "}}, f)

            with patch("builtins.open", wraps=open) as open_mock:
                d1 = get_cached_global_settings(path)
                d2 = get_cached_global_settings(path)
                d3 = get_cached_global_settings(path)
                self.assertEqual(open_mock.call_count, 1)
            self.assertEqual(d1, d2)
            self.assertEqual(d2, d3)


if __name__ == "__main__":
    unittest.main()
