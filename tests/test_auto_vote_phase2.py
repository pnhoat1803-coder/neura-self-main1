import asyncio
import json
import os
import tempfile
import time
import unittest
from types import SimpleNamespace

from cogs.auto_vote import AutoVote, _reset_fleet_pacer, reserve_fleet_slot
from core.bot import NeuraBot
from modules.topgg_client import (
    CloudflareChallenge,
    TopGGClient,
    TopGGVoteResult,
    _ChallengeGuard,
    extract_turnstile_providers,
)
from utils import history_tracker as ht


class _FakeCookies:
    def __init__(self):
        self._data: dict[str, str] = {}

    def set(self, name: str, value: str, domain: str = "") -> None:
        self._data[name] = value

    def get(self, name: str, default=None):
        return self._data.get(name, default)

    def items(self):
        return self._data.items()


class _FakeResponse:
    def __init__(self, status_code: int = 200, headers: dict | None = None, json_data: dict | None = None):
        self.status_code = status_code
        self.headers = headers or {}
        self._json_data = json_data or {}

    def json(self):
        return self._json_data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeRawSession:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.cookies = _FakeCookies()
        self.closed = False
        self.requests: list[tuple[str, str]] = []

    async def get(self, url: str, **kwargs):
        self.requests.append(("GET", url))
        return _FakeResponse(200, json_data={"user": {"id": "1"}, "csrfToken": "csrf1"})

    async def post(self, url: str, **kwargs):
        self.requests.append(("POST", url))
        return _FakeResponse(200, json_data={})

    async def close(self):
        self.closed = True


class TestChallengeGuard(unittest.IsolatedAsyncioTestCase):
    async def test_raises_only_on_403_cf_mitigated_challenge(self):
        class _DummyInner:
            def __init__(self, resp):
                self._resp = resp

            async def get(self, url, **kwargs):
                return self._resp

            async def post(self, url, **kwargs):
                return self._resp

        guard_cf = _ChallengeGuard(
            _DummyInner(_FakeResponse(403, headers={"cf-mitigated": "challenge"}))
        )
        with self.assertRaises(CloudflareChallenge):
            await guard_cf.get("https://top.gg/api/graphql")

        guard_403_plain = _ChallengeGuard(_DummyInner(_FakeResponse(403, headers={})))
        resp_plain = await guard_403_plain.post("https://top.gg/api/graphql")
        self.assertEqual(resp_plain.status_code, 403)

        guard_200 = _ChallengeGuard(_DummyInner(_FakeResponse(200, headers={"cf-mitigated": "challenge"})))
        resp_200 = await guard_200.get("https://top.gg/bot/408785106942164992/vote")
        self.assertEqual(resp_200.status_code, 200)


class TestSplitSessionBehavior(unittest.IsolatedAsyncioTestCase):
    async def test_single_proxied_session_used_for_login_and_graphql(self):
        created: list[_FakeRawSession] = []

        def factory(**kwargs):
            sess = _FakeRawSession(**kwargs)
            created.append(sess)
            return sess

        client = TopGGClient(
            "discord.raw.token",
            proxy="http://user:pass@proxy.example.com:8080",
            session_factory=factory,
        )
        await client.open()
        try:
            self.assertEqual(len(created), 1)
            self.assertIs(client.login_session, client.session)
            self.assertIs(client.discord_session, client.session)
            self.assertEqual(
                client.session._inner.kwargs.get("proxies"),
                {
                    "http": "http://user:pass@proxy.example.com:8080",
                    "https": "http://user:pass@proxy.example.com:8080",
                },
            )

            client.session.cookies.set("__Secure-authjs.session-token", "jwt_abc", domain="top.gg")
            self.assertEqual(
                client.session.cookies.get("__Secure-authjs.session-token"),
                "jwt_abc",
            )
            self.assertEqual(client.build_auth_header(), "Bearer jwt_abc")
        finally:
            await client.close()


class TestAutoVoteCogBehavior(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _reset_fleet_pacer()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_vote.db")
        ht.init_db(db_path=self.db_path)

    def tearDown(self):
        _reset_fleet_pacer()
        self.tmpdir.cleanup()

    def _make_bot(self, uid: str = "111222333444555666", proxy_url: str | None = None):
        bot = NeuraBot(token="tok.abc.def", channels=[123456], proxy_url=proxy_url)
        bot._connection.user = SimpleNamespace(id=int(uid), name="Tester", display_name="Tester")
        bot.user_id = uid
        bot.username = "Tester"
        bot.is_ready = True
        bot.config["auto_vote"] = {
            "enabled": True,
            "cooldown_hours": [12, 14],
            "jitter_seconds": [0, 0],
            "fleet_stagger_seconds": [0.1, 0.1],
            "use_account_proxy": True,
            "proxy": "",
            "webhook_notify": False,
        }
        return bot

    async def test_proxy_rotation_on_cloudflare_challenge_reuses_cookies(self):
        attempts: list[tuple[str | None, dict | None]] = []

        class _RotatingClient:
            def __init__(self, token, proxy=None, bot_config=None):
                self.proxy = proxy
                self._token = None
                self._cookies = {}

            async def open(self):
                pass

            async def close(self):
                pass

            def get_session_token(self):
                return self._token

            def export_cookies(self):
                return dict(self._cookies)

            async def vote(self, cached_cookies=None):
                attempts.append((self.proxy, cached_cookies))
                if len(attempts) == 1:
                    # Simulate login completed before CF hit the vote proxy
                    self._token = "saved_jwt_1"
                    self._cookies = {"__Secure-authjs.session-token": "saved_jwt_1"}
                    raise CloudflareChallenge("CF challenge")
                return TopGGVoteResult(success=True, new_vote_count=42)

        bot = self._make_bot(proxy_url="http://alice:pw@proxy.local:8080")
        cog = AutoVote(
            bot,
            db_path=self.db_path,
            client_cls=_RotatingClient,
            ip_switch_delay=(0.0, 0.0),
        )
        res = await cog._vote_once()
        self.assertIsNotNone(res)
        self.assertTrue(res.success)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0][0], "http://alice:pw@proxy.local:8080")
        self.assertRegex(
            attempts[1][0],
            r"^http://alice-session-[0-9a-f]{8}:pw@proxy\.local:8080$",
        )
        self.assertEqual(
            attempts[1][1],
            {"__Secure-authjs.session-token": "saved_jwt_1"},
        )

    async def test_reserve_fleet_slot_serializes_concurrent_callers(self):
        t0 = time.monotonic()
        waits = await asyncio.gather(
            reserve_fleet_slot([0.12, 0.12]),
            reserve_fleet_slot([0.12, 0.12]),
        )
        elapsed = time.monotonic() - t0
        self.assertEqual(waits[0], 0.0)
        self.assertGreaterEqual(waits[1], 0.10)
        self.assertGreaterEqual(elapsed, 0.10)

    async def test_captcha_pause_guard_blocks_vote_attempt(self):
        called = False

        class _NeverCalledClient:
            def __init__(self, *args, **kwargs):
                nonlocal called
                called = True

        bot = self._make_bot()
        bot.pause("captcha")
        cog = AutoVote(bot, db_path=self.db_path, client_cls=_NeverCalledClient)
        res = await cog._vote_once()
        self.assertIsNone(res)
        self.assertFalse(called)

    async def test_sqlite_persisted_cooldown_prevents_revote(self):
        called = False

        class _NeverCalledClient:
            def __init__(self, *args, **kwargs):
                nonlocal called
                called = True

        uid = "999888777666555444"
        bot = self._make_bot(uid=uid)
        future_next = time.time() + 3600.0
        ht.record_topgg_vote(uid, time.time(), future_next, 3, db_path=self.db_path)

        cog = AutoVote(bot, db_path=self.db_path, client_cls=_NeverCalledClient)
        res = await cog._vote_once()
        self.assertIsNotNone(res)
        self.assertTrue(res.on_cooldown)
        self.assertAlmostEqual(res.next_vote_at, future_next, delta=1.0)
        self.assertFalse(called)


class TestTurnstileProviderConfigExtraction(unittest.TestCase):
    def test_extracts_keys_from_neura_settings(self):
        """Verify extract_turnstile_providers reads from flat schema security.captcha_solver"""
        cfg = {
            "security": {
                "captcha_solver": {
                    "tiered": True,
                    "tier_retries": 4,
                    "service": "tiered",
                    "yescaptcha_api_key": "yc_key_1",
                    "captchaly_api_key": "cap_key_1",
                }
            },
            "auto_vote": {
                "enabled": True,
                "turnstile_retries": 3,
            },
        }
        providers = extract_turnstile_providers(cfg)
        # Module reads from auto_vote.turnstile_retries (default 3) for tiered config
        self.assertEqual(
            providers,
            [
                {"name": "captchaly", "api_key": "cap_key_1", "retries": 3},
                {"name": "yescaptcha", "api_key": "yc_key_1", "retries": 3},
            ],
        )

        # Single-service: uses generic api_key from security.captcha_solver
        cfg_yc_only = {
            "security": {
                "captcha_solver": {
                    "tiered": False,
                    "service": "yescaptcha",
                    "api_key": "legacy_yc",
                    "tier_retries": 4,
                }
            },
            "auto_vote": {"turnstile_retries": 3},
        }
        self.assertEqual(
            extract_turnstile_providers(cfg_yc_only),
            [{"name": "yescaptcha", "api_key": "legacy_yc", "retries": 3}],
        )


if __name__ == "__main__":
    unittest.main()
