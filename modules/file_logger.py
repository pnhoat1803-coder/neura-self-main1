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

"""Session-pinned file logger for NeuraSelf-UwU.

Creates a single startup-pinned session folder:
    Logs/<DD_MM_YYYY>/<HHMMSS>/
        run.log       (human-readable plain text, rotated at 25 MB)
        events.jsonl  (compact 1-line JSON per event, rotated at 25 MB)
        errors.jsonl  (mirror of WARN/ERROR/CRITICAL/SECURITY/ALARM events)

Even when a run crosses midnight, all logs stay in the startup-pinned folder.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import traceback
from datetime import datetime
from typing import Any

DEFAULT_LOGS_ROOT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Logs"
)
DEFAULT_MAX_BYTES = 25 * 1024 * 1024
ERROR_LEVELS = frozenset(
    {
        "WARN",
        "WARNING",
        "ERROR",
        "CRITICAL",
        "FATAL",
        "SECURITY",
        "ALARM",
        "EXCEPTION",
    }
)
NOISY_LIBRARY_WARNINGS = (
    "PyNaCl is not installed, voice will NOT be supported.",
    "INTERACTION_SUCCESS referencing an unknown interaction ID:",
)


def _is_noisy_library_warning(message: str) -> bool:
    """Return True if message matches known harmless third-party library noise."""
    if not message:
        return False
    return any(pattern in message for pattern in NOISY_LIBRARY_WARNINGS)

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_DISCORD_TOKEN_RE = re.compile(
    r"\b[MN][A-Za-z0-9_-]{23,28}\.[A-Za-z0-9_-]{6,7}\.[A-Za-z0-9_-]{27,45}\b"
)
_MFA_TOKEN_RE = re.compile(r"\bmfa\.[A-Za-z0-9_-]{20,}\b")
_WEBHOOK_URL_RE = re.compile(
    r"https?://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api(?:/v\d+)?/webhooks/\d+/[A-Za-z0-9_-]+"
)
_PROXY_CREDS_RE = re.compile(
    r"((?:https?|socks4a?|socks5h?)://[^/\s:@]+):([^/\s@]+)@"
)
_COOKIE_KV_RE = re.compile(
    r"((?:__Secure-|__Host-)[A-Za-z0-9_.-]+\s*=\s*)([^\s;,'\"\}]+)"
)
_COOKIE_JSON_RE = re.compile(
    r'("(?:__Secure-|__Host-)[^"]+"\s*:\s*")([^"]+)(")'
)
_AUTH_JSON_RE = re.compile(
    r'(?i)("authorization"\s*:\s*"(?:bearer\s+)?)([^"]+)(")'
)
_AUTH_HEADER_RE = re.compile(
    r"(?i)(\bauthorization\s*[:=]\s*(?:bearer\s+)?)([^\s,;'\"\}\]]+)"
)
_NAMED_KEY_RE = re.compile(
    r'(?i)((?:yescaptcha_api_key|captchaly_api_key|capsolver_api_key|nopecha_api_key|anticaptcha_api_key|gemini_api_key|clientKey|api[_-]?key|secret[_-]?key|session_token|captcha_key)\s*["\']?\s*[:=]\s*["\']?)([A-Za-z0-9_.-]{8,})'
)
_GOOGLE_API_KEY_RE = re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")
_CAPSOLVER_KEY_RE = re.compile(r"\bCAP-[A-Za-z0-9]{12,}\b")


def strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences and carriage returns from text."""
    if not text:
        return ""
    cleaned = _ANSI_RE.sub("", str(text))
    return cleaned.replace("\r", "").strip()


def redact_secrets(text: str) -> str:
    """Strip ANSI codes and redact tokens, cookies, webhooks, proxy credentials, and API keys."""
    cleaned = strip_ansi(text)
    if not cleaned:
        return ""
    cleaned = _DISCORD_TOKEN_RE.sub("[REDACTED_DISCORD_TOKEN]", cleaned)
    cleaned = _MFA_TOKEN_RE.sub("[REDACTED_DISCORD_TOKEN]", cleaned)
    cleaned = _WEBHOOK_URL_RE.sub("[REDACTED_WEBHOOK_URL]", cleaned)
    cleaned = _PROXY_CREDS_RE.sub(r"\1:[REDACTED]@", cleaned)
    cleaned = _COOKIE_JSON_RE.sub(r"\1[REDACTED_COOKIE]\3", cleaned)
    cleaned = _COOKIE_KV_RE.sub(r"\1[REDACTED_COOKIE]", cleaned)
    cleaned = _AUTH_JSON_RE.sub(r"\1[REDACTED_AUTH]\3", cleaned)
    cleaned = _AUTH_HEADER_RE.sub(r"\1[REDACTED_AUTH]", cleaned)
    cleaned = _NAMED_KEY_RE.sub(r"\1[REDACTED_KEY]", cleaned)
    cleaned = _GOOGLE_API_KEY_RE.sub("[REDACTED_API_KEY]", cleaned)
    cleaned = _CAPSOLVER_KEY_RE.sub("[REDACTED_API_KEY]", cleaned)
    return cleaned


def derive_category(log_type: str, message: str) -> str:
    """Infer structured log category from log_type and message prefix/content."""
    msg_low = (message or "").lower()
    if "[autovote]" in msg_low or "autovote:" in msg_low or "autovote " in msg_low:
        return "AUTOVOTE"
    if "[giveaway]" in msg_low or "giveaway:" in msg_low or "giveaway " in msg_low:
        return "GIVEAWAY"
    return str(log_type or "INFO").strip().upper() or "INFO"


class SessionFileLogger:
    """Thread-safe, startup-pinned session file logger with 25 MB rotation."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._session_dir: str | None = None
        self._initialized: bool = False
        self._disabled: bool = False
        self._max_bytes: int = DEFAULT_MAX_BYTES

    def init(
        self,
        base_dir: str | None = None,
        start_dt: datetime | None = None,
        max_bytes: int = DEFAULT_MAX_BYTES,
    ) -> str:
        """Create and pin the session directory once per process/reset."""
        with self._lock:
            self._disabled = False
            if self._initialized and self._session_dir:
                return self._session_dir

            dt = start_dt or datetime.now()
            root = os.path.abspath(base_dir) if base_dir else DEFAULT_LOGS_ROOT
            day_folder = dt.strftime("%d_%m_%Y")
            base_run_name = dt.strftime("%H%M%S")
            day_path = os.path.join(root, day_folder)

            os.makedirs(day_path, exist_ok=True)
            candidate = os.path.join(day_path, base_run_name)
            suffix = 2
            while os.path.exists(candidate):
                candidate = os.path.join(day_path, f"{base_run_name}_{suffix}")
                suffix += 1

            os.makedirs(candidate, exist_ok=True)
            self._session_dir = candidate
            self._max_bytes = max(128, int(max_bytes or DEFAULT_MAX_BYTES))
            self._initialized = True
            return candidate

    def reset(
        self,
        base_dir: str | None = None,
        start_dt: datetime | None = None,
        *,
        disable: bool = False,
        max_bytes: int = DEFAULT_MAX_BYTES,
    ) -> str | None:
        """Reset pinned session state (intended for deterministic tests)."""
        with self._lock:
            self._session_dir = None
            self._initialized = False
            self._disabled = bool(disable)
            self._max_bytes = max(128, int(max_bytes or DEFAULT_MAX_BYTES))
        if not disable and (base_dir is not None or start_dt is not None):
            return self.init(base_dir=base_dir, start_dt=start_dt, max_bytes=max_bytes)
        return None

    @property
    def session_dir(self) -> str | None:
        return self._session_dir

    @property
    def is_initialized(self) -> bool:
        return self._initialized and bool(self._session_dir)

    def _rotate_if_needed(self, filepath: str) -> None:
        if not os.path.exists(filepath):
            return
        if os.path.getsize(filepath) < self._max_bytes:
            return
        stem, ext = os.path.splitext(filepath)
        idx = 1
        while True:
            rotated = f"{stem}_{idx:03d}{ext}"
            if not os.path.exists(rotated):
                break
            idx += 1
        os.replace(filepath, rotated)

    def _append_line(self, filename: str, line: str) -> None:
        if not self._session_dir:
            return
        filepath = os.path.join(self._session_dir, filename)
        self._rotate_if_needed(filepath)
        with open(filepath, "a", encoding="utf-8") as fh:
            fh.write(line)

    def write_event(
        self,
        level: str,
        message: str,
        account: str = "System",
        category: str | None = None,
        ts: datetime | None = None,
    ) -> None:
        """Write a sanitized log event to run.log, events.jsonl, and optionally errors.jsonl."""
        try:
            if self._disabled:
                return

            if not self._initialized:
                if (
                    "unittest" in sys.modules
                    or os.environ.get("NEURA_DISABLE_AUTO_FILE_LOG") == "1"
                ):
                    return
                self.init()

            lvl = str(level or "INFO").strip().upper() or "INFO"
            cat = str(category or lvl).strip().upper() or lvl
            acct = redact_secrets(str(account or "System")) or "System"
            clean_msg = redact_secrets(str(message or ""))
            noisy = _is_noisy_library_warning(clean_msg)
            if noisy and lvl in ("WARN", "WARNING"):
                lvl = "DEBUG"

            now_dt = ts or datetime.now()
            human_ts = now_dt.strftime("%Y-%m-%d %H:%M:%S")
            iso_ts = now_dt.isoformat(timespec="milliseconds")

            run_line = f"[{human_ts}] [{lvl}] [{acct}] [{cat}] {clean_msg}\n"
            event_payload = {
                "ts": iso_ts,
                "level": lvl,
                "account": acct,
                "category": cat,
                "message": clean_msg,
            }
            json_line = (
                json.dumps(event_payload, ensure_ascii=False, separators=(",", ":"))
                + "\n"
            )

            with self._lock:
                if not self._session_dir:
                    return
                os.makedirs(self._session_dir, exist_ok=True)
                self._append_line("run.log", run_line)
                self._append_line("events.jsonl", json_line)
                if not noisy and (lvl in ERROR_LEVELS or cat in ERROR_LEVELS):
                    self._append_line("errors.jsonl", json_line)
        except Exception:
            # Disk or serialization errors must never crash the bot.
            return


class SessionLoggingHandler(logging.Handler):
    """Stdlib logging handler forwarding records into the active SessionFileLogger."""

    def __init__(self, logger_instance: SessionFileLogger) -> None:
        super().__init__()
        self._file_logger = logger_instance
        self._tls = threading.local()
        self.setFormatter(logging.Formatter("%(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        if getattr(self._tls, "in_emit", False):
            return
        self._tls.in_emit = True
        try:
            msg = self.format(record)
            lvl = record.levelname.upper()
            if lvl == "WARNING":
                lvl = "WARN"
            if _is_noisy_library_warning(msg) and lvl in ("WARN", "WARNING"):
                lvl = "DEBUG"
            rec_name = (record.name or "").lower()
            if "topgg" in rec_name or "auto_vote" in rec_name:
                cat = "AUTOVOTE"
            elif "giveaway" in rec_name:
                cat = "GIVEAWAY"
            else:
                cat = (record.name or lvl).upper()
            self._file_logger.write_event(
                level=lvl,
                message=msg,
                account=record.name or "Python",
                category=cat,
            )
        except Exception:
            pass
        finally:
            self._tls.in_emit = False


_session_logger = SessionFileLogger()
_stdlib_handler: SessionLoggingHandler | None = None
_orig_sys_excepthook = sys.excepthook
_orig_threading_excepthook = getattr(threading, "excepthook", None)
_hooks_installed = False


def _attach_stdlib_handler() -> None:
    global _stdlib_handler
    root = logging.getLogger()
    if _stdlib_handler is None:
        _stdlib_handler = SessionLoggingHandler(_session_logger)
    if _stdlib_handler not in root.handlers:
        root.addHandler(_stdlib_handler)
    if root.level == logging.NOTSET or root.level > logging.INFO:
        root.setLevel(logging.INFO)


def _detach_stdlib_handler() -> None:
    global _stdlib_handler
    if _stdlib_handler is None:
        return
    root = logging.getLogger()
    if _stdlib_handler in root.handlers:
        root.removeHandler(_stdlib_handler)


def _install_excepthooks() -> None:
    global _hooks_installed
    if _hooks_installed:
        return

    def _sys_hook(exc_type: Any, exc_value: BaseException, exc_tb: Any) -> None:
        if not issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
            tb_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
            _session_logger.write_event(
                level="CRITICAL",
                message=f"Unhandled exception: {tb_text}",
                account="System",
                category="EXCEPTION",
            )
        if _orig_sys_excepthook is not None:
            _orig_sys_excepthook(exc_type, exc_value, exc_tb)

    def _thread_hook(args: Any) -> None:
        exc_type = getattr(args, "exc_type", Exception)
        if not issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
            tb_text = "".join(
                traceback.format_exception(
                    exc_type,
                    getattr(args, "exc_value", None),
                    getattr(args, "exc_traceback", None),
                )
            )
            t_name = getattr(getattr(args, "thread", None), "name", "Thread")
            _session_logger.write_event(
                level="CRITICAL",
                message=f"Unhandled thread exception: {tb_text}",
                account=t_name,
                category="EXCEPTION",
            )
        if _orig_threading_excepthook is not None:
            _orig_threading_excepthook(args)

    sys.excepthook = _sys_hook
    if hasattr(threading, "excepthook"):
        threading.excepthook = _thread_hook
    _hooks_installed = True


def init_session_logger(
    base_dir: str | None = None,
    start_dt: datetime | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    attach_stdlib_logging: bool = True,
    install_excepthooks: bool = True,
) -> str:
    """Initialize and pin the session log folder under ``Logs/DD_MM_YYYY/HHMMSS/``."""
    session_dir = _session_logger.init(
        base_dir=base_dir,
        start_dt=start_dt,
        max_bytes=max_bytes,
    )
    if attach_stdlib_logging:
        _attach_stdlib_handler()
    if install_excepthooks:
        _install_excepthooks()
    return session_dir


def get_session_log_dir() -> str | None:
    """Return the active startup-pinned session log directory, or None."""
    return _session_logger.session_dir


def is_session_logger_initialized() -> bool:
    """Return True when the session logger has a pinned directory."""
    return _session_logger.is_initialized


def reset_session_logger(
    base_dir: str | None = None,
    start_dt: datetime | None = None,
    *,
    disable: bool = False,
    max_bytes: int = DEFAULT_MAX_BYTES,
    attach_stdlib_logging: bool = False,
    install_excepthooks: bool = False,
) -> str | None:
    """Reset the global session logger state (for unit tests)."""
    _detach_stdlib_handler()
    session_dir = _session_logger.reset(
        base_dir=base_dir,
        start_dt=start_dt,
        disable=disable,
        max_bytes=max_bytes,
    )
    if session_dir and attach_stdlib_logging:
        _attach_stdlib_handler()
    if session_dir and install_excepthooks:
        _install_excepthooks()
    return session_dir


def write_log_event(
    level: str,
    message: str,
    account: str = "System",
    category: str | None = None,
    ts: datetime | None = None,
) -> None:
    """Write a log event into the active session log directory."""
    _session_logger.write_event(
        level=level,
        message=message,
        account=account,
        category=category,
        ts=ts,
    )
