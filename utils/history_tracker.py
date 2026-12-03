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

import asyncio
import json
import os
import threading
import time
import sqlite3
from datetime import datetime
import calendar

HISTORY_FILE = 'data/neura_history.db'
LEGACY_HISTORY_FILE = 'data/history.json'

_db_lock = threading.Lock()
_wal_initialized_paths: set[str] = set()


def get_db(db_path=None):
    target = db_path or HISTORY_FILE
    norm_target = os.path.abspath(target)
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(target, timeout=10.0, check_same_thread=False)
    if norm_target not in _wal_initialized_paths:
        conn.execute('pragma journal_mode=wal')
        _wal_initialized_paths.add(norm_target)
    return conn


def _ensure_column(c, table: str, column: str, column_def: str) -> None:
    cols = {row[1] for row in c.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_def}")


def init_db(db_path=None):
    with _db_lock:
        conn = get_db(db_path)
        try:
            c = conn.cursor()
            c.execute('''
                CREATE TABLE IF NOT EXISTS sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    date TEXT,
                    start_time TEXT,
                    end_time TEXT,
                    hunts INTEGER DEFAULT 0,
                    battles INTEGER DEFAULT 0,
                    commands INTEGER DEFAULT 0,
                    captchas INTEGER DEFAULT 0,
                    user_id TEXT NOT NULL DEFAULT ''
                )
            ''')
            c.execute('''
                CREATE TABLE IF NOT EXISTS cash_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT,
                    amount INTEGER,
                    user_id TEXT NOT NULL DEFAULT ''
                )
            ''')
            c.execute('''
                CREATE TABLE IF NOT EXISTS command_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT,
                    log_type TEXT,
                    message TEXT
                )
            ''')
            c.execute('''
                CREATE TABLE IF NOT EXISTS topgg_votes (
                    user_id TEXT PRIMARY KEY,
                    session_token TEXT,
                    cookies_json TEXT,
                    session_expires_at REAL DEFAULT 0,
                    last_vote_at REAL DEFAULT 0,
                    next_vote_at REAL DEFAULT 0,
                    total_votes INTEGER DEFAULT 0
                )
            ''')
            c.execute('''
                CREATE TABLE IF NOT EXISTS joined_giveaways (
                    user_id TEXT NOT NULL,
                    message_id TEXT NOT NULL,
                    joined_at REAL NOT NULL,
                    PRIMARY KEY (user_id, message_id)
                )
            ''')
            _ensure_column(c, 'sessions', 'user_id', "TEXT NOT NULL DEFAULT ''")
            _ensure_column(c, 'cash_history', 'user_id', "TEXT NOT NULL DEFAULT ''")
            conn.commit()
        finally:
            conn.close()


def migrate_legacy_json():
    if not os.path.exists(LEGACY_HISTORY_FILE):
        return

    try:
        with open(LEGACY_HISTORY_FILE, 'r') as f:
            data = json.load(f)

        with _db_lock:
            conn = get_db()
            try:
                c = conn.cursor()
                c.execute('SELECT COUNT(*) FROM sessions')
                if c.fetchone()[0] > 0:
                    return

                for sess in data.get('sessions', []):
                    st = sess.get('stats', {})
                    c.execute('''
                        INSERT INTO sessions (date, start_time, end_time, hunts, battles, commands, captchas, user_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ''', (
                        sess.get('date', datetime.now().strftime("%Y-%m-%d")),
                        sess.get('start_time', datetime.now().strftime("%H:%M:%S")),
                        sess.get('end_time'),
                        st.get('hunts', 0),
                        st.get('battles', 0),
                        st.get('commands', 0),
                        st.get('captchas', 0),
                        str(sess.get('user_id', '') or ''),
                    ))

                for cash in data.get('cash_history', []):
                    c.execute(
                        'INSERT INTO cash_history (timestamp, amount, user_id) VALUES (?, ?, ?)',
                        (cash.get('timestamp'), cash.get('amount', 0), str(cash.get('user_id', '') or '')),
                    )

                conn.commit()
            finally:
                conn.close()

        os.rename(LEGACY_HISTORY_FILE, LEGACY_HISTORY_FILE + '.bak')
        print("Successfully migrated legacy history.json to SQLite")
    except Exception as e:
        print(f"Failed to migrate legacy history: {e}")


init_db()
migrate_legacy_json()


def load_history():
    return {}


def start_session(history_data=None, user_id: str = "", db_path=None):
    uid = str(user_id or "")
    with _db_lock:
        conn = get_db(db_path)
        try:
            c = conn.cursor()
            date_str = datetime.now().strftime("%Y-%m-%d")
            time_str = datetime.now().strftime("%H:%M:%S")

            c.execute(
                'UPDATE sessions SET end_time = ? WHERE end_time IS NULL AND user_id = ?',
                (time_str, uid),
            )
            c.execute(
                'INSERT INTO sessions (date, start_time, user_id) VALUES (?, ?, ?)',
                (date_str, time_str, uid),
            )
            session_id = c.lastrowid
            conn.commit()
        finally:
            conn.close()

    return {
        "id": session_id,
        "date": date_str,
        "start_time": time_str,
        "user_id": uid,
        "stats": {"hunts": 0, "battles": 0, "commands": 0, "captchas": 0},
    }


def end_session(history_data=None, user_id=None, db_path=None):
    with _db_lock:
        conn = get_db(db_path)
        try:
            c = conn.cursor()
            time_str = datetime.now().strftime("%H:%M:%S")
            if user_id is not None:
                c.execute(
                    'UPDATE sessions SET end_time = ? WHERE end_time IS NULL AND user_id = ?',
                    (time_str, str(user_id)),
                )
            else:
                c.execute('UPDATE sessions SET end_time = ? WHERE end_time IS NULL', (time_str,))
            conn.commit()
        finally:
            conn.close()


def _ensure_active_session(c, user_id: str = ""):
    uid = str(user_id or "")
    date_str = datetime.now().strftime("%Y-%m-%d")
    c.execute(
        'SELECT id FROM sessions WHERE end_time IS NULL AND user_id = ? ORDER BY id DESC LIMIT 1',
        (uid,),
    )
    row = c.fetchone()
    if not row:
        time_str = datetime.now().strftime("%H:%M:%S")
        c.execute(
            'INSERT INTO sessions (date, start_time, user_id) VALUES (?, ?, ?)',
            (date_str, time_str, uid),
        )
        return c.lastrowid
    return row[0]


def track_command(history_data=None, cmd_type=None, user_id: str = "", db_path=None):
    if not cmd_type:
        return
    uid = str(user_id or "")
    with _db_lock:
        conn = get_db(db_path)
        try:
            c = conn.cursor()
            sess_id = _ensure_active_session(c, user_id=uid)

            c.execute('UPDATE sessions SET commands = commands + 1 WHERE id = ?', (sess_id,))

            if cmd_type == 'hunt':
                c.execute('UPDATE sessions SET hunts = hunts + 1 WHERE id = ?', (sess_id,))
            elif cmd_type == 'battle':
                c.execute('UPDATE sessions SET battles = battles + 1 WHERE id = ?', (sess_id,))
            elif cmd_type == 'captcha':
                c.execute('UPDATE sessions SET captchas = captchas + 1 WHERE id = ?', (sess_id,))

            conn.commit()
        finally:
            conn.close()


def track_cash(history_data=None, amount=0, user_id: str = "", db_path=None):
    uid = str(user_id or "")
    with _db_lock:
        conn = get_db(db_path)
        try:
            c = conn.cursor()
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            c.execute(
                'INSERT INTO cash_history (timestamp, amount, user_id) VALUES (?, ?, ?)',
                (timestamp, amount, uid),
            )

            c.execute('SELECT COUNT(*) FROM cash_history WHERE user_id = ?', (uid,))
            count = c.fetchone()[0]
            if count > 100:
                c.execute(
                    '''DELETE FROM cash_history WHERE user_id = ? AND id NOT IN (
                        SELECT id FROM cash_history WHERE user_id = ? ORDER BY id DESC LIMIT 100
                    )''',
                    (uid, uid),
                )

            conn.commit()
        finally:
            conn.close()


def get_session_stats(history_data=None, user_id=None, db_path=None):
    conn = get_db(db_path)
    try:
        c = conn.cursor()
        if user_id:
            c.execute(
                'SELECT hunts, battles, commands, captchas FROM sessions WHERE user_id = ? ORDER BY id DESC LIMIT 1',
                (str(user_id),),
            )
        else:
            c.execute('SELECT hunts, battles, commands, captchas FROM sessions ORDER BY id DESC LIMIT 1')
        row = c.fetchone()
    finally:
        conn.close()

    if row:
        return {"hunts": row[0], "battles": row[1], "commands": row[2], "captchas": row[3]}
    return {"hunts": 0, "battles": 0, "commands": 0, "captchas": 0}


def get_all_time_stats(history_data=None, user_id=None, db_path=None):
    conn = get_db(db_path)
    try:
        c = conn.cursor()
        if user_id:
            c.execute(
                'SELECT SUM(hunts), SUM(battles), SUM(commands), SUM(captchas), COUNT(id) FROM sessions WHERE user_id = ?',
                (str(user_id),),
            )
        else:
            c.execute('SELECT SUM(hunts), SUM(battles), SUM(commands), SUM(captchas), COUNT(id) FROM sessions')
        row = c.fetchone()
    finally:
        conn.close()

    if row and row[4] > 0:
        return {
            "all_time_hunts": row[0] or 0,
            "all_time_battles": row[1] or 0,
            "all_time_commands": row[2] or 0,
            "all_time_captchas": row[3] or 0,
            "total_sessions": row[4],
        }
    return {
        "all_time_hunts": 0,
        "all_time_battles": 0,
        "all_time_commands": 0,
        "all_time_captchas": 0,
        "total_sessions": 0,
    }


def get_analytics_data(start_date=None, end_date=None, user_id=None, db_path=None):
    conn = get_db(db_path)
    try:
        c = conn.cursor()

        query = 'SELECT id, date, start_time, end_time, hunts, battles, commands, captchas FROM sessions'
        clauses = []
        params = []

        if user_id:
            clauses.append('user_id = ?')
            params.append(str(user_id))
        if start_date and end_date:
            clauses.append('date >= ? AND date <= ?')
            params.extend([start_date, end_date])
        elif start_date:
            clauses.append('date >= ?')
            params.append(start_date)

        if clauses:
            query += ' WHERE ' + ' AND '.join(clauses)

        query += ' ORDER BY id ASC'

        c.execute(query, params)
        sessions = []
        for row in c.fetchall():
            sess_id, date_str, start_str, end_str, hunts, battles, commands, captchas = row
            start_unix = None
            if date_str and start_str:
                try:
                    dt_str = f"{date_str} {start_str}"
                    dt = datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S")
                    start_unix = int(calendar.timegm(dt.timetuple()))
                except Exception:
                    start_unix = None
            end_unix = None
            if date_str and end_str:
                try:
                    dt_str = f"{date_str} {end_str}"
                    dt = datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S")
                    end_unix = int(calendar.timegm(dt.timetuple()))
                except Exception:
                    end_unix = None
            sessions.append({
                "id": sess_id,
                "date": date_str,
                "start_time": start_unix,
                "end_time": end_unix,
                "stats": {
                    "hunts": hunts,
                    "battles": battles,
                    "commands": commands,
                    "captchas": captchas,
                },
            })

        cash_history = []
        if user_id:
            c.execute(
                'SELECT timestamp, amount FROM cash_history WHERE user_id = ? ORDER BY id ASC',
                (str(user_id),),
            )
        else:
            c.execute('SELECT timestamp, amount FROM cash_history ORDER BY id ASC')
        for row in c.fetchall():
            cash_history.append({"timestamp": row[0], "amount": row[1]})

        totals = get_all_time_stats(user_id=user_id, db_path=db_path)
    finally:
        conn.close()

    return {
        "sessions": sessions,
        "cash_history": cash_history,
        "totals": totals,
    }


# ---- Top.gg vote & giveaway persistence helpers (Phase 2 / Phase 3) ----


def get_topgg_vote(user_id: str, db_path=None) -> dict | None:
    """Return the ``topgg_votes`` row for ``user_id``, or None."""
    uid = str(user_id)
    conn = get_db(db_path)
    try:
        c = conn.cursor()
        c.execute(
            '''SELECT session_token, cookies_json, session_expires_at,
                      last_vote_at, next_vote_at, total_votes
               FROM topgg_votes WHERE user_id = ?''',
            (uid,),
        )
        row = c.fetchone()
    finally:
        conn.close()

    if not row:
        return None
    return {
        "user_id": uid,
        "session_token": row[0],
        "cookies_json": row[1],
        "session_expires_at": float(row[2] or 0),
        "last_vote_at": float(row[3] or 0),
        "next_vote_at": float(row[4] or 0),
        "total_votes": int(row[5] or 0),
        "vote_count": int(row[5] or 0),
    }


def upsert_topgg_session(
    user_id: str,
    session_token: str,
    cookies_json: str,
    session_expires_at: float,
    db_path=None,
) -> None:
    """Create or update Top.gg session credentials for ``user_id``."""
    uid = str(user_id)
    with _db_lock:
        conn = get_db(db_path)
        try:
            c = conn.cursor()
            c.execute(
                '''INSERT INTO topgg_votes (user_id, session_token, cookies_json, session_expires_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET
                       session_token = excluded.session_token,
                       cookies_json = excluded.cookies_json,
                       session_expires_at = excluded.session_expires_at''',
                (uid, session_token, cookies_json, float(session_expires_at)),
            )
            conn.commit()
        finally:
            conn.close()


def record_topgg_vote(
    user_id: str,
    last_vote_at: float,
    next_vote_at: float,
    total_votes: int,
    db_path=None,
) -> None:
    """Record a completed vote or synced cooldown for ``user_id``."""
    uid = str(user_id)
    with _db_lock:
        conn = get_db(db_path)
        try:
            c = conn.cursor()
            c.execute(
                '''INSERT INTO topgg_votes (user_id, last_vote_at, next_vote_at, total_votes)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET
                       last_vote_at = CASE
                           WHEN excluded.last_vote_at > 0 THEN excluded.last_vote_at
                           ELSE topgg_votes.last_vote_at
                       END,
                       next_vote_at = excluded.next_vote_at,
                       total_votes = excluded.total_votes''',
                (uid, float(last_vote_at), float(next_vote_at), int(total_votes)),
            )
            conn.commit()
        finally:
            conn.close()


def has_joined_giveaway(user_id: str, message_id: str, db_path=None) -> bool:
    """Return True if ``user_id`` already recorded joining ``message_id``."""
    conn = get_db(db_path)
    try:
        c = conn.cursor()
        c.execute(
            'SELECT 1 FROM joined_giveaways WHERE user_id = ? AND message_id = ? LIMIT 1',
            (str(user_id), str(message_id)),
        )
        return c.fetchone() is not None
    finally:
        conn.close()


def record_joined_giveaway(
    user_id: str,
    message_id: str,
    joined_at: float | None = None,
    db_path=None,
) -> bool:
    """Record a joined giveaway for ``user_id``; returns False if already present."""
    ts = float(joined_at if joined_at is not None else time.time())
    with _db_lock:
        conn = get_db(db_path)
        try:
            c = conn.cursor()
            c.execute(
                '''INSERT OR IGNORE INTO joined_giveaways (user_id, message_id, joined_at)
                   VALUES (?, ?, ?)''',
                (str(user_id), str(message_id), ts),
            )
            inserted = c.rowcount > 0
            conn.commit()
            return inserted
        finally:
            conn.close()


def list_joined_giveaways(user_id: str, limit: int = 100, db_path=None) -> list[str]:
    """Return recently joined giveaway message IDs for ``user_id``."""
    conn = get_db(db_path)
    try:
        c = conn.cursor()
        c.execute(
            'SELECT message_id FROM joined_giveaways WHERE user_id = ? ORDER BY joined_at DESC LIMIT ?',
            (str(user_id), int(limit)),
        )
        return [row[0] for row in c.fetchall()]
    finally:
        conn.close()


# ---- Non-blocking async wrappers (offload sqlite3 to worker thread) ----


async def async_track_command(history_data=None, cmd_type=None, user_id: str = "", db_path=None) -> None:
    await asyncio.to_thread(track_command, history_data, cmd_type, user_id, db_path)


async def async_track_cash(history_data=None, amount=0, user_id: str = "", db_path=None) -> None:
    await asyncio.to_thread(track_cash, history_data, amount, user_id, db_path)


async def async_get_topgg_vote(user_id: str, db_path=None) -> dict | None:
    return await asyncio.to_thread(get_topgg_vote, user_id, db_path)


async def async_upsert_topgg_session(
    user_id: str,
    session_token: str,
    cookies_json: str,
    session_expires_at: float,
    db_path=None,
) -> None:
    await asyncio.to_thread(
        upsert_topgg_session, user_id, session_token, cookies_json, session_expires_at, db_path
    )


async def async_record_topgg_vote(
    user_id: str,
    last_vote_at: float,
    next_vote_at: float,
    total_votes: int,
    db_path=None,
) -> None:
    await asyncio.to_thread(
        record_topgg_vote, user_id, last_vote_at, next_vote_at, total_votes, db_path
    )


async def async_has_joined_giveaway(user_id: str, message_id: str, db_path=None) -> bool:
    return await asyncio.to_thread(has_joined_giveaway, user_id, message_id, db_path)


async def async_record_joined_giveaway(
    user_id: str,
    message_id: str,
    joined_at: float | None = None,
    db_path=None,
) -> bool:
    return await asyncio.to_thread(record_joined_giveaway, user_id, message_id, joined_at, db_path)
