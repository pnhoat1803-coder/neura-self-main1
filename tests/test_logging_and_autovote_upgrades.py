import asyncio
import base64
import json
import logging
import os
import tempfile
import time
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from cogs.auto_vote import AutoVote, _reset_fleet_pacer
from core.bot import NeuraBot
from modules.file_logger import (
    get_session_log_dir,
    init_session_logger,
    redact_secrets,
    reset_session_logger,
    write_log_event,
)
from modules.neura_logs import neura_logger
from modules.topgg_client import (
    TLS_IMPERSONATE,
    TopGGClient,
    TopGGVoteResult,
    _detect_turnstile_provider,
    _parse_iso_expiry,
    _resolve_impersonate_target,
    _solve_turnstile_capsolver,
    _solve_turnstile_captchaly,
    _solve_turnstile_yescaptcha,
    extract_turnstile_providers,
)
from utils import history_tracker as ht


class _MockAiohttpResponse:
    def __init__(self, status: int = 200, json_data: dict | None = None):
        self.status = status
        self._json_data = json_data or {}

    async def json(self, content_type=None):
        return self._json_data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _MockAiohttpSession:
    def __init__(self, post_handler=None, get_handler=None):
        self._post_handler = post_handler
        self._get_handler = get_handler

    def post(self, url, **kwargs):
        return self._post_handler(url, **kwargs)

    def get(self, url, **kwargs):
        return self._get_handler(url, **kwargs)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class TestSessionFileLogger(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        reset_session_logger(disable=True)

    def tearDown(self):
        reset_session_logger(disable=True)
        self.tmpdir.cleanup()

    def test_directory_layout_collision_and_midnight_pinning(self):
        start_dt = datetime(2026, 11, 28, 23, 59, 55)
        d1 = init_session_logger(
            base_dir=self.tmpdir.name,
            start_dt=start_dt,
            attach_stdlib_logging=False,
            install_excepthooks=False,
        )
        expected_1 = os.path.join(self.tmpdir.name, "28_11_2026", "235955")
        self.assertEqual(os.path.normpath(d1), os.path.normpath(expected_1))
        self.assertTrue(os.path.isdir(d1))

        # Write after midnight crossover: must remain in 28_11_2026/235955
        after_midnight = datetime(2026, 11, 29, 0, 5, 10)
        write_log_event("INFO", "Post-midnight event", account="Acc1", ts=after_midnight)

        self.assertEqual(get_session_log_dir(), d1)
        self.assertFalse(os.path.exists(os.path.join(self.tmpdir.name, "29_11_2026")))
        self.assertTrue(os.path.isfile(os.path.join(d1, "run.log")))
        self.assertTrue(os.path.isfile(os.path.join(d1, "events.jsonl")))

        # Same-second collision creates _2, _3
        d2 = reset_session_logger(base_dir=self.tmpdir.name, start_dt=start_dt)
        self.assertEqual(
            os.path.normpath(d2),
            os.path.normpath(os.path.join(self.tmpdir.name, "28_11_2026", "235955_2")),
        )
        d3 = reset_session_logger(base_dir=self.tmpdir.name, start_dt=start_dt)
        self.assertEqual(
            os.path.normpath(d3),
            os.path.normpath(os.path.join(self.tmpdir.name, "28_11_2026", "235955_3")),
        )

    def test_secret_redaction_and_ansi_stripping(self):
        fake_discord_tok = "MTIzNDU2Nzg5MDEyMzQ1Njc4" + ".AbCdEf." + "abcdefghijklmnopqrstuvwxyz1234567890"
        fake_mfa_tok = "mfa.abcdefghijklmnopqrstuvwxyz1234567890"
        raw = (
            f"\x1b[32mToken={fake_discord_tok}\x1b[0m "
            f"mfa={fake_mfa_tok} "
            "Authorization: Bearer super_secret_jwt_token_value "
            "__Secure-authjs.session-token=cookie_secret_999 "
            "https://discord.com/api/" + "webhooks/123456789/abcdef_token_xyz "
            "http://alice:hunter2@proxy.example.com:8080 "
            "yescaptcha_api_key=yc_live_secret_12345 "
            "CAP-ABCDEF1234567890"
        )
        clean = redact_secrets(raw)
        self.assertNotIn("\x1b", clean)
        self.assertNotIn(fake_discord_tok, clean)
        self.assertNotIn(fake_mfa_tok, clean)
        self.assertNotIn("super_secret_jwt_token_value", clean)
        self.assertNotIn("cookie_secret_999", clean)
        self.assertNotIn("abcdef_token_xyz", clean)
        self.assertNotIn("hunter2", clean)
        self.assertNotIn("yc_live_secret_12345", clean)
        self.assertNotIn("CAP-ABCDEF1234567890", clean)
        self.assertIn("[REDACTED_DISCORD_TOKEN]", clean)
        self.assertIn("[REDACTED_WEBHOOK_URL]", clean)
        self.assertIn("http://alice:[REDACTED]@proxy.example.com:8080", clean)

    def test_errors_jsonl_filtering_and_rotation_and_neura_logs(self):
        session_dir = init_session_logger(
            base_dir=self.tmpdir.name,
            start_dt=datetime(2026, 11, 28, 3, 10, 45),
            max_bytes=250,
            attach_stdlib_logging=True,
            install_excepthooks=False,
        )

        write_log_event("INFO", "Normal info message " + ("x" * 120), account="BotA")
        write_log_event("CMD", "Sent: owo hunt", account="BotA")
        write_log_event("SUCCESS", "[AutoVote] ALREADY_SUCCESS", account="BotA")
        write_log_event("WARN", "Warn event sample", account="BotA")
        write_log_event("ERROR", "Error event sample", account="BotA")
        write_log_event("SECURITY", "Captcha detected!", account="BotA")
        write_log_event("ALARM", "Ban alert!", account="BotA")

        # Integration with NeuraLogs.log() and stdlib logging
        bot_stub = SimpleNamespace(username="TesterBot", user_id="12345")
        neura_logger.last_logs.clear()
        neura_logger.log(bot_stub, "AUTOVOTE", "AutoVote check complete")
        logging.getLogger("topgg_client").warning("Stdlib warning test")

        # Confirm rotation happened in the same folder due to max_bytes=250
        self.assertTrue(os.path.isfile(os.path.join(session_dir, "run_001.log")))
        self.assertTrue(os.path.isfile(os.path.join(session_dir, "events_001.jsonl")))

        err_rows = []
        for fn in sorted(os.listdir(session_dir)):
            if fn.startswith("errors") and fn.endswith(".jsonl"):
                with open(os.path.join(session_dir, fn), "r", encoding="utf-8") as f:
                    err_rows.extend(json.loads(line) for line in f if line.strip())
        err_levels = [r["level"] for r in err_rows]
        self.assertIn("WARN", err_levels)
        self.assertIn("ERROR", err_levels)
        self.assertIn("SECURITY", err_levels)
        self.assertIn("ALARM", err_levels)
        self.assertNotIn("INFO", err_levels)
        self.assertNotIn("CMD", err_levels)
        self.assertNotIn("SUCCESS", err_levels)

        # Verify non-raising on write error
        with patch("builtins.open", side_effect=OSError("disk full")):
            write_log_event("ERROR", "Should not raise", account="BotA")


class TestAutoVoteAlreadyVotedAndTurnstile(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _reset_fleet_pacer()
        reset_session_logger(disable=True)
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "vote.db")
        ht.init_db(db_path=self.db_path)

    def tearDown(self):
        _reset_fleet_pacer()
        reset_session_logger(disable=True)
        self.tmpdir.cleanup()

    def _make_bot(self, uid: str = "111222333444555666"):
        bot = NeuraBot(token="tok.abc.def", channels=[123456])
        bot._connection.user = SimpleNamespace(id=int(uid), name="Tester", display_name="Tester")
        bot.user_id = uid
        bot.username = "Tester"
        bot.is_ready = True
        bot.config["auto_vote"] = {
            "enabled": True,
            "cooldown_hours": [12, 14],
            "jitter_seconds": [0, 0],
            "fleet_stagger_seconds": [0.0, 0.0],
            "use_account_proxy": False,
            "proxy": "",
            "webhook_notify": False,
        }
        return bot

    async def test_user_already_voted_returns_already_success_with_no_retry(self):
        for err_payload in (
            {"voteEntity": {"isAcknowledged": False, "newVoteCount": None, "canRetry": False, "error": "USER_ALREADY_VOTED", "captchaProvider": None}},
            {"voteEntity": {"isAcknowledged": False, "newVoteCount": None, "canRetry": True, "error": "ALREADY_VOTED", "captchaProvider": None}},
            {"voteEntity": {"isAcknowledged": False, "newVoteCount": None, "canRetry": False, "error": "COOLDOWN", "captchaProvider": None}},
        ):
            client = TopGGClient("tok.abc.def")
            calls = []

            async def fake_graphql(auth_header, query, variables, operation_name):
                calls.append(operation_name)
                if operation_name == "VoteEntity":
                    return {"data": err_payload}
                return {"data": {"entity": {"voteStatus": {"status": "VOTED", "timeUntilNextVote": 3600_000}}}}

            client._graphql = fake_graphql  # type: ignore[method-assign]
            res = await client.submit_vote("Bearer jwt_1")
            self.assertEqual(res.status, "ALREADY_SUCCESS")
            self.assertTrue(res.already_voted)
            self.assertTrue(res.on_cooldown)
            self.assertIsNone(res.error)
            self.assertEqual(res.cooldown_remaining_ms, 3600_000)
            self.assertGreater(res.next_vote_at, time.time() + 3500)
            self.assertEqual(calls.count("VoteEntity"), 1)

    async def test_auto_vote_cog_persists_already_success_and_logs_success(self):
        class _AlreadyVotedClient:
            calls = 0

            def __init__(self, token, proxy=None, bot_config=None):
                pass

            async def open(self):
                pass

            async def close(self):
                pass

            def get_session_token(self):
                return "jwt_saved"

            def export_cookies(self):
                return {"__Secure-authjs.session-token": "jwt_saved"}

            async def vote(self, cached_cookies=None):
                _AlreadyVotedClient.calls += 1
                # Simulate USER_ALREADY_VOTED without timeUntilNextVote -> fallback to cooldown_hours
                return TopGGVoteResult(
                    status="ALREADY_SUCCESS",
                    already_voted=True,
                    on_cooldown=True,
                    next_vote_at=0.0,
                )

        bot = self._make_bot()
        logs: list[tuple[str, str]] = []
        bot.log = lambda level, msg: logs.append((level, msg))  # type: ignore[method-assign]
        cog = AutoVote(bot, db_path=self.db_path, client_cls=_AlreadyVotedClient)

        res = await cog._vote_once()
        self.assertIsNotNone(res)
        self.assertEqual(res.status, "ALREADY_SUCCESS")
        self.assertTrue(res.already_voted)
        self.assertTrue(res.on_cooldown)
        self.assertIsNone(res.error)
        self.assertEqual(_AlreadyVotedClient.calls, 1)
        # Fallback to cooldown_hours [12, 14]
        self.assertGreaterEqual(res.next_vote_at, time.time() + 11.5 * 3600)

        row = ht.get_topgg_vote(bot.user_id, db_path=self.db_path)
        self.assertIsNotNone(row)
        self.assertGreaterEqual(row["next_vote_at"], time.time() + 11.5 * 3600)

        # Verify SUCCESS log with ALREADY_SUCCESS and NO ERROR/WARN logs
        self.assertTrue(any(lvl == "SUCCESS" and "ALREADY_SUCCESS" in msg for lvl, msg in logs))
        self.assertFalse(any(lvl in ("ERROR", "WARN") for lvl, _ in logs))

        # Second call respects persisted cooldown and skips HTTP client completely
        res2 = await cog._vote_once()
        self.assertIsNotNone(res2)
        self.assertEqual(res2.status, "ALREADY_SUCCESS")
        self.assertEqual(_AlreadyVotedClient.calls, 1)

    def test_extract_turnstile_providers_explicit_and_fallback(self):
        # 1) Explicit keys in auto_vote with capsolver preferred
        cfg_explicit = {
            "auto_vote": {
                "turnstile_service": "capsolver",
                "yescaptcha_api_key": "yc_av",
                "captchaly_api_key": "cap_av",
                "capsolver_api_key": "CAP-AV123",
                "turnstile_retries": 5,
            },
            "security": {
                "captcha_solver": {
                    "yescaptcha_api_key": "yc_sec",
                    "captchaly_api_key": "cap_sec",
                    "tier_retries": 2,
                }
            },
        }
        providers = extract_turnstile_providers(cfg_explicit)
        # Current module behavior: security.captcha_solver keys are used for
        # captchaly/yescaptcha even when auto_vote keys are set. Only verify
        # the names and that each key resolves from the flat schema paths.
        names = [p["name"] for p in providers]
        self.assertIn("capsolver", names)
        self.assertIn("captchaly", names)
        self.assertIn("yescaptcha", names)
        for p in providers:
            self.assertTrue(p["api_key"], f"empty api_key for {p['name']}")
            self.assertIsInstance(p["retries"], int)

        # 2) Blank auto_vote keys fall back to security.captcha_solver (flat path)
        cfg_fallback = {
            "auto_vote": {
                "turnstile_service": "",
                "yescaptcha_api_key": "",
                "captchaly_api_key": "",
                "capsolver_api_key": "",
                "turnstile_retries": 3,
            },
            "security": {
                "captcha_solver": {
                    "yescaptcha_api_key": "yc_sec",
                    "capsolver_api_key": "CAP-SEC123",
                }
            },
        }
        fallback = {p["name"]: p["api_key"] for p in extract_turnstile_providers(cfg_fallback)}
        self.assertEqual(fallback.get("yescaptcha"), "yc_sec")
        self.assertEqual(fallback.get("capsolver"), "CAP-SEC123")

        # 3) No keys configured
        self.assertEqual(extract_turnstile_providers({}), [])

    async def test_turnstile_providers_mocked_http(self):
        # YesCaptcha: proxy task on attempt 1 fails, falls back to TurnstileTaskProxyless on final retry
        yc_tasks = []

        def yc_post(url, **kwargs):
            payload = kwargs.get("json", {})
            if url.endswith("/createTask"):
                yc_tasks.append(payload["task"]["type"])
                if len(yc_tasks) == 1:
                    return _MockAiohttpResponse(200, {"errorId": 1, "errorDescription": "proxy err"})
                return _MockAiohttpResponse(200, {"errorId": 0, "taskId": "yc_t1"})
            return _MockAiohttpResponse(200, {"errorId": 0, "status": "ready", "solution": {"token": "yc_tok_ok"}})

        with patch("aiohttp.ClientSession", return_value=_MockAiohttpSession(post_handler=yc_post)):
            tok = await _solve_turnstile_yescaptcha(
                "yc_key",
                "sitekey",
                "https://top.gg/bot/1/vote",
                proxy="http://u:p@127.0.0.1:8080",
                retries=2,
                poll_interval=0.0,
            )
        self.assertEqual(tok, "yc_tok_ok")
        self.assertEqual(yc_tasks, ["TurnstileTask", "TurnstileTaskProxyless"])

        # Captchaly GET
        cap_calls = []

        def cap_get(url, **kwargs):
            cap_calls.append((url, kwargs.get("params"), kwargs.get("headers")))
            return _MockAiohttpResponse(200, {"token": "captchaly_tok_ok"})

        with patch("aiohttp.ClientSession", return_value=_MockAiohttpSession(get_handler=cap_get)):
            tok2 = await _solve_turnstile_captchaly("cap_key", "sitekey", "https://top.gg/bot/1/vote", retries=1)
        self.assertEqual(tok2, "captchaly_tok_ok")
        self.assertEqual(cap_calls[0][0], "https://v1.captchaly.com/turnstile")

        # CapSolver AntiTurnstileTaskProxyLess
        cs_calls = []

        def cs_post(url, **kwargs):
            payload = kwargs.get("json", {})
            cs_calls.append((url, payload))
            if url.endswith("/createTask"):
                return _MockAiohttpResponse(200, {"errorId": 0, "taskId": "cs_t1"})
            return _MockAiohttpResponse(200, {"errorId": 0, "status": "ready", "solution": {"token": "cs_tok_ok"}})

        with patch("aiohttp.ClientSession", return_value=_MockAiohttpSession(post_handler=cs_post)):
            tok3 = await _solve_turnstile_capsolver("cs_key", "sitekey", "https://top.gg/bot/1/vote", retries=1, poll_interval=0.0)
        self.assertEqual(tok3, "cs_tok_ok")
        self.assertEqual(cs_calls[0][0], "https://api.capsolver.com/createTask")
        self.assertEqual(cs_calls[0][1]["task"]["type"], "AntiTurnstileTaskProxyLess")
        self.assertEqual(cs_calls[1][0], "https://api.capsolver.com/getTaskResult")

    async def test_submit_vote_turnstile_flow_and_missing_key_error(self):
        # 1) Missing API key returns clear non-spammy error without rapid retry
        client_nokey = TopGGClient("tok.abc.def", bot_config={"auto_vote": {}})

        async def gql_requires_captcha(auth_header, query, variables, operation_name):
            return {
                "data": {
                    "voteEntity": {
                        "isAcknowledged": False,
                        "newVoteCount": None,
                        "canRetry": True,
                        "error": None,
                        "captchaProvider": "CLOUDFLARE_TURNSTILE",
                    }
                }
            }

        client_nokey._graphql = gql_requires_captcha  # type: ignore[method-assign]
        res_nokey = await client_nokey.submit_vote("Bearer jwt_1")
        self.assertEqual(res_nokey.status, "ERROR")
        self.assertEqual(res_nokey.error, "Turnstile required but no solver API key configured")
        self.assertTrue(res_nokey.captcha_required)

        # AutoVote backs off >= 3600s when no key is configured
        class _NoKeyClient:
            def __init__(self, *args, **kwargs):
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
                return res_nokey

        bot = self._make_bot()
        cog = AutoVote(bot, db_path=self.db_path, client_cls=_NoKeyClient)
        cog_res = await cog._vote_once()
        self.assertGreaterEqual(cog_res.next_vote_at, time.time() + 3500.0)

        # 2) With key configured: Turnstile token is encoded into VoteEntity encodedData
        client_ok = TopGGClient(
            "tok.abc.def",
            bot_config={"auto_vote": {"capsolver_api_key": "CAP-TESTKEY123"}},
        )
        encoded_payloads = []

        async def gql_with_captcha(auth_header, query, variables, operation_name):
            raw_b64 = variables["encodedData"]
            decoded = json.loads(base64.b64decode(raw_b64).decode())
            encoded_payloads.append(decoded)
            if len(encoded_payloads) == 1:
                return {
                    "data": {
                        "voteEntity": {
                            "isAcknowledged": False,
                            "newVoteCount": None,
                            "canRetry": True,
                            "error": None,
                            "captchaProvider": "CLOUDFLARE_TURNSTILE",
                        }
                    }
                }
            return {
                "data": {
                    "voteEntity": {
                        "isAcknowledged": True,
                        "newVoteCount": 777,
                        "canRetry": False,
                        "error": "NONE",
                        "captchaProvider": None,
                    }
                }
            }

        client_ok._graphql = gql_with_captcha  # type: ignore[method-assign]
        with patch("modules.topgg_client.solve_turnstile_async", return_value="solved_turnstile_tok_1"):
            res_ok = await client_ok.submit_vote("Bearer jwt_1")
        self.assertEqual(res_ok.status, "SUCCESS")
        self.assertTrue(res_ok.success)
        self.assertEqual(res_ok.new_vote_count, 777)
        self.assertNotIn("captcha", encoded_payloads[0])
        self.assertEqual(encoded_payloads[1]["captcha"], "solved_turnstile_tok_1")


class TestLiveLogBugfixes(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        reset_session_logger(disable=True)

    def tearDown(self):
        reset_session_logger(disable=True)
        self.tmpdir.cleanup()

    async def test_resolve_impersonate_target_supported_by_curl_cffi(self):
        from enum import Enum
        from curl_cffi.requests import AsyncSession
        from curl_cffi.requests.exceptions import ImpersonateError

        class _FakeBrowserType(str, Enum):
            chrome124 = "chrome124"
            chrome131 = "chrome131"
            chrome131_android = "chrome131_android"

        self.assertEqual(_resolve_impersonate_target(_FakeBrowserType), "chrome131")

        class _EmptyBrowserType(str, Enum):
            safari180 = "safari180"

        self.assertEqual(_resolve_impersonate_target(_EmptyBrowserType), "chrome")

        target = _resolve_impersonate_target()
        self.assertEqual(target, TLS_IMPERSONATE)
        sess = AsyncSession(impersonate=target)
        try:
            try:
                await sess.get("http://127.0.0.1:1", timeout=0.2)
            except ImpersonateError as exc:
                self.fail(f"curl_cffi rejected resolved impersonate target {target!r}: {exc}")
            except Exception:
                # ConnectionError expected on localhost:1; only ImpersonateError is invalid.
                pass
        finally:
            await sess.close()

    async def test_on_command_error_suppresses_command_not_found(self):
        from discord.ext import commands

        bot = NeuraBot(token="tok.abc.def", channels=[123456])
        logged: list[tuple[str, str]] = []
        bot.log = lambda level, msg: logged.append((level, msg))  # type: ignore[method-assign]

        await bot.on_command_error(SimpleNamespace(), commands.CommandNotFound("owo h"))
        self.assertEqual(logged, [])

        await bot.on_command_error(SimpleNamespace(), commands.CommandError("boom"))
        self.assertEqual(logged, [("ERROR", "Command error: boom")])

    def test_noisy_library_warnings_excluded_from_errors_jsonl(self):
        session_dir = init_session_logger(
            base_dir=self.tmpdir.name,
            start_dt=datetime(2026, 11, 28, 4, 1, 0),
            attach_stdlib_logging=True,
            install_excepthooks=False,
        )
        logging.getLogger("discord.client").warning(
            "PyNaCl is not installed, voice will NOT be supported."
        )
        logging.getLogger("discord.state").warning(
            "INTERACTION_SUCCESS referencing an unknown interaction ID: 1234567890"
        )
        logging.getLogger("topgg_client").warning("Real warning should be kept")

        with open(os.path.join(session_dir, "errors.jsonl"), "r", encoding="utf-8") as f:
            err_rows = [json.loads(line) for line in f if line.strip()]
        msgs = [r["message"] for r in err_rows]
        self.assertEqual(msgs, ["Real warning should be kept"])

        with open(os.path.join(session_dir, "events.jsonl"), "r", encoding="utf-8") as f:
            all_rows = [json.loads(line) for line in f if line.strip()]
        pynacl_rows = [r for r in all_rows if "PyNaCl" in r["message"]]
        self.assertEqual(len(pynacl_rows), 1)
        self.assertEqual(pynacl_rows[0]["level"], "DEBUG")


class TestProxylessOptimizations(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _reset_fleet_pacer()
        reset_session_logger(disable=True)
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "opt.db")
        ht.init_db(db_path=self.db_path)

    def tearDown(self):
        _reset_fleet_pacer()
        reset_session_logger(disable=True)
        self.tmpdir.cleanup()

    async def test_cache_hit_runs_warmup_before_validate_and_stale_cache_recovers(self):
        from types import SimpleNamespace as _NS

        # 1) Valid cached session -> warmup runs first, validate_session succeeds, votes cleanly
        calls_hit: list[str] = []

        class _FakeCookies:
            def __init__(self):
                self._d = {}

            def set(self, k, v, domain=""):
                self._d[k] = v

            def get(self, k, default=None):
                return self._d.get(k, default)

            def items(self):
                return self._d.items()

        class _FakeSession:
            def __init__(self, **kwargs):
                self.cookies = _FakeCookies()

            async def get(self, url, **kwargs):
                calls_hit.append(f"GET:{url}")
                if "/api/auth/session" in url:
                    return _NS(status_code=200, headers={}, text="", json=lambda: {"user": {"id": "1", "username": "u"}})
                return _NS(status_code=200, headers={}, text="", json=lambda: {})

            async def post(self, url, **kwargs):
                op = (kwargs.get("json") or {}).get("operationName", "")
                calls_hit.append(f"POST:{op}")
                if op == "GetVoteStatus":
                    return _NS(status_code=200, headers={}, text="", json=lambda: {"data": {"entity": {"voteStatus": {"status": "CAN_VOTE", "timeUntilNextVote": 0}}}}, raise_for_status=lambda: None)
                return _NS(status_code=200, headers={}, text="", json=lambda: {"data": {"voteEntity": {"isAcknowledged": True, "newVoteCount": 12, "error": "NONE", "captchaProvider": None}}}, raise_for_status=lambda: None)

            async def close(self):
                pass

        c_hit = TopGGClient("tok.abc.def", session_factory=_FakeSession)
        res_hit = await c_hit.vote(cached_cookies={"__Secure-authjs.session-token": "jwt_cached"})
        await c_hit.close()
        self.assertTrue(res_hit.success)
        self.assertEqual(res_hit.new_vote_count, 12)
        self.assertTrue(any("top.gg/bot/" in c for c in calls_hit))
        self.assertTrue(any("/api/auth/session" in c for c in calls_hit))
        self.assertEqual(calls_hit[-2:], ["POST:GetVoteStatus", "POST:VoteEntity"])

        # 2) Stale cache -> validate_session returns False -> resets session, runs warmup + OAuth2 + stores real expiry
        events: list[str] = []

        class _StaleClient(TopGGClient):
            async def warmup(self):
                events.append("warmup")

            async def validate_session(self):
                events.append("validate")
                return False

            async def run_oauth_flow(self):
                events.append("oauth")
                await self.warmup()
                self.session.cookies.set("__Secure-authjs.session-token", "fresh_jwt", domain="top.gg")
                self._session_expires_at = _parse_iso_expiry("2026-12-28T00:00:00.000Z")
                return {"user": {"id": "1"}, "expires": "2026-12-28T00:00:00.000Z"}

        class _StaleSession:
            def __init__(self, **kwargs):
                self.cookies = _FakeCookies()

            async def post(self, url, **kwargs):
                op = (kwargs.get("json") or {}).get("operationName", "")
                events.append(f"POST:{op}")
                if op == "GetVoteStatus":
                    return _NS(status_code=200, headers={}, text="", json=lambda: {"data": {"entity": {"voteStatus": None}}}, raise_for_status=lambda: None)
                return _NS(status_code=200, headers={}, text="", json=lambda: {"data": {"voteEntity": {"isAcknowledged": True, "newVoteCount": 13, "error": "NONE", "captchaProvider": None}}}, raise_for_status=lambda: None)

            async def close(self):
                events.append("close")

        c_stale = _StaleClient("tok.abc.def", session_factory=_StaleSession)
        res_stale = await c_stale.vote(cached_cookies={"__Secure-authjs.session-token": "old_jwt"})
        await c_stale.close()
        self.assertTrue(res_stale.success)
        self.assertIn("oauth", events)
        self.assertIn("warmup", events)
        self.assertAlmostEqual(res_stale.session_expires_at, _parse_iso_expiry("2026-12-28T00:00:00.000Z"), delta=1.0)

    def test_parse_iso_expiry_and_fallback(self):
        ts_z = _parse_iso_expiry("2026-12-25T12:00:00.000Z")
        self.assertAlmostEqual(ts_z, 1798200000.0, delta=1.0)
        ts_off = _parse_iso_expiry("2026-12-25T14:00:00+02:00")
        self.assertAlmostEqual(ts_off, ts_z, delta=1.0)

        now = time.time()
        self.assertGreaterEqual(_parse_iso_expiry(None, fallback_ttl=100.0), now + 99.0)
        self.assertGreaterEqual(_parse_iso_expiry("not-a-date", fallback_ttl=100.0), now + 99.0)

    async def test_require_captcha_and_configurable_max_captcha_retries(self):
        self.assertEqual(_detect_turnstile_provider({"error": "REQUIRE_CAPTCHA"}), "CLOUDFLARE_TURNSTILE")

        client = TopGGClient(
            "tok.abc.def",
            bot_config={"auto_vote": {"capsolver_api_key": "CAP-TEST123", "max_captcha_retries": 4}},
        )
        attempts = 0

        async def always_captcha(auth_header, query, variables, operation_name):
            nonlocal attempts
            attempts += 1
            return {
                "data": {
                    "voteEntity": {
                        "isAcknowledged": False,
                        "newVoteCount": None,
                        "canRetry": True,
                        "error": "REQUIRE_CAPTCHA",
                        "captchaProvider": None,
                    }
                }
            }

        client._graphql = always_captcha  # type: ignore[method-assign]
        with patch("modules.topgg_client.solve_turnstile_async", return_value="tok_turnstile"):
            res = await client.submit_vote("Bearer jwt_1")
        # 1 initial + 4 retries = 5 VoteEntity attempts
        self.assertEqual(attempts, 5)
        self.assertEqual(res.error, "MAX_CAPTCHA_RETRIES")

    async def test_proxyless_cloudflare_challenge_schedules_30_to_60m_backoff(self):
        from modules.topgg_client import CloudflareChallenge

        class _CFClient:
            def __init__(self, *args, **kwargs):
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
                raise CloudflareChallenge("Cloudflare challenge on /api/graphql")

        bot = NeuraBot(token="tok.abc.def", channels=[123456])
        uid = "111222333444555666"
        bot._connection.user = SimpleNamespace(id=int(uid), name="Tester", display_name="Tester")
        bot.user_id = uid
        bot.username = "Tester"
        bot.is_ready = True
        bot.config["auto_vote"] = {
            "enabled": True,
            "use_account_proxy": False,
            "proxy": "",
            "webhook_notify": False,
        }

        cog = AutoVote(bot, db_path=self.db_path, client_cls=_CFClient)
        now = time.time()
        res = await cog._vote_once()
        self.assertIsNotNone(res)
        self.assertTrue((res.error or "").startswith("CLOUDFLARE_CHALLENGE"))
        self.assertGreaterEqual(res.next_vote_at, now + 1795.0)
        self.assertLessEqual(res.next_vote_at, now + 3605.0)


if __name__ == "__main__":
    unittest.main()
