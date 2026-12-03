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

"""Headless Top.gg AutoVote client using split direct/proxied curl_cffi sessions.

Security invariants:
  - Raw Discord tokens are sent ONLY to ``discord.com`` via ``discord_session``
    (direct / unproxied), never through a voting proxy.
  - ``Bearer <jwt>`` is sent ONLY to Top.gg GraphQL endpoints using
    ``__Secure-authjs.session-token``.
  - Raw tokens, session cookies, and proxy credentials are never logged.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlencode, urlparse

try:
    from curl_cffi.requests import AsyncSession as _CurlAsyncSession
except ImportError:
    _CurlAsyncSession = None

log = logging.getLogger("topgg_client")

BOT_DISCORD_ID = "408785106942164992"
TOPGG_ENTITY_ID = "4283331369380249600"
TOPGG_CLIENT_ID = "422087909634736160"
TOPGG_REDIRECT = "https://top.gg/api/auth/callback/discord"
TOPGG_VOTE_URL = f"https://top.gg/bot/{BOT_DISCORD_ID}/vote"
TOPGG_LOGIN_REFERER = (
    "https://top.gg/auth/login?redir=%2Fbot%2F408785106942164992%2Fvote"
)
GRAPHQL_URL = "https://top.gg/api/graphql"


def _resolve_impersonate_target(browser_type: Any = None) -> str:
    """Resolve a supported Chrome impersonation target for the installed curl_cffi."""
    if browser_type is None:
        try:
            from curl_cffi.requests import impersonate as _imp

            real_map = getattr(_imp, "REAL_TARGET_MAP", {}) or {}
            if "chrome" in real_map or getattr(_imp, "DEFAULT_CHROME", None):
                return "chrome"
        except Exception:
            pass
        try:
            from curl_cffi.requests import BrowserType

            browser_type = BrowserType
        except Exception:
            return "chrome"

    best_ver = -1
    best_name: str | None = None
    try:
        for member in browser_type:
            val = str(getattr(member, "value", member))
            m = re.fullmatch(r"chrome(\d+)", val)
            if m:
                ver = int(m.group(1))
                if ver > best_ver:
                    best_ver = ver
                    best_name = val
    except Exception:
        return "chrome"
    return best_name or "chrome"


TLS_IMPERSONATE = _resolve_impersonate_target()

TURNSTILE_SITEKEY = "0x4AAAAAAA-TQ7IDP_8kRlq5"
TURNSTILE_PAGE_URL = TOPGG_VOTE_URL

DISCORD_OAUTH_PAYLOAD = {
    "permissions": "0",
    "authorize": True,
    "integration_type": 0,
    "location_context": {
        "guild_id": "10000",
        "channel_id": "10000",
        "channel_type": 10000,
    },
}

GET_CURRENT_USER_QUERY = """\
query GetCurrentUser {
  user {
    __typename
    avatarUrl
    username
    id
  }
}
"""

VOTE_STATUS_QUERY = """\
query GetVoteStatus($entityId: String!) {
  entity(id: $entityId) {
    id
    voteStatus {
      status
      timeUntilNextVote
      isSubscribed
    }
  }
}
"""

VOTE_ENTITY_MUTATION = """\
mutation VoteEntity($entityId: String!, $encodedData: String!, $query: String!) {
  voteEntity(entityId: $entityId, encodedData: $encodedData, query: $query) {
    isAcknowledged
    newVoteCount
    canRetry
    error
    captchaProvider
  }
}
"""


def _token_fingerprint(token: str) -> str:
    """Non-reversible 8-char SHA-256 prefix for safe log correlation."""
    return hashlib.sha256((token or "").encode()).hexdigest()[:8]


def _parse_iso_expiry(
    expires_str: str | None,
    fallback_ttl: float = 30 * 86400,
) -> float:
    """Parse an ISO-8601 expiry timestamp into Unix seconds with fallback TTL."""
    if expires_str and isinstance(expires_str, str):
        raw = expires_str.strip()
        if raw:
            try:
                normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
                dt = datetime.fromisoformat(normalized)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.timestamp()
            except ValueError:
                pass
    return time.time() + fallback_ttl


def _resolve_max_captcha_retries(
    bot_config: dict | None,
    override: int | None = None,
) -> int:
    """Resolve Turnstile solve+retry attempts (clamped 1..10, default 5)."""
    if override is not None:
        raw = override
    else:
        from core.defaults import get_advanced
        raw = get_advanced(bot_config, "max_captcha_retries", 5)
    try:
        return max(1, min(10, int(raw)))
    except (TypeError, ValueError):
        return 5


def encode_vote_data(
    trace_id: str | None = None,
    captcha_token: str | None = None,
) -> str:
    """Encode ``{"traceId": ..., "captcha"?: ...}`` as base64 JSON for VoteEntity."""
    obj: dict[str, Any] = {"traceId": trace_id or str(uuid.uuid4())}
    if captcha_token:
        obj["captcha"] = captcha_token
    return base64.b64encode(json.dumps(obj, separators=(",", ":")).encode()).decode()


class CloudflareChallenge(RuntimeError):
    """Raised when Top.gg returns HTTP 403 with ``cf-mitigated: challenge``."""


class TopGGRateLimitError(RuntimeError):
    """Raised when Top.gg responds with HTTP 429 rate limiting."""

    def __init__(
        self,
        message: str,
        *,
        retry_after: float | None = None,
        context: str = "",
    ):
        super().__init__(message)
        self.status_code = 429
        self.retry_after = retry_after
        self.context = context


def _parse_retry_after(headers: Any) -> float | None:
    """Parse numeric Retry-After header seconds, or return None if absent/non-numeric."""
    if not headers or not hasattr(headers, "get"):
        return None
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if raw is None:
        return None
    try:
        val = float(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return val if val > 0 else None


def _cf_challenged(resp: Any) -> bool:
    headers = getattr(resp, "headers", None) or {}
    return (
        getattr(resp, "status_code", 0) == 403
        and str(headers.get("cf-mitigated", "")).lower() == "challenge"
    )


class _ChallengeGuard:
    """Session wrapper that raises CloudflareChallenge on interactive CF challenges."""

    def __init__(self, inner: Any):
        self._inner = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    @staticmethod
    def _check(url: str, resp: Any) -> Any:
        if _cf_challenged(resp):
            raise CloudflareChallenge(
                f"Cloudflare challenge on {urlparse(str(url)).path or url}"
            )
        return resp

    async def get(self, url: str, **kwargs: Any) -> Any:
        return self._check(url, await self._inner.get(url, **kwargs))

    async def post(self, url: str, **kwargs: Any) -> Any:
        return self._check(url, await self._inner.post(url, **kwargs))


def _ensure_secure_cookies(session: Any, resp: Any) -> None:
    """Inject ``__Secure-`` / ``__Host-`` cookies if curl_cffi drops them on redirects."""
    raw_headers = getattr(resp, "headers", {}) or {}
    set_cookie_values: list[str] = []
    if hasattr(raw_headers, "get_list"):
        set_cookie_values = raw_headers.get_list("set-cookie")
    elif hasattr(raw_headers, "getlist"):
        set_cookie_values = raw_headers.getlist("set-cookie")
    else:
        sc = raw_headers.get("set-cookie", "")
        if sc:
            set_cookie_values = [sc] if isinstance(sc, str) else list(sc)

    for sc in set_cookie_values:
        if "=" not in sc:
            continue
        parts = sc.split(";")[0].strip()
        eq_pos = parts.index("=")
        name = parts[:eq_pos].strip()
        value = parts[eq_pos + 1 :].strip()
        if name.startswith(("__Secure-", "__Host-")) and not session.cookies.get(name):
            session.cookies.set(name, value, domain="top.gg")


def extract_turnstile_providers(bot_config: dict | None) -> list[dict[str, Any]]:
    """Extract ordered Turnstile providers from Neura's ``settings.json`` structure.

    Reads explicit keys under ``auto_vote`` (``turnstile_service``,
    ``yescaptcha_api_key``, ``captchaly_api_key``, ``capsolver_api_key``,
    ``turnstile_retries``) and falls back to ``security.captcha_solver`` when
    ``auto_vote`` keys are left blank.
    """
    from core.defaults import get_advanced, get_api_keys, get_captcha_security_cfg, get_social_cfg

    cfg = bot_config or {}
    sec_cfg = get_captcha_security_cfg(cfg)
    vote_cfg = get_social_cfg(cfg, "auto_vote")
    unified_keys = get_api_keys(cfg, prefer_auto_vote=True)

    active_service = str(sec_cfg.get("service", "") or "").lower().strip()

    yescaptcha_key = unified_keys.get("yescaptcha", "")
    captchaly_key = unified_keys.get("captchaly", "")
    capsolver_key = unified_keys.get("capsolver", "")

    raw_retries = get_advanced(cfg, "turnstile_retries", 3)
    try:
        retries = max(1, min(10, int(raw_retries)))
    except (TypeError, ValueError):
        retries = 3

    default_order = ("captchaly", "yescaptcha", "capsolver")
    pref = str(vote_cfg.get("turnstile_service", "") or "").lower().strip()
    if pref in default_order:
        order = (pref,) + tuple(p for p in default_order if p != pref)
    elif not pref and not sec_cfg.get("tiered", True) and active_service in default_order:
        order = (active_service,) + tuple(p for p in default_order if p != active_service)
    else:
        order = default_order

    keys = {
        "yescaptcha": yescaptcha_key,
        "captchaly": captchaly_key,
        "capsolver": capsolver_key,
    }
    providers: list[dict[str, Any]] = []
    for name in order:
        if keys[name]:
            providers.append({"name": name, "api_key": keys[name], "retries": retries})
    return providers


def _extract_graphql_error_texts(data: dict | None) -> list[str]:
    texts: list[str] = []
    for err in (data or {}).get("errors") or []:
        if isinstance(err, dict):
            msg = err.get("message")
            if msg:
                texts.append(str(msg))
            ext = err.get("extensions")
            if isinstance(ext, dict) and ext.get("code"):
                texts.append(str(ext["code"]))
        elif err:
            texts.append(str(err))
    return texts


def _is_already_voted_error(
    error_code: Any,
    graphql_errors: list[str] | None = None,
) -> bool:
    candidates: list[str] = []
    if error_code:
        candidates.append(str(error_code))
    if graphql_errors:
        candidates.extend(graphql_errors)
    for raw in candidates:
        norm = raw.strip().upper()
        if norm in ("USER_ALREADY_VOTED", "ALREADY_VOTED", "COOLDOWN"):
            return True
        low = raw.lower()
        if "already voted" in low or "cooldown" in low or "user_already_voted" in low:
            return True
    return False


def _detect_turnstile_provider(
    vote: dict[str, Any] | None,
    graphql_errors: list[str] | None = None,
) -> str | None:
    v = vote or {}
    provider = v.get("captchaProvider")
    if provider:
        return str(provider)
    candidates: list[str] = []
    if v.get("error"):
        candidates.append(str(v["error"]))
    if graphql_errors:
        candidates.extend(graphql_errors)
    for raw in candidates:
        norm = raw.strip().upper()
        if norm in (
            "REQUIRE_CAPTCHA",
            "CAPTCHA_REQUIRED",
            "TURNSTILE_REQUIRED",
            "INVALID_CAPTCHA",
            "CAPTCHA_FAILED",
        ):
            return "CLOUDFLARE_TURNSTILE"
        low = raw.lower()
        if "turnstile" in low or "captcha" in low:
            return "CLOUDFLARE_TURNSTILE"
    return None


def _yescaptcha_proxy_fields(proxy: str | None) -> dict[str, Any]:
    """Convert ``scheme://user:pass@host:port`` into YesCaptcha task proxy fields."""
    if not proxy:
        return {}
    try:
        parts = urlparse(proxy)
        port = parts.port
    except ValueError:
        return {}
    scheme = "socks5" if parts.scheme == "socks5h" else parts.scheme
    if scheme not in ("http", "https", "socks5") or not parts.hostname or not port:
        return {}

    fields: dict[str, Any] = {
        "proxyType": scheme,
        "proxyAddress": parts.hostname,
        "proxyPort": port,
    }
    if parts.username:
        fields["proxyLogin"] = unquote(parts.username)
        fields["proxyPassword"] = unquote(parts.password or "")
    return fields


async def _solve_turnstile_yescaptcha(
    api_key: str,
    sitekey: str,
    page_url: str,
    proxy: str | None = None,
    retries: int = 3,
    poll_interval: float = 3.0,
) -> str | None:
    """Solve Cloudflare Turnstile via YesCaptcha (proxied with proxyless final fallback)."""
    import aiohttp

    proxyless: dict[str, Any] = {
        "type": "TurnstileTaskProxyless",
        "websiteKey": sitekey,
        "websiteURL": page_url,
    }
    proxy_fields = _yescaptcha_proxy_fields(proxy)
    task = {**proxyless, "type": "TurnstileTask", **proxy_fields} if proxy_fields else proxyless

    for attempt in range(1, retries + 1):
        if attempt == retries and task is not proxyless and retries > 1:
            task = proxyless
        log.info(
            "[yescaptcha] Solving Turnstile (attempt %d/%d, mode=%s)",
            attempt,
            retries,
            task["type"],
        )
        try:
            async with aiohttp.ClientSession() as http:
                async with http.post(
                    "https://api.yescaptcha.com/createTask",
                    json={"clientKey": api_key, "task": task, "softID": 94493},
                    timeout=aiohttp.ClientTimeout(total=30),
                ) as resp:
                    data = await resp.json(content_type=None)
                if data.get("errorId") != 0:
                    log.warning("[yescaptcha] createTask error: %s", data.get("errorDescription"))
                    continue
                task_id = data.get("taskId")
                if not task_id:
                    continue

                for _ in range(60):
                    await asyncio.sleep(poll_interval)
                    async with http.post(
                        "https://api.yescaptcha.com/getTaskResult",
                        json={"clientKey": api_key, "taskId": task_id},
                        timeout=aiohttp.ClientTimeout(total=30),
                    ) as rr:
                        res = await rr.json(content_type=None)
                    if res.get("errorId") != 0:
                        log.warning("[yescaptcha] poll error: %s", res.get("errorDescription"))
                        break
                    if res.get("status") == "ready":
                        sol = res.get("solution", {}) or {}
                        token = sol.get("token") or sol.get("gRecaptchaResponse")
                        if token:
                            return token
        except Exception as exc:
            log.warning("[yescaptcha] Error on attempt %d: %s", attempt, exc)
    return None


async def _solve_turnstile_captchaly(
    api_key: str,
    sitekey: str,
    page_url: str,
    retries: int = 3,
) -> str | None:
    """Solve Cloudflare Turnstile via Captchaly GET endpoint."""
    import aiohttp

    for attempt in range(1, retries + 1):
        log.info("[captchaly] Solving Turnstile (attempt %d/%d)", attempt, retries)
        try:
            async with aiohttp.ClientSession() as http:
                async with http.get(
                    "https://v1.captchaly.com/turnstile",
                    params={"sitekey": sitekey, "url": page_url},
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Accept": "application/json",
                    },
                    timeout=aiohttp.ClientTimeout(total=120),
                ) as resp:
                    if resp.status == 429:
                        await asyncio.sleep(3)
                        continue
                    if resp.status != 200:
                        log.warning("[captchaly] HTTP %d on attempt %d", resp.status, attempt)
                        continue
                    data = await resp.json(content_type=None)
                    token = (data or {}).get("token", "")
                    if token:
                        return token
        except Exception as exc:
            log.warning("[captchaly] Error on attempt %d: %s", attempt, exc)
    return None


async def _solve_turnstile_capsolver(
    api_key: str,
    sitekey: str,
    page_url: str,
    retries: int = 3,
    poll_interval: float = 3.0,
) -> str | None:
    """Solve Cloudflare Turnstile via CapSolver ``AntiTurnstileTaskProxyLess``."""
    import aiohttp

    task_payload = {
        "type": "AntiTurnstileTaskProxyLess",
        "websiteURL": page_url,
        "websiteKey": sitekey,
    }
    for attempt in range(1, retries + 1):
        log.info("[capsolver] Solving Turnstile (attempt %d/%d)", attempt, retries)
        try:
            async with aiohttp.ClientSession() as http:
                async with http.post(
                    "https://api.capsolver.com/createTask",
                    json={"clientKey": api_key, "task": task_payload},
                    timeout=aiohttp.ClientTimeout(total=30),
                ) as resp:
                    data = await resp.json(content_type=None)
                if data.get("errorId", 0) != 0:
                    log.warning(
                        "[capsolver] createTask error: %s",
                        data.get("errorDescription") or data.get("errorCode"),
                    )
                    continue
                if data.get("status") == "ready":
                    sol = data.get("solution", {}) or {}
                    token = sol.get("token") or sol.get("gRecaptchaResponse")
                    if token:
                        return token
                task_id = data.get("taskId")
                if not task_id:
                    continue

                for _ in range(60):
                    await asyncio.sleep(poll_interval)
                    async with http.post(
                        "https://api.capsolver.com/getTaskResult",
                        json={"clientKey": api_key, "taskId": task_id},
                        timeout=aiohttp.ClientTimeout(total=30),
                    ) as rr:
                        res = await rr.json(content_type=None)
                    if res.get("errorId", 0) != 0:
                        log.warning(
                            "[capsolver] poll error: %s",
                            res.get("errorDescription") or res.get("errorCode"),
                        )
                        break
                    if res.get("status") == "ready":
                        sol = res.get("solution", {}) or {}
                        token = sol.get("token") or sol.get("gRecaptchaResponse")
                        if token:
                            return token
        except Exception as exc:
            log.warning("[capsolver] Error on attempt %d: %s", attempt, exc)
    return None


async def solve_turnstile_async(
    bot_config: dict | None,
    proxy: str | None = None,
) -> str | None:
    """Solve Cloudflare Turnstile using configured Neura providers in priority order."""
    providers = extract_turnstile_providers(bot_config)
    if not providers:
        log.error("No Turnstile captcha providers configured in settings.json")
        return None

    for prov in providers:
        name = prov["name"]
        api_key = prov["api_key"]
        retries = prov["retries"]
        log.info("Attempting Cloudflare Turnstile solve via %s (max %d retries)", name, retries)
        token: str | None = None
        if name == "yescaptcha":
            token = await _solve_turnstile_yescaptcha(
                api_key,
                TURNSTILE_SITEKEY,
                TURNSTILE_PAGE_URL,
                proxy=proxy,
                retries=retries,
            )
        elif name == "captchaly":
            token = await _solve_turnstile_captchaly(
                api_key,
                TURNSTILE_SITEKEY,
                TURNSTILE_PAGE_URL,
                retries=retries,
            )
        elif name == "capsolver":
            token = await _solve_turnstile_capsolver(
                api_key,
                TURNSTILE_SITEKEY,
                TURNSTILE_PAGE_URL,
                retries=retries,
            )
        if token:
            log.info("Cloudflare Turnstile solved via %s", name)
            return token
    return None


@dataclass
class TopGGVoteResult:
    """Structured result of a Top.gg vote attempt."""

    status: str = "ERROR"
    success: bool = False
    already_voted: bool = False
    on_cooldown: bool = False
    next_vote_at: float = 0.0
    error: str | None = None
    session_token: str | None = None
    cookies_json: str | None = None
    session_expires_at: float = 0.0
    cooldown_remaining_ms: int = 0
    new_vote_count: int | None = None
    captcha_required: bool = False
    captcha_provider: str | None = None
    rate_limited: bool = False
    retry_after_seconds: float | None = None

    def __post_init__(self) -> None:
        if self.success:
            self.status = "SUCCESS"
            self.error = None
        elif self.already_voted or self.on_cooldown or self.status == "ALREADY_SUCCESS":
            self.status = "ALREADY_SUCCESS"
            self.already_voted = True
            self.on_cooldown = True
            self.error = None


class TopGGClient:
    """Split-session async Top.gg client for a single Discord account."""

    def __init__(
        self,
        discord_token: str,
        proxy: str | None = None,
        bot_config: dict | None = None,
        timeout: int = 30,
        session_factory: Callable[..., Any] | None = None,
    ):
        self._discord_token = discord_token
        self._proxy = proxy or None
        self._bot_config = bot_config or {}
        self._timeout = timeout
        self._session_factory = session_factory
        self._session: Any = None
        self._direct_session: Any = None
        self._session_expires_at: float = 0.0
        self._fp = _token_fingerprint(discord_token)

    def get_session_expires_at(self) -> float:
        """Return parsed session expiry Unix timestamp (or 30-day fallback)."""
        if self._session_expires_at > 0:
            return self._session_expires_at
        return time.time() + 30 * 86400

    def _log_http_failure(
        self,
        method: str,
        url: str,
        resp: Any,
        context: str = "",
    ) -> None:
        """Log structured diagnostics for non-200 HTTP responses without secrets."""
        try:
            parsed = urlparse(str(url))
            safe_url = (
                f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
                if parsed.scheme and parsed.netloc
                else (parsed.path or str(url))
            )
            headers = getattr(resp, "headers", None) or {}
            status_code = getattr(resp, "status_code", "?")
            body_preview = ""
            text_attr = getattr(resp, "text", None)
            if isinstance(text_attr, str):
                body_preview = " ".join(text_attr.split())[:240]
            ctx_label = f" ({context})" if context else ""
            log.warning(
                "[%s] HTTP failure%s: %s %s -> %s | cf-mitigated=%s cf-ray=%s "
                "server=%s content-type=%s | body=%s",
                self._fp,
                ctx_label,
                method.upper(),
                safe_url,
                status_code,
                headers.get("cf-mitigated", ""),
                headers.get("cf-ray", ""),
                headers.get("server", ""),
                headers.get("content-type", ""),
                body_preview,
            )
        except Exception:
            pass

    async def __aenter__(self) -> "TopGGClient":
        await self.open()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    def _create_raw_session(self, proxies: dict[str, str] | None = None) -> Any:
        factory = self._session_factory or _CurlAsyncSession
        if factory is None:
            raise RuntimeError(
                "curl_cffi is required for AutoVote. Install it with: pip install curl_cffi"
            )
        kwargs: dict[str, Any] = {
            "impersonate": TLS_IMPERSONATE,
            "timeout": self._timeout,
        }
        if proxies:
            kwargs["proxies"] = proxies
        try:
            return factory(**kwargs)
        except (ValueError, TypeError):
            kwargs["impersonate"] = "chrome"
            return factory(**kwargs)

    async def open(self) -> None:
        """Open a single (optionally proxied) curl_cffi AsyncSession."""
        if self._session is not None:
            return
        proxies = {"http": self._proxy, "https": self._proxy} if self._proxy else None
        self._session = _ChallengeGuard(self._create_raw_session(proxies=proxies))

    async def close(self) -> None:
        """Safely close session."""
        if self._session is not None:
            try:
                await self._session.close()
            except Exception:
                pass
            self._session = None
        self._direct_session = None

    @property
    def session(self) -> Any:
        """Single Top.gg session (proxied when configured)."""
        if self._session is None:
            raise RuntimeError("TopGGClient is not open. Call open() first.")
        return self._session

    @property
    def login_session(self) -> Any:
        """Alias to the single TopGGClient session so CF cookies and IP match."""
        return self.session

    @property
    def discord_session(self) -> Any:
        """Alias to the single TopGGClient session."""
        return self.session

    def _share_login_with_vote_session(self) -> None:
        """No-op: login and GraphQL share the same session."""
        return

    def get_session_token(self) -> str | None:
        if self._session is None and self._direct_session is None:
            return None
        return self.login_session.cookies.get("__Secure-authjs.session-token")

    def build_auth_header(self) -> str:
        token = self.get_session_token()
        if not token:
            raise RuntimeError("__Secure-authjs.session-token not found in cookie jar")
        return f"Bearer {token}"

    def export_cookies(self) -> dict[str, str]:
        """Export top.gg cookies from ``login_session`` as a dict."""
        cookies: dict[str, str] = {}
        jar = getattr(self.login_session.cookies, "jar", None)
        if jar is not None:
            for cookie in jar:
                if hasattr(cookie, "domain") and "top.gg" in (cookie.domain or ""):
                    cookies[cookie.name] = cookie.value
        if not cookies and hasattr(self.login_session.cookies, "items"):
            for name, value in self.login_session.cookies.items():
                cookies[str(name)] = str(value)
        return cookies

    def load_cookies(self, cookies: dict[str, str]) -> None:
        """Load saved top.gg cookies into ``login_session``."""
        for name, value in cookies.items():
            self.login_session.cookies.set(name, value, domain="top.gg")

    async def warmup(self) -> None:
        r0a = await self.session.get(
            TOPGG_VOTE_URL,
            headers={
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Sec-Fetch-Site": "none",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-User": "?1",
                "Sec-Fetch-Dest": "document",
                "Upgrade-Insecure-Requests": "1",
            },
        )
        if r0a.status_code == 429:
            self._log_http_failure("GET", TOPGG_VOTE_URL, r0a, "warmup 0a")
            raise TopGGRateLimitError(
                "HTTP 429 rate limited (warmup 0a)",
                retry_after=_parse_retry_after(getattr(r0a, "headers", None)),
                context="warmup 0a",
            )
        if r0a.status_code != 200:
            self._log_http_failure("GET", TOPGG_VOTE_URL, r0a, "warmup 0a")
            raise RuntimeError(f"Warmup step 0a failed: HTTP {r0a.status_code}")

        r0b = await self.session.get(
            "https://top.gg/api/auth/session",
            headers={
                "Accept": "*/*",
                "Content-Type": "application/json",
                "Referer": TOPGG_VOTE_URL,
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Dest": "empty",
            },
        )
        if r0b.status_code == 429:
            self._log_http_failure("GET", "https://top.gg/api/auth/session", r0b, "warmup 0b")
            raise TopGGRateLimitError(
                "HTTP 429 rate limited (warmup 0b)",
                retry_after=_parse_retry_after(getattr(r0b, "headers", None)),
                context="warmup 0b",
            )
        if r0b.status_code != 200:
            self._log_http_failure(
                "GET", "https://top.gg/api/auth/session", r0b, "warmup 0b"
            )
            raise RuntimeError(f"Warmup step 0b failed: HTTP {r0b.status_code}")

    async def fetch_csrf_token(self) -> str:
        csrf_url = "https://top.gg/api/auth/csrf"
        resp = await self.session.get(
            csrf_url,
            headers={
                "Accept": "*/*",
                "Content-Type": "application/json",
                "Referer": TOPGG_LOGIN_REFERER,
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Dest": "empty",
            },
        )
        if resp.status_code == 429:
            self._log_http_failure("GET", csrf_url, resp, "csrf")
            raise TopGGRateLimitError(
                "HTTP 429 rate limited (csrf)",
                retry_after=_parse_retry_after(getattr(resp, "headers", None)),
                context="csrf",
            )
        if resp.status_code != 200:
            self._log_http_failure("GET", csrf_url, resp, "csrf")
            raise RuntimeError(f"CSRF fetch failed: HTTP {resp.status_code}")
        csrf = resp.json().get("csrfToken", "")
        if not csrf:
            raise ValueError("No csrfToken in CSRF response")
        return csrf

    async def trigger_signin(self, csrf_token: str) -> str:
        signin_url = "https://top.gg/api/auth/signin/discord"
        body = urlencode({
            "csrfToken": csrf_token,
            "callbackUrl": f"/bot/{BOT_DISCORD_ID}/vote",
        })
        resp = await self.session.post(
            signin_url,
            content=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "*/*",
                "x-auth-return-redirect": "1",
                "Origin": "https://top.gg",
                "Referer": TOPGG_LOGIN_REFERER,
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Dest": "empty",
            },
        )
        if resp.status_code == 429:
            self._log_http_failure("POST", signin_url, resp, "signin")
            raise TopGGRateLimitError(
                "HTTP 429 rate limited (signin)",
                retry_after=_parse_retry_after(getattr(resp, "headers", None)),
                context="signin",
            )
        if resp.status_code != 200:
            self._log_http_failure("POST", signin_url, resp, "signin")
            raise RuntimeError(f"Signin failed: HTTP {resp.status_code}")
        url = resp.json().get("url", "")
        if not url:
            raise ValueError("No redirect URL in signin response")
        return url

    async def discord_authorize(self, authorize_url: str) -> str:
        parsed = urlparse(authorize_url)
        params = parse_qs(parsed.query)

        def _first(key: str, default: str = "") -> str:
            return params.get(key, [default])[0]

        qs_parts = {
            "client_id": _first("client_id"),
            "response_type": _first("response_type", "code"),
            "redirect_uri": _first("redirect_uri"),
            "scope": _first("scope"),
            "code_challenge": _first("code_challenge"),
            "code_challenge_method": _first("code_challenge_method", "S256"),
        }
        if _first("state"):
            qs_parts["state"] = _first("state")
        if _first("integration_type"):
            qs_parts["integration_type"] = _first("integration_type")

        api_url = "https://discord.com/api/v9/oauth2/authorize?" + urlencode(qs_parts)
        discord_headers = {
            "Authorization": self._discord_token,
            "Accept": "*/*",
            "Referer": "https://top.gg/",
            "X-Discord-Locale": "en-US",
            "X-Discord-Timezone": "UTC",
        }

        r3a = await self.discord_session.get(api_url, headers=discord_headers)
        if r3a.status_code == 401:
            self._log_http_failure("GET", api_url, r3a, "discord GET authorize")
            raise PermissionError("Discord token rejected (401) on GET authorize")
        if r3a.status_code not in (200, 302):
            self._log_http_failure("GET", api_url, r3a, "discord GET authorize")

        resp = await self.discord_session.post(
            api_url,
            json=dict(DISCORD_OAUTH_PAYLOAD),
            headers={
                "Authorization": self._discord_token,
                "Content-Type": "application/json",
                "Accept": "*/*",
                "Origin": "https://discord.com",
                "Referer": authorize_url,
                "X-Discord-Locale": "en-US",
                "X-Discord-Timezone": "UTC",
            },
        )
        if resp.status_code == 401:
            self._log_http_failure("POST", api_url, resp, "discord POST authorize")
            raise PermissionError("Discord token rejected (401)")
        if resp.status_code not in (200, 302):
            self._log_http_failure("POST", api_url, resp, "discord POST authorize")
            raise RuntimeError(f"Discord authorize failed: HTTP {resp.status_code}")

        location = resp.json().get("location", "")
        if not location:
            raise ValueError("Discord authorize returned no location")
        return location

    async def exchange_callback(self, callback_url: str) -> dict:
        resp = await self.session.get(
            callback_url,
            headers={
                "Referer": "https://discord.com/",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Sec-Fetch-Site": "cross-site",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Dest": "document",
            },
            allow_redirects=False,
        )
        if resp.status_code == 429:
            self._log_http_failure("GET", callback_url, resp, "oauth callback")
            raise TopGGRateLimitError(
                "HTTP 429 rate limited (oauth callback)",
                retry_after=_parse_retry_after(getattr(resp, "headers", None)),
                context="oauth callback",
            )
        if resp.status_code >= 400:
            self._log_http_failure("GET", callback_url, resp, "oauth callback")
        _ensure_secure_cookies(self.session, resp)

        for _ in range(10):
            if resp.status_code not in (301, 302, 303, 307, 308):
                break
            location = resp.headers.get("location", "")
            if not location:
                break
            if location.startswith("/"):
                location = "https://top.gg" + location
            resp = await self.session.get(
                location,
                headers={
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Sec-Fetch-Site": "same-origin",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Dest": "document",
                },
                allow_redirects=False,
            )
            if resp.status_code == 429:
                self._log_http_failure("GET", location, resp, "oauth redirect")
                raise TopGGRateLimitError(
                    "HTTP 429 rate limited (oauth redirect)",
                    retry_after=_parse_retry_after(getattr(resp, "headers", None)),
                    context="oauth redirect",
                )
            if resp.status_code >= 400:
                self._log_http_failure("GET", location, resp, "oauth redirect")
            _ensure_secure_cookies(self.session, resp)

        session_url = "https://top.gg/api/auth/session"
        session_resp = await self.session.get(
            session_url,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Referer": TOPGG_VOTE_URL,
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Dest": "empty",
            },
        )
        if session_resp.status_code == 429:
            self._log_http_failure("GET", session_url, session_resp, "auth session")
            raise TopGGRateLimitError(
                "HTTP 429 rate limited (auth/session)",
                retry_after=_parse_retry_after(getattr(session_resp, "headers", None)),
                context="auth/session",
            )
        if session_resp.status_code != 200:
            self._log_http_failure("GET", session_url, session_resp, "auth session")
        session_resp.raise_for_status()
        session_data = session_resp.json()
        if not session_data or not session_data.get("user"):
            raise RuntimeError("Session not established after callback")
        self._session_expires_at = _parse_iso_expiry(session_data.get("expires"))
        return session_data

    async def run_oauth_flow(self) -> dict:
        await self.warmup()
        csrf = await self.fetch_csrf_token()
        authorize_url = await self.trigger_signin(csrf)
        callback_url = await self.discord_authorize(authorize_url)
        return await self.exchange_callback(callback_url)

    async def validate_session(self) -> bool:
        if not self.get_session_token():
            return False
        try:
            session_url = "https://top.gg/api/auth/session"
            resp = await self.session.get(
                session_url,
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "Referer": TOPGG_VOTE_URL,
                    "Sec-Fetch-Site": "same-origin",
                    "Sec-Fetch-Mode": "cors",
                    "Sec-Fetch-Dest": "empty",
                },
            )
            if resp.status_code == 429:
                self._log_http_failure("GET", session_url, resp, "validate_session")
                raise TopGGRateLimitError(
                    "HTTP 429 rate limited (validate_session)",
                    retry_after=_parse_retry_after(getattr(resp, "headers", None)),
                    context="validate_session",
                )
            if resp.status_code != 200:
                self._log_http_failure("GET", session_url, resp, "validate_session")
                return False
            data = resp.json()
            if data and data.get("expires"):
                self._session_expires_at = _parse_iso_expiry(data.get("expires"))
            return bool(data and data.get("user"))
        except (CloudflareChallenge, TopGGRateLimitError):
            raise
        except Exception:
            return False

    async def validate_session_graphql(self) -> bool:
        """Validate cached Top.gg session via GraphQL GetCurrentUser."""
        if not self.get_session_token():
            return False
        auth_header = self.build_auth_header()
        try:
            data = await self._graphql(
                auth_header,
                GET_CURRENT_USER_QUERY,
                {},
                "GetCurrentUser",
            )
            user = (data.get("data") or {}).get("user")
            return bool(user)
        except (CloudflareChallenge, TopGGRateLimitError):
            raise
        except Exception:
            return False

    async def _graphql(
        self,
        auth_header: str,
        query: str,
        variables: dict,
        operation_name: str,
    ) -> dict:
        resp = await self.session.post(
            GRAPHQL_URL,
            json={
                "query": query,
                "variables": variables,
                "operationName": operation_name,
            },
            headers={
                "Authorization": auth_header,
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Origin": "https://top.gg",
                "Referer": TOPGG_VOTE_URL,
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Dest": "empty",
            },
        )
        if getattr(resp, "status_code", 200) == 429:
            self._log_http_failure("POST", GRAPHQL_URL, resp, f"graphql:{operation_name}")
            raise TopGGRateLimitError(
                f"HTTP 429 rate limited (graphql:{operation_name})",
                retry_after=_parse_retry_after(getattr(resp, "headers", None)),
                context=f"graphql:{operation_name}",
            )
        if getattr(resp, "status_code", 200) != 200:
            self._log_http_failure("POST", GRAPHQL_URL, resp, f"graphql:{operation_name}")
        resp.raise_for_status()
        return resp.json()

    async def check_vote_status(self, auth_header: str) -> dict | None:
        data = await self._graphql(
            auth_header,
            VOTE_STATUS_QUERY,
            {"entityId": TOPGG_ENTITY_ID},
            "GetVoteStatus",
        )
        entity = data.get("data", {}).get("entity", {}) or {}
        return entity.get("voteStatus")

    async def submit_vote(
        self,
        auth_header: str,
        max_captcha_retries: int | None = None,
    ) -> TopGGVoteResult:
        result = TopGGVoteResult()
        pending_captcha_provider: str | None = None
        effective_retries = _resolve_max_captcha_retries(
            self._bot_config, max_captcha_retries
        )

        for attempt in range(1, effective_retries + 2):
            captcha_token: str | None = None
            if pending_captcha_provider:
                providers = extract_turnstile_providers(self._bot_config)
                if not providers:
                    result.status = "ERROR"
                    result.error = "Turnstile required but no solver API key configured"
                    result.captcha_required = True
                    result.captcha_provider = pending_captcha_provider
                    log.warning("[%s] %s", self._fp, result.error)
                    return result

                captcha_token = await solve_turnstile_async(
                    self._bot_config, proxy=self._proxy
                )
                if not captcha_token:
                    result.status = "ERROR"
                    result.error = "CAPTCHA_SOLVE_FAILED"
                    result.captcha_required = True
                    result.captcha_provider = pending_captcha_provider
                    return result

            encoded = encode_vote_data(captcha_token=captcha_token)
            data = await self._graphql(
                auth_header,
                VOTE_ENTITY_MUTATION,
                {"entityId": TOPGG_ENTITY_ID, "encodedData": encoded, "query": ""},
                "VoteEntity",
            )
            vote = (data.get("data") or {}).get("voteEntity") or {}
            gql_errors = _extract_graphql_error_texts(data)

            if _is_already_voted_error(vote.get("error"), gql_errors):
                result.status = "ALREADY_SUCCESS"
                result.already_voted = True
                result.on_cooldown = True
                result.error = None
                result.new_vote_count = vote.get("newVoteCount")
                ms_remaining = vote.get("timeUntilNextVote")
                if ms_remaining is None:
                    try:
                        status_info = await self.check_vote_status(auth_header)
                        if status_info:
                            ms_remaining = status_info.get("timeUntilNextVote")
                    except Exception:
                        ms_remaining = None
                if isinstance(ms_remaining, (int, float)) and ms_remaining > 0:
                    result.cooldown_remaining_ms = int(ms_remaining)
                    result.next_vote_at = time.time() + (float(ms_remaining) / 1000.0)
                return result

            pending_captcha_provider = _detect_turnstile_provider(vote, gql_errors)
            if not pending_captcha_provider:
                is_ack = bool(vote.get("isAcknowledged", False))
                error = vote.get("error")
                result.new_vote_count = vote.get("newVoteCount")
                if is_ack and str(error or "NONE").upper() == "NONE":
                    result.status = "SUCCESS"
                    result.success = True
                    result.error = None
                else:
                    result.status = "ERROR"
                    result.error = str(
                        error or (gql_errors[0] if gql_errors else "UNKNOWN")
                    )
                return result

            if attempt > effective_retries:
                result.status = "ERROR"
                result.error = "MAX_CAPTCHA_RETRIES"
                result.captcha_required = True
                result.captcha_provider = pending_captcha_provider
                return result

        return result

    def _populate_session_fields(self, result: TopGGVoteResult) -> None:
        token = self.get_session_token()
        if token:
            result.session_token = token
            result.cookies_json = json.dumps(self.export_cookies())
            result.session_expires_at = self.get_session_expires_at()

    async def vote(
        self,
        cached_cookies: dict[str, str] | None = None,
        max_captcha_retries: int | None = None,
    ) -> TopGGVoteResult:
        """Execute full Top.gg vote flow (warmup + cached session -> OAuth2 -> vote)."""
        result = TopGGVoteResult()
        try:
            await self.open()

            session_valid = False
            if cached_cookies and cached_cookies.get("__Secure-authjs.session-token"):
                self.load_cookies(cached_cookies)
                await self.warmup()
                session_valid = await self.validate_session()
                if not session_valid:
                    log.info("[%s] Cached session stale; resetting for OAuth2...", self._fp)
                    await self.close()
                    await self.open()
                    self._session_expires_at = 0.0

            if not session_valid:
                log.info("[%s] Running OAuth2 PKCE login flow...", self._fp)
                await self.run_oauth_flow()

            auth_header = self.build_auth_header()

            vote_status = await self.check_vote_status(auth_header)
            if vote_status is not None:
                ms_remaining = vote_status.get("timeUntilNextVote")
                status_str = str(vote_status.get("status", "") or "").upper()
                is_on_cooldown = (
                    isinstance(ms_remaining, (int, float)) and ms_remaining > 0
                ) or (
                    status_str in ("VOTED", "COOLDOWN", "ALREADY_VOTED", "USER_ALREADY_VOTED")
                    and ms_remaining is None
                )

                if is_on_cooldown:
                    safe_ms = (
                        int(ms_remaining)
                        if isinstance(ms_remaining, (int, float)) and ms_remaining > 0
                        else 0
                    )
                    result.status = "ALREADY_SUCCESS"
                    result.already_voted = True
                    result.on_cooldown = True
                    result.error = None
                    result.cooldown_remaining_ms = safe_ms
                    if safe_ms > 0:
                        result.next_vote_at = time.time() + (safe_ms / 1000.0)
                    self._populate_session_fields(result)
                    return result

            result = await self.submit_vote(
                auth_header, max_captcha_retries=max_captcha_retries
            )
            self._populate_session_fields(result)
            return result

        except CloudflareChallenge:
            raise
        except TopGGRateLimitError as exc:
            result.status = "ERROR"
            result.rate_limited = True
            result.retry_after_seconds = exc.retry_after
            result.error = str(exc)
            self._populate_session_fields(result)
            return result
        except PermissionError as exc:
            result.error = f"AUTH_FAILED: {exc}"
            self._populate_session_fields(result)
            return result
        except Exception as exc:
            result.error = f"{type(exc).__name__}: {exc}"
            self._populate_session_fields(result)
            return result
