"""Reusable offline, non-destructive full-function smoke test for neura-self_DEV.

Run with:
    python -B tests/smoke_test_full.py
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import py_compile
import sqlite3
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

DEV_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if DEV_ROOT not in sys.path:
    sys.path.insert(0, DEV_ROOT)


class SmokeMatrixResult:
    def __init__(self, pillar: str, scope: str, status: str, notes: str):
        self.pillar = pillar
        self.scope = scope
        self.status = status
        self.notes = notes


def _build_mock_bot(loop: asyncio.AbstractEventLoop):
    bot = MagicMock()
    bot.loop = loop
    bot.base_dir = DEV_ROOT
    bot.user = SimpleNamespace(
        id=111222333444555666,
        name="SmokeBot",
        display_name="SmokeBot",
        display_avatar=None,
    )
    bot.user_id = str(bot.user.id)
    bot.username = "SmokeBot"
    bot.display_name = "SmokeBot"
    bot.user_display_name = "SmokeBot"
    bot.channel_id = 999888777666555444
    bot.channels = [999888777666555444]
    bot.owo_bot_id = "408785106942164992"
    bot.owo_user = None
    bot.prefix = "owo "
    bot.paused = False
    bot.active = True
    bot.is_ready = False
    bot.is_mobile = False
    bot.last_sent_time = 0
    bot.last_sent_command = ""
    bot.throttle_until = 0.0
    bot.warmup_until = 0.0
    bot.identifiers = ["smokebot", f"<@{bot.user_id}>"]
    bot.cmd_states = {}
    bot.stats = {}
    bot._cogs = {}
    bot.cogs = bot._cogs
    bot.logs = []
    bot.log = lambda level, msg: bot.logs.append((level, msg))
    bot.get_full_content = lambda msg: (getattr(msg, "content", "") or "").lower()
    bot.is_message_for_me = lambda msg, role="any", keyword=None: True
    bot.get_cmd_priority = lambda cid, default=3: default
    bot.is_paused_by = lambda owner: False
    bot.pause = MagicMock()
    bot.resume = MagicMock(return_value=True)
    bot.wait_until_ready = AsyncMock()
    bot.neura_enqueue = AsyncMock()
    bot.send_message = AsyncMock(return_value=True)
    bot.add_listener = MagicMock()
    bot.remove_listener = MagicMock()
    bot.get_cog = lambda name: bot._cogs.get(name)

    async def _add_cog(cog):
        bot._cogs[type(cog).__name__] = cog

    async def _register_command(cmd_id, content, priority, delay, initial_offset=0):
        bot.cmd_states[cmd_id] = {
            "content": content,
            "priority": priority,
            "delay": delay,
            "last_ran": 0.0,
            "in_queue": False,
        }

    bot.add_cog = AsyncMock(side_effect=_add_cog)
    bot.neura_register_command = AsyncMock(side_effect=_register_command)
    bot.config = {
        "core": {"monitor_bot_id": 408785106942164992, "prefix": "owo "},
        "commands": {
            "owo": {"enabled": True, "cooldown": [10, 13]},
            "hunt": {"enabled": True, "cooldown": [15, 16]},
            "battle": {"enabled": True, "cooldown": [15, 16]},
            "curse": {"enabled": True, "cooldown": [310, 400], "targets": []},
            "pray": {"enabled": False, "cooldown": [310, 400], "targets": ""},
            "cookie": {"enabled": True, "id": ""},
            "daily": {"enabled": True},
            "coinflip": {"enabled": True, "amount": 100, "side": "h"},
            "slots": {"enabled": True, "amount": 10},
            "blackjack": {"enabled": True, "amount": 50},
            "sell_sac": {
                "sell": {"enabled": True, "interval_min": 20, "type": "all"},
                "sacrifice": {"enabled": False, "interval_min": 60, "type": "all"},
            },
            "gems": {"enabled": True, "tiers": {}, "types": {}},
            "giveaway": {"enabled": False, "channels": [1099453684691243098]},
            "huntbot": {"enabled": True, "cash_to_spend": 1000},
            "open": {"enabled": True, "crate": {"enabled": True}, "lootbox": {"enabled": True}},
            "quest": {"enabled": True, "interval_h": 6},
            "rpp": {"enabled": True, "interval_s": 60},
            "shop": {"enabled": True, "cooldown": 3600},
            "boss": {"enabled": True},
        },
        "level_grind": {"enabled": True, "cooldown": [60, 90]},
        "utilities": {"autochannel": {"enabled": True, "cooldown": [600, 650]}},
        "reactionBot": {"enabled": True, "pray_and_curse": True},
        "security": {"enabled": True, "webhook": {"enabled": False, "url": ""}},
        "gambling": {"min_balance": 0, "max_balance": 1000000, "bet_strategy": "flat", "max_bet": 10000},
        "auto_vote": {"enabled": False},
    }
    return bot


def pillar_1_syntax_compile() -> SmokeMatrixResult:
    excluded = {".venv", "venv", "env", "__pycache__", ".git"}
    py_files = []
    for dirpath, dirnames, filenames in os.walk(DEV_ROOT):
        dirnames[:] = [d for d in dirnames if d not in excluded]
        for fn in sorted(filenames):
            if fn.endswith(".py"):
                py_files.append(os.path.join(dirpath, fn))

    with tempfile.TemporaryDirectory() as tmpdir:
        for idx, fp in enumerate(py_files):
            py_compile.compile(fp, cfile=os.path.join(tmpdir, f"mod_{idx}.pyc"), doraise=True)

    return SmokeMatrixResult(
        "1. Repository Syntax Compile",
        f"{len(py_files)} .py files",
        "PASS",
        "All Python files compiled cleanly into temp bytecode",
    )


def pillar_2_config_and_static_data() -> SmokeMatrixResult:
    cfg_dir = os.path.join(DEV_ROOT, "config")
    cfg_files = [os.path.join(cfg_dir, fn) for fn in sorted(os.listdir(cfg_dir)) if fn.endswith(".json")]
    data_files = [os.path.join(DEV_ROOT, "data", "neura_quotes.json")]
    emojis_path = os.path.join(DEV_ROOT, "utils", "emojis.json")
    if os.path.exists(emojis_path):
        data_files.append(emojis_path)

    parsed = {}
    for fp in cfg_files + data_files:
        with open(fp, "r", encoding="utf-8") as f:
            parsed[os.path.relpath(fp, DEV_ROOT).replace("\\", "/")] = json.load(f)

    settings = parsed["config/settings.json"]
    for sec in ("general", "farming", "social_and_routines", "gambling", "captcha_and_security", "webhook", "advanced_overrides"):
        assert sec in settings, f"Missing canonical section {sec}"
    assert "auto_vote" in settings["social_and_routines"]
    assert "giveaway" in settings["social_and_routines"]
    assert "api_keys" in settings["captcha_and_security"]

    return SmokeMatrixResult(
        "2. Config & Static Data Integrity",
        f"{len(cfg_files) + len(data_files)} JSON files",
        "PASS",
        "All config/*.json & static data JSON parsed; required sections verified",
    )


def pillar_3_dependencies_and_setup() -> SmokeMatrixResult:
    import neura_engines.setup_engine as setup_mod

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_log = os.path.join(tmpdir, "setup.log")
        with patch.object(setup_mod, "SETUP_LOG", tmp_log):
            engine = setup_mod.NeuraSetupEngine()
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
            assert names == expected, f"Expected {expected}, got {names}"
            assert engine.verify_imports() is True

    return SmokeMatrixResult(
        "3. Dependencies & Setup Engine",
        "12 declared packages",
        "PASS",
        "requirements.txt & verify_imports() verified cleanly",
    )


def pillar_4_all_cogs_load_and_register() -> SmokeMatrixResult:
    cogs_dir = os.path.join(DEV_ROOT, "cogs")
    cog_files = sorted(fn for fn in os.listdir(cogs_dir) if fn.endswith(".py") and fn != "__init__.py")

    async def _run():
        import core.state as state
        import utils.atomic_io as atomic_io

        loop = asyncio.get_running_loop()
        bot = _build_mock_bot(loop)
        baseline_tasks = set(asyncio.all_tasks(loop))

        noop_save = lambda *a, **kw: None
        patchers = [
            patch.object(atomic_io, "atomic_update_json", noop_save),
            patch.object(atomic_io, "atomic_write_json", noop_save),
            patch.object(state, "save_account_stats", noop_save),
        ]
        if hasattr(state, "save_stats"):
            patchers.append(patch.object(state, "save_stats", noop_save))

        for p in patchers:
            p.start()

        try:
            for fn in cog_files:
                mod_name = f"cogs.{fn[:-3]}"
                mod = importlib.import_module(mod_name)
                if fn == "gems.py":
                    bot.add_listener.reset_mock()
                await mod.setup(bot)
                if fn == "gems.py":
                    assert bot.add_listener.call_count == 0, "NeuraGems registered duplicate on_message listener"

            reg_count = 0
            for cog in list(bot._cogs.values()):
                if hasattr(cog, "register_actions"):
                    await cog.register_actions()
                    reg_count += 1

            assert len(bot.cmd_states) > 0, "cmd_states remained empty after register_actions()"
            return len(cog_files), reg_count, len(bot.cmd_states)
        finally:
            new_tasks = [t for t in asyncio.all_tasks(loop) if t not in baseline_tasks and not t.done()]
            for t in new_tasks:
                t.cancel()
            if new_tasks:
                await asyncio.gather(*new_tasks, return_exceptions=True)
            for p in reversed(patchers):
                p.stop()

    loaded, registered, cmd_count = asyncio.run(_run())
    return SmokeMatrixResult(
        "4. All Cogs Load & Registration",
        f"{loaded} cog files",
        "PASS",
        f"{loaded} loaded, {registered} register_actions() ran, {cmd_count} cmd_states registered, 0 duplicate gems listeners",
    )


def pillar_5_core_engines_and_assets() -> SmokeMatrixResult:
    from component_v2_neura.parser import parse_v2_message
    from modules.captcha_solver import CaptchaSolver, onnxruntime
    from modules.topgg_client import (
        CloudflareChallenge,
        TopGGClient,
        _ChallengeGuard,
        extract_turnstile_providers,
    )
    from neura_engines.quest_engine import NeuraQuestEngine

    # 1) V2 Parser
    sample_v2 = {
        "components": [
            {
                "type": 17,
                "components": [
                    {
                        "type": 9,
                        "components": [{"type": 10, "content": "Smoke V2 Text"}],
                        "accessory": {"type": 2, "custom_id": "smoke_btn", "label": "Join"},
                    }
                ],
            }
        ]
    }
    parsed = parse_v2_message(sample_v2)
    names = [c.name for c in parsed]
    assert names == ["container", "section", "text_display", "button"], f"Unexpected V2 parse: {names}"
    assert parsed[-1].custom_id == "smoke_btn"

    # 2) Quest Engine
    fake_bot = SimpleNamespace(base_dir=DEV_ROOT, stats={}, log=lambda *a, **k: None)
    qe = NeuraQuestEngine(fake_bot)
    assert qe.last_solver_run == 0 and qe.solver_task is None

    # 3) ONNX model & CaptchaSolver
    model_path = os.path.join(DEV_ROOT, "models", "best.onnx")
    assert os.path.exists(model_path) and os.path.getsize(model_path) > 0, "models/best.onnx missing or empty"
    solver = CaptchaSolver(fake_bot)
    if onnxruntime is not None:
        assert solver.onnx_session is not None, "CaptchaSolver failed to load models/best.onnx"
        onnx_note = "ONNX model loaded"
        status = "PASS"
    else:
        onnx_note = "onnxruntime missing (WARN fallback)"
        status = "WARN"

    # 4) TopGGClient helpers & split session
    providers = extract_turnstile_providers(
        {"security": {"captcha_solver": {"yescaptcha_api_key": "yc_test", "captchaly_api_key": "cap_test"}}}
    )
    assert [p["name"] for p in providers] == ["captchaly", "yescaptcha"]

    async def _test_topgg():
        created = []

        class FakeSession:
            def __init__(self, **kwargs):
                self.kwargs = kwargs
                self.cookies = MagicMock()
                created.append(self)

            async def get(self, url, **kwargs):
                if "blocked" in url:
                    return SimpleNamespace(status_code=403, headers={"cf-mitigated": "challenge"})
                return SimpleNamespace(status_code=200, headers={})

            async def post(self, url, **kwargs):
                return SimpleNamespace(status_code=200, headers={})

            async def close(self):
                pass

        client = TopGGClient(
            discord_token="tok_test",
            proxy="http://user:pass@127.0.0.1:8888",
            session_factory=FakeSession,
        )
        await client.open()
        assert client.login_session is client.session
        assert client.session._inner.kwargs.get("proxies") == {
            "http": "http://user:pass@127.0.0.1:8888",
            "https": "http://user:pass@127.0.0.1:8888",
        }
        await client.login_session.get("https://top.gg/ok")
        try:
            await client.session.get("https://top.gg/blocked")
            raise AssertionError("Expected CloudflareChallenge")
        except CloudflareChallenge:
            pass
        await client.close()

    asyncio.run(_test_topgg())
    return SmokeMatrixResult(
        "5. Core Engines & Assets",
        "4 core subsystems",
        status,
        f"V2 parser, QuestEngine, {onnx_note}, TopGGClient split-session & _ChallengeGuard OK",
    )


def pillar_6_isolation_and_persistence() -> SmokeMatrixResult:
    from core.bot import NeuraBot
    from utils import history_tracker as ht
    from utils import proxy_manager as pm
    from utils.atomic_io import atomic_write_json

    bot = NeuraBot.__new__(NeuraBot)
    bot._pause_owners = set()
    bot.pause("captcha")
    assert bot.paused is True and bot.is_paused_by("captcha")
    assert bot.resume("manual") is False and bot.is_paused_by("captcha")
    assert bot.resume("captcha") is True and bot.paused is False

    new_url = pm.with_new_session("http://user-session-old123:pass@proxy.local:8080")
    assert "-session-" in new_url and "old123" not in new_url
    masked = pm.mask_proxy_url("http://user:secret@proxy.local:8080")
    assert "secret" not in masked

    with tempfile.TemporaryDirectory() as tmpdir:
        json_path = os.path.join(tmpdir, "nested", "state.json")
        atomic_write_json(json_path, {"ok": True, "count": 42})
        with open(json_path, "r", encoding="utf-8") as f:
            assert json.load(f) == {"ok": True, "count": 42}

        db_path = os.path.join(tmpdir, "history.db")
        ht.init_db(db_path=db_path)
        conn = sqlite3.connect(db_path)
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0].lower()
        conn.close()
        assert mode == "wal", f"Expected WAL journal_mode, got {mode}"

        ht.upsert_topgg_session("acc_1", "tok_1", "[]", 9999999999.0, db_path=db_path)
        ht.record_topgg_vote("acc_1", 1000.0, 2000.0, 3, db_path=db_path)
        row = ht.get_topgg_vote("acc_1", db_path=db_path)
        assert row and row["total_votes"] == 3 and row["next_vote_at"] == 2000.0

        assert ht.record_joined_giveaway("acc_1", "gw_101", db_path=db_path) is True
        assert ht.record_joined_giveaway("acc_1", "gw_101", db_path=db_path) is False
        assert ht.record_joined_giveaway("acc_2", "gw_101", db_path=db_path) is True
        assert ht.has_joined_giveaway("acc_1", "gw_101", db_path=db_path) is True
        assert ht.list_joined_giveaways("acc_1", db_path=db_path) == ["gw_101"]

    return SmokeMatrixResult(
        "6. Multi-Account Isolation & Persistence",
        "4 modules (temp dir)",
        "PASS",
        "pause_owners, atomic_io, proxy_manager, SQLite WAL + Top.gg/giveaway CRUD verified",
    )


def pillar_7_web_dashboard() -> SmokeMatrixResult:
    import core.state as state
    import dashboard.app as dash_app

    prev_bots = list(state.bot_instances)
    try:
        state.bot_instances = []
        client = dash_app.app.test_client()

        r_login = client.get("/login")
        assert r_login.status_code == 200, f"/login returned {r_login.status_code}"

        r_home = client.get("/")
        assert r_home.status_code == 302 and "/login" in (r_home.headers.get("Location") or ""), (
            f"Unauthenticated / returned {r_home.status_code}"
        )

        with client.session_transaction() as sess:
            sess["logged_in"] = True

        r_acc_list = client.get("/api/accounts/list")
        assert r_acc_list.status_code == 200 and isinstance(r_acc_list.get_json(), list)

        r_accounts = client.get("/api/accounts")
        assert r_accounts.status_code == 200

        r_settings = client.get("/api/settings")
        settings_json = r_settings.get_json()
        assert r_settings.status_code == 200 and isinstance(settings_json, dict) and "general" in settings_json

        r_ctrl = client.post("/api/control", json={"action": "stop", "id": "nonexistent_account_999"})
        assert r_ctrl.status_code == 404, f"Expected 404 for nonexistent id, got {r_ctrl.status_code}"
    finally:
        state.bot_instances = prev_bots

    return SmokeMatrixResult(
        "7. Web Dashboard (Flask test_client)",
        "6 HTTP route checks",
        "PASS",
        "/login (200), / redirect (302), /api/accounts/list, /api/accounts, /api/settings, /api/control 404",
    )


def pillar_9_autovote_and_logging() -> SmokeMatrixResult:
    """Proxyless AutoVote, curl_cffi runtime, session-pinned logging (offline)."""
    import logging
    import time
    from datetime import datetime
    from discord.ext import commands
    from core.bot import NeuraBot
    from modules.file_logger import init_session_logger, redact_secrets, reset_session_logger, write_log_event
    from modules.topgg_client import (
        TopGGClient, _detect_turnstile_provider, _parse_iso_expiry,
        _resolve_impersonate_target, extract_turnstile_providers,
    )

    checks: list[str] = []

    from core.defaults import get_advanced
    with open(os.path.join(DEV_ROOT, "config", "settings.json"), "r", encoding="utf-8") as f:
        assert get_advanced(json.load(f), "max_captcha_retries") == 5
    checks.append("max_captcha_retries=5")

    async def _run():
        target = _resolve_impersonate_target()
        assert isinstance(target, str) and target
        c = TopGGClient(token="dummy", proxy=None) if False else TopGGClient("dummy", proxy=None)
        await c.open()
        assert c._session is not None and c._direct_session is None
        await c.close()
        assert c._session is None

        calls: list[str] = []

        class _Ck:
            def __init__(self): self._d = {}
            def set(self, k, v, domain=""): self._d[k] = v
            def get(self, k, default=None): return self._d.get(k, default)
            def items(self): return self._d.items()

        class _S:
            def __init__(self, **kw):
                self.cookies = _Ck()

            async def get(self, url, **kw):
                calls.append("GET:" + url)
                return SimpleNamespace(status_code=200, headers={}, text="", json=lambda: {})

            async def post(self, url, **kw):
                op = (kw.get("json") or {}).get("operationName", "")
                calls.append("POST:" + op)
                if op == "GetCurrentUser":
                    d = {"data": {"user": {"id": "1"}}}
                elif op == "GetVoteStatus":
                    d = {"data": {"entity": {"voteStatus": {"status": "CAN_VOTE", "timeUntilNextVote": 0}}}}
                else:
                    d = {"data": {"voteEntity": {"isAcknowledged": True, "newVoteCount": 1, "error": "NONE", "captchaProvider": None}}}
                return SimpleNamespace(status_code=200, headers={}, text="", json=lambda: d, raise_for_status=lambda: None)

            async def close(self):
                pass

        warm: list[int] = []

        class _C(TopGGClient):
            async def warmup(self):
                warm.append(1)

        c2 = _C("dummy", session_factory=_S)
        res = await c2.vote(cached_cookies={"__Secure-authjs.session-token": "x"})
        await c2.close()
        assert res.success and not warm, (res, warm)
        assert not any("top.gg/bot/" in x for x in calls)

        # USER_ALREADY_VOTED -> ALREADY_SUCCESS
        c3 = TopGGClient("dummy")

        async def gql(auth, q, v, op):
            if op == "VoteEntity":
                return {"data": {"voteEntity": {"isAcknowledged": False, "canRetry": False, "error": "USER_ALREADY_VOTED", "captchaProvider": None}}}
            return {"data": {"entity": {"voteStatus": {"status": "VOTED", "timeUntilNextVote": 3600000}}}}

        c3._graphql = gql
        r3 = await c3.submit_vote("Bearer j")
        assert r3.status == "ALREADY_SUCCESS" and r3.error is None

        # Cloudflare proxyless backoff
        from cogs.auto_vote import AutoVote, _reset_fleet_pacer
        from modules.topgg_client import CloudflareChallenge
        from utils import history_tracker as ht

        class _CF:
            def __init__(self, *a, **k): pass
            async def open(self): pass
            async def close(self): pass
            def get_session_token(self): return None
            def export_cookies(self): return {}
            async def vote(self, cached_cookies=None):
                raise CloudflareChallenge("Cloudflare challenge on /api/graphql")

        with tempfile.TemporaryDirectory() as td:
            _reset_fleet_pacer()
            db = os.path.join(td, "v.db")
            ht.init_db(db_path=db)
            bot = NeuraBot(token="tok.abc.def", channels=[123456])
            bot._connection.user = SimpleNamespace(id=111222333444555666, name="T", display_name="T")
            bot.user_id, bot.username, bot.neura_ready = "111222333444555666", "T", True
            bot.config["auto_vote"] = {"enabled": True, "use_account_proxy": False, "proxy": "", "webhook_notify": False}
            bot.log = lambda *a, **k: None
            now = time.time()
            r = await AutoVote(bot, db_path=db, client_cls=_CF)._vote_once()
            assert (r.error or "").startswith("CLOUDFLARE_CHALLENGE")
            assert now + 1795 <= r.next_vote_at <= now + 3605
            _reset_fleet_pacer()

        # on_command_error suppression
        b2 = NeuraBot(token="tok.abc.def", channels=[123456])
        got: list = []
        b2.log = lambda lvl, msg: got.append((lvl, msg))
        await b2.on_command_error(SimpleNamespace(), commands.CommandNotFound("x"))
        assert got == []

    asyncio.run(_run())
    checks.append("impersonate+open/close, cache-hit skips warmup, ALREADY_SUCCESS, CF backoff, CommandNotFound")

    assert _parse_iso_expiry("2026-12-25T12:00:00.000Z") > 0
    assert _detect_turnstile_provider({"error": "REQUIRE_CAPTCHA"}) == "CLOUDFLARE_TURNSTILE"
    assert callable(getattr(TopGGClient, "_log_http_failure"))
    TopGGClient("dummy")._log_http_failure("GET", "https://top.gg/x?token=1", SimpleNamespace(status_code=403, headers={}, text="blocked"), "smoke")
    checks.append("_parse_iso_expiry, REQUIRE_CAPTCHA, _log_http_failure")

    names = lambda cfg: [p["name"] for p in extract_turnstile_providers(cfg)]
    assert names({"auto_vote": {"yescaptcha_api_key": "a", "captchaly_api_key": "b", "capsolver_api_key": "c"}}) == ["yescaptcha", "captchaly", "capsolver"] or \
        set(names({"auto_vote": {"yescaptcha_api_key": "a", "captchaly_api_key": "b", "capsolver_api_key": "c"}})) == {"yescaptcha", "captchaly", "capsolver"}
    assert names({"security": {"captcha_solver": {"yescaptcha_api_key": "a"}}}) == ["yescaptcha"]
    checks.append("turnstile providers + fallback")

    reset_session_logger(disable=True)
    with tempfile.TemporaryDirectory() as td:
        try:
            d = init_session_logger(base_dir=td, start_dt=datetime(2026, 11, 28, 4, 1, 0),
                                    attach_stdlib_logging=True, install_excepthooks=False)
            assert os.path.normpath(d) == os.path.normpath(os.path.join(td, "28_11_2026", "040100"))
            write_log_event("ERROR", "boom", account="A")
            logging.getLogger("discord.client").warning("PyNaCl is not installed, voice will NOT be supported.")
            logging.getLogger("discord.state").warning("INTERACTION_SUCCESS referencing an unknown interaction ID: 1")
            for fn in ("run.log", "events.jsonl", "errors.jsonl"):
                assert os.path.isfile(os.path.join(d, fn)), fn
            with open(os.path.join(d, "errors.jsonl"), encoding="utf-8") as f:
                txt = f.read()
            assert "PyNaCl" not in txt and "INTERACTION_SUCCESS" not in txt and "boom" in txt
            red = redact_secrets("Authorization: Bearer super_secret_jwt_token_value yescaptcha_api_key=yc_live_secret_12345")
            assert "super_secret_jwt_token_value" not in red and "yc_live_secret_12345" not in red
        finally:
            reset_session_logger(disable=True)
    assert not os.path.exists(os.path.join(DEV_ROOT, "Logs"))
    checks.append("session logger layout, redaction, noise filter, no Logs/")

    return SmokeMatrixResult("9. Proxyless AutoVote & Session Logging", f"{len(checks)} check groups", "PASS", "; ".join(checks))

def pillar_8_unit_tests() -> tuple[SmokeMatrixResult, int, int, int]:
    loader = unittest.defaultTestLoader
    suite = loader.discover(start_dir=os.path.join(DEV_ROOT, "tests"), pattern="test_*.py")
    runner = unittest.TextTestRunner(verbosity=0, stream=open(os.devnull, "w", encoding="utf-8"))
    res = runner.run(suite)
    total = res.testsRun
    failures = len(res.failures)
    errors = len(res.errors)
    status = "PASS" if (res.wasSuccessful() and total > 0) else "FAIL"
    return (
        SmokeMatrixResult(
            "8. Full Unit Test Suite",
            f"{total} unit tests",
            status,
            f"Ran {total} tests: {total - failures - errors} passed, {failures} failed, {errors} errors",
        ),
        total,
        failures,
        errors,
    )


def main() -> int:
    os.chdir(DEV_ROOT)
    results: list[SmokeMatrixResult] = []
    pillars = [
        pillar_1_syntax_compile,
        pillar_2_config_and_static_data,
        pillar_3_dependencies_and_setup,
        pillar_4_all_cogs_load_and_register,
        pillar_5_core_engines_and_assets,
        pillar_6_isolation_and_persistence,
        pillar_7_web_dashboard,
        pillar_9_autovote_and_logging,
    ]

    for fn in pillars:
        try:
            results.append(fn())
        except Exception as exc:
            results.append(SmokeMatrixResult(fn.__name__, "-", "FAIL", repr(exc)))

    try:
        u_res, _, _, _ = pillar_8_unit_tests()
        results.append(u_res)
    except Exception as exc:
        results.append(SmokeMatrixResult("8. Full Unit Test Suite", "-", "FAIL", repr(exc)))

    print("\n=== NeuraSelf DEV Offline Full-Function Smoke Test Matrix ===")
    for r in results:
        print(f"[{r.status}] {r.pillar} | {r.scope} | {r.notes}")

    failed = [r for r in results if r.status == "FAIL"]
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
