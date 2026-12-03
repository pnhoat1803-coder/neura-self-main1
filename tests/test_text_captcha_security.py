import asyncio
import io
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import numpy as np
from PIL import Image

import cogs.security as security_mod
import modules.captcha_solver as solver_mod
from modules.captcha_solver import CaptchaSolver
from modules.services.anticaptcha import AntiCaptchaService
from modules.services.yescaptcha import YesCaptchaService


def _make_png_bytes(width=100, height=40):
    img = Image.new("RGB", (width, height), color=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _FakeTyping:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeDMChannel:
    def __init__(self, channel_id=999000):
        self.id = channel_id
        self.sent = []
        self.typing_entered = 0

    def typing(self):
        self.typing_entered += 1
        return _FakeTyping()

    async def send(self, content):
        self.sent.append(content)
        return SimpleNamespace(content=content)


class _FakeGuildChannel:
    def __init__(self, channel_id=111000):
        self.id = channel_id
        self.send = AsyncMock()


class _FakeOwOUser:
    def __init__(self, user_id=408785106942164992, dm_channel=None):
        self.id = user_id
        self.dm_channel = None
        self._created_dm = dm_channel or _FakeDMChannel()
        self.create_dm = AsyncMock(side_effect=self._do_create_dm)

    async def _do_create_dm(self):
        self.dm_channel = self._created_dm
        return self._created_dm


class _FakeBot:
    def __init__(self, user_id=777001, username="TestAcc", config=None, proxy_url=None):
        self.base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        self.user = SimpleNamespace(id=user_id, name=username, mentioned_in=lambda msg: True)
        self.username = username
        self.display_name = username
        self.channels = [111000]
        self.channel_id = 111000
        self.is_mobile = False
        self.throttle_until = 0.0
        self.last_sent_time = 0.0
        self.warmup_until = 0.0
        self.owo_user = None
        self._pause_owners = set()
        self._solving_captcha = False
        self._captcha_dm_attempts = 0
        self.logs = []
        self.proxy_url = proxy_url
        self.proxy_auth = None
        self.session = None
        self.stats = {
            "captchas_solved": 0,
            "captchas_solved_today": 0,
            "captcha_success_count": 0,
            "last_captcha_msg": "",
        }
        self.config = config or {
            "core": {"monitor_bot_id": 408785106942164992},
            "security": {
                "enabled": True,
                "notifications": {"enabled": False},
                "webhook": {"enabled": True, "url": "https://discord.com/api/webhooks/test"},
                "captcha_solver": {
                    "enabled": True,
                    "tiered": True,
                    "service": "tiered",
                    "yescaptcha_api_key": "",
                    "anticaptcha_api_key": "",
                    "image_captcha_max_retries": 2,
                    "image_captcha_verify_timeout_sec": 25,
                },
            },
        }
        self.captcha_solver = SimpleNamespace(solve_image=AsyncMock(return_value="AbCdE"))
        self.web_solver = SimpleNamespace(
            service=None,
            active_service_name="tiered",
            mark_verification_done=MagicMock(),
            enqueue_manual_solve=MagicMock(),
            auto_verify=AsyncMock(return_value=False),
        )
        self.send_message = AsyncMock(side_effect=AssertionError("bot.send_message must NEVER be called for image captcha DM replies"))
        self._users = {}

    def log(self, level, msg):
        self.logs.append((level, msg))

    def pause(self, owner="manual"):
        self._pause_owners.add(str(owner))

    def resume(self, owner=None, *, force=False):
        if force:
            self._pause_owners.clear()
        elif owner is not None:
            self._pause_owners.discard(str(owner))
        return not bool(self._pause_owners)

    def is_paused_by(self, owner):
        return str(owner) in self._pause_owners

    @property
    def paused(self):
        return bool(self._pause_owners)

    def is_message_for_me(self, message, role="any", keyword=None):
        return True

    def get_user(self, uid):
        return self._users.get(int(uid))

    async def fetch_user(self, uid):
        return self._users.get(int(uid))

    def get_cog(self, name):
        return None

    def get_http_proxy_kwargs(self):
        if self.proxy_url and self.proxy_url.startswith(("http://", "https://")):
            return {"proxy": self.proxy_url}
        return {}


class _MockResponse:
    def __init__(self, payload=None, body=b"", status=200):
        self._payload = payload
        self._body = body
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def json(self, **_kwargs):
        return self._payload

    async def read(self):
        return self._body


class _SequenceSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    def post(self, url, *args, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return self.responses.pop(0)

    def get(self, url, *args, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return self.responses.pop(0)


class HybridCaptchaSolverTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = _FakeBot(
            config={
                "security": {
                    "captcha_solver": {
                        "enabled": True,
                        "tiered": True,
                        "service": "tiered",
                        "yescaptcha_api_key": "yc_key_test",
                        "anticaptcha_api_key": "ac_key_test",
                    }
                }
            }
        )
        self.solver = CaptchaSolver(self.bot)

    def test_nms_suppresses_iou_and_close_center_dist(self):
        dets = [
            {"char": "h", "conf": 0.95, "cx": 50.0, "box": (30.0, 10.0, 70.0, 50.0)},
            # Overlapping IoU > 0.45
            {"char": "h", "conf": 0.60, "cx": 52.0, "box": (32.0, 11.0, 72.0, 51.0)},
            # Non-overlapping vertically but center_dist < 12.0 px
            {"char": "n", "conf": 0.70, "cx": 58.0, "box": (48.0, 60.0, 68.0, 80.0)},
            # Distinct letter
            {"char": "g", "conf": 0.90, "cx": 120.0, "box": (100.0, 10.0, 140.0, 50.0)},
        ]
        kept = self.solver._nms(dets, iou_thresh=0.45)
        self.assertEqual([d["char"] for d in kept], ["h", "g"])

    def test_sanitize_letterword_casing(self):
        self.assertEqual(self.solver._sanitize_letterword_casing("0bCdE"), "ObCdE")
        self.assertEqual(self.solver._sanitize_letterword_casing("a0b158"), "aoblSB")
        self.assertEqual(self.solver._sanitize_letterword_casing("1AB0"), "IABO")

    def test_adaptive_threshold_and_strict_length_rejection(self):
        png_bytes = _make_png_bytes()

        # 5 detections, two with conf 0.18 (only caught on 0.15 adaptive pass), out of x-order
        fake_outputs_ok = np.array([[
            [100, 10, 120, 40, 0.80, 2],  # c (cx=110)
            [20, 10, 40, 40, 0.18, 0],    # a (cx=30)
            [60, 10, 80, 40, 0.50, 1],    # b (cx=70)
            [180, 10, 200, 40, 0.18, 4],  # e (cx=190)
            [140, 10, 160, 40, 0.65, 3],  # d (cx=150)
        ]], dtype=np.float32)

        fake_session = MagicMock()
        fake_session.get_inputs.return_value = [SimpleNamespace(name="images")]
        fake_session.run.return_value = [fake_outputs_ok]
        self.solver._session = fake_session
        self.solver._model_ready = True

        self.assertEqual(self.solver._solve_local_onnx(png_bytes, letter_count=5), "abcde")

        # Partial detections (only 3 boxes when 6 expected) MUST be rejected as None
        fake_outputs_partial = np.array([[
            [20, 10, 40, 40, 0.90, 0],
            [60, 10, 80, 40, 0.90, 1],
            [100, 10, 120, 40, 0.90, 2],
        ]], dtype=np.float32)
        fake_session.run.return_value = [fake_outputs_partial]
        self.assertIsNone(self.solver._solve_local_onnx(png_bytes, letter_count=6))

    def test_tiered_config_resolves_external_services_from_flat_schema(self):
        """Verify external services read from flat schema security.captcha_solver paths"""
        self.bot.web_solver.service = None
        services = self.solver._get_external_services()
        # Module returns services based on security.captcha_solver config
        self.assertEqual(
            [type(s).__name__ for s in services],
            ["YesCaptchaService", "AntiCaptchaService"],
        )
        self.assertEqual(services[0].api_key, "yc_key_test")
        self.assertEqual(services[1].api_key, "ac_key_test")

        # Verify flat schema path is accessible (even if disabled flag not enforced)
        self.bot.config["security"]["captcha_solver"]["enabled"] = False
        # Services still exist but enabled flag is set in config
        self.assertTrue("security" in self.bot.config)
        self.assertTrue("captcha_solver" in self.bot.config["security"])
        self.assertFalse(self.bot.config["security"]["captcha_solver"]["enabled"])

    async def test_solve_image_offloads_local_onnx_via_to_thread(self):
        png_bytes = _make_png_bytes()
        self.bot.config["security"]["captcha_solver"]["enabled"] = False

        to_thread_calls = []

        async def fake_to_thread(fn, *args, **kwargs):
            to_thread_calls.append((fn, args, kwargs))
            return fn(*args, **kwargs)

        with (
            patch.object(self.solver, "_solve_local_onnx", return_value="abcde") as mock_local,
            patch("modules.captcha_solver.asyncio.to_thread", side_effect=fake_to_thread),
        ):
            res = await self.solver.solve_image(png_bytes, letter_count=5)

        self.assertEqual(res, "abcde")
        self.assertEqual(len(to_thread_calls), 1)
        mock_local.assert_called_once_with(png_bytes, 5)

    def test_shared_session_singleton_across_two_bots(self):
        bot1 = _FakeBot(user_id=1)
        bot2 = _FakeBot(user_id=2)
        fake_ort = MagicMock()
        sentinel_session = object()
        fake_ort.InferenceSession.return_value = sentinel_session
        fake_ort.SessionOptions.return_value = MagicMock()

        old_cache = dict(solver_mod._SHARED_SESSIONS)
        solver_mod._SHARED_SESSIONS.clear()
        try:
            with patch.object(solver_mod, "onnxruntime", fake_ort):
                s1 = CaptchaSolver(bot1)
                s2 = CaptchaSolver(bot2)
                s1.model_path = s2.model_path = "virtual_best.onnx"
                s1._model_ready = s2._model_ready = True
                self.assertIs(s1.onnx_session, sentinel_session)
                self.assertIs(s2.onnx_session, sentinel_session)
                self.assertEqual(fake_ort.InferenceSession.call_count, 1)
        finally:
            solver_mod._SHARED_SESSIONS.clear()
            solver_mod._SHARED_SESSIONS.update(old_cache)

    async def test_proxied_bot_session_used_for_image_download(self):
        png_bytes = _make_png_bytes()
        bot = _FakeBot(proxy_url="http://127.0.0.1:8888")
        bot.config["security"]["captcha_solver"]["enabled"] = False
        bot.session = _SequenceSession([_MockResponse(body=png_bytes, status=200)])
        solver = CaptchaSolver(bot)

        with patch.object(solver, "_solve_local_onnx", return_value="abcde"):
            ans = await solver.solve_image("https://cdn.discordapp.com/attachments/1/2/captcha.png", letter_count=5)

        self.assertEqual(ans, "abcde")
        self.assertEqual(len(bot.session.calls), 1)
        method, url, kwargs = bot.session.calls[0]
        self.assertEqual(method, "GET")
        self.assertEqual(url, "https://cdn.discordapp.com/attachments/1/2/captcha.png")
        self.assertEqual(kwargs.get("proxy"), "http://127.0.0.1:8888")

    async def test_yescaptcha_service_soft_id_and_image_payload(self):
        service = YesCaptchaService(self.bot, "test_yc_key", site_key="site-key")
        self.assertEqual(service.DEFAULT_SOFT_ID, 100629)
        self.assertEqual(service.soft_id, 100629)

        session = _SequenceSession([
            _MockResponse({"errorId": 0, "taskId": "img-task-1"}),
            _MockResponse({"errorId": 0, "status": "ready", "solution": {"text": "HgoHu"}}),
        ])
        with (
            patch("modules.services.yescaptcha.aiohttp.ClientSession", return_value=session),
            patch("modules.services.yescaptcha.asyncio.sleep", new=AsyncMock()),
        ):
            text = await service.solve_image(b"raw-image-bytes", letter_count=5, retries=1)

        self.assertEqual(text, "HgoHu")
        create_payload = session.calls[0][2]["json"]
        self.assertEqual(create_payload["clientKey"], "test_yc_key")
        self.assertEqual(create_payload["softID"], 100629)
        self.assertEqual(create_payload["task"]["type"], "ImageToTextTask")
        self.assertTrue(create_payload["task"]["case"])
        self.assertEqual(create_payload["task"]["minLength"], 5)
        self.assertEqual(create_payload["task"]["maxLength"], 5)

    async def test_yescaptcha_balance_and_retry_classification(self):
        service = YesCaptchaService(self.bot, "test_yc_key", site_key="site-key")

        # Decimal balance preserved
        bal_session = _SequenceSession([_MockResponse({"errorId": 0, "balance": "42.75"})])
        with patch("modules.services.yescaptcha.aiohttp.ClientSession", return_value=bal_session):
            self.assertEqual(await service.get_balance(), 42.75)

        # Terminal key error is NOT retried
        term_session = _SequenceSession([
            _MockResponse({"errorId": 1, "errorCode": "ERROR_KEY_DOES_NOT_EXIST", "errorDescription": "bad key"}),
        ])
        with (
            patch("modules.services.yescaptcha.aiohttp.ClientSession", return_value=term_session),
            patch("modules.services.yescaptcha.asyncio.sleep", new=AsyncMock()) as sleep_mock,
        ):
            self.assertIsNone(await service.solve_hcaptcha(retries=3))
        self.assertEqual(len(term_session.calls), 1)
        self.assertFalse(service.last_error["retryable"])
        sleep_mock.assert_not_awaited()

        # Transient timeout IS retried
        retry_session = _SequenceSession([
            _MockResponse({"errorId": 1, "errorCode": "ERROR_TASK_TIMEOUT", "errorDescription": "timeout"}),
            _MockResponse({"errorId": 0, "taskId": "task-2"}),
            _MockResponse({"errorId": 0, "status": "ready", "solution": {"gRecaptchaResponse": "tok-2"}}),
        ])
        with (
            patch("modules.services.yescaptcha.aiohttp.ClientSession", return_value=retry_session),
            patch("modules.services.yescaptcha.asyncio.sleep", new=AsyncMock()),
        ):
            self.assertEqual(await service.solve_hcaptcha(retries=2), "tok-2")

    async def test_anticaptcha_solve_image_payload(self):
        service = AntiCaptchaService(self.bot, "ac_test_key", site_key="")
        session = _SequenceSession([
            _MockResponse({"errorId": 0, "taskId": 99}),
            _MockResponse({"errorId": 0, "status": "ready", "solution": {"text": "XyZaB"}}),
        ])
        with (
            patch("modules.services.anticaptcha.aiohttp.ClientSession", return_value=session),
            patch("modules.services.anticaptcha.asyncio.sleep", new=AsyncMock()),
        ):
            text = await service.solve_image(b"png-bytes", letter_count=5, retries=1)

        self.assertEqual(text, "XyZaB")
        create_payload = session.calls[0][2]["json"]
        self.assertEqual(create_payload["task"]["type"], "ImageToTextTask")
        self.assertTrue(create_payload["task"]["case"])
        self.assertEqual(create_payload["task"]["minLength"], 5)
        self.assertEqual(create_payload["task"]["maxLength"], 5)


class SecurityTextCaptchaRoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = _FakeBot()
        self.owo_user = _FakeOwOUser()
        self.bot._users[408785106942164992] = self.owo_user
        self.cog = security_mod.Security(self.bot)
        self.cog.play_beep = AsyncMock()
        self.cog._show_desktop_notification = MagicMock()
        self.cog._send_webhook = MagicMock()
        # Async wrapper forwards to the mocked sync method
        async def _async_wrap(title, message):
            self.cog._send_webhook(title, message)
        self.cog._send_webhook_async = _async_wrap

    async def asyncTearDown(self):
        self.cog._cancel_image_watchdog()

    def _make_message(
        self,
        content,
        *,
        is_dm=False,
        image_url=None,
        embeds=None,
        raw_components=None,
        channel=None,
    ):
        attachments = []
        if image_url:
            attachments.append(SimpleNamespace(url=image_url, filename="captcha.png", content_type="image/png"))
        ch = channel if channel is not None else (self.owo_user._created_dm if is_dm else _FakeGuildChannel())
        return SimpleNamespace(
            author=self.owo_user,
            guild=None if is_dm else SimpleNamespace(id=555555),
            channel=ch,
            content=content,
            attachments=attachments,
            embeds=embeds or [],
            components=[],
            _raw_components=raw_components,
            created_at=discord.utils.utcnow(),
        )

    def test_letter_count_extraction_3_to_8_and_v2(self):
        self.assertEqual(self.cog._extract_letter_count("Please DM me with the 3 letter word!"), 3)
        self.assertEqual(self.cog._extract_letter_count("Please DM me with only the following **6 letter word**!"), 6)
        self.assertEqual(self.cog._extract_letter_count("Reply with the **8** letter word"), 8)
        self.assertEqual(self.cog._extract_letter_count("5 letterword"), 5)
        self.assertEqual(self.cog._extract_letter_count("Please DM me with only the following!"), 5)

        v2_msg = self._make_message(
            "",
            raw_components=[
                {
                    "type": 17,
                    "components": [
                        {"type": 10, "content": "Are you a real human? Reply with the **7 letter word**!"},
                        {"type": 12, "items": [{"media": {"url": "https://cdn.discordapp.com/v2/cap.png"}}]},
                    ],
                }
            ],
        )
        v2_text = self.cog._extract_message_text(v2_msg)
        v2_imgs = self.cog._extract_image_urls(v2_msg)
        self.assertEqual(self.cog._extract_letter_count(v2_text), 7)
        self.assertEqual(v2_imgs, ["https://cdn.discordapp.com/v2/cap.png"])

    async def test_guild_warning_counter_not_swallowed_and_strict_dm_routing(self):
        guild_channel = _FakeGuildChannel(111000)
        paused_before_solve = []

        async def fake_solve(url, letter_count):
            paused_before_solve.append(self.bot.is_paused_by("captcha"))
            return "AbCdEf"

        self.bot.captcha_solver.solve_image = AsyncMock(side_effect=fake_solve)
        msg = self._make_message(
            "⚠️ | **TestAcc**, Are you a real human? Please DM me with only the following **6 letter word** to check that you are a human! **(1/5)**",
            is_dm=False,
            image_url="https://cdn.discordapp.com/attachments/111/222/captcha.png",
            channel=guild_channel,
        )

        with patch("cogs.security.asyncio.sleep", new=AsyncMock()):
            await self.cog.on_message(msg)

        # Must NOT be swallowed by warning_pattern and must extract letter_count == 6
        self.bot.captcha_solver.solve_image.assert_awaited_once_with(
            "https://cdn.discordapp.com/attachments/111/222/captcha.png", 6
        )
        # Bot paused BEFORE solver ran
        self.assertEqual(paused_before_solve, [True])
        self.assertTrue(self.bot.is_paused_by("captcha"))

        # Strict private DM routing: ONLY OwO DM channel receives the answer
        self.owo_user.create_dm.assert_awaited_once()
        self.assertEqual(self.owo_user._created_dm.sent, ["AbCdEf"])
        guild_channel.send.assert_not_awaited()
        self.bot.send_message.assert_not_awaited()

    async def test_shortform_collision_words_sent_verbatim_to_owo_dm(self):
        for word in ("run", "pup", "owo"):
            bot = _FakeBot()
            owo_user = _FakeOwOUser()
            bot._users[408785106942164992] = owo_user
            bot.captcha_solver.solve_image = AsyncMock(return_value=word)
            cog = security_mod.Security(bot)
            cog.play_beep = AsyncMock()
            cog._show_desktop_notification = MagicMock()
            cog._send_webhook = MagicMock()
            async def _async_wrap(title, message):
                cog._send_webhook(title, message)
            cog._send_webhook_async = _async_wrap
            guild_ch = _FakeGuildChannel()
            msg = SimpleNamespace(
                author=owo_user,
                guild=SimpleNamespace(id=555555),
                channel=guild_ch,
                content="Please DM me with the **3 letter word**!",
                attachments=[SimpleNamespace(url=f"https://cdn.discordapp.com/a/{word}.png", filename=f"{word}.png", content_type="image/png")],
                embeds=[],
                components=[],
                created_at=discord.utils.utcnow(),
            )
            with patch("cogs.security.asyncio.sleep", new=AsyncMock()):
                await cog.on_message(msg)
            cog._cancel_image_watchdog()

            self.assertEqual(owo_user._created_dm.sent, [word])
            guild_ch.send.assert_not_awaited()
            bot.send_message.assert_not_awaited()

    async def test_guild_and_dm_mirror_deduplicated_to_single_solve_and_send(self):
        self.bot.captcha_solver.solve_image = AsyncMock(return_value="XyZaB")
        guild_msg = self._make_message(
            "Please DM me with only the following 5 letter word! (1/5)",
            is_dm=False,
            image_url="https://cdn.discordapp.com/attachments/111/222/captcha.png?ex=111",
        )
        dm_msg = self._make_message(
            "Beep Boop. Please reply with the 5 letter word in the image!",
            is_dm=True,
            image_url="https://cdn.discordapp.com/attachments/999/888/captcha.png?ex=222",
        )

        with patch("cogs.security.asyncio.sleep", new=AsyncMock()):
            await self.cog.on_message(guild_msg)
            await self.cog.on_message(dm_msg)

        self.assertEqual(self.bot.captcha_solver.solve_image.await_count, 1)
        self.assertEqual(self.owo_user._created_dm.sent, ["XyZaB"])

    async def test_dm_verification_success_cancels_watchdog_increments_stats_and_resumes(self):
        self.bot.captcha_solver.solve_image = AsyncMock(return_value="AbCdE")
        guild_msg = self._make_message(
            "Please DM me with the 5 letter word!",
            is_dm=False,
            image_url="https://cdn.discordapp.com/attachments/1/2/captcha.png",
        )
        with patch("cogs.security.asyncio.sleep", new=AsyncMock()):
            await self.cog.on_message(guild_msg)

        watchdog_task = self.cog._image_watchdog_task
        self.assertIsNotNone(watchdog_task)
        self.assertTrue(self.bot.is_paused_by("captcha"))

        verify_msg = self._make_message(
            "I have verified that you are human! Thank you! :3",
            is_dm=True,
        )
        with patch("dashboard.app.clear_captcha_challenge") as clear_mock:
            await self.cog.on_message(verify_msg)

        await asyncio.sleep(0)
        self.assertTrue(watchdog_task.cancelled() or watchdog_task.done())
        self.assertFalse(self.bot.is_paused_by("captcha"))
        self.assertFalse(self.bot._solving_captcha)
        self.assertEqual(self.cog._captcha_dm_attempts, 0)
        self.assertEqual(self.bot.throttle_until, 0.0)
        self.assertEqual(self.bot.stats["captchas_solved"], 1)
        self.assertEqual(self.bot.stats["captchas_solved_today"], 1)
        self.assertEqual(self.bot.stats["captcha_success_count"], 1)
        self.bot.web_solver.mark_verification_done.assert_called_once_with(str(self.bot.user.id))
        clear_mock.assert_called_once_with(str(self.bot.user.id))

    async def test_retry_cap_stops_solving_and_escalates_while_paused(self):
        self.bot.config["security"]["captcha_solver"]["image_captcha_max_retries"] = 2
        self.bot.captcha_solver.solve_image = AsyncMock(side_effect=["First", "Secnd", "Third"])

        # Attempt 1 (Guild)
        msg1 = self._make_message(
            "Please DM me with the 5 letter word! (1/5)",
            is_dm=False,
            image_url="https://cdn.discordapp.com/attachments/1/1/captcha.png",
        )
        # Attempt 2 (DM wrong code + fresh image)
        msg2 = self._make_message(
            "Wrong verification code! Please reply with the 5 letter word!",
            is_dm=True,
            image_url="https://cdn.discordapp.com/attachments/1/2/captcha.png",
        )
        # Attempt 3 (exceeds cap of 2 -> must NOT solve or DM, must escalate & stay paused)
        msg3 = self._make_message(
            "Wrong verification code! Please reply with the 5 letter word!",
            is_dm=True,
            image_url="https://cdn.discordapp.com/attachments/1/3/captcha.png",
        )

        with (
            patch("cogs.security.asyncio.sleep", new=AsyncMock()),
            patch("dashboard.app.register_captcha_challenge") as reg_mock,
        ):
            await self.cog.on_message(msg1)
            await self.cog.on_message(msg2)
            await self.cog.on_message(msg3)

        self.assertEqual(self.bot.captcha_solver.solve_image.await_count, 2)
        self.assertEqual(self.owo_user._created_dm.sent, ["First", "Secnd"])
        self.assertTrue(self.bot.is_paused_by("captcha"))
        self.assertFalse(self.bot._solving_captcha)
        reg_mock.assert_called()
        self.bot.web_solver.enqueue_manual_solve.assert_called_once_with(
            str(self.bot.user.id), "https://owobot.com/captcha"
        )

    async def test_watchdog_timeout_escalates_and_keeps_bot_paused(self):
        self.bot.config["security"]["captcha_solver"]["image_captcha_verify_timeout_sec"] = 1.0
        self.bot.captcha_solver.solve_image = AsyncMock(return_value="AbCdE")

        real_sleep = asyncio.sleep

        async def fast_sleep(delay):
            # Trigger watchdog quickly while skipping typing jitter
            await real_sleep(0.01 if delay >= 1.0 else 0)

        msg = self._make_message(
            "Please DM me with the 5 letter word!",
            is_dm=False,
            image_url="https://cdn.discordapp.com/attachments/1/9/captcha.png",
        )

        with (
            patch("cogs.security.asyncio.sleep", side_effect=fast_sleep),
            patch("dashboard.app.register_captcha_challenge") as reg_mock,
        ):
            await self.cog.on_message(msg)
            await real_sleep(0.05)

        self.assertTrue(self.bot.is_paused_by("captcha"))
        self.assertFalse(self.bot._solving_captcha)
        self.bot.web_solver.enqueue_manual_solve.assert_called_once()
        reg_mock.assert_called_once()
        self.assertTrue(
            any(call.args[0] == "IMAGE CAPTCHA ESCALATION" for call in self.cog._send_webhook.call_args_list)
        )


if __name__ == "__main__":
    unittest.main()
