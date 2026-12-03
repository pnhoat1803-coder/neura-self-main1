# This file is part of NeuraSelf-UwU.
# Copyright (c) 2025-Present Routo
#
# Portions adapted from owo-dusk (EchoQuill, GPL-3.0).
#
# NeuraSelf-UwU is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Per-account captcha timestamp tracking and adaptive hunt/battle slowdown."""

from __future__ import annotations

import json
import logging
import os
import threading
import time

logger = logging.getLogger(__name__)

PATH = "data/captcha_stats.json"
ACCOUNT_KEEP_SECONDS = 7 * 86400
SLOWDOWN_WINDOW_SECONDS = 72 * 3600
SLOWDOWN_STEPS = ((4, 1.75), (3, 1.5), (2, 1.25))
REPLACE_TRIES = 4
REPLACE_WAIT = 0.03


class CaptchaStats:
    def __init__(self, path=PATH, clock=time.time):
        self.path = str(path)
        self.clock = clock
        self._lock = threading.Lock()
        self._data = None

    def _load(self):
        if self._data is None:
            try:
                with open(self.path, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                if not isinstance(data, dict):
                    data = {}
            except (OSError, ValueError):
                data = {}
            accounts = data.get("accounts")
            if not isinstance(accounts, dict):
                data["accounts"] = {}
            self._data = data
        return self._data

    def _flush(self, now: float):
        data = self._data
        for account, times in list(data["accounts"].items()):
            cleaned = [t for t in times if now - float(t) <= ACCOUNT_KEEP_SECONDS]
            if cleaned:
                data["accounts"][account] = cleaned
            else:
                data["accounts"].pop(account, None)
        try:
            parent = os.path.dirname(self.path) or "."
            os.makedirs(parent, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            last_error = None
            for _ in range(REPLACE_TRIES):
                try:
                    os.replace(tmp, self.path)
                    return
                except PermissionError as err:
                    last_error = err
                    time.sleep(REPLACE_WAIT)
            if last_error is not None:
                raise last_error
        except OSError as error:
            logger.warning("captcha stats: not saved (%s)", error)

    def record_captcha(self, account_id, ts=None) -> None:
        if account_id in (None, ""):
            return
        now = float(self.clock() if ts is None else ts)
        with self._lock:
            data = self._load()
            data["accounts"].setdefault(str(account_id), []).append(now)
            self._flush(now)

    def recent_captchas(self, account_id, window=SLOWDOWN_WINDOW_SECONDS) -> int:
        if account_id in (None, ""):
            return 0
        now = float(self.clock())
        with self._lock:
            times = self._load()["accounts"].get(str(account_id), [])
            return sum(1 for t in times if now - float(t) <= window)

    def slowdown_factor(self, account_id) -> float:
        """Cooldown multiplier (>= 1.0) based on captchas in the last 72h."""
        count = self.recent_captchas(account_id)
        for at_least, factor in SLOWDOWN_STEPS:
            if count >= at_least:
                return float(factor)
        return 1.0


STATS = CaptchaStats()


async def paced_wait(bot, base_seconds: float, stats: CaptchaStats | None = None) -> float:
    """Multiply hunt/battle cooldown by this account's captcha slowdown factor (never < 1.0)."""
    tracker = stats or STATS
    try:
        user = getattr(bot, "user", None)
        uid = getattr(user, "id", None) or getattr(bot, "user_id", None)
        factor = max(1.0, float(tracker.slowdown_factor(uid))) if uid not in (None, "") else 1.0
    except Exception:
        factor = 1.0

    previous = getattr(bot, "_captcha_slowdown", 1.0)
    if factor != previous:
        try:
            bot._captcha_slowdown = factor
            if hasattr(bot, "log"):
                if factor > 1.0:
                    bot.log(
                        "STEALTH",
                        f"Slowing down hunt/battle x{factor:g} (recent captchas in last 72h).",
                    )
                else:
                    bot.log(
                        "STEALTH",
                        "Captcha slowdown cleared: hunt/battle pace back to normal.",
                    )
        except Exception:
            pass
    return max(float(base_seconds), float(base_seconds) * factor)
