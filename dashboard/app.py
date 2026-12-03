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




import importlib.metadata
import werkzeug

if not hasattr(werkzeug, "__version__"):
    try:
        werkzeug.__version__ = importlib.metadata.version("werkzeug")
    except Exception:
        werkzeug.__version__ = "3.0.0"

from flask import Flask, render_template, jsonify, request, session, redirect, url_for
from functools import wraps
import threading
import time
import json
import logging
import os
import re
import secrets
import core.state as state
import utils.utils as utils
import asyncio
from datetime import datetime, timedelta
import socket
import aiohttp
# from modules.webhook_manager import resolve_activity_webhook_url, PRIORITY_HIGH  # DEPRECATED
PRIORITY_HIGH = 1  # Legacy constant for compatibility

_original_getaddrinfo = socket.getaddrinfo

def patched_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    if host == 'owobot.com':
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('104.21.35.189', port))]
    return _original_getaddrinfo(host, port, family, type, proto, flags)

socket.getaddrinfo = patched_getaddrinfo

app = Flask(__name__)
app.config['JSON_SORT_KEYS'] = False
try:
    app.json.sort_keys = False
except AttributeError:
    pass

log = logging.getLogger('werkzeug')
log.setLevel(logging.ERROR)

AUTH_FILE = os.path.join(state.CONFIG_DIR, 'auth.json')
LOGIN_ATTEMPTS = {}
BLOCK_DURATION = 300  
MAX_ATTEMPTS = 5

def load_auth_config():
    if os.path.exists(AUTH_FILE):
        try:
            with open(AUTH_FILE, 'r') as f:
                cfg = json.load(f)
            if not cfg.get('secret_key') or cfg.get('secret_key', '').startswith("generate_a_random_long_secret_key_here_please"):
                cfg['secret_key'] = secrets.token_hex(32)
            return cfg
        except:
            pass
    return None

auth_cfg = load_auth_config()
if auth_cfg:
    app.secret_key = auth_cfg.get('secret_key') or secrets.token_hex(32)
else:
    app.secret_key = secrets.token_hex(32)

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'logged_in' not in session:
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def check_rate_limit(ip):
    now = time.time()
    if ip in LOGIN_ATTEMPTS:
        attempts, block_time = LOGIN_ATTEMPTS[ip]
        if block_time > now:
            return False, int(block_time - now)
        if now - block_time > BLOCK_DURATION: 
             LOGIN_ATTEMPTS[ip] = [0, 0]
    return True, 0

def fail_login(ip):
    now = time.time()
    if ip not in LOGIN_ATTEMPTS:
        LOGIN_ATTEMPTS[ip] = [1, 0]
    else:
        attempts, block_time = LOGIN_ATTEMPTS[ip]
        attempts += 1
        if attempts >= MAX_ATTEMPTS:
            block_time = now + BLOCK_DURATION
        LOGIN_ATTEMPTS[ip] = [attempts, block_time]

def protect_large_ints(obj):
    if isinstance(obj, dict):
        return {k: protect_large_ints(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [protect_large_ints(v) for v in obj]
    elif isinstance(obj, int) and (obj > 9007199254740991 or obj < -9007199254740991):
        return str(obj)
    return obj

@app.route('/')
@login_required
def home():
    return render_template('index.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        ip = request.remote_addr
        allowed, wait_time = check_rate_limit(ip)
        if not allowed:
             return jsonify({'success': False, 'error': f'Too many failed attempts. Try again in {wait_time}s'})
        data = request.json
        cfg = load_auth_config()
        if not cfg:
             return jsonify({'success': False, 'error': 'Auth config missing'})
        if data.get('username') == cfg.get('username') and data.get('password') == cfg.get('password'):
            session['logged_in'] = True
            session.permanent = True
            if ip in LOGIN_ATTEMPTS: del LOGIN_ATTEMPTS[ip]
            return jsonify({'success': True})
        else:
            fail_login(ip)
            return jsonify({'success': False, 'error': 'Invalid Credentials'})
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.pop('logged_in', None)
    return redirect(url_for('login'))

def _is_bot_ready_flag(bot) -> bool:
    if getattr(bot, 'neura_ready', False):
        return True
    r = getattr(bot, 'is_ready', False)
    return bool(r() if callable(r) else r)


@app.route('/api/accounts/list')
@login_required
def account_list():
    accounts = []
    for bot in state.bot_instances:
        if not bot.user or not _is_bot_ready_flag(bot): continue
        uid = str(bot.user.id)
        st = state.account_stats.get(uid, {})
        cash_val = state.resolve_account_cash(st)
        session_total = st.get('session_hunt_count', 0) + st.get('session_battle_count', 0) + st.get('session_owo_count', 0) + st.get('session_other_count', 0)
        accounts.append({
            'id': uid,
            'username': bot.username,
            'avatar': str(bot.user.display_avatar.url) if bot.user.display_avatar else None,
            'paused': bot.paused,
            'captcha_paused': bool(bot.is_paused_by("captcha")) if hasattr(bot, "is_paused_by") else False,
            'cash': cash_val,
            'balance': cash_val,
            'session_total': session_total,
            'gems_used': st.get('gems_used', 0)
        })
    return jsonify(accounts)

def get_bot(account_id):
    if not account_id:
        return state.bot_instances[0] if state.bot_instances else None
    for bot in state.bot_instances:
        if bot.user and str(bot.user.id) == str(account_id):
            return bot
        if str(getattr(bot, 'user_id', '') or '') == str(account_id):
            return bot
    return None

def _enqueue_bot_command(bot, raw_cmd: str, priority: int = 1, skip_typing: bool = True) -> str:
    """Normalize command via ``bot._fix_command`` and enqueue into ``bot.neura_queue``."""
    cmd = bot._fix_command(raw_cmd) if hasattr(bot, '_fix_command') else str(raw_cmd or '').strip()
    loop = getattr(bot, 'loop', None)
    if loop is not None and getattr(loop, 'is_running', lambda: False)():
        asyncio.run_coroutine_threadsafe(
            bot.neura_enqueue(cmd, priority=priority, skip_typing=skip_typing),
            loop,
        )
    elif getattr(bot, 'neura_queue', None) is not None:
        options = {"skip_typing": skip_typing, "_cmd_id": None, "target_channel_id": None}
        bot.neura_queue.put_nowait((priority, time.time(), cmd, options))
    return cmd

def _build_fleet_overview() -> dict:
    """Aggregate live metrics across all accounts in the fleet."""
    now = time.time()
    accounts_rows = []
    seen_uids = set()

    totals = {
        'total_accounts': 0,
        'active_accounts': 0,
        'paused_accounts': 0,
        'captcha_accounts': 0,
        'offline_accounts': 0,
        'total_cash': 0,
        'total_session_profit': 0,
        'total_hunts': 0,
        'total_battles': 0,
        'total_owos': 0,
        'total_commands': 0,
        'total_session_hunts': 0,
        'total_session_battles': 0,
        'total_session_owos': 0,
        'total_session_commands': 0,
        'total_quests_done': 0,
        'total_quests': 0,
        'total_captchas': 0,
        'total_warnings': 0,
        'fleet_cpm': 0.0,
    }

    for bot in state.bot_instances:
        uid = str(bot.user.id) if getattr(bot, 'user', None) else str(getattr(bot, 'user_id', '') or '')
        if not uid:
            continue
        seen_uids.add(uid)
        st = state.account_stats.get(uid)
        if not st:
            st = state.get_empty_stats()
            st['username'] = getattr(bot, 'username', 'Unknown')
            state.account_stats[uid] = st

        is_ready = bool(_is_bot_ready_flag(bot) and getattr(bot, 'user', None))
        is_captcha = bool(bot.is_paused_by("captcha")) if hasattr(bot, "is_paused_by") else False
        is_paused = bool(getattr(bot, 'paused', False))

        if not is_ready:
            status_label = "Offline"
            totals['offline_accounts'] += 1
        elif is_captcha:
            status_label = "Captcha"
            totals['captcha_accounts'] += 1
            totals['paused_accounts'] += 1
        elif is_paused:
            status_label = "Paused"
            totals['paused_accounts'] += 1
        else:
            status_label = "Farming"
            totals['active_accounts'] += 1

        cash_val = state.resolve_account_cash(st)
        start_cash = int(st.get('start_cash', 0) or 0)
        profit = (cash_val - start_cash) if start_cash > 0 else 0

        hunts = int(st.get('hunt_count', 0) or 0)
        battles = int(st.get('battle_count', 0) or 0)
        owos = int(st.get('owo_count', 0) or 0)
        cmds = int(st.get('total_cmd_count', 0) or 0)
        s_hunts = int(st.get('session_hunt_count', 0) or 0)
        s_battles = int(st.get('session_battle_count', 0) or 0)
        s_owos = int(st.get('session_owo_count', 0) or 0)
        s_other = int(st.get('session_other_count', 0) or 0)
        s_total = s_hunts + s_battles + s_owos + s_other

        uptime_start = float(st.get('uptime_start', now) or now)
        elapsed = max(0.0, now - uptime_start)
        mins = elapsed / 60.0
        cpm = round(s_total / mins, 1) if mins > 0.1 else 0.0

        quests = st.get('quest_data', [])
        if not isinstance(quests, list):
            quests = []
        q_total = len(quests)
        q_done = sum(1 for q in quests if isinstance(q, dict) and q.get('completed', False))

        gems_used = int(st.get('gems_used', 0) or 0)
        missing_gems = state.missing_gems_cache.get(uid, [])
        if missing_gems:
            gems_status = f"{gems_used} used ({len(missing_gems)} low)"
        elif gems_used > 0:
            gems_status = f"{gems_used} used"
        else:
            gems_status = "Ready"

        captchas = int(st.get('captchas_solved', 0) or 0)
        warnings = int(st.get('warnings_detected', 0) or 0)

        totals['total_accounts'] += 1
        totals['total_cash'] += cash_val
        totals['total_session_profit'] += profit
        totals['total_hunts'] += hunts
        totals['total_battles'] += battles
        totals['total_owos'] += owos
        totals['total_commands'] += cmds
        totals['total_session_hunts'] += s_hunts
        totals['total_session_battles'] += s_battles
        totals['total_session_owos'] += s_owos
        totals['total_session_commands'] += s_total
        totals['total_quests_done'] += q_done
        totals['total_quests'] += q_total
        totals['total_captchas'] += captchas
        totals['total_warnings'] += warnings
        totals['fleet_cpm'] = round(totals['fleet_cpm'] + cpm, 1)

        avatar_url = None
        if getattr(bot, 'user', None) and getattr(bot.user, 'display_avatar', None):
            avatar_url = str(bot.user.display_avatar.url)

        accounts_rows.append({
            'id': uid,
            'username': getattr(bot, 'username', None) or st.get('username', 'Unknown'),
            'avatar': avatar_url,
            'status': status_label,
            'paused': is_paused,
            'captcha_paused': is_captcha,
            'cash': cash_val,
            'balance': cash_val,
            'start_cash': start_cash,
            'profit': profit,
            'hunts': hunts,
            'battles': battles,
            'owos': owos,
            'commands': cmds,
            'session_hunts': s_hunts,
            'session_battles': s_battles,
            'session_owos': s_owos,
            'session_total': s_total,
            'gems_used': gems_used,
            'gems_status': gems_status,
            'quests_done': q_done,
            'quests_total': q_total,
            'quest_summary': f"{q_done}/{q_total}",
            'uptime': utils.format_seconds(elapsed),
            'cpm': cpm,
            'captchas_solved': captchas,
            'warnings': warnings,
        })

    return {
        'fleet': totals,
        'accounts': accounts_rows,
        'fleet_logs': list(state.command_logs)[:200],
    }

@app.route('/api/fleet/overview')
@login_required
def fleet_overview():
    return jsonify(_build_fleet_overview())

@app.route('/api/stats')
@login_required
def stats():
    fleet_data = _build_fleet_overview()
    account_id = request.args.get('id')
    bot = get_bot(account_id)
    uid = str(account_id) if account_id else (str(bot.user.id) if bot and bot.user else None)
    if not uid:
        return jsonify({
            'fleet': fleet_data['fleet'],
            'accounts': fleet_data['accounts'],
            'fleet_logs': fleet_data['fleet_logs'],
        })
    st = state.account_stats.get(uid)
    if not st:
        if bot and bot.user:
             st = state.get_empty_stats()
             st['username'] = bot.username
             state.account_stats[uid] = st
        else:
            return jsonify({
                'fleet': fleet_data['fleet'],
                'accounts': fleet_data['accounts'],
                'fleet_logs': fleet_data['fleet_logs'],
            })
    
    uptime_start = st.get('uptime_start', time.time())
    elapsed = time.time() - uptime_start
    session_cmds = st.get('session_hunt_count', 0) + st.get('session_battle_count', 0) + st.get('session_owo_count', 0) + st.get('session_other_count', 0)
    mins = elapsed / 60
    cpm = round(session_cmds / mins, 1) if mins > 0.1 else 0
    cph = 0
    history = st.get('cowoncy_history', [])
    if len(history) > 1:
        first = history[0]; last = history[-1]
        time_diff_hrs = (last[0] - first[0]) / 3600
        cash_diff = last[1] - first[1]
        if time_diff_hrs > 0.01: cph = round(cash_diff / time_diff_hrs)

    cash_val = state.resolve_account_cash(st)
    is_active = bot and str(bot.user.id) == uid if bot and bot.user else False
    current_status = ("PAUSED" if bot.paused else "ONLINE") if is_active else "OFFLINE"
    response_data = {
        'uptime': utils.format_seconds(elapsed),
        'cash': cash_val,
        'balance': cash_val,
        'logs': [l for l in state.command_logs if str(l.get('bot_id')) == uid][:200],
        'status': current_status,
        'security': {
             'captchas': st.get('captchas_solved', 0),
             'bans': st.get('bans_detected', 0),
             'warnings': st.get('warnings_detected', 0),
             'last_message': st.get('last_captcha_msg', '')
        },
        'analytics': {'cph': cph, 'gems_used': st.get('gems_used', 0)},
        'bot': {
            'user_id': uid,
            'username': st.get('username', 'Unknown'),
            'channel_id': bot.channel_id if is_active else None,
            'paused': bot.paused if is_active else True,
            'throttled': (time.time() < bot.throttle_until) if is_active else False,
            'cooldown_remaining': 999999 if (is_active and bot.throttle_until == float('inf')) else (max(0, int(bot.throttle_until - time.time())) if is_active else 0),
            'cooldown_command': bot.last_sent_command if is_active else None
        },
        'chart_data': {
            'hunt': st.get('hunt_count', 0), 'battle': st.get('battle_count', 0),
            'session_hunt': st.get('session_hunt_count', 0), 'session_battle': st.get('session_battle_count', 0),
            'session_owo': st.get('session_owo_count', 0), 'other': st.get('other_count', 0),
            'owo': st.get('owo_count', 0), 'total': st.get('total_cmd_count', 0), 'perf_bpm': cpm
        },
        'system': {'last_cash_update': st.get('last_cash_update', 0), 'pending_commands': len(st.get('pending_commands', []))},
        'quest_data': st.get('quest_data', []),
        'next_quest_timer': st.get('next_quest_timer'),
        'cmd_states': {k: {**v, 'content': '[Dynamic function]' if callable(v.get('content')) else v.get('content')} for k, v in bot.cmd_states.items()} if bot else {},
        'gambling_stats': st.get('gambling_stats', {}),
        'fleet': fleet_data['fleet'],
        'accounts': fleet_data['accounts'],
        'fleet_logs': fleet_data['fleet_logs'],
    }
    return jsonify(response_data)

@app.route('/api/settings', methods=['GET', 'POST'])
@login_required
def settings():
    from core.defaults import build_effective_config, compute_sparse_diff, get_default_settings
    from utils.config_migrator import is_legacy_config, migrate_and_compact_account_override, migrate_to_v245_schema

    account_id = request.args.get('id')
    global_path = os.path.join(state.CONFIG_DIR, 'global_settings.json')
    config_path = os.path.join(state.CONFIG_DIR, f'{account_id}_settings.json') if account_id else global_path

    def _load_global_cfg():
        if os.path.exists(global_path):
            with open(global_path, 'r', encoding='utf-8') as f:
                raw = json.load(f)
            return build_effective_config(migrate_to_v245_schema(raw) if is_legacy_config(raw) else raw)
        return get_default_settings()

    if request.method == 'POST':
        new_config = request.json
        
        def restore_large_ints(obj):
            if isinstance(obj, dict):
                return {k: restore_large_ints(v) for k, v in obj.items()}
            elif isinstance(obj, list):
                return [restore_large_ints(v) for v in obj]
            elif isinstance(obj, str) and obj.isdigit() and len(obj) >= 15:
                try: return int(obj)
                except ValueError: return obj
            return obj
            
        new_config = restore_large_ints(new_config)
        if is_legacy_config(new_config):
            new_config = migrate_to_v245_schema(new_config)
        
        try:
            save_to_all = request.args.get('all_accounts') == 'true' or request.args.get('all') == 'true'
            
            if save_to_all:
                # Save to global + clear all per-account overrides
                with open(global_path, 'w', encoding='utf-8') as f:
                    json.dump(new_config, f, indent=4)
                for filename in os.listdir(state.CONFIG_DIR):
                    if filename.endswith("_settings.json") and filename != "global_settings.json":
                        file_path = os.path.join(state.CONFIG_DIR, filename)
                        with open(file_path, 'w', encoding='utf-8') as f:
                            json.dump({}, f, indent=4)
                for bot in state.bot_instances:
                    asyncio.run_coroutine_threadsafe(bot.sync_settings(new_config), bot.loop)
                state.log_command("SYS", "Settings updated for ALL accounts (global saved, per-account overrides cleared)", "success")
            elif account_id:
                # Per-account mode: save sparse override to <account_id>_settings.json
                # Load raw global (not effective) to compute sparse diff
                raw_global = {}
                if os.path.exists(global_path):
                    with open(global_path, 'r', encoding='utf-8') as f:
                        raw = json.load(f)
                    raw_global = migrate_to_v245_schema(raw) if is_legacy_config(raw) else raw
                # Strip internal/engine keys from new_config before diffing (monitor_bot_id is engine-managed)
                internal_keys = {"advanced_overrides"}  # Add other internal keys here if needed
                def strip_internal(cfg):
                    if not isinstance(cfg, dict):
                        return cfg
                    result = {}
                    for k, v in cfg.items():
                        if k in internal_keys:
                            continue
                        if k == "core" and isinstance(v, dict):
                            # Strip monitor_bot_id from core (it's engine-managed, not user-editable)
                            result[k] = {sub_k: sub_v for sub_k, sub_v in v.items() if sub_k != "monitor_bot_id"}
                        else:
                            result[k] = v
                    return result
                clean_config = strip_internal(new_config)
                sparse_diff = compute_sparse_diff(raw_global, clean_config)
                with open(config_path, 'w', encoding='utf-8') as f:
                    json.dump(sparse_diff, f, indent=4)
                for bot in state.bot_instances:
                    if bot.user and str(bot.user.id) == str(account_id):
                        asyncio.run_coroutine_threadsafe(bot.sync_settings(new_config), bot.loop)
                state.log_command("SYS", f"[per_account mode] Sparse overrides saved for Account {account_id}", "success")
            else:
                # No account_id: save to global
                with open(global_path, 'w', encoding='utf-8') as f:
                    json.dump(new_config, f, indent=4)
                for bot in state.bot_instances:
                    asyncio.run_coroutine_threadsafe(bot.sync_settings(new_config), bot.loop)
                state.log_command("SYS", "Global settings updated", "success")
            return jsonify({"status": "success"})
        except Exception as e:
            state.log_command("ERROR", f"Failed to save settings: {e}")
            return jsonify({"status": "error", "message": str(e)}), 500
    else:
        try:
            global_cfg = _load_global_cfg()
            
            user_override = {}
            # Only load per-account override if account_id provided AND file exists
            if account_id and os.path.exists(config_path):
                with open(config_path, 'r', encoding='utf-8') as f:
                    raw_user = json.load(f)
                if isinstance(raw_user, dict):
                    user_override = (
                        migrate_and_compact_account_override(global_cfg, raw_user)
                        if is_legacy_config(raw_user)
                        else raw_user
                    )
            effective = build_effective_config(global_cfg, user_override)
            # Strip internal keys (advanced_overrides) so dashboard only edits user-facing config
            response_cfg = {k: v for k, v in effective.items() if k != "advanced_overrides"}
            return jsonify(protect_large_ints(response_cfg))
        except Exception:
            default_cfg = get_default_settings()
            response_cfg = {k: v for k, v in default_cfg.items() if k != "advanced_overrides"}
            return jsonify(protect_large_ints(response_cfg))

@app.route('/api/settings/meta', methods=['GET'])
@login_required
def settings_meta():
    """Return global effective config and per-account sparse override metadata for the Configuration UI."""
    from core.defaults import build_effective_config, get_default_settings
    from utils.config_migrator import is_legacy_config, migrate_and_compact_account_override, migrate_to_v245_schema

    global_path = os.path.join(state.CONFIG_DIR, 'global_settings.json')
    try:
        if os.path.exists(global_path):
            with open(global_path, 'r', encoding='utf-8') as f:
                raw_global = json.load(f)
            global_cfg = build_effective_config(migrate_to_v245_schema(raw_global) if is_legacy_config(raw_global) else raw_global)
        else:
            global_cfg = get_default_settings()
    except Exception:
        global_cfg = get_default_settings()

    def _count_leaf_keys(d):
        if not isinstance(d, dict):
            return 1
        total = 0
        for v in d.values():
            total += _count_leaf_keys(v) if isinstance(v, dict) else 1
        return total

    overrides = {}
    if os.path.isdir(state.CONFIG_DIR):
        for filename in sorted(os.listdir(state.CONFIG_DIR)):
            if filename.endswith('_settings.json') and filename != 'global_settings.json':
                uid = filename[:-len('_settings.json')]
                if not re.fullmatch(r'[A-Za-z0-9_-]+', uid):
                    continue
                fpath = os.path.join(state.CONFIG_DIR, filename)
                try:
                    with open(fpath, 'r', encoding='utf-8') as f:
                        raw_ov = json.load(f)
                    if isinstance(raw_ov, dict):
                        ov = migrate_and_compact_account_override(global_cfg, raw_ov) if is_legacy_config(raw_ov) else raw_ov
                        if ov:
                            overrides[uid] = {
                                'has_override': True,
                                'override_keys_count': _count_leaf_keys(ov),
                                'override': protect_large_ints(ov),
                            }
                except Exception:
                    pass

    seen_ids = set()
    accounts_meta = []
    for bot in state.bot_instances:
        if not getattr(bot, 'user', None):
            continue
        uid = str(bot.user.id)
        seen_ids.add(uid)
        ov_info = overrides.get(uid, {'has_override': False, 'override_keys_count': 0, 'override': {}})
        accounts_meta.append({
            'id': uid,
            'username': getattr(bot, 'username', None) or getattr(bot.user, 'name', uid),
            'online': _is_bot_ready_flag(bot),
            'has_override': ov_info['has_override'],
            'override_keys_count': ov_info['override_keys_count'],
        })

    for uid, ov_info in overrides.items():
        if uid not in seen_ids:
            accounts_meta.append({
                'id': uid,
                'username': f'Account {uid}',
                'online': False,
                'has_override': ov_info['has_override'],
                'override_keys_count': ov_info['override_keys_count'],
            })

    custom_count = sum(1 for a in accounts_meta if a['has_override'])
    inheriting_count = max(0, len(accounts_meta) - custom_count)

    clean_global = {k: v for k, v in global_cfg.items() if k != 'advanced_overrides'}
    return jsonify({
        'global_config': protect_large_ints(clean_global),
        'overrides': overrides,
        'accounts': accounts_meta,
        'total_accounts': len(accounts_meta),
        'inheriting_count': inheriting_count,
        'custom_count': custom_count,
    })

@app.route('/api/settings/<discord_uid>', methods=['DELETE'])
@login_required
def delete_account_settings(discord_uid):
    """Delete per-account settings override and revert to global config."""
    try:
        uid_str = str(discord_uid or '').strip()
        if not uid_str or uid_str.lower() == 'global' or not re.fullmatch(r'[A-Za-z0-9_-]+', uid_str):
            return jsonify({"status": "error", "message": "Invalid account ID"}), 400
        # Only allow deletion of per-account files (not global)
        per_account_path = os.path.join(state.CONFIG_DIR, f'{uid_str}_settings.json')
        
        if os.path.exists(per_account_path):
            os.remove(per_account_path)
            state.log_command("SYS", f"Deleted per-account settings for {uid_str}", "success")
        
        # Sync this account's bot to load global config
        from core.defaults import build_effective_config, get_default_settings
        global_path = os.path.join(state.CONFIG_DIR, 'global_settings.json')
        if os.path.exists(global_path):
            with open(global_path, 'r', encoding='utf-8') as f:
                global_cfg = build_effective_config(json.load(f))
        else:
            global_cfg = get_default_settings()
        for bot in state.bot_instances:
            if bot.user and str(bot.user.id) == uid_str:
                asyncio.run_coroutine_threadsafe(bot.sync_settings(global_cfg), bot.loop)
                state.log_command("SYS", f"Account {uid_str} reverted to global settings", "success")
                break
        
        return jsonify({"status": "success", "message": "Per-account settings deleted, reverted to global"})
    except Exception as e:
        state.log_command("ERROR", f"Failed to delete settings for {discord_uid}: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/debug')
@login_required
def debug():
    return jsonify({
        'account_stats': state.account_stats,
        'bot_instances': len(state.bot_instances),
        'command_logs_count': len(state.command_logs),
        'full_history_count': len(state.full_session_history)
    })

@app.route('/api/debug_status')
def debug_status():
    res = []
    for bot in state.bot_instances:
        res.append({
            'username': bot.username,
            'id': str(bot.user.id) if bot.user else None,
            'ready': _is_bot_ready_flag(bot),
            'cmd_count': len(bot.cmd_states),
            'cmds': list(bot.cmd_states.keys())
        })
    return jsonify(res)

@app.route('/api/history')
@login_required
def get_history():
    return jsonify(list(reversed(state.full_session_history)))

@app.route('/api/history/analytics')
@login_required
def get_analytics():
    try:
        from utils import history_tracker
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')
        dat = history_tracker.get_analytics_data(start_date=start_date, end_date=end_date)
        dat['recent_logs'] = list(state.full_session_history)[-500:]
        return jsonify(dat)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500

@app.route('/api/accounts/config', methods=['GET', 'POST'])
@login_required
def accounts_config_api():
    accounts_path = os.path.join(state.CONFIG_DIR, 'accounts.json')
    if request.method == 'POST':
        payload = request.json or {}
        accounts = payload.get('accounts', payload if isinstance(payload, list) else [])
        try:
            with open(accounts_path, 'w', encoding='utf-8') as f:
                json.dump({'accounts': accounts}, f, indent=4)
            from utils import proxy_manager
            proxy_manager.sync_proxy_assignments()
            for bot in state.bot_instances:
                bot.accounts = accounts
            state.log_command("SYS", "Accounts config updated. Restart recommended.", "success")
            return jsonify({"status": "success"})
        except Exception as e:
            return jsonify({"status": "error", "message": str(e)}), 500
    try:
        from utils import proxy_manager
        with open(accounts_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        accounts = data.get('accounts', [])
        for acc in accounts:
            if acc.get('token'):
                acc['token_masked'] = proxy_manager.mask_token(acc['token'])
        return jsonify({'accounts': accounts})
    except Exception:
        return jsonify({'accounts': []})

@app.route('/api/accounts', methods=['GET', 'POST'])
@login_required
def accounts_api():
    if request.method == 'POST':
        new_accounts = request.json
        try:
            accounts_path = os.path.join(state.CONFIG_DIR, 'accounts.json')
            with open(accounts_path, 'w') as f:
                json.dump(new_accounts, f, indent=4)
            for bot in state.bot_instances:
                bot.accounts = new_accounts.get('accounts', new_accounts) if isinstance(new_accounts, dict) else new_accounts
            state.log_command("SYS", "Accounts updated successfully. Restart recommended.", "success")
            return jsonify({"status": "success"})
        except Exception as e:
            return jsonify({"status": "error", "message": str(e)}), 500
    else:
        try:
            accounts_path = os.path.join(state.CONFIG_DIR, 'accounts.json')
            with open(accounts_path, 'r') as f:
                return jsonify(json.load(f))
        except Exception:
            return jsonify([])

@app.route('/api/proxies', methods=['GET', 'POST'])
@login_required
def proxies_api():
    from utils import proxy_manager
    if request.method == 'POST':
        payload = request.json or {}
        proxies = payload.get('proxies', [])
        proxy_manager.save_proxies(proxies)
        proxy_manager.sync_proxy_assignments()
        state.log_command("SYS", "Proxy pool saved", "success")
        return jsonify({"status": "success", "proxies": proxy_manager.load_proxies()})
    return jsonify({"proxies": proxy_manager.load_proxies()})

@app.route('/api/proxies/bulk', methods=['POST'])
@login_required
def proxies_bulk():
    from utils import proxy_manager
    text = (request.json or {}).get('text', '')
    result = proxy_manager.bulk_import(text)
    state.log_command("SYS", f"Bulk imported {len(result['added'])} proxies", "success")
    return jsonify({
        "status": "success",
        "added": len(result['added']),
        "errors": result['errors'],
        "proxies": proxy_manager.load_proxies(),
    })

@app.route('/api/proxies/test', methods=['POST'])
@login_required
def proxies_test():
    from utils import proxy_manager
    payload = request.json or {}
    proxy_id = payload.get('id')
    async def _run():
        if proxy_id:
            proxy = proxy_manager.get_proxy_by_id(proxy_id)
            if not proxy: return {"ok": False, "error": "not found"}
            ok = await proxy_manager.test_proxy(proxy)
            proxies = proxy_manager.load_proxies()
            for p in proxies:
                if p.get('id') == proxy_id:
                    p['status'] = proxy['status']
                    p['last_check'] = proxy['last_check']
            proxy_manager.save_proxies(proxies)
            return {"ok": ok, "id": proxy_id, "status": proxy['status']}
        results = await proxy_manager.test_all_proxies()
        return {"results": results, "proxies": proxy_manager.load_proxies()}
    result = asyncio.run(_run())
    return jsonify({"status": "success", **result})

@app.route('/api/proxies/assign', methods=['POST'])
@login_required
def proxies_assign():
    from utils import proxy_manager
    assigned = proxy_manager.auto_assign()
    state.log_command("SYS", f"Auto-assigned {len(assigned)} proxies to accounts", "success")
    return jsonify({"status": "success", "assigned": assigned, "proxies": proxy_manager.load_proxies()})

@app.route('/api/proxies/<proxy_id>', methods=['DELETE'])
@login_required
def proxies_delete(proxy_id):
    from utils import proxy_manager
    proxy_manager.remove_proxy(proxy_id)
    state.log_command("SYS", f"Removed proxy {proxy_id}", "info")
    return jsonify({"status": "success", "proxies": proxy_manager.load_proxies()})

@app.route('/api/proxies/all', methods=['DELETE'])
@login_required
def proxies_delete_all():
    from utils import proxy_manager
    proxy_manager.remove_all_proxies()
    state.log_command("SYS", "Deleted ALL proxies", "info")
    return jsonify({"status": "success", "proxies": []})

@app.route('/api/proxies/failed', methods=['DELETE'])
@login_required
def proxies_delete_failed():
    from utils import proxy_manager
    count = proxy_manager.remove_failed_proxies()
    state.log_command("SYS", f"Deleted {count} failed proxies", "info")
    return jsonify({"status": "success", "count": count, "proxies": proxy_manager.load_proxies()})

@app.route('/api/security/test', methods=['POST'])
@login_required
def test_security():
    account_id = request.args.get('id')
    bot = get_bot(account_id)
    if not bot: return jsonify({'status': 'error', 'error': 'Account not found', 'message': 'Account not found'}), 404
    sec = bot.get_cog('Security')
    if sec:
        asyncio.run_coroutine_threadsafe(sec.play_beep(), bot.loop)
        sec._show_desktop_notification("Test: Neura Security Alert working!")
        sec._send_webhook("SYSTEM TEST", "This is a test of your security notification system. All systems are operational.")
        return jsonify({'status': 'success', 'message': 'Test signals sent'})
    return jsonify({'status': 'error', 'message': 'Security module not loaded'}), 500

@app.route('/api/control', methods=['POST'])
@login_required
def control():
    data = request.json or {}
    action = data.get('action')
    account_id = data.get('id')

    if str(account_id or '').lower() == 'all':
        bots = [b for b in state.bot_instances if _is_bot_ready_flag(b)]
        if not bots:
            return jsonify({'success': False, 'error': 'No online accounts available'}), 404
        affected = 0
        captcha_locked = 0
        for b in bots:
            if action == 'stop':
                b.pause("manual")
                b.log("SYS", "Bot PAUSED via Dashboard (Fleet)")
                affected += 1
            elif action == 'start':
                if b.is_paused_by("captcha"):
                    b.resume("manual")
                    captcha_locked += 1
                    continue
                b.resume("manual")
                if not b.paused:
                    b.throttle_until = 0
                b.log("SYS", "Bot RESUMED via Dashboard (Fleet)")
                affected += 1
            elif action in ('cash', 'checkcash'):
                _enqueue_bot_command(b, "cash", priority=1, skip_typing=True)
                affected += 1
        return jsonify({
            'success': True,
            'affected': affected,
            'captcha_locked': captcha_locked,
        })

    bot = get_bot(account_id)
    if not bot: return jsonify({'success': False, 'error': 'Account not found'}), 404
    if action == 'stop':
        bot.pause("manual")
        bot.log("SYS", "Bot STOPPED via Dashboard")
    elif action == 'start':
        if bot.is_paused_by("captcha"):
            bot.resume("manual")
            bot.log("WARN", "Manual pause cleared, but captcha pause is still active")
            return jsonify({'success': False, 'error': 'Captcha pause is still active'}), 409
        bot.resume("manual")
        if not bot.paused:
            bot.throttle_until = 0
        bot.log("SYS", "Bot RESUMED via Dashboard")
    elif action in ('cash', 'checkcash'):
        cmd = _enqueue_bot_command(bot, "cash", priority=1, skip_typing=True)
        state.log_command("CMD", f"Manual Cash Check Queued: {cmd}", "info", bot_name=bot.username, bot_id=str(getattr(bot, 'user_id', '') or ''))
        return jsonify({'success': True, 'command': cmd})
    return jsonify({'success': True})

@app.route('/api/accounts/<uid>/action', methods=['POST'])
@login_required
def account_action(uid):
    data = request.json or {}
    action = str(data.get('action') or '').strip().lower()
    bot = get_bot(uid)
    if not bot:
        return jsonify({'success': False, 'error': 'Account not found'}), 404
    if action in ('cash', 'checkcash'):
        cmd = _enqueue_bot_command(bot, "cash", priority=1, skip_typing=True)
        state.log_command(
            "CMD",
            f"Manual Cash Check Queued: {cmd}",
            "info",
            bot_name=getattr(bot, 'username', 'Bot'),
            bot_id=str(uid),
        )
        return jsonify({'success': True, 'action': 'cash', 'command': cmd, 'account_id': str(uid)})
    if action == 'stop':
        bot.pause("manual")
        bot.log("SYS", "Bot STOPPED via Dashboard")
        return jsonify({'success': True, 'action': 'stop', 'account_id': str(uid)})
    if action == 'start':
        if bot.is_paused_by("captcha"):
            bot.resume("manual")
            bot.log("WARN", "Manual pause cleared, but captcha pause is still active")
            return jsonify({'success': False, 'error': 'Captcha pause is still active'}), 409
        bot.resume("manual")
        if not bot.paused:
            bot.throttle_until = 0
        bot.log("SYS", "Bot RESUMED via Dashboard")
        return jsonify({'success': True, 'action': 'start', 'account_id': str(uid)})
    return jsonify({'success': False, 'error': f'Unsupported action: {action}'}), 400

@app.route('/api/fleet/sync-cash', methods=['POST'])
@login_required
def fleet_sync_cash():
    bots = [b for b in state.bot_instances if _is_bot_ready_flag(b)]
    if not bots:
        return jsonify({'success': False, 'error': 'No online accounts available'}), 404
    commands = []
    for b in bots:
        cmd = _enqueue_bot_command(b, "cash", priority=1, skip_typing=True)
        commands.append(cmd)
        state.log_command(
            "CMD",
            f"Fleet Cash Sync Queued: {cmd}",
            "info",
            bot_name=getattr(b, 'username', 'Bot'),
            bot_id=str(getattr(b, 'user_id', '') or (b.user.id if getattr(b, 'user', None) else '')),
        )
    return jsonify({'success': True, 'affected': len(commands), 'commands': commands})

@app.route('/api/security', methods=['POST'])
@login_required
def security():
    data = request.json
    action = data.get('action')
    account_id = data.get('id')
    bot = get_bot(account_id)
    if not bot: return jsonify({'success': False, 'error': 'Account not found'}), 404
    if action == 'resume':
        bot.resume("captcha")
        if not bot.paused:
            bot.throttle_until = 0
        state.log_command("SEC", f"User Resumed {bot.username} from Security Alert", "success")
    return jsonify({'success': True})

@app.route('/api/captcha/current')
@login_required
def captcha_current():
    account_id = request.args.get('id')
    bot = get_bot(account_id)
    if not bot: return jsonify({'success': False, 'error': 'Account not found'}), 404
    st = bot.stats
    captcha_data = st.get('current_captcha')
    if captcha_data and captcha_data.get('image_url'):
        timestamp = captcha_data.get('timestamp', 0)
        if time.time() - timestamp < 600:
            return jsonify({'success': True, 'url': captcha_data['image_url'], 'cash': captcha_data.get('cash', 16000), 'command': captcha_data.get('command_template', 'owo autohunt {cash} {password}'), 'age_seconds': int(time.time() - timestamp)})
        else:
            if 'current_captcha' in st: del st['current_captcha']
    return jsonify({'success': False, 'message': 'No active captcha'})

@app.route('/api/captcha/submit', methods=['POST'])
@login_required
def captcha_submit():
    data = request.json
    code = data.get('code', '').strip()
    account_id = data.get('id')
    bot = get_bot(account_id)
    if not bot: return jsonify({'success': False, 'error': 'Account not found'}), 404
    if not code: return jsonify({'success': False, 'error': 'No password provided'})
    st = bot.stats
    captcha_data = st.get('current_captcha')
    if not captcha_data: return jsonify({'success': False, 'error': 'No active captcha'})
    cash = captcha_data.get('cash', 16000)
    command_template = captcha_data.get('command_template', f"owo autohunt {cash} {{password}}")
    full_command = command_template.replace('{password}', code)
    asyncio.run_coroutine_threadsafe(bot.send_message(full_command, skip_typing=True, priority=True), bot.loop)
    if 'current_captcha' in st: del st['current_captcha']
    st['captchas_solved_today'] = st.get('captchas_solved_today', 0) + 1
    st['captcha_success_count'] = st.get('captcha_success_count', 0) + 1
    state.log_command("CMD", f"Captcha solution sent: {full_command}", bot_name=bot.username)
    return jsonify({'success': True, 'message': f'Captcha solution sent: {full_command}'})

@app.route('/api/captcha/balance', methods=['GET', 'POST'])
@login_required
def captcha_balance():
    account_id = request.args.get('id')
    bot = get_bot(account_id)
    if not bot: return jsonify({'balance': None, 'service': 'unknown', 'error': 'Account not found'}), 404
    from core.defaults import get_api_keys, get_captcha_security_cfg
    sec_cfg = get_captcha_security_cfg(bot.config)
    keys = get_api_keys(bot.config)
    service = str(sec_cfg.get('service', 'yescaptcha') or 'yescaptcha').lower()
    solver_enabled = bool(sec_cfg.get('auto_solve', True))
    api_key = ''
    if request.method == 'POST':
        data = request.json or {}
        if 'service' in data and data['service']:
            service = str(data['service']).lower()
        if 'api_key' in data:
            api_key = data['api_key']

    if service == 'tiered':
        from modules.tiered_solver import TieredCaptchaSolver
        tiered_solver = TieredCaptchaSolver(bot)
        active = tiered_solver.reload()
        if not active:
            return jsonify({
                'balance': None,
                'balances': {},
                'service': 'tiered',
                'enabled': solver_enabled,
                'error': 'No tiered API keys configured',
            })

        async def _collect_tiered_balances():
            results = {}
            for name in active:
                svc = tiered_solver._build_service(name)
                if not svc:
                    continue
                try:
                    results[name] = await svc.get_balance()
                except Exception as exc:
                    results[name] = f"err: {exc}"
            return results

        try:
            future = asyncio.run_coroutine_threadsafe(_collect_tiered_balances(), bot.loop)
            balances = future.result(timeout=15)
            units = {'yescaptcha': 'pts', 'nopecha': 'credits', 'anticaptcha': '$', 'captchaly': '$'}
            parts = []
            for name, val in balances.items():
                unit = units.get(name, '')
                if isinstance(val, (int, float)):
                    fmt = f"${val:.2f}" if unit == '$' else f"{round(val):,} {unit}".strip()
                else:
                    fmt = str(val)
                parts.append(f"{name}: {fmt}")
            return jsonify({
                'balance': " | ".join(parts) if parts else None,
                'balances': balances,
                'service': 'tiered',
                'enabled': solver_enabled,
            })
        except Exception as e:
            return jsonify({'balance': None, 'service': 'tiered', 'error': str(e)})

    if not api_key:
        api_key = keys.get(service, '')
    temp_solver = None
    if service == 'nopecha':
        from modules.services.nopecha import NopeCaptchaService
        temp_solver = NopeCaptchaService(bot, api_key, "")
    elif service == 'anticaptcha':
        from modules.services.anticaptcha import AntiCaptchaService
        temp_solver = AntiCaptchaService(bot, api_key, "")
    elif service == 'captchaly':
        from modules.services.captchaly import CaptchalyService
        temp_solver = CaptchalyService(bot, api_key, "")
    else:
        from modules.services.yescaptcha import YesCaptchaService
        temp_solver = YesCaptchaService(bot, api_key, "")
    try:
        future = asyncio.run_coroutine_threadsafe(temp_solver.get_balance(), bot.loop)
        balance = future.result(timeout=10)
        return jsonify({'balance': balance, 'service': service, 'enabled': solver_enabled})
    except Exception as e:
        return jsonify({'balance': None, 'service': service, 'error': str(e)})

@app.route('/api/captcha/stats')
@login_required
def captcha_stats():
    account_id = request.args.get('id')
    bot = get_bot(account_id)
    if account_id and not bot:
        return jsonify({'error': 'Account not found'}), 404
    st = bot.stats if bot else {}
    solved = st.get('captchas_solved_today', 0)
    success = st.get('captcha_success_count', 0)
    success_rate = 100 if solved == 0 else round((success / max(solved, 1)) * 100)
    return jsonify({'solved': solved, 'success_rate': success_rate})

@app.route('/api/bot/command', methods=['POST'])
@login_required
def bot_command():
    data = request.json
    command = data.get('command', '').strip()
    account_id = data.get('id')
    bot = get_bot(account_id)
    if not bot: return jsonify({'success': False, 'error': 'Account not found'}), 404
    if not command: return jsonify({'success': False, 'error': 'No command provided'})
    asyncio.run_coroutine_threadsafe(bot.send_message(command, skip_typing=True, priority=True), bot.loop)
    state.log_command("CMD", f"Manual command sent: {command}", bot_name=bot.username)
    return jsonify({'success': True, 'message': f'Command sent: {command}'})

_pending_captchas = {}

@app.route('/api/captcha_challenge', methods=['GET'])
@login_required
def get_captcha_challenge():
    account_id = request.args.get('account_id', type=str)
    if account_id and account_id in _pending_captchas:
        return jsonify({'success': True, 'challenge': _pending_captchas[account_id]})
    if _pending_captchas:
        for acc_id, challenge in _pending_captchas.items():
            return jsonify({'success': True, 'challenge': challenge, 'account_id': acc_id})
    return jsonify({'success': False, 'message': 'No captcha pending'})

@app.route('/api/captcha_solve', methods=['POST'])
@login_required
def submit_captcha_solution():
    import socket
    import requests
    data = request.get_json()
    account_id = data.get('account_id', '')
    token = data.get('token', '')
    if not account_id or not token: return jsonify({'success': False, 'error': 'Missing account_id or token'})
    bot = get_bot(account_id)
    if not bot: return jsonify({'success': False, 'error': 'Account not found'}), 404
    headers = {
        "Authorization": bot.token,
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    payload = {"token": token}
    try:
        response = requests.post("https://owobot.com/api/captcha/verify", json=payload, headers=headers, verify=False, timeout=10)
        if response.status_code == 200:
            from modules.web_solver import WebSolver
            WebSolver.mark_verification_done(account_id)
            clear_captcha_challenge(account_id)
            state.log_command("SEC", f"Captcha verified for account {account_id}", "success")
            return jsonify({'success': True, 'message': 'Captcha verified successfully'})
        else:
            state.log_command("SEC", f"Captcha verification failed: {response.text}", "error")
            return jsonify({'success': False, 'error': 'Invalid captcha token'})
    except Exception as e:
        state.log_command("SEC", f"Verification error: {e}", "error")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/captcha/oauth_url', methods=['POST'])
@login_required
def captcha_oauth_url():
    data = request.get_json()
    account_id = data.get('account_id')
    if not account_id: return jsonify({'success': False, 'error': 'Missing account_id'})
    bot = get_bot(account_id)
    if not bot: return jsonify({'success': False, 'error': 'Account not found'}), 404
    import aiohttp
    import asyncio
    auth_url = "https://discord.com/api/v9/oauth2/authorize?client_id=408785106942164992&response_type=code&redirect_uri=https://owobot.com/api/auth/discord/redirect&scope=identify guilds"
    async def get_redirect_url():
        headers = {
            "Authorization": bot.token,
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }
        async with aiohttp.ClientSession(headers=headers) as session:
            auth_payload = {
                "authorize": True,
                "permissions": "0",
                "integration_type": 0,
                "location_context": {"guild_id": "10000", "channel_id": "10000", "channel_type": 10000}
            }
            async with session.post(auth_url, json=auth_payload) as resp:
                if resp.status != 200: return None
                data = await resp.json()
                return data.get("location")
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    redirect_url = loop.run_until_complete(get_redirect_url())
    loop.close()
    if not redirect_url: return jsonify({'success': False, 'error': 'Failed to get OAuth URL'})
    return jsonify({'success': True, 'url': redirect_url})

@app.route('/api/webhook/test', methods=['POST'])
@login_required
def webhook_test():
    """
    Test webhook by rendering a live Crimson Red ``Neura-Self`` template from
    ``config/webhook_templates.json`` and delivering via ``WebhookSender.post_direct``.
    Request: { "account_id": "user_id", "webhook_url": "optional_override" }
    Response: { "success": bool, "status": int, "message": str }
    """
    try:
        from modules.webhook_manager import (
            WEBHOOK_AVATAR_URL,
            WEBHOOK_USERNAME,
            WebhookSender,
            build_template_payload,
            is_valid_webhook_url,
            resolve_webhook_config,
        )

        data = request.json or {}
        account_id = data.get('account_id')
        provided_url = str(data.get('webhook_url') or '').strip()
        bot = get_bot(account_id)
        wh_mgr = getattr(bot, 'webhook_manager', None) if bot else None

        url = provided_url
        if not url and bot:
            cfg = getattr(bot, 'config', {}) or {}
            url = resolve_webhook_config(cfg)['url']
        if not url:
            global_path = os.path.join(state.CONFIG_DIR, 'global_settings.json')
            if os.path.exists(global_path):
                try:
                    with open(global_path, 'r', encoding='utf-8') as f:
                        gcfg = json.load(f)
                    url = resolve_webhook_config(gcfg)['url']
                except Exception:
                    pass

        if not url:
            return jsonify({'success': False, 'status': 400, 'message': 'Webhook URL not configured'})
        if not is_valid_webhook_url(url):
            return jsonify({'success': False, 'status': 400, 'message': 'Webhook URL must be a valid https:// URL'})

        # Render live template from config/webhook_templates.json
        template_path = os.path.join(state.CONFIG_DIR, 'webhook_templates.json')
        template = None
        if os.path.exists(template_path):
            try:
                with open(template_path, 'r', encoding='utf-8') as tf:
                    template = (json.load(tf).get('templates') or {}).get('rare_pet')
            except Exception:
                template = None

        uid_str = str(getattr(bot, 'user_id', None) or (bot.user.id if bot and getattr(bot, 'user', None) else '408785106942164992'))
        uname_str = str(getattr(bot, 'username', None) or WEBHOOK_USERNAME)
        sample_ctx = {
            'userid': uid_str,
            'user_id': uid_str,
            'username': uname_str,
            'rank_code': 'S',
            'rank_emoji': '🌟',
            'rank_label': 'Special',
            'pet_name': 'Neura-Self Test Pet',
            'animal_image_url': '',
            'current_time': datetime.now().strftime('%H:%M:%S • %d/%m/%Y'),
        }
        if isinstance(template, dict):
            payload = build_template_payload(
                template,
                sample_ctx,
                username=WEBHOOK_USERNAME,
                avatar_url=WEBHOOK_AVATAR_URL,
                include_timestamp=True,
            )
        else:
            payload = build_template_payload(
                {
                    'title': '🌟 Bắt Được Pet Hiếm [S]',
                    'description': '▸ **Tài khoản:** `{username}` (<@{userid}>)\n▸ **Pet & Dòng:** 🌟 **{pet_name}** (`Dòng S - Special`)\n▸ **Thời gian:** `{current_time}`',
                    'color': '#DC2626',
                    'footer': 'Neura-Self • Rare Pet Alert',
                },
                sample_ctx,
                username=WEBHOOK_USERNAME,
                avatar_url=WEBHOOK_AVATAR_URL,
                include_timestamp=True,
            )

        async def _send_direct():
            if wh_mgr and hasattr(wh_mgr, '_post_once'):
                st, _ra, _rem, _res = await wh_mgr._post_once(url, payload, None, None)
                return st
            sender = WebhookSender(url, start_worker=False)
            st, _ra, _rem, _res = await sender.post_direct(url, payload)
            return st

        loop = asyncio.new_event_loop()
        try:
            status = loop.run_until_complete(_send_direct())
        finally:
            loop.close()

        success = 200 <= status < 300
        return jsonify({
            'success': success,
            'status': status,
            'message': 'Webhook test delivered' if success else f'Discord returned HTTP {status}'
        })
    except Exception as e:
        return jsonify({'success': False, 'status': 500, 'message': str(e)})

@app.route('/api/captcha/pending', methods=['GET'])
@login_required
def pending_captchas():
    pending = []
    for acc_id, challenge in _pending_captchas.items():
        pending.append({'account_id': acc_id, 'account_name': challenge.get('account_name', acc_id), 'created_at': challenge.get('created_at', time.time())})
    return jsonify({'pending': pending})

def register_captcha_challenge(account_id, challenge_data):
    _pending_captchas[account_id] = {'account_id': account_id, 'created_at': time.time(), **challenge_data}
    state.log_command("SEC", f"Captcha challenge registered for account {account_id}", "info")

def clear_captcha_challenge(account_id):
    if account_id in _pending_captchas:
        _pending_captchas.pop(account_id, None)
        state.log_command("SEC", f"Captcha challenge cleared for account {account_id}", "info")