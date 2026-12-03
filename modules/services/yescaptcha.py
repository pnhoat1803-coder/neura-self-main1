# This file is part of NeuraSelf-UwU.
# Copyright (c) 2025-Present Routo
#
# NeuraSelf-UwU is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# You should have received a copy of the GNU General Public License
# along with NeuraSelf-UwU. If not, see <https://www.gnu.org/licenses/>.

"""YesCaptcha provider used by Neura's OwO web-verification and image-captcha flows.

The upstream project uses the standard ``createTask`` -> ``getTaskResult``
protocol. This implementation keeps that protocol, adds ``ImageToTextTask``
support for classic text-image captchas, enforces wall-clock deadlines, and
preserves provider failure metadata so the security state machine can decide
whether retrying is useful instead of treating every failure as an ambiguous
empty solution.
"""

import asyncio
import aiohttp
import base64


class YesCaptchaProviderError(RuntimeError):
    """A credential-safe YesCaptcha API failure."""

    def __init__(
        self,
        stage,
        code,
        message,
        *,
        retryable=False,
        http_status=None,
    ):
        super().__init__(str(message or code or "YesCaptcha request failed"))
        self.stage = str(stage or "provider")
        self.code = str(code or "provider_error")
        self.retryable = bool(retryable)
        self.http_status = http_status

    def as_dict(self):
        result = {
            "stage": self.stage,
            "code": self.code,
            "message": str(self)[:240],
            "retryable": self.retryable,
        }
        if self.http_status is not None:
            result["http_status"] = self.http_status
        return result


class YesCaptchaService:
    CREATE_URL = "https://api.yescaptcha.com/createTask"
    RESULT_URL = "https://api.yescaptcha.com/getTaskResult"
    BALANCE_URL = "https://api.yescaptcha.com/getBalance"
    # Keep the task target identical to Neura upstream. YesCaptcha binds the
    # solution to the OwO origin; using the /captcha path can produce a token
    # that the OwO verification endpoint rejects.
    WEBSITE_URL = "https://owobot.com"

    # Codes that will fail identically on every retry: a wrong key, no money,
    # a blocked account/IP, or a request the provider cannot accept at all.
    _TERMINAL_CODES = {
        "ERROR_KEY_DOES_NOT_EXIST",
        "ERROR_ZERO_BALANCE",
        "ERROR_ACCOUNT_SUSPENDED",
        "ERROR_IP_NOT_ALLOWED",
        "ERROR_TASK_NOT_SUPPORTED",
        "ERROR_BAD_PARAMETERS",
        "ERROR_INVALID_TASK_DATA",
    }
    # Known-transient codes, kept explicit so intent survives a refactor.
    # ``ERROR_TASK_TIMEOUT`` is the provider's own "task expired in our queue"
    # and is the same failure the local poll deadline already retries.
    _RETRYABLE_CODES = {
        "ERROR_NO_SLOT_AVAILABLE",
        "ERROR_SERVICE_UNAVAILABLE",
        "ERROR_SERVICE_NOT_AVAILABLE",
        "ERROR_TASK_ABSENT",
        "ERROR_TASK_NOT_READY",
        "ERROR_TASK_TIMEOUT",
        "ERROR_CAPTCHA_UNSOLVABLE",
        "ERROR_RATE_LIMIT",
        "ERROR_TOO_MUCH_REQUESTS",
    }

    # Preserve NeuraSelf-UwU's upstream softID.
    DEFAULT_SOFT_ID = 100629

    def __init__(self, bot, api_key, site_key):
        self.bot = bot
        self.api_key = str(api_key or "").strip()
        self.site_key = str(site_key or "").strip()
        self.last_error = None
        self.soft_id = self.DEFAULT_SOFT_ID

    def _solver_config(self):
        config = getattr(self.bot, "config", {}) or {}
        value = config.get("security", {}).get("captcha_solver", {})
        return value if isinstance(value, dict) else {}

    def _setting(self, key, default, minimum, maximum):
        try:
            value = float(self._solver_config().get(key, default))
        except (TypeError, ValueError):
            value = float(default)
        return min(float(maximum), max(float(minimum), value))

    @staticmethod
    def _error_id(payload):
        try:
            return int(payload.get("errorId", 0))
        except (AttributeError, TypeError, ValueError):
            return None

    @staticmethod
    def _http_status_is_terminal(http_status):
        """4xx means the request itself is wrong; 408/429 mean 'try again'."""
        if not isinstance(http_status, int):
            return False
        return 400 <= http_status < 500 and http_status not in (408, 429)

    @classmethod
    def _provider_error(cls, stage, payload, *, http_status=None):
        payload = payload if isinstance(payload, dict) else {}
        raw_code = payload.get("errorCode")
        error_id = cls._error_id(payload)
        code = str(raw_code or (
            f"provider_error_{error_id}" if error_id not in (None, 0)
            else "invalid_response"
        ))
        description = str(
            payload.get("errorDescription")
            or payload.get("errorMessage")
            or code.replace("_", " ").lower()
        )[:240]
        if http_status is not None:
            message = f"YesCaptcha {stage} endpoint returned HTTP {http_status}"
        elif error_id not in (None, 0):
            message = f"YesCaptcha {stage} error {error_id}: {description}"
        else:
            message = description
        retryable = (
            code in cls._RETRYABLE_CODES
            or not (
                code in cls._TERMINAL_CODES
                or cls._http_status_is_terminal(http_status)
            )
        )
        return YesCaptchaProviderError(
            stage,
            code,
            message,
            retryable=retryable,
            http_status=http_status,
        )

    async def _post_json(
        self, session, url, payload, stage, *, timeout_seconds=None
    ):
        if timeout_seconds is None:
            timeout_seconds = self._setting(
                "provider_request_timeout_seconds", 20, 5, 60
            )
        timeout = aiohttp.ClientTimeout(
            total=float(timeout_seconds)
        )
        try:
            async with session.post(url, json=payload, timeout=timeout) as resp:
                if resp.status != 200:
                    raise self._provider_error(
                        stage,
                        {"errorCode": f"HTTP_{resp.status}"},
                        http_status=resp.status,
                    )
                try:
                    data = await resp.json(content_type=None)
                except Exception as exc:
                    raise YesCaptchaProviderError(
                        stage,
                        "invalid_json",
                        "YesCaptcha returned an invalid JSON response.",
                        retryable=True,
                    ) from exc
        except asyncio.TimeoutError as exc:
            raise YesCaptchaProviderError(
                stage,
                "timeout",
                "YesCaptcha request timed out.",
                retryable=True,
            ) from exc

        if not isinstance(data, dict):
            raise YesCaptchaProviderError(
                stage,
                "invalid_response",
                "YesCaptcha returned an invalid response object.",
                retryable=True,
            )
        error_id = self._error_id(data)
        if error_id is None:
            raise YesCaptchaProviderError(
                stage,
                "invalid_response",
                "YesCaptcha response omitted a valid errorId.",
                retryable=True,
            )
        if error_id != 0:
            raise self._provider_error(stage, data)
        return data

    def _remember_error(self, error):
        if isinstance(error, YesCaptchaProviderError):
            self.last_error = error.as_dict()
        else:
            self.last_error = {
                "stage": "provider",
                "code": "unexpected_error",
                "message": "Unexpected YesCaptcha provider failure.",
                "retryable": True,
            }

    async def get_balance(self):
        if not self.api_key:
            raise ValueError("YesCaptcha API key is missing")
        self.last_error = None
        try:
            async with aiohttp.ClientSession() as session:
                data = await self._post_json(
                    session,
                    self.BALANCE_URL,
                    {"clientKey": self.api_key},
                    "balance",
                    timeout_seconds=10,
                )
            if "balance" not in data:
                raise YesCaptchaProviderError(
                    "balance",
                    "missing_balance",
                    "YesCaptcha balance response omitted balance.",
                    retryable=True,
                )
            try:
                return float(data["balance"])
            except (TypeError, ValueError) as exc:
                raise YesCaptchaProviderError(
                    "balance",
                    "invalid_balance",
                    "YesCaptcha returned an invalid balance.",
                    retryable=True,
                ) from exc
        except Exception as exc:
            self._remember_error(exc)
            self.bot.log("ERROR", f"Failed to get YesCaptcha balance: {exc}")
            # Transport/provider errors must never be converted to a real zero.
            raise

    async def solve_hcaptcha(self, retries=2):
        """Create and poll an hCaptcha task, returning a verified-shape token."""
        self.last_error = None
        if not self.api_key:
            error = YesCaptchaProviderError(
                "create_task", "missing_api_key", "YesCaptcha API key is missing."
            )
            self._remember_error(error)
            return None
        if not self.site_key:
            error = YesCaptchaProviderError(
                "create_task", "missing_site_key", "OwO hCaptcha site key is missing."
            )
            self._remember_error(error)
            return None

        try:
            retries = min(5, max(1, int(retries or 1)))
        except (TypeError, ValueError):
            retries = 2

        poll_interval = 2.0
        max_polls = 45
        task_timeout = self._setting(
            "provider_task_timeout_seconds", 110, 60, 180
        )
        payload = {
            "clientKey": self.api_key,
            "task": {
                "type": "HCaptchaTaskProxyless",
                "websiteKey": self.site_key,
                "websiteURL": self.WEBSITE_URL,
            },
        }
        if self.soft_id:
            payload["softID"] = self.soft_id

        async with aiohttp.ClientSession() as session:
            for attempt in range(1, retries + 1):
                try:
                    self.bot.log(
                        "SYS", f"Creating YesCaptcha task (Attempt {attempt}/{retries})..."
                    )
                    data = await self._post_json(
                        session,
                        self.CREATE_URL,
                        payload,
                        "create_task",
                        timeout_seconds=15,
                    )
                    task_id = data.get("taskId")
                    if task_id in (None, ""):
                        raise YesCaptchaProviderError(
                            "create_task",
                            "missing_task_id",
                            "YesCaptcha accepted the task but returned no taskId.",
                            retryable=True,
                        )

                    poll_deadline = asyncio.get_running_loop().time() + task_timeout
                    for _poll in range(max_polls):
                        remaining = poll_deadline - asyncio.get_running_loop().time()
                        if remaining <= 0:
                            break
                        await asyncio.sleep(min(poll_interval, remaining))
                        remaining = poll_deadline - asyncio.get_running_loop().time()
                        if remaining <= 0:
                            break
                        try:
                            result = await self._post_json(
                                session,
                                self.RESULT_URL,
                                {"clientKey": self.api_key, "taskId": task_id},
                                "get_task_result",
                                timeout_seconds=min(10.0, max(1.0, remaining)),
                            )
                        except YesCaptchaProviderError as exc:
                            if exc.code == "timeout":
                                self._remember_error(exc)
                                continue
                            raise
                        status = str(result.get("status") or "").lower()
                        if status == "processing":
                            continue
                        if status != "ready":
                            raise YesCaptchaProviderError(
                                "get_task_result",
                                "unexpected_status",
                                f"YesCaptcha returned unexpected task status: {status or 'missing'}.",
                                retryable=True,
                            )
                        solution = result.get("solution")
                        solution = solution if isinstance(solution, dict) else {}
                        token = str(
                            solution.get("gRecaptchaResponse")
                            or solution.get("token")
                            or ""
                        ).strip()
                        if not token:
                            raise YesCaptchaProviderError(
                                "get_task_result",
                                "empty_solution",
                                "YesCaptcha marked the task ready without a solution token.",
                                retryable=True,
                            )
                        self.last_error = None
                        self.bot.log(
                            "SUCCESS", "YesCaptcha solved hCaptcha successfully."
                        )
                        return token

                    raise YesCaptchaProviderError(
                        "get_task_result",
                        "task_timeout",
                        "YesCaptcha task did not finish within "
                        f"{round(task_timeout)}s.",
                        retryable=True,
                    )
                except asyncio.CancelledError:
                    raise
                except YesCaptchaProviderError as exc:
                    self._remember_error(exc)
                    self.bot.log(
                        "WARN" if exc.retryable else "ERROR",
                        f"YesCaptcha {exc.stage}/{exc.code}: {exc}",
                    )
                    if not exc.retryable or attempt >= retries:
                        break
                    await asyncio.sleep(min(10.0, 1.5 * attempt))
                except Exception as exc:
                    self._remember_error(exc)
                    self.bot.log("ERROR", f"YesCaptcha solver task failed: {exc}")
                    if attempt >= retries:
                        break
                    await asyncio.sleep(min(10.0, 1.5 * attempt))
        return None

    async def solve_image(self, image_data, letter_count=5, retries=2):
        """Create and poll an ImageToTextTask, returning the case-sensitive solved string."""
        self.last_error = None
        if not self.api_key:
            error = YesCaptchaProviderError(
                "create_task", "missing_api_key", "YesCaptcha API key is missing."
            )
            self._remember_error(error)
            return None

        if isinstance(image_data, bytes):
            b64_body = base64.b64encode(image_data).decode("utf-8")
        elif isinstance(image_data, str):
            b64_body = image_data
            if "," in b64_body:
                b64_body = b64_body.split(",", 1)[1]
            b64_body = b64_body.strip()
        else:
            return None

        try:
            retries = min(5, max(1, int(retries or 1)))
        except (TypeError, ValueError):
            retries = 2

        poll_interval = 1.0
        max_polls = 30
        task_timeout = self._setting(
            "image_provider_task_timeout_seconds", 30, 10, 60
        )
        task_payload = {
            "type": "ImageToTextTask",
            "body": b64_body,
            "case": True,
        }
        if letter_count and int(letter_count) > 0:
            task_payload["minLength"] = int(letter_count)
            task_payload["maxLength"] = int(letter_count)

        payload = {
            "clientKey": self.api_key,
            "task": task_payload,
        }
        if self.soft_id:
            payload["softID"] = self.soft_id

        async with aiohttp.ClientSession() as session:
            for attempt in range(1, retries + 1):
                try:
                    self.bot.log(
                        "SYS", f"Creating YesCaptcha ImageToTextTask (Attempt {attempt}/{retries})..."
                    )
                    data = await self._post_json(
                        session,
                        self.CREATE_URL,
                        payload,
                        "create_task",
                        timeout_seconds=15,
                    )
                    task_id = data.get("taskId")
                    if task_id in (None, ""):
                        raise YesCaptchaProviderError(
                            "create_task",
                            "missing_task_id",
                            "YesCaptcha accepted the image task but returned no taskId.",
                            retryable=True,
                        )

                    poll_deadline = asyncio.get_running_loop().time() + task_timeout
                    for _poll in range(max_polls):
                        remaining = poll_deadline - asyncio.get_running_loop().time()
                        if remaining <= 0:
                            break
                        await asyncio.sleep(min(poll_interval, remaining))
                        remaining = poll_deadline - asyncio.get_running_loop().time()
                        if remaining <= 0:
                            break
                        try:
                            result = await self._post_json(
                                session,
                                self.RESULT_URL,
                                {"clientKey": self.api_key, "taskId": task_id},
                                "get_task_result",
                                timeout_seconds=min(10.0, max(1.0, remaining)),
                            )
                        except YesCaptchaProviderError as exc:
                            if exc.code == "timeout":
                                self._remember_error(exc)
                                continue
                            raise

                        status = str(result.get("status") or "").lower()
                        if status == "processing":
                            continue
                        if status != "ready":
                            raise YesCaptchaProviderError(
                                "get_task_result",
                                "unexpected_status",
                                f"YesCaptcha returned unexpected task status: {status or 'missing'}.",
                                retryable=True,
                            )
                        solution = result.get("solution")
                        solution = solution if isinstance(solution, dict) else {}
                        text = str(solution.get("text") or "").strip()
                        text = "".join(text.split())
                        if not text:
                            raise YesCaptchaProviderError(
                                "get_task_result",
                                "empty_solution",
                                "YesCaptcha marked the task ready without solution text.",
                                retryable=True,
                            )
                        self.last_error = None
                        self.bot.log(
                            "SUCCESS", f"YesCaptcha solved image captcha successfully: {text}"
                        )
                        return text

                    raise YesCaptchaProviderError(
                        "get_task_result",
                        "task_timeout",
                        f"YesCaptcha image task did not finish within {round(task_timeout)}s.",
                        retryable=True,
                    )
                except asyncio.CancelledError:
                    raise
                except YesCaptchaProviderError as exc:
                    self._remember_error(exc)
                    self.bot.log(
                        "WARN" if exc.retryable else "ERROR",
                        f"YesCaptcha {exc.stage}/{exc.code}: {exc}",
                    )
                    if not exc.retryable or attempt >= retries:
                        break
                    await asyncio.sleep(min(5.0, 1.0 * attempt))
                except Exception as exc:
                    self._remember_error(exc)
                    self.bot.log("ERROR", f"YesCaptcha image solver task failed: {exc}")
                    if attempt >= retries:
                        break
                    await asyncio.sleep(min(5.0, 1.0 * attempt))
        return None
