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

"""Thread-safe atomic JSON read/write helpers."""

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable

_lock = threading.RLock()


def atomic_write_json(path: str | Path, data: Any, indent: int = 4) -> None:
    """Atomically write JSON data to ``path`` using a temp file and os.replace."""
    target = Path(path)
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)

    with _lock:
        fd, tmp_path = tempfile.mkstemp(
            dir=str(parent),
            prefix=target.name + ".",
            suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=indent)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, str(target))
        except BaseException:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise


def atomic_update_json(
    path: str | Path,
    updater: Callable[[dict], dict],
    indent: int = 4,
) -> dict:
    """Safely read, transform, and atomically rewrite a JSON object file."""
    target = Path(path)
    with _lock:
        current: dict = {}
        if target.exists():
            try:
                with open(target, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    current = loaded
            except (json.JSONDecodeError, OSError):
                current = {}
        updated = updater(current)
        if not isinstance(updated, dict):
            updated = current
        atomic_write_json(target, updated, indent=indent)
        return updated
