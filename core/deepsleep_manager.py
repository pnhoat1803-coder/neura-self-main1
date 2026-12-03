# This file is part of NeuraSelf-UwU.
# Copyright (c) 2025-Present Routo
#
# Portions adapted from owo-dusk (EchoQuill, GPL-3.0).
#
# NeuraSelf-UwU is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Synchronised DeepSleep: fleet-wide pause/wake without disconnecting gateway sessions."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import random
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)

STATE_SCHEMA = 1
STATE_PATH = Path(__file__).resolve().parent.parent / "data" / "deepsleep_state.json"

AWAKE = "awake"
SLEEPING = "sleeping"

STEP_SECONDS = 1.0
POLL_SECONDS = 1.0
WRITE_TRIES = 5
WRITE_WAIT = 0.05

DEFAULT_RUN_MINUTES = (80.0, 100.0)
DEFAULT_SLEEP_MINUTES = (120.0, 300.0)
DEFAULT_JITTER_SECONDS = (5.0, 45.0)


def _pair(value, default):
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        low = high = float(value)
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        try:
            low, high = float(value[0]), float(value[1])
        except (TypeError, ValueError):
            return default
    else:
        return default
    if not (math.isfinite(low) and math.isfinite(high)) or low < 0 or high < 0:
        return default
    return (low, high) if low <= high else (high, low)


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if math.isfinite(parsed) else None


def _whole(value, default=0):
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, sort_keys=True)
    last_error = None
    for _ in range(WRITE_TRIES):
        try:
            os.replace(tmp, path)
            return
        except PermissionError as error:
            last_error = error
            time.sleep(WRITE_WAIT)
    raise last_error if last_error is not None else OSError(f"could not replace {path}")


def _account_index(client=None) -> int:
    return _whole(getattr(client, "account_index", 0), 0)


def captcha_in_progress(client) -> bool:
    """True while account is solving or waiting on a captcha; DeepSleep lets it finish."""
    if client is None:
        return False
    try:
        is_paused_by = getattr(client, "is_paused_by", None)
        if callable(is_paused_by) and is_paused_by("captcha"):
            return True
        if getattr(client, "_solving_captcha", False):
            return True
        return False
    except Exception:
        return False


def _cfg_get(settings, attr: str, snake: str, default=None):
    if settings is None:
        return default
    if isinstance(settings, dict):
        if snake in settings:
            return settings[snake]
        return settings.get(attr, default)
    if hasattr(settings, snake):
        return getattr(settings, snake)
    return getattr(settings, attr, default)


class DeepSleepManager:
    """Shared fleet sleep/wake schedule."""

    def __init__(
        self,
        settings=None,
        path=STATE_PATH,
        step=STEP_SECONDS,
        poll=POLL_SECONDS,
        clock=time.time,
        rng=None,
    ):
        self._path = Path(path)
        self._step = max(0.02, float(step))
        self._poll = max(0.02, float(poll))
        self._clock = clock
        self._rng = rng if rng is not None else random.Random()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._enabled = False
        self._mode = AWAKE
        self._next_sleep_time = None
        self._wake_up_time = None
        self._cycle = 0
        self._jitter: dict[int, float] = {}
        self._resume_at = None
        self._run_seconds = (DEFAULT_RUN_MINUTES[0] * 60.0, DEFAULT_RUN_MINUTES[1] * 60.0)
        self._sleep_seconds = (DEFAULT_SLEEP_MINUTES[0] * 60.0, DEFAULT_SLEEP_MINUTES[1] * 60.0)
        self._jitter_seconds = DEFAULT_JITTER_SECONDS
        self.configure(settings)

    def configure(self, settings) -> None:
        enabled = bool(_cfg_get(settings, "enabled", "enabled", False)) if settings is not None else False
        run = _pair(_cfg_get(settings, "runDurationMinutes", "run_duration_minutes", None), DEFAULT_RUN_MINUTES)
        nap = _pair(_cfg_get(settings, "sleepDurationMinutes", "sleep_duration_minutes", None), DEFAULT_SLEEP_MINUTES)
        jitter = _pair(_cfg_get(settings, "wakeUpJitterSeconds", "wake_up_jitter_seconds", None), DEFAULT_JITTER_SECONDS)
        with self._lock:
            self._enabled = enabled
            self._run_seconds = (run[0] * 60.0, run[1] * 60.0)
            self._sleep_seconds = (nap[0] * 60.0, nap[1] * 60.0)
            self._jitter_seconds = jitter

    def start(self, settings=None):
        if settings is not None:
            self.configure(settings)
        with self._lock:
            enabled = self._enabled
            running = self._thread is not None and self._thread.is_alive()
        if not enabled:
            return None
        if running:
            return self._thread
        self.restore()
        with self._lock:
            state = self._state_locked()
        self._persist(state)
        self._stop.clear()
        thread = threading.Thread(target=self._run, name="deepsleep-timer", daemon=True)
        with self._lock:
            self._thread = thread
        thread.start()
        return thread

    def stop(self, timeout=2.0):
        self._stop.set()
        with self._lock:
            thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout)
        with self._lock:
            self._thread = None

    def restore(self):
        with self._lock:
            if not self._enabled:
                return None
        data = _read_json(self._path)
        now = self._clock()
        with self._lock:
            self._jitter.clear()
            self._resume_at = None
            if data is None or data.get("schema") != STATE_SCHEMA:
                self._mode = AWAKE
                self._wake_up_time = None
                self._plan_next_sleep_locked(now)
                return "fresh"
            mode = data.get("mode")
            next_sleep = _number(data.get("next_sleep_time"))
            wake_up = _number(data.get("wake_up_time"))
            self._cycle = max(0, _whole(data.get("cycle"), 0))
            if mode == SLEEPING and wake_up is not None and wake_up > now:
                self._mode = SLEEPING
                self._wake_up_time = wake_up
                self._next_sleep_time = next_sleep if next_sleep is not None else now
                return "resumed"
            if next_sleep is not None and next_sleep > now:
                self._mode = AWAKE
                self._next_sleep_time = next_sleep
                self._wake_up_time = wake_up if wake_up is not None and wake_up <= now else None
                return "kept"
            self._mode = AWAKE
            self._wake_up_time = None
            self._plan_next_sleep_locked(now)
            return "fresh"

    def _run(self):
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as error:
                logger.warning("DeepSleep timer error (%s: %s)", type(error).__name__, error)
            self._stop.wait(self._step)

    def tick(self):
        now = self._clock()
        event = None
        with self._lock:
            if not self._enabled:
                return
            if self._mode == SLEEPING:
                if self._wake_up_time is not None and now >= self._wake_up_time:
                    self._mode = AWAKE
                    self._wake_up_time = now
                    self._resume_at = now + self._jitter_seconds[1]
                    self._plan_next_sleep_locked(now)
                    event = ("wake", self._state_locked())
            elif self._next_sleep_time is None:
                self._plan_next_sleep_locked(now)
                event = ("plan", self._state_locked())
            elif now >= self._next_sleep_time:
                self._mode = SLEEPING
                self._wake_up_time = now + self._roll(self._sleep_seconds)
                self._jitter.clear()
                self._cycle += 1
                self._resume_at = None
                event = ("sleep", self._state_locked())
            elif self._resume_at is not None and now >= self._resume_at:
                self._resume_at = None
                event = ("resume", self._state_locked())
        if event is not None:
            self._persist(event[1])

    def _roll(self, span):
        low, high = span
        if high <= 0:
            return 0.0
        if high <= low:
            return max(0.0, low)
        return self._rng.uniform(low, high)

    def _plan_next_sleep_locked(self, now):
        self._next_sleep_time = now + self._roll(self._run_seconds)

    def _state_locked(self):
        return {
            "schema": STATE_SCHEMA,
            "mode": self._mode,
            "next_sleep_time": round(self._next_sleep_time, 3) if self._next_sleep_time is not None else None,
            "wake_up_time": round(self._wake_up_time, 3) if self._wake_up_time is not None else None,
            "cycle": self._cycle,
            "updated_at": round(self._clock(), 3),
        }

    def _persist(self, state):
        try:
            _write_json(self._path, state)
        except OSError as error:
            logger.warning("DeepSleep state file not written (%s: %s)", type(error).__name__, error)

    def enabled(self) -> bool:
        with self._lock:
            return self._enabled

    def sleeping(self) -> bool:
        with self._lock:
            return self._enabled and self._mode == SLEEPING

    def cycle(self) -> int:
        with self._lock:
            return self._cycle

    def wake_delay(self, account_index=0) -> float:
        key = _whole(account_index, 0)
        with self._lock:
            if key not in self._jitter:
                self._jitter[key] = self._roll(self._jitter_seconds)
            return self._jitter[key]

    def release_time(self, account_index=0):
        with self._lock:
            if not self._enabled:
                return None
            if self._mode == SLEEPING:
                return self._wake_up_time
            if self._wake_up_time is None:
                return None
            key = _whole(account_index, 0)
            if key not in self._jitter:
                self._jitter[key] = self._roll(self._jitter_seconds)
            return self._wake_up_time + self._jitter[key]

    def holding(self, client=None) -> bool:
        if client is not None and captcha_in_progress(client):
            return False
        release = self.release_time(_account_index(client))
        if release is None:
            return False
        return self._clock() < release

    async def wait_until_awake(self, account_index=0, captcha_active=None) -> None:
        while True:
            if callable(captcha_active) and captcha_active():
                return
            release = self.release_time(account_index)
            if release is None:
                return
            remaining = release - self._clock()
            if remaining <= 0:
                return
            await asyncio.sleep(min(self._poll, remaining))


manager = DeepSleepManager()


def start(settings=None):
    return manager.start(settings)


def stop(timeout=2.0):
    manager.stop(timeout=timeout)


def enabled() -> bool:
    return manager.enabled()


def sleeping() -> bool:
    return manager.sleeping()


def holding(client=None) -> bool:
    return manager.holding(client)


async def wait_until_awake(account_index=0, captcha_active=None) -> None:
    await manager.wait_until_awake(account_index, captcha_active=captcha_active)
