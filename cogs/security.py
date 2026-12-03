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
Author: Routo
NeuraSelf-UwU - https://github.com/routo-loop/neura-self
"""


import sys
import asyncio
import time
import re
import os
import threading
import unicodedata
import requests
import random
import json
from urllib.parse import urlparse
import discord
from discord.ext import commands
from plyer import notification
import core.state as state
from core import captcha_stats, captcha_wave
from core.defaults import get_advanced, get_api_keys, get_captcha_security_cfg
from component_v2_neura.parser import parse_v2_message
from modules.webhook_manager import (
    WEBHOOK_AVATAR_URL,
    WEBHOOK_CRIMSON_COLOR,
    WEBHOOK_USERNAME,
    WebhookManager,
    is_valid_webhook_url,
    resolve_webhook_config,
)


class Security(commands.Cog):
    OWO_BOT_ID = 408785106942164992
    _IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif")
    _LETTER_COUNT_RE = re.compile(r'(\d+)\s*\**\s*[-\s]*letter\s*word', re.IGNORECASE)
    _OWO_CAPTCHA_URL_RE = re.compile(r'https?://(?:www\.)?owobot\.com/captcha(?:/[^\s)>\]]*)?', re.IGNORECASE)

    def __init__(self, bot):
        self.bot = bot
        sec_view = get_captcha_security_cfg(bot.config)
        cfg = bot.config.get('security', {})
        self.enabled = sec_view.get('enabled', True)
        self.notifications_enabled = sec_view.get('desktop_notifications', True)
        self.notification_title = str(get_advanced(bot.config, 'notification_title', "Neura Security Alert"))
        self.webhook_url = self._resolve_webhook_url(cfg)
        self.monitor_id = str(self.OWO_BOT_ID)
        self._beep_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "beeps")
        self.beep_file = os.path.join(self._beep_dir, "security_beep.mp3")
        self._beep_wav_fallback = os.path.join(self._beep_dir, "security_beep.wav")
        self._missing_beep_logged = False
        self._wav_generated = False
        self.ban_keywords = [
            "youhavebeenbanned",
            "bannedforbotting",
            "bannedformacros",
        ]
        self.captcha_keywords = [
            "areyouarealhuman",
            "verifythatyouarehuman",
            "pleasecompletethiswithin",
            "pleaseusethelinkbelow",
            "completeyourcaptcha",
            "pleasedmmewiththefollowing",
            "pleasedmmewithonly",
            "ifyouhavetroublesolvingthecaptcha",
            "tocheckthatyouareahuman",
            "pleasecompleteyourcaptcha",
            "pleasecompletethecaptcha",
        ]
        self.web_captcha_keywords = [
            "pleaseusethelinkbelow",
            "completeyourcaptcha",
            "areyouarealhuman",
            "verifythatyouarehuman",
            "pleasecompletethiswithin",
        ]
        self.warning_pattern = re.compile(r'\(\s*(\d+)\s*/\s*(\d+)\s*\)')
        self.image_captcha_keywords = [
            "pleasedmme",
            "dmmewithonly",
            "beepboop",
            "checkthatyouareahuman",
            "solvingthecaptcha",
            "letterword",
            "areyouarealhuman",
            "verifythatyouarehuman",
            "replywiththe",
        ]
        self.wrong_code_keywords = [
            "wrongverificationcode",
            "incorrectverificationcode",
            "wrongcode",
            "incorrect",
            "pleasetryagain",
        ]

        # Per-bot image captcha state & deduplication (multi-account isolated)
        self._image_solve_lock = asyncio.Lock()
        self._recent_image_keys = {}
        self._image_dedupe_window_sec = 10.0
        self._image_watchdog_task = None
        self._image_captcha_deadline = None
        self._captcha_dm_attempts = 0
        self.bot._captcha_dm_attempts = 0
        self._captcha_episode_recorded = False

    def _record_captcha_event(self) -> None:
        if getattr(self, "_captcha_episode_recorded", False):
            return
        self._captcha_episode_recorded = True
        user = getattr(self.bot, "user", None)
        uid = getattr(user, "id", None) or getattr(self.bot, "user_id", None)
        if uid not in (None, ""):
            captcha_stats.STATS.record_captcha(uid)
            captcha_wave.note_captcha(uid)

    def _get_webhook_manager(self) -> WebhookManager:
        mgr = getattr(self.bot, "webhook_manager", None)
        if mgr is None:
            mgr = WebhookManager(self.bot)
            try:
                self.bot.webhook_manager = mgr
            except Exception:
                pass
        return mgr

    def _resolve_webhook_url(self, cfg=None):
        bot_cfg = getattr(self.bot, 'config', {}) or {}
        bot_wh = bot_cfg.get('webhook')
        if isinstance(bot_wh, dict) and ('url' in bot_wh or 'enabled' in bot_wh):
            if not bot_wh.get('enabled', True):
                return None
            if bot_wh.get('url'):
                return bot_wh['url']
        if cfg is None:
            cfg = bot_cfg.get('security', {})
        if isinstance(cfg, dict):
            wh_cfg = cfg.get('webhook', {})
            if isinstance(wh_cfg, dict):
                if not wh_cfg.get('enabled', True):
                    return None
                if wh_cfg.get('url'):
                    return wh_cfg['url']
                if wh_cfg.get('security_url'):
                    return wh_cfg['security_url']
            if cfg.get('security_webhook_url'):
                return cfg['security_webhook_url']
            if cfg.get('webhook_url'):
                return cfg['webhook_url']
        return ""

    async def register_actions(self):
        sec_view = get_captcha_security_cfg(self.bot.config)
        cfg = self.bot.config.get('security', {})
        self.enabled = sec_view.get('enabled', True)
        self.notifications_enabled = sec_view.get('desktop_notifications', True)
        self.notification_title = str(get_advanced(self.bot.config, 'notification_title', "Neura Security Alert"))
        self.webhook_url = self._resolve_webhook_url(cfg)
        self.monitor_id = str(self.OWO_BOT_ID)
        self.bot.log("SYS", "Security Module settings refreshed (Live Sync).")

    def _normalize(self, text):
        if not text:
            return ""
        text = unicodedata.normalize("NFKD", text)
        return re.sub(r'[^a-zA-Z0-9]', '', text.lower())

    def _show_desktop_notification(self, message):
        if not self.notifications_enabled:
            return
        sec_cfg = self.bot.config.get('security', {})
        notif_cfg = sec_cfg.get('notifications', {})
        if self.bot.is_mobile:
            mobile = notif_cfg.get('mobile', {})
            if mobile.get('enabled', True):
                try:
                    asyncio.ensure_future(self._show_termux_notification(message, mobile))
                except Exception:
                    pass
            return
        desktop = notif_cfg.get('desktop', {})
        if desktop.get('enabled', True):
            try:
                notification.notify(title=self.notification_title, message=message, timeout=10)
            except Exception:
                pass

    async def _show_termux_notification(self, message, mobile_cfg):
        """Non-blocking Termux notifications using subprocess_exec (no shell interpolation)."""
        try:
            proc = await asyncio.create_subprocess_exec(
                "termux-notification", "--title", self.notification_title, "--content", str(message)
            )
            await proc.wait()
        except Exception:
            pass

        vib = mobile_cfg.get('vibrate', {})
        if vib.get('enabled', True):
            try:
                duration = str(int(vib.get('time', 0.5) * 1000))
                proc = await asyncio.create_subprocess_exec("termux-vibrate", "-d", duration)
                await proc.wait()
            except Exception:
                pass

        toast = mobile_cfg.get('toast', {})
        if toast.get('enabled', True):
            try:
                bg = str(toast.get('bg_color', 'black'))
                fg = str(toast.get('text_color', 'white'))
                pos = str(toast.get('position', 'middle'))
                proc = await asyncio.create_subprocess_exec(
                    "termux-toast", "-b", bg, "-c", fg, "-g", pos, str(message)
                )
                await proc.wait()
            except Exception:
                pass

        tts = mobile_cfg.get('tts', {})
        if tts.get('enabled', False):
            try:
                proc = await asyncio.create_subprocess_exec("termux-tts-speak", str(message))
                await proc.wait()
            except Exception:
                pass

    def _build_legacy_webhook_target_and_payload(self, title, message):
        bot_cfg = getattr(self.bot, 'config', {}) or {}
        bot_wh = bot_cfg.get('webhook')
        if isinstance(bot_wh, dict) and not bot_wh.get('enabled', True):
            return None, None
        cfg = bot_cfg.get('security', {})
        wh_cfg = cfg.get('webhook', {}) if isinstance(cfg, dict) else {}
        if isinstance(wh_cfg, dict) and not wh_cfg.get('enabled', True):
            return None, None
        url = self._resolve_webhook_url(cfg)
        if not url:
            return None, None
        payload = {
            "username": WEBHOOK_USERNAME,
            "avatar_url": WEBHOOK_AVATAR_URL,
            "embeds": [{
                "title": title,
                "description": message,
                "color": WEBHOOK_CRIMSON_COLOR,
                "footer": {"text": f"Neura-Self • Security Guard ({self.bot.username})"},
                "timestamp": time.strftime('%Y-%m-%dT%H:%M:%S')
            }]
        }
        return url, payload

    def _send_webhook(self, title, message):
        url, payload = self._build_legacy_webhook_target_and_payload(title, message)
        if not url:
            return
        try:
            requests.post(url, json=payload, timeout=5)
        except Exception:
            pass

    async def _send_webhook_async(self, title, message):
        """Non-blocking webhook send via thread offload."""
        try:
            await asyncio.to_thread(self._send_webhook, title, message)
        except Exception:
            pass

    async def _fetch_captcha_image_bytes(self, image_url: str | None, message=None) -> bytes | None:
        """Download image captcha bytes when webhook delivery is active."""
        wh_cfg = resolve_webhook_config(getattr(self.bot, "config", None))
        if not wh_cfg["enabled"] or not wh_cfg["events"].get("captcha", True) or not is_valid_webhook_url(wh_cfg["url"]):
            return None
        try:
            atts = getattr(message, "attachments", None) or []
            if atts and callable(getattr(atts[0], "read", None)):
                raw = await asyncio.wait_for(atts[0].read(), timeout=4.0)
                if isinstance(raw, (bytes, bytearray)) and raw:
                    return bytes(raw)
        except Exception:
            pass
        if not image_url or not str(image_url).startswith(("http://", "https://")):
            return None
        try:
            import aiohttp
            sess = getattr(self.bot, "session", None)
            if isinstance(sess, aiohttp.ClientSession) and not sess.closed:
                async with sess.get(image_url, timeout=aiohttp.ClientTimeout(total=4)) as resp:
                    if resp.status == 200:
                        raw = await resp.read()
                        return bytes(raw) if raw else None
            else:
                async with aiohttp.ClientSession() as tmp_sess:
                    async with tmp_sess.get(image_url, timeout=aiohttp.ClientTimeout(total=4)) as resp:
                        if resp.status == 200:
                            raw = await resp.read()
                            return bytes(raw) if raw else None
        except Exception:
            return None
        return None

    async def _send_rich_webhook(
        self,
        captcha_type: str,
        *,
        title: str,
        legacy_message: str,
        status: str = "",
        timeout_seconds: int | float | None = None,
        letter_count: int | None = None,
        captcha_url: str | None = None,
        image_url: str | None = None,
        image_bytes: bytes | None = None,
        message_preview: str = "",
        method: str = "DM Verification",
        emit_live: bool = True,
    ):
        # Preserve test hooks that override _send_webhook_async / _send_webhook directly
        if "_send_webhook_async" in self.__dict__:
            await self._send_webhook_async(title, legacy_message)
            return
        if "_send_webhook" in self.__dict__:
            await asyncio.to_thread(self._send_webhook, title, legacy_message)
            return

        if not emit_live or captcha_type not in ("image", "web", "hcaptcha"):
            return

        if not hasattr(self.bot, "send_webhook"):
            return

        user_obj = getattr(self.bot, "user", None)
        uname = getattr(user_obj, "name", None) or getattr(self.bot, "username", "Unknown")
        uid = getattr(user_obj, "id", None) or getattr(self.bot, "user_id", "0")

        if captcha_type == "image":
            lc_label = f" ({letter_count} ký tự)" if letter_count else ""
            c_type_label = f"Image Captcha{lc_label}"
            action_detail = status or "Đang tự động giải Image Captcha"
            resolved_url = captcha_url or image_url or "https://owobot.com/captcha"
            if image_bytes is None and image_url:
                image_bytes = await self._fetch_captcha_image_bytes(image_url)
        else:
            c_type_label = "Web hCaptcha" if captcha_type == "hcaptcha" else "Web Captcha"
            resolved_url = captcha_url or "https://owobot.com/captcha"
            action_detail = f"[Mở liên kết xác minh]({resolved_url})"

        await self.bot.send_webhook(
            "captcha",
            username=uname,
            userid=uid,
            captcha_type=c_type_label,
            action_detail=action_detail,
            captcha_url=resolved_url,
            image_bytes=image_bytes,
        )

    def _generate_fallback_wav(self):
        """Generate a simple beep WAV file using built-in modules."""
        if self._wav_generated or os.path.exists(self._beep_wav_fallback):
            return True
        try:
            import wave
            import struct
            import math
            os.makedirs(self._beep_dir, exist_ok=True)
            sample_rate = 44100
            duration = 0.4  # seconds
            frequency = 880  # Hz (A5)
            n_samples = int(sample_rate * duration)
            with wave.open(self._beep_wav_fallback, 'w') as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)  # 16-bit
                wf.setframerate(sample_rate)
                for i in range(n_samples):
                    t = i / sample_rate
                    # Simple sine wave with envelope
                    envelope = min(1.0, min(t / 0.02, (duration - t) / 0.05))
                    value = int(32767 * envelope * math.sin(2 * math.pi * frequency * t))
                    wf.writeframes(struct.pack('<h', value))
            self._wav_generated = True
            return True
        except Exception:
            return False

    async def play_beep(self):
        # Try mp3 first, then fallback to wav
        beep_path = None
        if os.path.exists(self.beep_file):
            beep_path = self.beep_file
        elif os.path.exists(self._beep_wav_fallback):
            beep_path = self._beep_wav_fallback
        else:
            # Generate fallback wav
            if self._generate_fallback_wav() and os.path.exists(self._beep_wav_fallback):
                beep_path = self._beep_wav_fallback

        if not beep_path:
            if not self._missing_beep_logged:
                self._missing_beep_logged = True
                self.bot.log("WARN", f"Security beep file not found: {self.beep_file} — skipping audio alert.")
            return

        def _play():
            if self.bot.is_mobile:
                # Use subprocess instead of os.system for safety
                import subprocess
                try:
                    subprocess.run(["termux-media-player", "play", beep_path], check=False)
                except Exception:
                    pass
                return
            try:
                from playsound3 import playsound
                playsound(beep_path, block=False)
            except Exception:
                pass

        threading.Thread(target=_play, daemon=True).start()

    def _contains_keyword(self, text, keywords):
        cleaned = self._normalize(text)
        return any(k in cleaned for k in keywords)

    def _extract_v2_components(self, message):
        """Parse Components V2 payload when raw component dicts are available."""
        raw_components = (
            getattr(message, "_raw_components", None)
            or getattr(message, "raw_components", None)
        )
        if not raw_components:
            comps = getattr(message, "components", None)
            if isinstance(comps, (list, tuple)) and comps:
                extracted = []
                for comp in comps:
                    if isinstance(comp, dict):
                        extracted.append(comp)
                    elif hasattr(comp, "to_dict") and callable(comp.to_dict):
                        try:
                            d = comp.to_dict()
                            if isinstance(d, dict):
                                extracted.append(d)
                        except Exception:
                            pass
                raw_components = extracted
        if not raw_components:
            return []
        try:
            return parse_v2_message({"components": raw_components})
        except Exception:
            return []

    def _extract_message_text(self, message):
        """Extract unified text from content, embeds (including fields), and Components V2."""
        parts = []
        content = getattr(message, "content", None) or ""
        if content:
            parts.append(content)

        for e in (getattr(message, "embeds", None) or []):
            if getattr(e, "title", None):
                parts.append(str(e.title))
            if getattr(e, "description", None):
                parts.append(str(e.description))
            footer = getattr(e, "footer", None)
            if footer and getattr(footer, "text", None):
                parts.append(str(footer.text))
            for field in (getattr(e, "fields", None) or []):
                fname = getattr(field, "name", None)
                fval = getattr(field, "value", None)
                if fname:
                    parts.append(str(fname))
                if fval:
                    parts.append(str(fval))

        for comp in self._extract_v2_components(message):
            if comp.name == "text_display" and comp.content:
                parts.append(str(comp.content))

        return " ".join(parts).strip()

    def _extract_image_urls(self, message):
        """Extract candidate captcha image URLs from attachments, embeds, and V2 media galleries."""
        urls = []

        def _add(url):
            if url and isinstance(url, str) and url not in urls:
                urls.append(url)

        for att in (getattr(message, "attachments", None) or []):
            url = getattr(att, "url", None)
            if not url:
                continue
            ctype = str(getattr(att, "content_type", "") or "").lower()
            filename = str(getattr(att, "filename", "") or "").lower()
            path_lower = urlparse(url).path.lower()
            if ctype:
                if ctype.startswith("image/"):
                    _add(url)
            elif (
                not filename
                or filename.endswith(self._IMAGE_EXTENSIONS)
                or path_lower.endswith(self._IMAGE_EXTENSIONS)
            ):
                _add(url)

        for e in (getattr(message, "embeds", None) or []):
            img = getattr(e, "image", None)
            if img and getattr(img, "url", None):
                _add(str(img.url))
            thumb = getattr(e, "thumbnail", None)
            if thumb and getattr(thumb, "url", None):
                _add(str(thumb.url))

        for comp in self._extract_v2_components(message):
            if comp.name == "media_gallery" and comp.media:
                for item in comp.media:
                    _add(item.get("url") or item.get("proxy_url"))

        return urls

    def _extract_letter_count(self, text):
        """Extract expected OwO classic captcha length (3-8) with space/markdown tolerance."""
        if not text:
            return None
        match = self._LETTER_COUNT_RE.search(text)
        if match:
            try:
                count = int(match.group(1))
                if 3 <= count <= 8:
                    return count
            except ValueError:
                pass
        cleaned = self._normalize(text)
        if (
            "letterword" in cleaned
            or "dmmewithonlythefollowing" in cleaned
            or "pleasedmmewithonly" in cleaned
        ):
            return 5
        return None

    def _is_image_captcha_prompt(self, text, image_urls):
        if not image_urls:
            return False
        if self._extract_letter_count(text) is not None:
            return True
        return self._contains_keyword(text, self.image_captcha_keywords)

    def _is_wrong_code_message(self, text):
        return self._contains_keyword(text, self.wrong_code_keywords)

    def _is_explicit_web_prompt(self, text):
        return self._contains_keyword(text, self.web_captcha_keywords)

    def _is_message_addressed_to_me(self, message) -> bool:
        identity = getattr(self.bot, "identity", None)
        if identity is not None and callable(getattr(identity, "is_message_for_me", None)):
            return bool(identity.is_message_for_me(message))
        is_for_me_fn = getattr(self.bot, "is_message_for_me", None)
        if callable(is_for_me_fn):
            return bool(is_for_me_fn(message))
        return False

    def _get_captcha_url(self, message, text_to_check=None):
        for comp in self._extract_v2_components(message):
            url = str(getattr(comp, "url", "") or "")
            if "owobot.com/captcha" in url.lower():
                return url
        if getattr(message, "components", None):
            for comp in message.components:
                if not getattr(comp, "children", None):
                    continue
                for child in comp.children:
                    url = str(getattr(child, "url", "") or "")
                    if "owobot.com/captcha" in url.lower():
                        return url
        for e in (getattr(message, "embeds", None) or []):
            e_url = str(getattr(e, "url", "") or "")
            if "owobot.com/captcha" in e_url.lower():
                return e_url
        text = text_to_check if text_to_check is not None else self._extract_message_text(message)
        if text:
            m = self._OWO_CAPTCHA_URL_RE.search(text)
            if m:
                return m.group(0)
        return None

    def _get_image_captcha_limits(self):
        try:
            max_retries = max(1, int(get_advanced(self.bot.config, "image_captcha_max_retries", 3)))
        except (TypeError, ValueError):
            max_retries = 3
        raw_timeout = get_advanced(self.bot.config, "image_captcha_verify_timeout_sec", 90.0)
        try:
            timeout_sec = max(1.0, float(raw_timeout))
        except (TypeError, ValueError):
            timeout_sec = 90.0
        return max_retries, timeout_sec

    def _cancel_image_watchdog(self):
        task = self._image_watchdog_task
        self._image_watchdog_task = None
        if task is not None and not task.done():
            task.cancel()

    def _clear_image_dedupe(self):
        self._recent_image_keys.clear()

    def _image_dedupe_keys(self, image_url, letter_count):
        parsed = urlparse(str(image_url or ""))
        base_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}".lower()
        filename = parsed.path.rsplit("/", 1)[-1].lower() if parsed.path else ""
        keys = [f"url:{base_url}"]
        if filename:
            keys.append(f"file:{filename}:{letter_count}")
        return keys

    def _is_duplicate_image_trigger(self, image_url, letter_count):
        now = time.monotonic()
        expired = [k for k, ts in self._recent_image_keys.items() if (now - ts) > self._image_dedupe_window_sec]
        for k in expired:
            self._recent_image_keys.pop(k, None)
        keys = self._image_dedupe_keys(image_url, letter_count)
        return any(k in self._recent_image_keys for k in keys)

    def _record_image_trigger(self, image_url, letter_count):
        now = time.monotonic()
        for k in self._image_dedupe_keys(image_url, letter_count):
            self._recent_image_keys[k] = now

    async def _resolve_owo_dm_channel(self):
        """Strictly resolve the private DM channel between this bot account and OwO."""
        monitor_id_int = int(self.monitor_id)
        owo_user = getattr(self.bot, "owo_user", None)
        if owo_user is None or str(getattr(owo_user, "id", "")) != str(monitor_id_int):
            get_user = getattr(self.bot, "get_user", None)
            if callable(get_user):
                owo_user = get_user(monitor_id_int)
        if owo_user is None:
            fetch_user = getattr(self.bot, "fetch_user", None)
            if callable(fetch_user):
                try:
                    owo_user = await fetch_user(monitor_id_int)
                except Exception as e:
                    self.bot.log("ERROR", f"Failed to fetch OwO user ({monitor_id_int}) for DM routing: {e}")
                    return None
        if owo_user is None:
            return None
        self.bot.owo_user = owo_user
        dm_channel = getattr(owo_user, "dm_channel", None)
        if dm_channel is None:
            dm_channel = await owo_user.create_dm()
        return dm_channel

    async def _send_answer_to_owo_dm(self, answer):
        """Send raw text captcha answer directly to OwO private DM (never guild channel or send_message)."""
        dm_channel = await self._resolve_owo_dm_channel()
        if dm_channel is None:
            self.bot.log("ERROR", "Cannot route image captcha answer: OwO private DM channel unavailable.")
            return False

        await asyncio.sleep(random.uniform(1.8, 3.5))
        typing_fn = getattr(dm_channel, "typing", None)
        typing_delay = len(answer) * random.uniform(0.08, 0.14)
        if callable(typing_fn):
            async with typing_fn():
                await asyncio.sleep(typing_delay)
                await dm_channel.send(answer)
        else:
            await asyncio.sleep(typing_delay)
            await dm_channel.send(answer)
        return True

    def _register_dashboard_challenge(self, captcha_url=None):
        if not captcha_url:
            return
        try:
            from dashboard.app import register_captcha_challenge
            register_captcha_challenge(
                str(self.bot.user.id),
                {
                    "account_name": self.bot.username,
                    "captcha_url": captcha_url,
                },
            )
            self.bot.log("SYS", f"Captcha registered for dashboard display (account_id={self.bot.user.id})")
        except Exception as e:
            self.bot.log("ERROR", f"Failed to register captcha for dashboard: {e}")

    async def _escalate_image_captcha(self, reason, captcha_url=None, content=""):
        """Keep captcha pause active, alert user, register dashboard challenge, and fall back to web/manual."""
        self._cancel_image_watchdog()
        self._image_captcha_deadline = None
        self.bot.pause("captcha")
        self.bot.throttle_until = float('inf')
        self.bot._solving_captcha = False

        fallback_url = captcha_url or "https://owobot.com/captcha"
        self.bot.log("ALARM", f"Image captcha escalation: {reason}")
        await self.play_beep()
        self._show_desktop_notification(f"Image captcha requires attention: {reason}")
        await self._send_rich_webhook(
            "web",
            title="IMAGE CAPTCHA ESCALATION",
            legacy_message=f"Reason: {reason}\nSolve link: {fallback_url}\n{content[:300]}".strip(),
            status=f"Open link: {fallback_url}",
            timeout_seconds=float(get_advanced(self.bot.config, "manual_solve_timeout_seconds", 600)),
            captcha_url=fallback_url,
            message_preview=reason,
            emit_live=False,
        )
        self._register_dashboard_challenge(fallback_url)

        sec_view = get_captcha_security_cfg(self.bot.config)
        keys = get_api_keys(self.bot.config)
        web_solver = getattr(self.bot, "web_solver", None)
        if web_solver is None:
            return

        autosolved = False
        has_key = bool(
            keys.get("yescaptcha")
            or keys.get("nopecha")
            or keys.get("anticaptcha")
            or keys.get("captchaly")
        )
        if captcha_url and sec_view.get("auto_solve", True) and has_key and hasattr(web_solver, "auto_verify"):
            self.bot._solving_captcha = True
            try:
                service_name = getattr(web_solver, "active_service_name", "web").capitalize()
                self.bot.log("SYS", f"Escalating to {service_name} web auto-verify...")
                autosolved = await web_solver.auto_verify()
                if autosolved:
                    self.bot._solving_captcha = False
                    self.bot.log("SUCCESS", f"{service_name} fallback auto-verify succeeded!")
            except Exception as e:
                self.bot.log("ERROR", f"Web fallback auto-verify failed: {e}")
                self.bot._solving_captcha = False

        if not autosolved and hasattr(web_solver, "enqueue_manual_solve"):
            self.bot._solving_captcha = False
            web_solver.enqueue_manual_solve(str(self.bot.user.id), fallback_url)

    def _arm_image_watchdog(self, timeout_sec, captcha_url=None, content=""):
        self._cancel_image_watchdog()

        async def _watchdog():
            try:
                await asyncio.sleep(timeout_sec)
            except asyncio.CancelledError:
                return
            if not self.bot.is_paused_by("captcha"):
                return
            await self._escalate_image_captcha(
                f"No OwO DM verification confirmation received within {int(timeout_sec)}s.",
                captcha_url=captcha_url,
                content=content,
            )

        self._image_watchdog_task = asyncio.create_task(_watchdog())

    async def _handle_web_captcha(self, text_to_check, captcha_url, *, source="GUILD", log_label="CAPTCHA DETECTED!"):
        """Branch A: Unified Web hCaptcha handler (auto-solve or serialized manual queue)."""
        self.bot.pause("captcha")
        self.bot.throttle_until = float('inf')
        self._record_captcha_event()
        if isinstance(self.bot.stats, dict):
            self.bot.stats['last_captcha_msg'] = text_to_check[:200]
        self.bot.log("ALARM", log_label)
        await self.play_beep()
        self._show_desktop_notification("Web Captcha detected!")

        sec_view = get_captcha_security_cfg(self.bot.config)
        keys = get_api_keys(self.bot.config)
        solve_link = captcha_url or "https://owobot.com/captcha"
        manual_timeout = float(get_advanced(self.bot.config, "manual_solve_timeout_seconds", 600))
        self._register_dashboard_challenge(solve_link)

        if getattr(self.bot, "_solving_captcha", False):
            self.bot.log("SECURITY", f"[GUARD] Captcha already being solved – skipping duplicate {source} captcha task.")
            return
        self.bot._solving_captcha = True

        has_key = bool(
            keys.get("yescaptcha")
            or keys.get("nopecha")
            or keys.get("anticaptcha")
            or keys.get("captchaly")
        )
        web_solver = getattr(self.bot, "web_solver", None)
        will_auto = bool(web_solver and sec_view.get("auto_solve", True) and has_key and hasattr(web_solver, "auto_verify"))
        service_name = getattr(web_solver, "active_service_name", "web").capitalize() if web_solver else "Web"

        initial_status = f"Auto-solving via {service_name}..." if will_auto else f"Open link: {solve_link}"
        await self._send_rich_webhook(
            "web",
            title=f"WEB CAPTCHA DETECTED ({source})",
            legacy_message=f"Solve: {solve_link}",
            status=initial_status,
            timeout_seconds=manual_timeout,
            captcha_url=solve_link,
            message_preview=text_to_check[:300],
        )

        autosolved = False
        if will_auto:
            self.bot.log("SYS", f"Attempting {service_name} auto-solve ({source})...")
            try:
                autosolved = await web_solver.auto_verify()
            except Exception as exc:
                self.bot.log("ERROR", f"{service_name} auto-solve exception ({source}): {exc}")
                autosolved = False
            self.bot._solving_captcha = False
            if autosolved:
                self.bot.log("SUCCESS", f"{service_name} solved successfully ({source})!")
                self._show_desktop_notification(f"{service_name} solved successfully!")
            else:
                self.bot.log("ERROR", f"{service_name} auto-solve failed ({source})!")
                self._show_desktop_notification(f"{service_name} failed! Solve manually.")
        else:
            self.bot._solving_captcha = False

        if not autosolved and web_solver is not None:
            if not getattr(self.bot, "is_mobile", False):
                auto_open = sec_view.get("open_captcha_url_on_pc", False)
            else:
                auto_open = sec_view.get("open_captcha_url_on_mobile", False)
            if auto_open or not will_auto:
                self.bot.log("SYS", f"Queuing manual solve for {source} captcha...")
                web_solver.enqueue_manual_solve(str(self.bot.user.id), solve_link)
                self._show_desktop_notification(f"Manual solve queued for {self.bot.username}")

    async def _handle_image_captcha(self, message, text_to_check, image_urls, *, source="GUILD", captcha_url=None):
        """Branch B: Unified, race-safe handler for classic 3-8 char text-image captchas (guild & DM)."""
        # 1. Immediately pause this account before any network/model I/O
        self.bot.pause("captcha")
        self.bot.throttle_until = float('inf')
        if not (source == "DM" and self._is_wrong_code_message(text_to_check)):
            self._record_captcha_event()
        if isinstance(self.bot.stats, dict):
            self.bot.stats['last_captcha_msg'] = text_to_check[:200]

        image_url = image_urls[0]
        letter_count = self._extract_letter_count(text_to_check) or 5
        max_retries, timeout_sec = self._get_image_captcha_limits()

        async with self._image_solve_lock:
            is_retry_prompt = source == "DM" and self._is_wrong_code_message(text_to_check)
            if is_retry_prompt:
                self._cancel_image_watchdog()
                self.bot._solving_captcha = False
                self._clear_image_dedupe()

            if getattr(self.bot, "_solving_captcha", False) or self._is_duplicate_image_trigger(image_url, letter_count):
                self.bot.log("SECURITY", f"[GUARD] Duplicate {source} image captcha ignored.")
                return

            if self._captcha_dm_attempts >= max_retries:
                await self._escalate_image_captcha(
                    f"Image captcha retry limit reached ({self._captcha_dm_attempts}/{max_retries}).",
                    captcha_url=captcha_url,
                    content=text_to_check,
                )
                return

            if self._image_captcha_deadline is None:
                self._image_captcha_deadline = time.monotonic() + timeout_sec

            self.bot._solving_captcha = True
            self._record_image_trigger(image_url, letter_count)
            self._captcha_dm_attempts += 1
            self.bot._captcha_dm_attempts = self._captcha_dm_attempts

        remaining_timeout = max(1.0, self._image_captcha_deadline - time.monotonic())
        solver_status = "Auto-solving via ONNX..." if self._captcha_dm_attempts <= 1 else "Retrying via external OCR..."

        self.bot.log(
            "ALARM",
            f"IMAGE CAPTCHA DETECTED ({source}, attempt {self._captcha_dm_attempts}/{max_retries}, {letter_count} letters)!",
        )
        await self.play_beep()
        self._show_desktop_notification(f"Image captcha detected ({source}). Solving...")
        img_list = "\n".join(image_urls)
        att_bytes = None
        try:
            atts = getattr(message, "attachments", None) or []
            if atts and callable(getattr(atts[0], "read", None)):
                raw = await asyncio.wait_for(atts[0].read(), timeout=4.0)
                if isinstance(raw, (bytes, bytearray)) and raw:
                    att_bytes = bytes(raw)
        except Exception:
            att_bytes = None
        await self._send_rich_webhook(
            "image",
            title=f"IMAGE CAPTCHA DETECTED ({source})",
            legacy_message=f"Attempt {self._captcha_dm_attempts}/{max_retries}\nMessage:\n{text_to_check[:500]}\n\nImages:\n{img_list}",
            status=solver_status,
            timeout_seconds=remaining_timeout,
            letter_count=letter_count,
            image_url=image_url,
            image_bytes=att_bytes,
            message_preview=text_to_check[:300],
        )

        solver = getattr(self.bot, "captcha_solver", None)
        answer = None
        if solver is not None:
            self.bot.log("SYS", f"Attempting to solve image captcha ({letter_count} letters)...")
            try:
                answer = await solver.solve_image(image_url, letter_count)
            except Exception as e:
                self.bot.log("ERROR", f"Image captcha solver exception: {e}")
                answer = None

        if not answer:
            await self._escalate_image_captcha(
                "AI/OCR solver failed to produce a valid answer.",
                captcha_url=captcha_url,
                content=text_to_check,
            )
            return

        self.bot.log("SUCCESS", f"Image Captcha Answer: {answer}. Routing strictly to OwO private DM...")
        try:
            sent = await self._send_answer_to_owo_dm(answer)
        except Exception as e:
            self.bot.log("ERROR", f"Failed to send image captcha answer to OwO DM: {e}")
            sent = False

        if not sent:
            await self._escalate_image_captcha(
                "Failed to deliver captcha answer to OwO private DM.",
                captcha_url=captcha_url,
                content=text_to_check,
            )
            return

        self._show_desktop_notification(f"Image captcha answer sent to OwO DM: {answer}")
        remaining_timeout = max(1.0, (self._image_captcha_deadline or (time.monotonic() + timeout_sec)) - time.monotonic())
        self._arm_image_watchdog(remaining_timeout, captcha_url=captcha_url, content=text_to_check)

    def _handle_dm_verified(self):
        self._cancel_image_watchdog()
        self._image_captcha_deadline = None
        self._captcha_dm_attempts = 0
        self.bot._captcha_dm_attempts = 0
        self.bot._solving_captcha = False
        self._captcha_episode_recorded = False
        self._clear_image_dedupe()

        web_solver = getattr(self.bot, "web_solver", None)
        if web_solver and hasattr(web_solver, "mark_verification_done"):
            web_solver.mark_verification_done(str(self.bot.user.id))

        try:
            from dashboard.app import clear_captcha_challenge
            clear_captcha_challenge(str(self.bot.user.id))
        except Exception as e:
            self.bot.log("ERROR", f"Failed to clear captcha challenge: {e}")

        st = self.bot.stats
        if isinstance(st, dict):
            st['captchas_solved'] = st.get('captchas_solved', 0) + 1
            st['captchas_solved_today'] = st.get('captchas_solved_today', 0) + 1
            st['captcha_success_count'] = st.get('captcha_success_count', 0) + 1

        if callable(getattr(self.bot, "unpause", None)):
            self.bot.unpause("captcha")
        else:
            self.bot.resume("captcha")
        self.bot.throttle_until = 0.0
        self.bot.last_sent_time = 0
        self.bot.warmup_until = 0
        grinding_cog = self.bot.get_cog('Grinding') if hasattr(self.bot, 'get_cog') else None
        if grinding_cog and hasattr(grinding_cog, 'cooldowns'):
            grinding_cog.cooldowns['hunt'] = 0
            grinding_cog.cooldowns['battle'] = 0
            grinding_cog.cooldowns['owo'] = 0
        self.bot.log("SUCCESS", "Verified detected in DM. Captcha solved successfully. Resuming...")

    @commands.Cog.listener()
    async def on_message(self, message):
        if not self.enabled:
            return

        # Enforce strictly OwO Bot (408785106942164992) — never trigger on users or third-party bots
        author = getattr(message, "author", None)
        try:
            author_id = int(getattr(author, "id", 0) or 0)
        except (TypeError, ValueError):
            author_id = 0
        if author_id != self.OWO_BOT_ID:
            return

        if getattr(self.bot, "owo_user", None) is None:
            self.bot.owo_user = author

        is_dm = message.guild is None or isinstance(message.channel, discord.DMChannel)

        # ---- Branch 1: Direct Messages from OwO ----
        if is_dm:
            if getattr(message, "created_at", None) is not None:
                if (discord.utils.utcnow() - message.created_at).total_seconds() > 30:
                    return

            text_to_check = self._extract_message_text(message)
            image_urls = self._extract_image_urls(message)
            captcha_url = self._get_captcha_url(message, text_to_check)

            # 1a. Verification confirmed
            if "i have verified that you are human" in text_to_check.lower():
                self._handle_dm_verified()
                return

            # 1b. Ban alert in DM
            if self._contains_keyword(text_to_check, self.ban_keywords):
                self._cancel_image_watchdog()
                self._image_captcha_deadline = None
                self.bot.pause("captcha")
                self.bot.throttle_until = float('inf')
                self.bot.log("ALARM", "BAN DETECTED IN DM!")
                await self.play_beep()
                self._show_desktop_notification("Ban detected in DM!")
                await self._send_rich_webhook(
                    "ban",
                    title="BAN DETECTED (DM)",
                    legacy_message=f"Message:\n{text_to_check[:500]}",
                    status="Account banned — bot paused",
                    message_preview=text_to_check[:300],
                )
                return

            # 1c. Branch A in DM: Web hCaptcha link takes precedence if present
            if captcha_url:
                await self._handle_web_captcha(
                    text_to_check,
                    captcha_url,
                    source="DM",
                    log_label="LINK CAPTCHA DETECTED IN DM!",
                )
                return

            # 1d. Branch B in DM: Classic text-image captcha (handles initial prompt AND fresh retry image)
            if self._is_image_captcha_prompt(text_to_check, image_urls):
                await self._handle_image_captcha(
                    message,
                    text_to_check,
                    image_urls,
                    source="DM",
                    captcha_url=None,
                )
                return

            # 1e. Wrong verification code reply in DM without a new image
            if self._is_wrong_code_message(text_to_check):
                self._cancel_image_watchdog()
                self.bot.pause("captcha")
                self.bot.throttle_until = float('inf')
                self.bot._solving_captcha = False
                self._clear_image_dedupe()
                max_retries, timeout_sec = self._get_image_captcha_limits()
                self.bot.log(
                    "WARN",
                    f"OwO DM reported wrong verification code (attempt {self._captcha_dm_attempts}/{max_retries}).",
                )
                if self._captcha_dm_attempts >= max_retries:
                    await self._escalate_image_captcha(
                        f"Wrong code reported and retry cap reached ({self._captcha_dm_attempts}/{max_retries}).",
                        captcha_url=None,
                        content=text_to_check,
                    )
                else:
                    # Wait briefly in case OwO sends a follow-up image; otherwise escalate
                    self._arm_image_watchdog(min(timeout_sec, 10.0), captcha_url=None, content=text_to_check)
                return

            # 1f. Explicit web-verification prompt in DM without explicit URL text
            if self._is_explicit_web_prompt(text_to_check):
                await self._handle_web_captcha(
                    text_to_check,
                    "https://owobot.com/captcha",
                    source="DM",
                    log_label="LINK CAPTCHA DETECTED IN DM!",
                )
            return

        # ---- Branch 2: Guild Messages from OwO ----
        if not self._is_message_addressed_to_me(message):
            return

        content = message.content or ""
        text_to_check = self._extract_message_text(message)
        image_urls = self._extract_image_urls(message)
        captcha_url = self._get_captcha_url(message, text_to_check)

        is_image_captcha = self._is_image_captcha_prompt(text_to_check, image_urls)
        is_web_captcha = bool(captcha_url) or (
            not is_image_captcha and self._contains_keyword(text_to_check, self.captcha_keywords)
        )

        # 2a. Ban detection
        if self._contains_keyword(text_to_check, self.ban_keywords):
            self._cancel_image_watchdog()
            self._image_captcha_deadline = None
            self.bot.pause("captcha")
            self.bot.log("ALARM", "BAN DETECTED!")
            await self.play_beep()
            self._show_desktop_notification("Ban detected!")
            await self._send_rich_webhook(
                "ban",
                title="BAN DETECTED",
                legacy_message=f"Message:\n{content}",
                status="Account banned — bot paused",
                message_preview=text_to_check[:300],
            )
            return

        # 2b. Branch A: Web hCaptcha (explicit owobot.com/captcha link present)
        if captcha_url:
            warning_match = self.warning_pattern.search(text_to_check)
            label = (
                f"CAPTCHA WARNING DETECTED ({warning_match.group(1)}/{warning_match.group(2)})!"
                if warning_match
                else "CAPTCHA DETECTED!"
            )
            await self._handle_web_captcha(
                text_to_check,
                captcha_url,
                source="GUILD",
                log_label=label,
            )
            return

        # 2c. Branch B: Classic text-image captcha (attached image, no web link)
        if is_image_captcha:
            warning_match = self.warning_pattern.search(text_to_check)
            if warning_match:
                self.bot.log(
                    "ALARM",
                    f"CAPTCHA WARNING ({warning_match.group(1)}/{warning_match.group(2)}) WITH IMAGE ATTACHMENT!",
                )
            await self._handle_image_captcha(
                message,
                text_to_check,
                image_urls,
                source="GUILD",
                captcha_url=None,
            )
            return

        # 2d. Explicit web-verification prompt without inline URL
        if is_web_captcha and self._is_explicit_web_prompt(text_to_check):
            warning_match = self.warning_pattern.search(text_to_check)
            label = (
                f"CAPTCHA WARNING DETECTED ({warning_match.group(1)}/{warning_match.group(2)})!"
                if warning_match
                else "CAPTCHA DETECTED!"
            )
            await self._handle_web_captcha(
                text_to_check,
                "https://owobot.com/captcha",
                source="GUILD",
                log_label=label,
            )
            return


async def setup(bot):
    await bot.add_cog(Security(bot))
