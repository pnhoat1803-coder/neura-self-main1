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
import time
import json
import os
import re
import datetime
from collections import deque
import utils.history_tracker as ht
from utils.atomic_io import atomic_write_json

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(BASE_DIR, 'config')
DATA_DIR = os.path.join(BASE_DIR, 'data')

from core.defaults import get_log_misc

LOG_MISC_PATH = os.path.join(CONFIG_DIR, 'logmisc.json')
log_config = get_log_misc(CONFIG_DIR)

bot_instances = []
bot_paused = False
active_session_start = time.time()
stats = {
    'uptime_start': time.time()
}

checking_gems = {}
missing_gems_cache = {}
STATS_FILE = os.path.join(DATA_DIR, 'stats.json')

account_stats = {}

def get_empty_stats():
    return {
        'uptime_start': time.time(),
        'last_reset_date': datetime.datetime.now().strftime("%Y-%m-%d"),
        'start_cash': 0,
        'current_cash': 0,
        'cash': 0,
        'balance': 0,
        'cash_synced': False,
        'last_cash_update': 0,
        'cowoncy_history': [],
        'gems_used': 0,
        'captchas_solved': 0,
        'bans_detected': 0,
        'warnings_detected': 0,
        'hunt_count': 0,
        'battle_count': 0,
        'owo_count': 0,
        'last_captcha_msg': '',
        'current_captcha': None,
        'captchas_solved_today': 0,
        'captcha_success_count': 0,
        'pending_commands': [],
        'last_cooldown': {},
        'total_cmd_count': 0,
        'other_count': 0,
        'username': 'Unknown',
        'quest_data': [],
        'next_quest_timer': None,
        'session_hunt_count': 0,
        'session_battle_count': 0,
        'session_owo_count': 0,
        'gambling_stats': {
            'total_wins': 0,
            'total_losses': 0,
            'total_wagered': 0,
            'net_profit': 0,
            'current_streak': 0,
            'best_streak': 0,
            'worst_streak': 0,
            'biggest_win': 0,
            'last_outcome': None
        }
    }

def resolve_account_cash(st: dict | None) -> int:
    """Resolve account balance across ``cash``, ``current_cash``, and ``balance`` keys."""
    if not isinstance(st, dict):
        return 0
    cash = st.get('cash')
    cur = st.get('current_cash')
    bal = st.get('balance')
    if cash is not None and (cash != 0 or not cur):
        try:
            return int(cash)
        except (TypeError, ValueError):
            pass
    if cur is not None:
        try:
            return int(cur)
        except (TypeError, ValueError):
            pass
    if bal is not None:
        try:
            return int(bal)
        except (TypeError, ValueError):
            pass
    return 0

def update_account_cash(user_id, amount: int, *, record_history: bool = True, save: bool = True) -> int:
    """Update balance fields (``cash``, ``current_cash``, ``balance``) and optionally persist."""
    uid = str(user_id or "")
    val = max(0, int(amount))
    if not uid:
        return val
    if uid not in account_stats:
        account_stats[uid] = get_empty_stats()
    st = account_stats[uid]
    st['current_cash'] = val
    st['cash'] = val
    st['balance'] = val
    st['cash_synced'] = True
    st['last_cash_update'] = time.time()
    if record_history:
        record_snapshot(uid)
    if save:
        save_account_stats()
    return val

def save_account_stats():
    try:
        serializable_stats = {}
        for uid, st in account_stats.items():
            cash_val = resolve_account_cash(st)
            serializable_stats[uid] = {
                'last_reset_date': st.get('last_reset_date'),
                'captchas_solved': st.get('captchas_solved', 0),
                'bans_detected': st.get('bans_detected', 0),
                'warnings_detected': st.get('warnings_detected', 0),
                'hunt_count': st.get('hunt_count', 0),
                'battle_count': st.get('battle_count', 0),
                'owo_count': st.get('owo_count', 0),
                'total_cmd_count': st.get('total_cmd_count', 0),
                'other_count': st.get('other_count', 0),
                'gems_used': st.get('gems_used', 0),
                'username': st.get('username', 'Unknown'),
                'quest_data': st.get('quest_data', []),
                'next_quest_timer': st.get('next_quest_timer'),
                'current_cash': cash_val,
                'cash': cash_val,
                'balance': cash_val,
                'cash_synced': bool(st.get('cash_synced', False)),
                'last_cash_update': st.get('last_cash_update', 0),
                'gambling_stats': st.get('gambling_stats', {
                    'total_wins': 0, 'total_losses': 0, 'total_wagered': 0,
                    'net_profit': 0, 'current_streak': 0, 'best_streak': 0,
                    'worst_streak': 0, 'biggest_win': 0, 'last_outcome': None
                })
            }
        
        os.makedirs(DATA_DIR, exist_ok=True)
        atomic_write_json(STATS_FILE, serializable_stats)
    except Exception as e:
        print(f"Error saving stats: {e}")

def load_account_stats():
    if os.path.exists(STATS_FILE):
        try:
            with open(STATS_FILE, 'r') as f:
                saved = json.load(f)
                today = datetime.datetime.now().strftime("%Y-%m-%d")
                for uid, st in saved.items():
                    new_st = get_empty_stats()
                    last_date = st.get('last_reset_date')
                    if last_date != today:
                        st['hunt_count'] = 0
                        st['battle_count'] = 0
                        st['owo_count'] = 0
                        st['total_cmd_count'] = 0
                        st['other_count'] = 0
                        st['gems_used'] = 0
                        st['captchas_solved_today'] = 0
                        st['last_reset_date'] = today
  
                    new_st.update(st)
                    cash_val = resolve_account_cash(new_st)
                    new_st['current_cash'] = cash_val
                    new_st['cash'] = cash_val
                    new_st['balance'] = cash_val
                    new_st['session_hunt_count'] = 0
                    new_st['session_battle_count'] = 0
                    new_st['session_owo_count'] = 0
                    
                    account_stats[uid] = new_st
        except Exception as e:
            print(f"Error loading stats: {e}")

command_logs = deque(maxlen=1000)
full_session_history = []

_KNOWN_CMD_TOKENS = {
    "hunt", "h", "battle", "b", "owo", "uwu", "curse", "pray", "cookie", "rep",
    "daily", "quest", "checklist", "cf", "coinflip", "slots", "slot", "s",
    "bj", "blackjack", "huntbot", "hb", "autohunt", "upgrade", "sacrifice", "sac", "sc",
    "team", "zoo", "use", "inv", "sell", "crate", "wc", "lootbox", "lb", "run", "pup",
    "piku", "rpp", "shop", "buy", "ab", "fight", "cash", "level",
}

_PREFIX_CANDIDATES = ("owo", "uwu", "o")


def _extract_cmd_token(full_text):
    """Extract the command token from a sent-command string.

    Handles both spaced ("owo hunt", "owo h", "o h") and unspaced ("owoh",
    "owohunt", "owob", "oh", "ob", "owodaily") forms so neither is
    misclassified as ``other_count``.
    """
    text = (full_text or "").lower().strip()
    text = re.sub(r"\s*\(\d+(?:\.\d+)?s\)\s*$", "", text).strip()
    if not text:
        return ""

    for prefix in _PREFIX_CANDIDATES:
        if text == prefix:
            return "owo" if prefix in ("owo", "o") else prefix
        # Spaced form: "owo hunt", "o h"
        if text.startswith(prefix + " "):
            rest = text[len(prefix):].strip()
            parts = rest.split()
            if parts and parts[0] in _KNOWN_CMD_TOKENS:
                return parts[0]
            if prefix != "o":
                return parts[0] if parts else "owo"
        # Unspaced form: "owohunt" / "owoh" / "owob" / "oh" / "ob"
        if text.startswith(prefix) and len(text) > len(prefix) and not text[len(prefix)].isspace():
            rest = text[len(prefix):]
            candidate = rest.split()[0] if rest.split() else ""
            if candidate in _KNOWN_CMD_TOKENS:
                return candidate

    parts = text.split()
    return parts[0] if parts else ""


def log_command(type, message, status="info", bot_name=None, bot_id=None):
    hex_color = log_config.get("colors", {}).get(type, "#ffffff")

    if "Sent: " in message:
        split_msg = message.split("Sent: ", 1)
        if len(split_msg) > 1:
            cmd_part = _extract_cmd_token(split_msg[1])
            if cmd_part in log_config.get("commands", {}):
                hex_color = log_config["commands"][cmd_part]
    elif "RPP: owo " in message:
        hex_color = log_config.get("commands", {}).get("rpp", "#00ffff")
        
    entry = {
        "time": time.strftime("%I:%M:%S %p"),
        "timestamp": time.time(),
        "type": type,
        "message": message,
        "status": status,
        "color": hex_color,
        "bot_name": bot_name,
        "bot_id": bot_id
    }
    
    command_logs.appendleft(entry)
    if len(full_session_history) >= 500:
        full_session_history.pop(0)
    full_session_history.append(entry)
    
    if type in ["CMD", "SUCCESS", "ALARM", "SECURITY"] and bot_id and bot_id in account_stats:
        st = account_stats[bot_id]
        
        if "level quote:" in message.lower() or "level grind:" in message.lower():
            return
        
        cmd = "other"
        if type == "CMD":
            parts = message.split("Sent: ")
            if len(parts) > 1:
                full_text = parts[1].lower().strip()
                cmd_text = _extract_cmd_token(full_text)
                
                if cmd_text in ["hunt", "h"]: 
                    cmd = "hunt"
                    st['hunt_count'] = st.get('hunt_count', 0) + 1
                    st['session_hunt_count'] = st.get('session_hunt_count', 0) + 1
                elif cmd_text in ["battle", "b"]: 
                    cmd = "battle"
                    st['battle_count'] = st.get('battle_count', 0) + 1
                    st['session_battle_count'] = st.get('session_battle_count', 0) + 1
                elif cmd_text == "owo" or full_text.strip() == "owo":
                    cmd = "owo"
                    st['owo_count'] = st.get('owo_count', 0) + 1
                    st['session_owo_count'] = st.get('session_owo_count', 0) + 1
                elif "autohunt" in cmd_text: 
                    cmd = "captcha"
                else:
                    st['other_count'] = st.get('other_count', 0) + 1
                
                st['total_cmd_count'] = st.get('total_cmd_count', 0) + 1
   
        msg_low = message.lower()
        if type == "SUCCESS":
            if any(k in msg_low for k in ["captcha solved", "verified", "resuming"]):
                st['captchas_solved'] = st.get('captchas_solved', 0) + 1
                st['captcha_success_count'] = st.get('captcha_success_count', 0) + 1
                st['captchas_solved_today'] = st.get('captchas_solved_today', 0) + 1
            
        elif type in ["ALARM", "SECURITY"]:
            if "ban detected" in msg_low:
                st['bans_detected'] = st.get('bans_detected', 0) + 1
            elif any(k in msg_low for k in ["captcha warning", "captcha detected", "captcha identified", "image captcha"]):
                st['warnings_detected'] = st.get('warnings_detected', 0) + 1
        
        if type in ["SUCCESS", "ALARM", "SECURITY"]:
            save_account_stats()
        
        if type == "CMD":
            history = ht.load_history()
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None and loop.is_running():
                loop.create_task(ht.async_track_command(history, cmd, user_id=str(bot_id or "")))
            else:
                ht.track_command(history, cmd, user_id=str(bot_id or ""))

def record_snapshot(user_id):
    if user_id not in account_stats: return
    st = account_stats[user_id]
    
    if st['current_cash'] is None: return
    now = time.time()
    if st['start_cash'] == 0:
        st['start_cash'] = st['current_cash']
    st['cowoncy_history'].append((now, st['current_cash']))
    
    history = ht.load_history()
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is not None and loop.is_running():
        loop.create_task(ht.async_track_cash(history, st['current_cash'], user_id=str(user_id or "")))
    else:
        ht.track_cash(history, st['current_cash'], user_id=str(user_id or ""))
    
    if len(st['cowoncy_history']) > 100:
        st['cowoncy_history'].pop(0)