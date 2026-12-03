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

"""Headless Top.gg AutoVote cog running independently of the farm queue."""

from __future__ import annotations

import asyncio
from datetime import datetime
import json
import random
import threading
import time
from urllib.parse import quote, urlparse

import aiohttp
from discord.ext import commands

from modules.topgg_client import CloudflareChallenge, TopGGClient, TopGGVoteResult
from utils import history_tracker as ht
from utils import proxy_manager
from utils.vote_pacer import get_or_create_pacer

MAX_IP_SWITCHES = 8
MAX_FLEET_STAGGER_SECONDS = 120.0
RATE_LIMIT_MIN_SECONDS = 3600.0
RATE_LIMIT_MAX_SECONDS = 3900.0

_pacer_locks: dict[int, asyncio.Lock] = {}
_next_allowed_slots: dict[int, float] = {}

_egress_cooldown_lock = threading.Lock()
_egress_cooldown_until: dict[str, float] = {}


def normalize_egress_key(proxy: str | None) -> str:
    """Return a deterministic key identifying the outbound IP/proxy egress."""
    raw = (proxy or "").strip()
    if not raw:
        return "direct"
    parsed = urlparse(raw)
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}".rstrip("/")
    return raw.rstrip("/").lower()


def egress_cooldown_remaining(proxy: str | None, *, now: float | None = None) -> float:
    """Return remaining seconds of 429 cooldown for this egress, or 0.0."""
    key = normalize_egress_key(proxy)
    cur = time.monotonic() if now is None else now
    with _egress_cooldown_lock:
        until = _egress_cooldown_until.get(key, 0.0)
        if until <= cur:
            _egress_cooldown_until.pop(key, None)
            return 0.0
        return until - cur


def trip_egress_cooldown(
    proxy: str | None,
    retry_after: float | None = None,
    *,
    now: float | None = None,
) -> tuple[bool, float]:
    """Trip a 60-65 minute (or Retry-After) 429 cooldown for this egress."""
    key = normalize_egress_key(proxy)
    cur = time.monotonic() if now is None else now
    wait = random.uniform(RATE_LIMIT_MIN_SECONDS, RATE_LIMIT_MAX_SECONDS)
    if retry_after is not None and retry_after > wait:
        wait = float(retry_after)
    target = cur + wait
    with _egress_cooldown_lock:
        prev = _egress_cooldown_until.get(key, 0.0)
        newly_tripped = prev <= cur
        effective_until = max(prev, target)
        _egress_cooldown_until[key] = effective_until
    return newly_tripped, max(0.0, effective_until - cur)


def reset_egress_cooldowns() -> None:
    """Clear all per-egress 429 cooldowns (used by tests)."""
    with _egress_cooldown_lock:
        _egress_cooldown_until.clear()


def _is_rate_limited_result(result: TopGGVoteResult) -> bool:
    if getattr(result, "rate_limited", False):
        return True
    err = str(getattr(result, "error", "") or "")
    return "429" in err or "going too fast" in err.lower()


async def _db_call(fn, *args, **kwargs):
    """Run sync SQLite helper in a worker thread; wait for handle close on cancel."""
    fut = asyncio.ensure_future(asyncio.to_thread(fn, *args, **kwargs))
    try:
        return await asyncio.shield(fut)
    except asyncio.CancelledError:
        try:
            await fut
        except Exception:
            pass
        raise


def _reset_fleet_pacer() -> None:
    """Reset shared fleet pacer state (for deterministic unit tests)."""
    _next_allowed_slots.clear()
    _pacer_locks.clear()


def _get_pacer_lock() -> asyncio.Lock:
    loop_id = id(asyncio.get_running_loop())
    lock = _pacer_locks.get(loop_id)
    if lock is None:
        lock = asyncio.Lock()
        _pacer_locks[loop_id] = lock
    return lock


async def reserve_fleet_slot(stagger_range: list[float] | tuple[float, float]) -> float:
    """Serialize and stagger Top.gg requests across accounts by a short spacing window only.

    Never blocks an account by another account's 12h vote cooldown; each reservation
    only advances the loop-local pacer by a bounded stagger step (<= MAX_FLEET_STAGGER_SECONDS).
    """
    try:
        low = float(stagger_range[0])
        high = float(stagger_range[1]) if len(stagger_range) > 1 else low
    except (TypeError, ValueError, IndexError):
        low, high = 15.0, 30.0
    if low > high:
        low, high = high, low
    low = max(0.0, min(low, MAX_FLEET_STAGGER_SECONDS))
    high = max(low, min(high, MAX_FLEET_STAGGER_SECONDS))

    loop_id = id(asyncio.get_running_loop())
    lock = _get_pacer_lock()
    async with lock:
        now = time.monotonic()
        stagger = random.uniform(low, high)
        next_slot = _next_allowed_slots.get(loop_id, 0.0)
        if next_slot <= now:
            _next_allowed_slots[loop_id] = now + stagger
            wait = 0.0
        else:
            wait = next_slot - now
            _next_allowed_slots[loop_id] = next_slot + stagger

    if wait > 0:
        await asyncio.sleep(wait)
    return wait


def _pick_cooldown_seconds(cfg: dict) -> float:
    raw = cfg.get("cooldown_hours", [12, 14])
    try:
        if isinstance(raw, (list, tuple)) and len(raw) >= 2:
            a = max(0.1, float(raw[0]))
            b = max(0.1, float(raw[1]))
            lo, hi = sorted((a, b))
            if hi > lo:
                return random.uniform(lo * 3600.0, hi * 3600.0)
            return lo * 3600.0 + _pick_jitter_seconds(cfg)
        val = max(0.1, float(raw))
        return val * 3600.0 + _pick_jitter_seconds(cfg)
    except (TypeError, ValueError):
        return random.uniform(12.0 * 3600.0, 14.0 * 3600.0)


def _pick_jitter_seconds(cfg: dict) -> float:
    raw = cfg.get("jitter_seconds", [60, 600])
    try:
        if isinstance(raw, (list, tuple)) and len(raw) >= 2:
            lo, hi = sorted((max(0.0, float(raw[0])), max(0.0, float(raw[1]))))
            return random.uniform(lo, hi)
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return random.uniform(60.0, 600.0)


def _fmt_seconds(secs: float) -> str:
    total = max(0, int(secs))
    h, rem = divmod(total, 3600)
    m = rem // 60
    if h and m:
        return f"{h}h {m}m"
    if h:
        return f"{h}h"
    return f"{m}m"


class AutoVote(commands.Cog):
    """Background cog that votes for OwO Bot on Top.gg independently of neura_queue."""

    def __init__(
        self,
        bot,
        db_path: str | None = None,
        client_cls=TopGGClient,
        ip_switch_delay: tuple[float, float] = (3.0, 8.0),
    ):
        self.bot = bot
        self._db_path = db_path
        self._client_cls = client_cls
        self._ip_switch_delay = ip_switch_delay
        self._vote_task: asyncio.Task | None = None
        self._active_client: TopGGClient | None = None
        self._last_cooldown_log_ts: float = 0.0

    def _get_account_label(self) -> str:
        user = getattr(self.bot, "user", None)
        return str(
            getattr(self.bot, "username", None)
            or (getattr(user, "name", None) if user else None)
            or self._get_uid()
            or "Account"
        )

    def _get_cfg(self) -> dict:
        from core.defaults import get_advanced, get_social_cfg
        cfg = dict(get_social_cfg(self.bot.config, "auto_vote"))
        cmd_cfg = (self.bot.config or {}).get("commands", {}).get("auto_vote")
        if isinstance(cmd_cfg, dict):
            for k, v in cmd_cfg.items():
                if k == "enabled":
                    # Explicit config.commands.auto_vote.enabled overrides social defaults if present
                    cfg["enabled"] = bool(v if v is not None else cfg.get("enabled", False))
                elif v is not None:
                    cfg[k] = v
        if "fleet_stagger_seconds" not in cfg:
            cfg["fleet_stagger_seconds"] = get_advanced(self.bot.config, "fleet_stagger_seconds", [15, 30])
        return cfg

    def _is_bot_ready(self) -> bool:
        if getattr(self.bot, "neura_ready", False):
            return True
        ready_attr = getattr(self.bot, "is_ready", False)
        return bool(ready_attr() if callable(ready_attr) else ready_attr)

    def _get_uid(self) -> str:
        user = getattr(self.bot, "user", None)
        if user and getattr(user, "id", None):
            return str(user.id)
        raw_uid = getattr(self.bot, "user_id", None)
        if raw_uid is None:
            return ""
        uid_str = str(raw_uid).strip()
        return "" if uid_str.lower() == "none" else uid_str

    def _resolve_proxy(self, cfg: dict) -> str | None:
        explicit = str(cfg.get("proxy", "") or "").strip()
        if explicit:
            return explicit
        if cfg.get("use_account_proxy", True) and getattr(self.bot, "proxy_url", None):
            proxy_url = str(self.bot.proxy_url)
            proxy_auth = getattr(self.bot, "proxy_auth", None)
            if proxy_auth is not None and "@" not in proxy_url and "://" in proxy_url:
                scheme, rest = proxy_url.split("://", 1)
                login = quote(str(getattr(proxy_auth, "login", "") or ""), safe="")
                pwd = quote(str(getattr(proxy_auth, "password", "") or ""), safe="")
                if login:
                    return f"{scheme}://{login}:{pwd}@{rest}"
            return proxy_url
        return None

    async def register_actions(self) -> None:
        cfg = self._get_cfg()
        acc = self._get_account_label()
        is_enabled = cfg.get("enabled", False)
        
        if is_enabled:
            if self._vote_task is None or self._vote_task.done():
                self._vote_task = asyncio.create_task(self._vote_loop())
                self.bot.log("AUTOVOTE", f"[{acc}] AutoVote: Background loop started (account_index={self.bot.account_index}).")
            else:
                self.bot.log("AUTOVOTE", f"[{acc}] AutoVote: Settings refreshed (Live Sync).")
        else:
            if self._vote_task is not None and not self._vote_task.done():
                self._vote_task.cancel()
                self._vote_task = None
            self.bot.log("AUTOVOTE", f"[{acc}] AutoVote: Disabled in config — background loop not started.")

    async def cog_unload(self) -> None:
        if self._vote_task is not None and not self._vote_task.done():
            self._vote_task.cancel()
            try:
                await self._vote_task
            except asyncio.CancelledError:
                pass
        self._vote_task = None
        if self._active_client is not None:
            try:
                await self._active_client.close()
            except Exception:
                pass
            self._active_client = None

    async def _send_vote_webhook(
        self,
        total_votes: int,
        vote_count: int | None,
        voted_at: float | None = None,
    ) -> None:
        if hasattr(self.bot, "send_webhook"):
            try:
                epoch = int(voted_at if voted_at else time.time())
                vote_time = datetime.fromtimestamp(epoch).strftime("%H:%M:%S • %d/%m/%Y")
                await self.bot.send_webhook(
                    "vote",
                    username=self._get_account_label(),
                    userid=self._get_uid() or "0",
                    vote_number=int(total_votes),
                    vote_time=vote_time,
                    vote_epoch=epoch,
                    total_votes=total_votes,
                )
            except Exception:
                pass

    async def _run_single_attempt(
        self,
        uid: str,
        state_row: dict | None,
        proxy: str | None,
    ) -> TopGGVoteResult:
        cached_cookies: dict[str, str] | None = None
        if (
            state_row
            and state_row.get("cookies_json")
            and float(state_row.get("session_expires_at", 0) or 0) > time.time()
        ):
            try:
                cached_cookies = json.loads(state_row["cookies_json"])
            except Exception:
                cached_cookies = None

        client = self._client_cls(
            self.bot.token,
            proxy=proxy,
            bot_config=self.bot.config,
        )
        self._active_client = client
        vote_result: TopGGVoteResult | None = None
        try:
            await client.open()
            vote_result = await client.vote(cached_cookies=cached_cookies)
            return vote_result
        finally:
            try:
                session_token = client.get_session_token()
                if session_token:
                    cookies = client.export_cookies()
                    now_ts = time.time()
                    expires_at = 0.0
                    if vote_result and float(getattr(vote_result, "session_expires_at", 0) or 0) > now_ts:
                        expires_at = float(vote_result.session_expires_at)
                    elif hasattr(client, "get_session_expires_at"):
                        cand = float(client.get_session_expires_at() or 0)
                        if cand > now_ts:
                            expires_at = cand
                    elif state_row and float(state_row.get("session_expires_at", 0) or 0) > now_ts:
                        expires_at = float(state_row["session_expires_at"])
                    if expires_at <= now_ts:
                        expires_at = now_ts + 30 * 86400
                    await _db_call(ht.upsert_topgg_session,
                        uid,
                        session_token,
                        json.dumps(cookies),
                        expires_at,
                        db_path=self._db_path,
                    )
            except Exception:
                pass
            try:
                await client.close()
            except Exception:
                pass
            self._active_client = None

    async def _attempt_with_ip_rotation(
        self,
        uid: str,
        state_row: dict | None,
        proxy: str | None,
    ) -> TopGGVoteResult:
        switches = 0
        cur_proxy = proxy
        cur_state = state_row

        while True:
            try:
                return await self._run_single_attempt(uid, cur_state, cur_proxy)
            except CloudflareChallenge as exc:
                if switches >= MAX_IP_SWITCHES or not cur_proxy:
                    return TopGGVoteResult(error=f"CLOUDFLARE_CHALLENGE: {exc}")
                fresh = proxy_manager.with_new_session(cur_proxy)
                if not fresh or fresh == cur_proxy:
                    return TopGGVoteResult(error=f"CLOUDFLARE_CHALLENGE: {exc}")
                switches += 1
                self.bot.log(
                    "WARN",
                    f"AutoVote: Cloudflare challenge on {proxy_manager.mask_proxy_url(cur_proxy)}; "
                    f"rotating IP ({switches}/{MAX_IP_SWITCHES})",
                )
                lo, hi = self._ip_switch_delay
                if hi > 0:
                    await asyncio.sleep(random.uniform(lo, hi))
                cur_proxy = fresh
                cur_state = await _db_call(ht.get_topgg_vote, uid, db_path=self._db_path) or cur_state

    async def _vote_once(self, cfg: dict | None = None) -> TopGGVoteResult | None:
        """Attempt one Top.gg vote cycle if not paused and not on persisted cooldown."""
        if self.bot.paused or self.bot.is_paused_by("captcha"):
            return None

        uid = self._get_uid()
        if not uid:
            return None

        cfg = cfg if cfg is not None else self._get_cfg()
        state_row = await _db_call(ht.get_topgg_vote, uid, db_path=self._db_path)
        now = time.time()
        if state_row and state_row.get("next_vote_at", 0) > now:
            return TopGGVoteResult(
                status="ALREADY_SUCCESS",
                already_voted=True,
                on_cooldown=True,
                next_vote_at=float(state_row["next_vote_at"]),
            )

        proxy = self._resolve_proxy(cfg)
        cd_rem = egress_cooldown_remaining(proxy)
        if cd_rem > 0:
            sleep_s = cd_rem + random.uniform(5.0, 60.0)
            return TopGGVoteResult(
                status="ERROR",
                error=f"HTTP 429 egress cooldown ({_fmt_seconds(cd_rem)} remaining)",
                rate_limited=True,
                retry_after_seconds=cd_rem,
                next_vote_at=time.time() + sleep_s,
            )

        masked = proxy_manager.mask_proxy_url(proxy) if proxy else "direct"
        acc = self._get_account_label()
        self.bot.log("AUTOVOTE", f"[{acc}] AutoVote: Starting vote check via {masked}")

        result = await self._attempt_with_ip_rotation(uid, state_row, proxy)
        prior_total = int(state_row.get("total_votes", 0) or 0) if state_row else 0

        if result.success:
            cooldown_secs = _pick_cooldown_seconds(cfg)
            voted_at = time.time()
            next_at = voted_at + cooldown_secs
            total = prior_total + 1
            await _db_call(ht.record_topgg_vote, uid, voted_at, next_at, total, db_path=self._db_path)
            result.status = "SUCCESS"
            result.next_vote_at = next_at
            self.bot.log(
                "SUCCESS",
                f"[{acc}] AutoVote: Top.gg vote succeeded (total: {total}) — next in {_fmt_seconds(cooldown_secs)}",
            )
            if cfg.get("webhook_notify", True):
                await self._send_vote_webhook(total, result.new_vote_count, voted_at=voted_at)
        elif result.status == "ALREADY_SUCCESS" or result.already_voted or result.on_cooldown:
            now_ts = time.time()
            jitter = _pick_jitter_seconds(cfg)
            if result.next_vote_at and result.next_vote_at > now_ts:
                next_at = float(result.next_vote_at) + jitter
            elif result.cooldown_remaining_ms and result.cooldown_remaining_ms > 0:
                next_at = now_ts + (float(result.cooldown_remaining_ms) / 1000.0) + jitter
            else:
                next_at = now_ts + _pick_cooldown_seconds(cfg)
            next_at = max(now_ts + 60.0, next_at)
            await _db_call(ht.record_topgg_vote, uid, 0.0, next_at, prior_total, db_path=self._db_path)
            result.status = "ALREADY_SUCCESS"
            result.already_voted = True
            result.on_cooldown = True
            result.error = None
            result.next_vote_at = next_at
            rem = max(0.0, next_at - time.time())
            self.bot.log(
                "SUCCESS",
                f"[{acc}] AutoVote: ALREADY_SUCCESS (already voted) — next vote in {_fmt_seconds(rem)}",
            )
        elif _is_rate_limited_result(result):
            newly_tripped, rem_s = trip_egress_cooldown(
                proxy,
                retry_after=getattr(result, "retry_after_seconds", None),
            )
            jitter = random.uniform(5.0, 60.0)
            next_at = time.time() + rem_s + jitter
            await _db_call(ht.record_topgg_vote, uid, 0.0, next_at, prior_total, db_path=self._db_path)
            result.rate_limited = True
            result.next_vote_at = next_at
            if newly_tripped:
                self.bot.log(
                    "WARN",
                    f"[{acc}] AutoVote: HTTP 429 rate limited (egress={masked}) — pausing egress for {_fmt_seconds(rem_s)}",
                )
        else:
            err_msg = result.error or "unknown"
            if "no solver api key configured" in err_msg.lower():
                backoff = random.uniform(3600.0, 7200.0)
            elif proxy is None and err_msg.startswith("CLOUDFLARE_CHALLENGE"):
                backoff = random.uniform(1800.0, 3600.0)
            else:
                backoff = random.uniform(300.0, 900.0)
            next_at = time.time() + backoff
            await _db_call(ht.record_topgg_vote, uid, 0.0, next_at, prior_total, db_path=self._db_path)
            result.next_vote_at = next_at
            self.bot.log("WARN", f"[{acc}] AutoVote: Vote failed ({err_msg}); retrying in {_fmt_seconds(backoff)}")

        return result

    async def _wait_for_bot_ready(self) -> bool:
        """Wait for Discord ready event and a non-empty per-account user_id."""
        if getattr(self.bot, "_ready", None) is not None:
            try:
                await self.bot.wait_until_ready()
            except RuntimeError:
                pass
        while getattr(self.bot, "active", True):
            if self._is_bot_ready() and self._get_uid():
                return True
            await asyncio.sleep(1.0)
        return False

    async def _vote_loop(self) -> None:
        try:
            acc = self._get_account_label()
            self.bot.log("AUTOVOTE", f"[{acc}] AutoVote: Waiting for bot to be ready (account_index={self.bot.account_index})...")
            if not await self._wait_for_bot_ready():
                self.bot.log("AUTOVOTE", f"[{acc}] AutoVote: Failed to wait for ready — aborting loop.")
                return
            self.bot.log("AUTOVOTE", f"[{acc}] AutoVote: Bot ready. Initial stagger starting...")
            await asyncio.sleep(random.uniform(5.0, 15.0))
            self.bot.log("AUTOVOTE", f"[{acc}] AutoVote: Initial stagger complete — entering main loop.")
            while getattr(self.bot, "active", True):
                cfg = self._get_cfg()
                if not cfg.get("enabled", False):
                    return

                uid = self._get_uid()
                if not self._is_bot_ready() or not uid or self.bot.paused or self.bot.is_paused_by("captcha"):
                    await asyncio.sleep(5.0)
                    continue

                state_row = await _db_call(ht.get_topgg_vote, uid, db_path=self._db_path)
                now = time.time()
                if state_row and state_row.get("next_vote_at", 0) > now:
                    rem = state_row["next_vote_at"] - now
                    if now - self._last_cooldown_log_ts >= 1800.0:
                        self._last_cooldown_log_ts = now
                        self.bot.log(
                            "AUTOVOTE",
                            f"[{self._get_account_label()}] AutoVote: On cooldown — next vote in {_fmt_seconds(rem)}",
                        )
                    wait_secs = min(rem, 60.0)
                    await asyncio.sleep(max(1.0, wait_secs))
                    continue

                proxy = self._resolve_proxy(cfg)
                cd_rem = egress_cooldown_remaining(proxy)
                if cd_rem > 0:
                    sleep_s = cd_rem + random.uniform(5.0, 60.0)
                    await asyncio.sleep(min(sleep_s, 60.0))
                    continue

                stagger_raw = cfg.get("fleet_stagger_seconds", [15, 30])
                try:
                    s_lo = float(stagger_raw[0])
                    s_hi = float(stagger_raw[1]) if len(stagger_raw) > 1 else s_lo
                except (TypeError, ValueError, IndexError):
                    s_lo, s_hi = 15.0, 30.0
                stack_size = max(1, int(cfg.get("vote_stack_size", 10) or 10))
                pacer = get_or_create_pacer(
                    stack_size=stack_size,
                    stagger_min=min(s_lo, s_hi),
                    stagger_max=max(s_lo, s_hi),
                )

                try:
                    async with pacer.slot(check_stopped=lambda: not getattr(self.bot, "active", True)):
                        if not getattr(self.bot, "active", True):
                            return
                        cd_rem = egress_cooldown_remaining(proxy)
                        if cd_rem > 0:
                            sleep_s = cd_rem + random.uniform(5.0, 60.0)
                            await asyncio.sleep(min(sleep_s, 60.0))
                            continue
                        if self.bot.paused or self.bot.is_paused_by("captcha"):
                            continue
                        await self._vote_once(cfg)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    backoff = random.uniform(900.0, 2700.0)
                    self.bot.log(
                        "ERROR",
                        f"[{self._get_account_label()}] AutoVote: Unexpected error ({type(exc).__name__}: {exc}); sleeping {_fmt_seconds(backoff)}",
                    )
                    await asyncio.sleep(backoff)
        except asyncio.CancelledError:
            return


async def setup(bot):
    await bot.add_cog(AutoVote(bot))
