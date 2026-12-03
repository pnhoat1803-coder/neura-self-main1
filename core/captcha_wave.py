# This file is part of NeuraSelf-UwU.
# Copyright (c) 2025-Present Routo
#
# Portions adapted from owo-dusk (EchoQuill, GPL-3.0).
#
# NeuraSelf-UwU is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Process-wide captcha wave shield.

When at least ``WAVE_ACCOUNTS`` distinct accounts hit a captcha within
``WAVE_WINDOW_SECONDS``, eligible sibling accounts are paused (``wave_hold``)
for a randomized ``HOLD_SECONDS`` duration and released staggered over
``RESUME_SPREAD_SECONDS``.
"""

from __future__ import annotations

import logging
import random
import threading
import time

logger = logging.getLogger(__name__)

WAVE_ACCOUNTS = 3
WAVE_WINDOW_SECONDS = 5 * 60.0
HOLD_SECONDS = (20 * 60.0, 40 * 60.0)
RESUME_SPREAD_SECONDS = 10 * 60.0


def _default_clients():
    import core.state as state

    return list(getattr(state, "bot_instances", []) or [])


def _default_deepsleep_holding(client) -> bool:
    try:
        from core import deepsleep_manager as deepsleep

        return deepsleep.holding(client)
    except Exception:
        return False


def _bot_uid(bot) -> str:
    user = getattr(bot, "user", None)
    if user and getattr(user, "id", None):
        return str(user.id)
    raw = getattr(bot, "user_id", None)
    return str(raw) if raw not in (None, "") else ""


class WaveShield:
    def __init__(
        self,
        clients_fn=None,
        clock=time.monotonic,
        wall_clock=time.time,
        rng=None,
        timer=threading.Timer,
        log=None,
        deepsleep_holding_fn=None,
    ):
        self.clients_fn = clients_fn or _default_clients
        self.clock = clock
        self.wall_clock = wall_clock
        self.rng = rng if rng is not None else random.Random()
        self.timer = timer
        self._log_fn = log
        self._deepsleep_holding = deepsleep_holding_fn or _default_deepsleep_holding
        self._lock = threading.Lock()
        self._recent: list[tuple[float, str]] = []
        self.hold_until = 0.0
        self._wave_seq = 0
        self._wave_remaining: dict[int, int] = {}

    def _emit_log(self, text: str) -> None:
        if self._log_fn is not None:
            self._log_fn(text)
        else:
            logger.warning("%s", text)

    def _snapshot_clients(self):
        raw = self.clients_fn()
        if isinstance(raw, dict):
            return list(raw.values())
        return list(raw or [])

    def note_captcha(self, account_id) -> bool:
        """Record a captcha for ``account_id``; return True if this triggered a wave hold."""
        if account_id in (None, ""):
            return False
        acct_key = str(account_id)
        now = float(self.clock())
        wall_now = float(self.wall_clock())

        with self._lock:
            self._recent = [
                (t, a) for t, a in self._recent if now - t <= WAVE_WINDOW_SECONDS
            ]
            self._recent.append((now, acct_key))
            hit = {a for _, a in self._recent}
            if len(hit) < WAVE_ACCOUNTS or now < self.hold_until:
                return False

        clients = self._snapshot_clients()
        targets = []
        for client in clients:
            if not getattr(client, "active", True):
                continue
            uid = _bot_uid(client)
            if uid and uid in hit:
                continue
            is_paused_by = getattr(client, "is_paused_by", None)
            if callable(is_paused_by) and (
                is_paused_by("captcha")
                or is_paused_by("manual")
                or is_paused_by("stopped")
                or is_paused_by("wave_hold")
            ):
                continue
            if getattr(client, "paused", False) or self._deepsleep_holding(client):
                continue
            targets.append(client)

        if not targets:
            return False

        with self._lock:
            if now < self.hold_until:
                return False
            hold = self.rng.uniform(*HOLD_SECONDS)
            self.hold_until = now + hold
            self._wave_seq += 1
            wave_id = self._wave_seq
            self._wave_remaining[wave_id] = len(targets)
            scheduled = []
            for client in targets:
                delay = hold + self.rng.uniform(0.0, RESUME_SPREAD_SECONDS)
                if callable(getattr(client, "pause", None)):
                    client.pause("wave_hold")
                client.wave_hold_until = wall_now + delay
                scheduled.append((client, delay))

        self._emit_log(
            f"Captcha wave started: {len(hit)} accounts hit captcha within "
            f"{WAVE_WINDOW_SECONDS / 60:.0f}m — holding {len(scheduled)} sibling accounts "
            f"for ~{hold / 60:.0f}m (staggered resume over {RESUME_SPREAD_SECONDS / 60:.0f}m)."
        )

        for client, delay in scheduled:
            release_timer = self.timer(
                delay, self._release, args=(client, wave_id)
            )
            release_timer.daemon = True
            release_timer.start()

        return True

    def _release(self, client, wave_id: int) -> None:
        def _do_resume():
            if callable(getattr(client, "resume", None)):
                client.resume("wave_hold")
            client.wave_hold_until = None
            try:
                client.last_activity_time = float(self.wall_clock())
            except Exception:
                pass

        loop = getattr(client, "loop", None)
        if loop is not None and getattr(loop, "is_running", lambda: False)():
            try:
                loop.call_soon_threadsafe(_do_resume)
            except Exception:
                _do_resume()
        else:
            _do_resume()

        ended = False
        with self._lock:
            if wave_id in self._wave_remaining:
                self._wave_remaining[wave_id] -= 1
                if self._wave_remaining[wave_id] <= 0:
                    self._wave_remaining.pop(wave_id, None)
                    ended = True
        if ended:
            self._emit_log("Captcha wave ended: all held accounts released.")


SHIELD = WaveShield()


def note_captcha(account_id) -> bool:
    try:
        return SHIELD.note_captcha(account_id)
    except Exception as error:
        logger.warning("captcha wave: %s", error)
        return False
