# This file is part of NeuraSelf-UwU.
# Copyright (c) 2025-Present Routo
#
# Portions adapted from owo-dusk (EchoQuill, GPL-3.0).
#
# NeuraSelf-UwU is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Thread-safe bounded concurrency vote pacer."""

from __future__ import annotations

import asyncio
import random
import threading
import time
from contextlib import asynccontextmanager
from typing import Callable


class VotePacer:
    """Coordinate vote dispatch across threads/event-loops."""

    def __init__(
        self,
        stack_size: int = 10,
        stagger_min: float = 1.0,
        stagger_max: float = 3.0,
    ) -> None:
        if stack_size < 1:
            stack_size = 1
        if stagger_min < 0:
            stagger_min = 0.0
        if stagger_max < stagger_min:
            stagger_max = stagger_min

        self._stack_size = int(stack_size)
        self._stagger_min = float(stagger_min)
        self._stagger_max = float(stagger_max)

        self._lock = threading.Lock()
        self._active_count: int = 0
        self._next_stagger_ts: float = 0.0

    @property
    def active_count(self) -> int:
        with self._lock:
            return self._active_count

    @property
    def stack_size(self) -> int:
        return self._stack_size

    @asynccontextmanager
    async def slot(self, check_stopped: Callable[[], bool] | None = None):
        wait_after_claim = 0.0

        while True:
            if check_stopped and check_stopped():
                raise asyncio.CancelledError("stopped while waiting for vote slot")

            with self._lock:
                if self._active_count < self._stack_size:
                    self._active_count += 1
                    now = time.monotonic()
                    wait_after_claim = max(0.0, self._next_stagger_ts - now)
                    self._next_stagger_ts = (
                        max(now, self._next_stagger_ts)
                        + random.uniform(self._stagger_min, self._stagger_max)
                    )
                    break

            await asyncio.sleep(0.25)

        try:
            if wait_after_claim > 0:
                deadline = time.monotonic() + wait_after_claim
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    if check_stopped and check_stopped():
                        raise asyncio.CancelledError("stopped during stagger wait")
                    await asyncio.sleep(min(remaining, 0.5))

            yield
        finally:
            with self._lock:
                self._active_count = max(0, self._active_count - 1)


_global_pacer: VotePacer | None = None
_global_pacer_lock = threading.Lock()


def get_or_create_pacer(
    stack_size: int = 10,
    stagger_min: float = 1.0,
    stagger_max: float = 3.0,
) -> VotePacer:
    global _global_pacer
    with _global_pacer_lock:
        if _global_pacer is None:
            _global_pacer = VotePacer(stack_size, stagger_min, stagger_max)
        return _global_pacer


def reset_global_pacer() -> None:
    global _global_pacer
    with _global_pacer_lock:
        _global_pacer = None
