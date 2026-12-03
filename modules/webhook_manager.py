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

"""
Shared rate-limited Discord webhook transport for NeuraSelf-UwU.

Architecture:
  - GlobalRateLimiter: thread-safe token bucket shared across all accounts & loops
  - WebhookSender: dedicated background asyncio worker + thread-safe Queue,
    HTTPS URL validation, single reused ClientSession, Discord 429 Retry-After
    handling, exponential 5xx backoff, multipart binary uploads, and clean flush
  - all_ready_event: optional startup readiness gate preventing startup bursts
  - Template rendering & post-render sanitization guaranteeing zero raw {tokens}
  - WebhookManager: per-bot async facade wired into WebhookSender + GlobalRateLimiter
"""

from __future__ import annotations

import asyncio
import copy
import io
import json
import logging
import math
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from queue import Empty, Queue
from typing import Any
from urllib.parse import urlparse

import aiohttp

_log = logging.getLogger(__name__)

# Canonical Neura-Self Webhook Identity & Palette
WEBHOOK_USERNAME = "Neura-Self"
WEBHOOK_AVATAR_URL = "https://i.pinimg.com/736x/83/8c/82/838c82f5f0020a98490053c34a6548f4.jpg"
WEBHOOK_CRIMSON_COLOR = 0xDC2626  # 14427686

WEBHOOK_EVENT_IDS: tuple[str, ...] = (
    "rare_pet",
    "captcha",
    "daily",
    "boss",
    "rare_boxes",
    "vote",
)
MANDATORY_WEBHOOK_EVENTS: frozenset[str] = frozenset({"system_startup"})
ALL_WEBHOOK_EVENTS: frozenset[str] = frozenset({"system_startup", *WEBHOOK_EVENT_IDS})

RARE_PET_RANKS: tuple[str, ...] = ("S", "L", "F", "H", "d", "B")
RARE_PET_RANK_META: dict[str, tuple[str, str]] = {
    "S": ("🌟", "Special"),
    "L": ("🐉", "Legendary"),
    "F": ("🔥", "Fabled"),
    "H": ("👁️", "Hidden"),
    "d": ("🌀", "Distorted"),
    "B": ("🤖", "Bot"),
}
RARE_BOX_EMOJIS: dict[str, str] = {
    "Fabled Lootbox": "💎",
    "Boss Crate": "👑",
    "Crate": "🧰",
    "Lootbox": "🎁",
}

# Priority constants
PRIORITY_CRITICAL = 0  # Captcha alert
PRIORITY_HIGH = 1      # Rare pet, rare boxes, system_startup
PRIORITY_LOW = 2       # Daily, boss, vote

_STOP = object()
POLL_SECONDS = 0.05

_UNEXPANDED_PLACEHOLDER_RE = re.compile(r"\{[a-zA-Z0-9_]+\}")
_URL_FIELD_KEYS = frozenset({"url", "icon_url", "avatar_url"})


# ---------------------------------------------------------------------------
# 1. Thread-Safe Global Rate Limiter (shared across accounts & event loops)
# ---------------------------------------------------------------------------

class GlobalRateLimiter:
    """Limit callers across threads and event loops with a shared one-token bucket."""

    def __init__(self, rate_per_second: float = 3.0) -> None:
        self._lock = threading.Lock()
        self._rate = self._validate_rate(rate_per_second)
        self._capacity = 1.0
        self._tokens = self._capacity
        self._updated_at = time.monotonic()

    @staticmethod
    def _validate_rate(rate_per_second: float) -> float:
        rate = float(rate_per_second)
        if not math.isfinite(rate) or rate <= 0:
            raise ValueError("rate_per_second must be a finite positive number")
        return rate

    def _refill_locked(self, now: float) -> None:
        elapsed = max(0.0, now - self._updated_at)
        self._tokens = min(self._capacity, self._tokens + elapsed * self._rate)
        self._updated_at = now

    def set_rate(self, rate_per_second: float) -> None:
        """Set the shared refill rate while preserving current bucket state."""
        rate = self._validate_rate(rate_per_second)
        with self._lock:
            self._refill_locked(time.monotonic())
            self._rate = rate

    @property
    def rate_per_second(self) -> float:
        with self._lock:
            return self._rate

    def try_acquire(self) -> bool:
        """Take a token immediately, returning False when the bucket is empty."""
        with self._lock:
            self._refill_locked(time.monotonic())
            if self._tokens < 1.0:
                return False
            self._tokens -= 1.0
            return True

    async def acquire(self) -> None:
        """Wait asynchronously until a shared token is available."""
        while True:
            with self._lock:
                now = time.monotonic()
                self._refill_locked(now)
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return
                delay = (1.0 - self._tokens) / self._rate
            await asyncio.sleep(delay)


rate_limiter = GlobalRateLimiter(3.0)


# ---------------------------------------------------------------------------
# 2. Startup Readiness Gate (all_ready_event)
# ---------------------------------------------------------------------------

all_ready_event = threading.Event()
# Set by default so standalone / unit-test sends deliver immediately;
# neura.py clears it during multi-account wave launch and sets it once waves finish.
all_ready_event.set()


def begin_fleet_startup() -> None:
    """Hold webhook delivery briefly while fleet wave startup completes."""
    all_ready_event.clear()


def mark_fleet_ready() -> None:
    """Release deferred startup webhooks once fleet startup is complete."""
    all_ready_event.set()


async def await_all_ready(timeout: float = 30.0) -> bool:
    """Wait asynchronously until ``all_ready_event`` is set or timeout elapses."""
    if all_ready_event.is_set():
        return True
    deadline = time.monotonic() + max(0.1, float(timeout))
    while not all_ready_event.is_set() and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    return all_ready_event.is_set()


# ---------------------------------------------------------------------------
# 3. URL Validation, Template Rendering & Zero-Placeholder Sanitizer
# ---------------------------------------------------------------------------

def is_valid_webhook_url(url: Any) -> bool:
    """Return True if ``url`` is a syntactically valid HTTPS Discord webhook URL."""
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url.strip())
    except (ValueError, TypeError):
        return False
    return parsed.scheme == "https" and bool(parsed.netloc)


class SafeFormatDict(dict):
    """Dict for ``str.format_map`` that substitutes missing keys with ``'N/A'``."""

    def __missing__(self, key: str) -> str:
        return "N/A"


def render_template_text(text: Any, context: dict[str, Any], *, is_url: bool = False) -> str:
    """Expand ``{placeholder}`` tokens safely without ever leaking raw ``{...}`` syntax."""
    if not text:
        return ""
    raw = str(text)
    safe_ctx = SafeFormatDict({
        k: ("" if (v is None and is_url) else ("N/A" if v is None else str(v)))
        for k, v in (context or {}).items()
    })
    try:
        rendered = raw.format_map(safe_ctx)
    except Exception:
        rendered = _UNEXPANDED_PLACEHOLDER_RE.sub(
            lambda m: safe_ctx.get(m.group(0)[1:-1], "" if is_url else "N/A"),
            raw,
        )
    replacement = "" if is_url else "N/A"
    rendered = _UNEXPANDED_PLACEHOLDER_RE.sub(replacement, rendered)
    if is_url and rendered.strip().upper() == "N/A":
        return ""
    return rendered


def sanitize_webhook_payload(payload: Any) -> Any:
    """Recursively eliminate any unexpanded ``{token}`` placeholders in a Discord payload."""
    def _clean(obj: Any, parent_key: str = "") -> Any:
        if isinstance(obj, str):
            is_url = parent_key in _URL_FIELD_KEYS
            cleaned = _UNEXPANDED_PLACEHOLDER_RE.sub("" if is_url else "N/A", obj)
            if is_url and cleaned.strip().upper() == "N/A":
                return ""
            return cleaned
        if isinstance(obj, list):
            return [_clean(item, parent_key) for item in obj]
        if isinstance(obj, dict):
            out = {}
            for k, v in obj.items():
                cleaned_val = _clean(v, k)
                if k in ("thumbnail", "image") and isinstance(cleaned_val, dict) and not cleaned_val.get("url"):
                    continue
                if k == "author" and isinstance(cleaned_val, dict):
                    if not cleaned_val.get("icon_url"):
                        cleaned_val.pop("icon_url", None)
                    if not cleaned_val.get("name"):
                        continue
                out[k] = cleaned_val
            return out
        return obj

    return _clean(copy.deepcopy(payload))


def normalize_pet_rank_code(code: Any) -> str:
    """Normalize a rare pet rank label or code into canonical ('S','L','F','H','d','B') or ''."""
    s = str(code or "").strip()
    if not s:
        return ""
    low = s.lower()
    if low in ("d", "distorted"):
        return "d"
    alias = {
        "s": "S",
        "special": "S",
        "l": "L",
        "legendary": "L",
        "f": "F",
        "fabled": "F",
        "h": "H",
        "hidden": "H",
        "b": "B",
        "bot": "B",
    }
    return alias.get(low, "")


def normalize_pet_ranks(ranks: Any) -> list[str]:
    """Normalize a configured ``pet_ranks`` list preserving canonical order/uniqueness."""
    if not isinstance(ranks, (list, tuple, set)):
        return list(RARE_PET_RANKS)
    out: list[str] = []
    for item in ranks:
        code = normalize_pet_rank_code(item)
        if code and code not in out:
            out.append(code)
    return out


def resolve_webhook_config(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """Return normalized ``webhook`` configuration from canonical or legacy config dicts."""
    cfg = cfg if isinstance(cfg, dict) else {}
    wh = cfg.get("webhook") if isinstance(cfg.get("webhook"), dict) else {}
    sec = cfg.get("security") if isinstance(cfg.get("security"), dict) else {}
    sec_wh = sec.get("webhook") if isinstance(sec.get("webhook"), dict) else {}

    url = str(
        wh.get("url")
        or sec_wh.get("url")
        or sec.get("webhook_url")
        or cfg.get("webhook_url")
        or ""
    ).strip()

    enabled = bool(wh.get("enabled", sec_wh.get("enabled", True)))
    ping_user_id = str(wh.get("ping_user_id") or sec.get("ping_user_id") or "").strip()
    ping_on_captcha = bool(wh.get("ping_on_captcha", False))

    if "pet_ranks" in wh and isinstance(wh.get("pet_ranks"), list):
        pet_ranks = normalize_pet_ranks(wh.get("pet_ranks"))
    else:
        pet_ranks = list(RARE_PET_RANKS)

    raw_events = wh.get("events") if isinstance(wh.get("events"), dict) else {}
    events = {eid: bool(raw_events.get(eid, True)) for eid in WEBHOOK_EVENT_IDS}

    return {
        "enabled": enabled,
        "url": url,
        "username": WEBHOOK_USERNAME,
        "avatar_url": WEBHOOK_AVATAR_URL,
        "ping_on_captcha": ping_on_captcha,
        "ping_user_id": ping_user_id,
        "pet_ranks": pet_ranks,
        "events": events,
    }


def parse_embed_color(color_val: Any, default: int = WEBHOOK_CRIMSON_COLOR) -> int:
    """Convert hex string (``#DC2626`` / ``0xDC2626``) or int into Discord color int."""
    if color_val is None or color_val == "":
        return default
    if isinstance(color_val, int):
        return color_val
    if isinstance(color_val, str):
        s = color_val.strip()
        try:
            if s.startswith("#"):
                return int(s.lstrip("#"), 16)
            if s.lower().startswith("0x"):
                return int(s, 16)
            return int(s)
        except ValueError:
            return default
    return default


def build_template_payload(
    template: dict[str, Any],
    context: dict[str, Any],
    *,
    username: str = WEBHOOK_USERNAME,
    avatar_url: str = WEBHOOK_AVATAR_URL,
    ping_user_ids: list[str] | None = None,
    image_bytes: bytes | None = None,
    include_timestamp: bool = True,
) -> dict[str, Any]:
    """Render a Discord webhook JSON payload from a template dict and normalized context."""
    def fmt(val: Any, *, is_url: bool = False) -> str:
        return render_template_text(val, context, is_url=is_url)

    color = WEBHOOK_CRIMSON_COLOR
    author_name = fmt(template.get("author_name", "")) or fmt(template.get("category", ""))
    author_icon = fmt(template.get("author_image", ""), is_url=True)

    embed: dict[str, Any] = {
        "title": fmt(template.get("title", "")),
        "description": fmt(template.get("description", "")),
        "color": color,
    }
    if author_name:
        embed["author"] = {"name": author_name}
        if author_icon:
            embed["author"]["icon_url"] = author_icon

    footer_text = fmt(template.get("footer", ""))
    if footer_text:
        embed["footer"] = {"text": footer_text}

    thumb_url = fmt(template.get("thumbnail", ""), is_url=True).strip()
    if thumb_url.startswith(("http://", "https://")):
        embed["thumbnail"] = {"url": thumb_url}

    image_url = fmt(template.get("image", ""), is_url=True).strip()
    if image_url:
        if image_url.startswith("attachment://"):
            if image_bytes:
                embed["image"] = {"url": image_url}
        elif image_url.startswith(("http://", "https://")):
            embed["image"] = {"url": image_url}

    if isinstance(template.get("fields"), list):
        fields = []
        for fld in template["fields"]:
            if isinstance(fld, dict):
                fields.append({
                    "name": fmt(fld.get("name", "")),
                    "value": fmt(fld.get("value", "")),
                    "inline": bool(fld.get("inline", False)),
                })
        if fields:
            embed["fields"] = fields

    if include_timestamp:
        embed["timestamp"] = datetime.now(timezone.utc).isoformat()

    content = fmt(template.get("content", ""))
    if ping_user_ids:
        mentions = " ".join(f"<@{str(uid).strip()}>" for uid in ping_user_ids if str(uid).strip().isdigit())
        if mentions:
            content = f"{content}\n{mentions}".strip() if content else mentions

    resolved_avatar = str(avatar_url or WEBHOOK_AVATAR_URL).strip()
    if not resolved_avatar.startswith(("http://", "https://")):
        resolved_avatar = WEBHOOK_AVATAR_URL

    return sanitize_webhook_payload({
        "username": WEBHOOK_USERNAME,
        "avatar_url": resolved_avatar,
        "embeds": [embed],
        "content": content,
    })


# ---------------------------------------------------------------------------
# 4. Shared Background WebhookSender (ported from BA_DUsefk + upgraded)
# ---------------------------------------------------------------------------

@dataclass
class _QueuedWebhookItem:
    url: str
    payload: dict[str, Any]
    image_bytes: bytes | None = None
    filename: str = "captcha.png"
    priority: int = PRIORITY_LOW
    timestamp: float = field(default_factory=time.time)


class WebhookSender:
    """Thread-safe shared Discord webhook sender with rate limiting & 429 retry."""

    def __init__(
        self,
        webhook_url: str = "",
        *,
        limiter: GlobalRateLimiter | None = None,
        max_retries: int = 3,
        start_worker: bool = True,
    ) -> None:
        self.webhook_url = (webhook_url or "").strip()
        self.limiter = limiter or rate_limiter
        self.max_retries = max(1, int(max_retries))
        self.queue: Queue = Queue()
        self.disabled = bool(self.webhook_url) and not is_valid_webhook_url(self.webhook_url)
        self.loop: asyncio.AbstractEventLoop | None = None
        self.thread: threading.Thread | None = None
        self._start_lock = threading.Lock()
        if self.disabled:
            _log.warning("[Webhook] Invalid webhook URL (<redacted>); default URL disabled")
            return
        if start_worker and is_valid_webhook_url(self.webhook_url):
            self._ensure_worker_started()

    def _ensure_worker_started(self) -> None:
        with self._start_lock:
            if self.thread is not None and self.thread.is_alive():
                return
            self.loop = asyncio.new_event_loop()
            self.thread = threading.Thread(
                target=self.start_loop,
                name="neura-webhook-sender",
                daemon=True,
            )
            self.thread.start()

    def start_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self.worker())
        finally:
            try:
                self.loop.close()
            except Exception:
                pass

    def stop(self, timeout: float = 5.0) -> bool:
        """Flush queued webhook events up to ``timeout`` seconds and stop worker thread."""
        if self.thread is None or not self.thread.is_alive():
            return self.queue.unfinished_tasks == 0
        deadline = time.monotonic() + max(0.1, float(timeout))
        while self.queue.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.02)
        flushed = self.queue.unfinished_tasks == 0
        self.queue.put(_STOP)
        self.thread.join(max(0.0, deadline - time.monotonic()) + 1.0)
        return flushed

    def send(
        self,
        data: dict[str, Any],
        *,
        webhook_url: str | None = None,
        image_bytes: bytes | None = None,
        filename: str = "captcha.png",
        priority: int = PRIORITY_LOW,
    ) -> bool:
        """Thread-safely enqueue a sanitized webhook payload for background delivery."""
        target_url = (webhook_url or self.webhook_url or "").strip()
        if not is_valid_webhook_url(target_url):
            return False
        clean_payload = sanitize_webhook_payload(data)
        self._ensure_worker_started()
        self.queue.put(
            _QueuedWebhookItem(
                url=target_url,
                payload=clean_payload,
                image_bytes=image_bytes,
                filename=filename,
                priority=priority,
            )
        )
        return True

    async def post_direct(
        self,
        url: str,
        payload: dict[str, Any],
        image_bytes: bytes | None = None,
        filename: str = "captcha.png",
        *,
        session: aiohttp.ClientSession | None = None,
    ) -> tuple[int, float | None, int | None, float | None]:
        """POST a single sanitized webhook payload with Discord 429 & 5xx retry handling."""
        if not is_valid_webhook_url(url):
            return 400, None, None, None
        clean_payload = sanitize_webhook_payload(payload)
        own_session = session is None
        sess = session or aiohttp.ClientSession()
        try:
            for attempt in range(self.max_retries):
                await self.limiter.acquire()
                try:
                    if image_bytes:
                        form = aiohttp.FormData()
                        form.add_field("payload_json", json.dumps(clean_payload))
                        form.add_field(
                            "file",
                            io.BytesIO(image_bytes),
                            filename=filename or "captcha.png",
                            content_type="image/png",
                        )
                        req_ctx = sess.post(
                            url,
                            data=form,
                            timeout=aiohttp.ClientTimeout(total=12),
                        )
                    else:
                        req_ctx = sess.post(
                            url,
                            json=clean_payload,
                            headers={"Content-Type": "application/json"},
                            timeout=aiohttp.ClientTimeout(total=12),
                        )

                    async with req_ctx as resp:
                        rem_hdr = resp.headers.get("X-RateLimit-Remaining")
                        reset_hdr = resp.headers.get("X-RateLimit-Reset-After")
                        retry_hdr = resp.headers.get("Retry-After")
                        rem = int(rem_hdr) if rem_hdr and rem_hdr.isdigit() else None
                        reset_after = float(reset_hdr) if reset_hdr else None
                        retry_after = float(retry_hdr) if retry_hdr else reset_after

                        if 200 <= resp.status < 300:
                            return resp.status, retry_after, rem, reset_after
                        if resp.status == 429:
                            wait = retry_after
                            if wait is None:
                                try:
                                    body = await resp.json(content_type=None)
                                    wait = float(body.get("retry_after", 1.0))
                                except Exception:
                                    wait = 1.0
                            await asyncio.sleep(min(max(0.2, float(wait)), 30.0))
                            continue
                        if resp.status >= 500:
                            await asyncio.sleep(0.5 * (2 ** attempt))
                            continue
                        return resp.status, retry_after, rem, reset_after
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    if attempt + 1 >= self.max_retries:
                        return 599, None, None, None
                    await asyncio.sleep(0.5 * (2 ** attempt))
            return 429, None, None, None
        finally:
            if own_session:
                await sess.close()

    async def custom_send(
        self,
        data: dict[str, Any],
        webhook_url: str,
        *,
        image_bytes: bytes | None = None,
        filename: str = "captcha.png",
    ) -> int:
        """Deliver to an override webhook URL respecting GlobalRateLimiter and 429."""
        status, _, _, _ = await self.post_direct(
            webhook_url,
            data,
            image_bytes=image_bytes,
            filename=filename,
        )
        return status

    async def worker(self) -> None:
        async with aiohttp.ClientSession() as session:
            while True:
                try:
                    item = self.queue.get_nowait()
                except Empty:
                    await asyncio.sleep(POLL_SECONDS)
                    continue
                if item is _STOP:
                    self.queue.task_done()
                    break
                try:
                    await self.post_direct(
                        item.url,
                        item.payload,
                        image_bytes=item.image_bytes,
                        filename=item.filename,
                        session=session,
                    )
                except Exception as exc:
                    _log.warning("[Webhook] send failed (%s) for <redacted>", type(exc).__name__)
                finally:
                    self.queue.task_done()
                    await asyncio.sleep(0.1)


# Shared process-wide WebhookSender singleton
_shared_sender_lock = threading.Lock()
_shared_sender: WebhookSender | None = None


def get_shared_webhook_sender(default_url: str = "") -> WebhookSender:
    """Return the shared process-wide ``WebhookSender`` instance."""
    global _shared_sender
    with _shared_sender_lock:
        if _shared_sender is None:
            _shared_sender = WebhookSender(default_url, start_worker=False)
        elif default_url and is_valid_webhook_url(default_url) and not _shared_sender.webhook_url:
            _shared_sender.webhook_url = default_url.strip()
            _shared_sender.disabled = False
        return _shared_sender


def shutdown_shared_webhook_senders(timeout: float = 8.0) -> bool:
    """Flush and stop the shared process-wide ``WebhookSender`` cleanly."""
    global _shared_sender
    with _shared_sender_lock:
        sender = _shared_sender
        _shared_sender = None
    if sender is None:
        return True
    return sender.stop(timeout=timeout)


# ---------------------------------------------------------------------------
# 5. Per-Bot Async Facade (WebhookManager)
# ---------------------------------------------------------------------------

class _WorkerHandle:
    """Lifecycle handle exposing ``done()`` / ``cancel()`` for backward compatibility."""

    def __init__(self, sender: WebhookSender) -> None:
        self._sender = sender
        self._closed = False

    def done(self) -> bool:
        return self._closed or self._sender.thread is None or not self._sender.thread.is_alive()

    def cancel(self) -> None:
        self._closed = True


class WebhookManager:
    """Per-bot async webhook manager delegating to the shared ``WebhookSender``."""

    def __init__(
        self,
        bot,
        *,
        sender: WebhookSender | None = None,
        min_interval_sec: float = 0.25,
        max_retries: int = 3,
    ):
        self.bot = bot
        self.min_interval_sec = min_interval_sec
        self.max_retries = max_retries
        self._sender = sender
        self._worker_task: _WorkerHandle | None = None

    def _get_sender(self, url: str = "") -> WebhookSender:
        if self._sender is not None:
            return self._sender
        return get_shared_webhook_sender(url)

    def _resolve_url(self, explicit_url: str | None = None) -> str:
        if explicit_url and str(explicit_url).strip():
            return str(explicit_url).strip()
        cfg = getattr(self.bot, "config", {}) or {}
        return resolve_webhook_config(cfg)["url"]

    async def enqueue(
        self,
        payload: dict[str, Any] | None = None,
        *,
        url: str | None = None,
        priority: int = PRIORITY_LOW,
        image_bytes: bytes | None = None,
        filename: str = "captcha.png",
    ) -> bool:
        """Sanitize and enqueue payload into the shared rate-limited ``WebhookSender``."""
        if payload is None:
            return False
        target_url = self._resolve_url(url)
        if not is_valid_webhook_url(target_url):
            return False
        clean_payload = sanitize_webhook_payload(payload)
        sender = self._get_sender(target_url)
        ok = sender.send(
            clean_payload,
            webhook_url=target_url,
            image_bytes=image_bytes,
            filename=filename,
            priority=priority,
        )
        if ok and self._worker_task is None:
            self._worker_task = _WorkerHandle(sender)
        return ok

    async def _post_once(
        self,
        url: str,
        payload: dict[str, Any],
        image_bytes: bytes | None = None,
        filename: str | None = "captcha.png",
    ) -> tuple[int, float | None, int | None, float | None]:
        """Direct single-shot POST (used by Dashboard /api/webhook/test)."""
        sender = self._get_sender(url)
        return await sender.post_direct(
            url,
            payload,
            image_bytes=image_bytes,
            filename=filename or "captcha.png",
        )

    async def flush(self, timeout: float = 8.0) -> None:
        sender = self._sender or _shared_sender
        if sender is None:
            return
        deadline = time.monotonic() + max(0.1, float(timeout))
        while sender.queue.unfinished_tasks and time.monotonic() < deadline:
            await asyncio.sleep(0.05)

    async def close(self, timeout: float = 8.0) -> None:
        await self.flush(timeout=timeout)
        if self._sender is not None:
            self._sender.stop(timeout=timeout)
        if self._worker_task is not None:
            self._worker_task.cancel()


async def emit_system_startup_webhook(
    bots: list[Any],
    global_cfg: dict[str, Any] | None = None,
    *,
    template_path: str | None = None,
) -> bool:
    """Emit one consolidated ``system_startup`` webhook after account startup waves complete."""
    if not bots:
        return False

    cfg = global_cfg if isinstance(global_cfg, dict) and global_cfg else (getattr(bots[0], "config", None) or {})
    wh_cfg = resolve_webhook_config(cfg)
    if not wh_cfg["enabled"] or not is_valid_webhook_url(wh_cfg["url"]):
        # Fallback: check if any bot has a valid enabled webhook config
        fallback_bot = next(
            (
                b for b in bots
                if resolve_webhook_config(getattr(b, "config", None))["enabled"]
                and is_valid_webhook_url(resolve_webhook_config(getattr(b, "config", None))["url"])
            ),
            None,
        )
        if fallback_bot is None:
            return False
        wh_cfg = resolve_webhook_config(getattr(fallback_bot, "config", None))

    names = [
        str(getattr(b, "display_name", None) or getattr(b, "username", None) or f"Account {idx + 1}")
        for idx, b in enumerate(bots)
    ]
    account_names = ", ".join(names)
    if len(account_names) > 1500:
        account_names = account_names[:1497] + "..."

    now_dt = datetime.now()
    start_epoch = int(time.time())
    start_time = now_dt.strftime("%H:%M:%S • %d/%m/%Y")

    lead_bot = bots[0]
    if hasattr(lead_bot, "send_webhook"):
        try:
            await lead_bot.send_webhook(
                "system_startup",
                webhook_url=wh_cfg["url"],
                active_count=len(bots),
                account_names=account_names,
                start_time=start_time,
                start_epoch=start_epoch,
                webhook_priority=PRIORITY_HIGH,
            )
            return True
        except Exception as exc:
            _log.warning("[Webhook] Failed to emit system_startup via bot.send_webhook: %s", exc)

    if template_path is None:
        import core.state as state
        import os
        template_path = os.path.join(state.CONFIG_DIR, "webhook_templates.json")

    template = None
    try:
        with open(template_path, "r", encoding="utf-8") as f:
            template = (json.load(f).get("templates") or {}).get("system_startup")
    except Exception:
        template = None

    if not isinstance(template, dict):
        template = {
            "title": "🚀 Neura-Self • Hệ Thống Đã Khởi Động",
            "description": (
                "▸ **Tài khoản đang chạy:** `{active_count}` tài khoản ({account_names})\n"
                "▸ **Thời gian bắt đầu:** `{start_time}` (<t:{start_epoch}:R>)"
            ),
            "color": "#DC2626",
            "footer": "Neura-Self • Startup Monitor",
        }

    payload = build_template_payload(
        template,
        {
            "active_count": len(bots),
            "account_names": account_names,
            "start_time": start_time,
            "start_epoch": start_epoch,
        },
        username=WEBHOOK_USERNAME,
        avatar_url=WEBHOOK_AVATAR_URL,
        include_timestamp=True,
    )
    sender = get_shared_webhook_sender(wh_cfg["url"])
    return sender.send(payload, webhook_url=wh_cfg["url"], priority=PRIORITY_HIGH)
