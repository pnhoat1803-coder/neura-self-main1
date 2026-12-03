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



import discord
from discord.ext import commands
from collections import OrderedDict, deque
import json
import os
import time
import random
import asyncio
import re
import sys
from modules.neura_human import NeuraHuman
from modules.neura_logs import neura_logger
from modules.identity import IdentityManager
from component_v2_neura import setup_interactions
from modules.captcha_solver import setup_solver
from modules.web_solver import setup_web_solver
from modules.webhook_manager import WebhookManager
# from modules.webhook_manager import resolve_activity_webhook_url  # DEPRECATED
from core import deepsleep_manager as deepsleep
import core.state as state
import core.target_filter as target_filter
from core.gateway_options import gateway_options
from core.defaults import (
    build_effective_config,
    deep_merge_inplace,
    get_advanced,
    get_cached_accounts,
    get_cached_global_settings,
    get_cmd_priorities,
    get_farming_cfg,
    get_gambling_game_cfg,
    get_prefix,
    get_reaction_bot_cfg,
    get_shortforms,
    get_social_cfg,
    get_typing_enabled,
)
import aiohttp
import unicodedata
import copy
import logging
import traceback
from rich.console import Console
from rich.align import Align
from modules.file_logger import redact_secrets, write_log_event

_log = logging.getLogger(__name__)
_FRAME_START = re.compile(r'\{"t":(?:"([A-Z_]+)"|null)')
_MESSAGE_EVENTS = ("MESSAGE_CREATE", "MESSAGE_UPDATE")

# Module-level template cache (key: template path, value: (mtime, templates_dict))
_webhook_template_cache: dict[str, tuple[float, dict]] = {}

def _load_webhook_templates(template_path: str) -> dict | None:
    """Load webhook templates with file-change detection (reload only on mtime change)."""
    global _webhook_template_cache
    try:
        mtime = os.path.getmtime(template_path)
        cached_mtime, cached_data = _webhook_template_cache.get(template_path, (0, None))
        if mtime == cached_mtime and cached_data is not None:
            return cached_data
        
        with open(template_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        
        _webhook_template_cache[template_path] = (mtime, data)
        return data
    except Exception:
        return None

class NeuraBot(commands.Bot):
    def __init__(self, token=None, channels=None, proxy_url=None, proxy_auth=None, proxy_label="direct", account_index: int = 0, account_name: str | None = None):
        self.session = None
        self.base_dir = state.BASE_DIR
        self.config_file = os.path.join(state.CONFIG_DIR, 'global_settings.json')
        
        self.console = Console()
        self.aliases = {}
        self.config = {}
        self.accounts = []
        self.token = token
        self.channels = channels or []
        self.proxy_url = proxy_url
        self.proxy_auth = proxy_auth
        self.proxy_label = proxy_label or "direct"
        self.account_index = max(0, int(account_index or 0))
        self.username = str(account_name).strip() if account_name else "Bot"
        self.display_name = self.username
        self.startup_state = "init"
        self.startup_error = None
        self._load_config()
        
        if not self.token or not self.channels:
            if self.accounts:
                primary = self.accounts[0]
                self.token = self.token or primary.get('token')
                self.channels = self.channels or primary.get('channels', [])
        
        self.channel_id = int(self.channels[0]) if self.channels else None
        
        core_cfg = self.config.get('core', {}) if isinstance(self.config, dict) else {}
        self.prefix = get_prefix(self.config)
        self.user_id = core_cfg.get('user_id')
        self.owo_bot_id = str(get_advanced(self.config, 'monitor_bot_id', '408785106942164992'))
        self.owo_user = None
        
        gw_cfg = self.config.get('gateway') if isinstance(self.config, dict) else None
        if gw_cfg is None and isinstance(self.config, dict):
            gw_cfg = (self.config.get('advanced_overrides') or {}).get('gateway')
        self.gateway_lean = bool(gw_cfg.get('lean', True)) if isinstance(gw_cfg, dict) else bool(getattr(gw_cfg, 'lean', True))

        super().__init__(
            command_prefix=self.prefix,
            self_bot=True,
            enable_debug_events=True,
            proxy=proxy_url,
            proxy_auth=proxy_auth,
            **gateway_options(gw_cfg),
        )
        
        self.nickname = None
        self.identifiers = []
        self.identity = IdentityManager(self)
        self.modules = {}
        self.active = True
        self._pause_owners: set[str] = set()
        self.wave_hold_until = None
        self.deepsleep_seen_cycle = -1
        self._recent_message_ids: OrderedDict = OrderedDict()
        self._send_times: deque = deque(maxlen=3)

        try:
            stagger_step = float(get_advanced(self.config, 'first_send_stagger_step', 4.0))
        except (TypeError, ValueError):
            stagger_step = 4.0
        try:
            stagger_cap = float(get_advanced(self.config, 'first_send_stagger_cap', 120.0))
        except (TypeError, ValueError):
            stagger_cap = 120.0
        stagger = min(self.account_index * max(0.0, stagger_step), max(0.0, stagger_cap))
        self.warmup_until = time.time() + 10.0 + stagger + random.uniform(0.0, 2.0)
        self.throttle_until = 0.0
        self.last_sent_time = 0
        self.last_sent_command = ""
        self.command_lock = asyncio.Lock()
        self.min_command_interval = 2.2
        self.command_history = []
        self.neura_ready = False
        self.cmd_cooldowns = {}
        self.cmd_states = {}
        self.neura_queue = asyncio.PriorityQueue()
        self.neura_scheduler_task = None
        self.is_busy = False
        self.grind_active_time = 0.0
        self.last_break_check = 0.0
        self.is_on_break = False
        self.break_lock = asyncio.Lock()

        # Response-gated command progression state
        self.pending_responses: dict = {}
        # Timestamp of last confirmed command activity (send or OwO reply)
        # Used by the self-healing stall watchdog
        self.last_activity_time = time.time()
        self._last_stall_check = 0.0

        
        self.is_mobile = "TERMUX_VERSION" in os.environ or "com.termux" in os.environ.get("PREFIX", "")
        platform = "Mobile (Termux)" if self.is_mobile else "Desktop"
        _log.info(f"Initialized bot on platform: {platform}")
        
    def _log_exception(self, context: str, exc: BaseException) -> None:
        """Log a clear [ERR] summary and full redacted traceback to CLI and errors.jsonl."""
        safe_exc = redact_secrets(f"{type(exc).__name__}: {exc}")
        tb_raw = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        safe_tb = redact_secrets(tb_raw)
        self.log("ERROR", f"[ERR] {context}: {safe_exc}")
        if safe_tb:
            try:
                self.console.print(safe_tb, style="red", markup=False)
            except Exception:
                pass
            write_log_event(
                level="ERROR",
                message=f"[ERR] {context}\n{safe_tb}",
                account=getattr(self, "username", "Bot"),
                category="EXCEPTION",
            )

    def _spawn_background_task(self, coro, name: str):
        """Create a managed background task that never fails silently."""
        task = asyncio.create_task(coro, name=f"{self.username}:{name}")

        def _done_cb(t: asyncio.Task) -> None:
            if t.cancelled():
                return
            exc = t.exception()
            if exc is not None:
                self._log_exception(f"Background task '{name}' crashed", exc)

        task.add_done_callback(_done_cb)
        return task

    def _is_neura_ready(self) -> bool:
        if getattr(self, "neura_ready", False):
            return True
        ready_attr = getattr(self, "is_ready", False)
        return not callable(ready_attr) and bool(ready_attr)

    async def _safe_wait_until_ready(self) -> bool:
        """Wait for ready without throwing RuntimeError if client was not logged in."""
        if getattr(self, "_ready", None) is None:
            return False
        try:
            await self.wait_until_ready()
            return not self.is_closed()
        except RuntimeError:
            return False

    async def setup_hook(self):
        try:
            # Patch OAUTH2_TOKEN_REVOKE KeyError('application_id') in discord.py-self
            try:
                import discord.state as _dstate
                _orig_parse = getattr(_dstate.ConnectionState, 'parse_oauth2_token_revoke', None)
                if _orig_parse is not None:
                    def _safe_parse_oauth2_token_revoke(self_state, data):
                        if 'application_id' not in data:
                            data['application_id'] = data.get('application_id', '0')
                        try:
                            return _orig_parse(self_state, data)
                        except (KeyError, TypeError):
                            pass  # silently ignore malformed event
                    _dstate.ConnectionState.parse_oauth2_token_revoke = _safe_parse_oauth2_token_revoke
            except Exception:
                pass  # library version without this method — no patch needed

            http_timeout = aiohttp.ClientTimeout(total=30, connect=15, sock_connect=15, sock_read=30)
            if self.proxy_url and self.proxy_url.startswith(("socks4://", "socks5://")):
                try:
                    from aiohttp_socks import ProxyConnector
                    connector = ProxyConnector.from_url(self.proxy_url, rdns=True)
                    self.session = aiohttp.ClientSession(connector=connector, timeout=http_timeout)
                except Exception as e:
                    self._log_exception("SOCKS proxy connector setup failed, falling back to direct session", e)
                    self.session = aiohttp.ClientSession(timeout=http_timeout)
            else:
                self.session = aiohttp.ClientSession(timeout=http_timeout)

            self.interactions = setup_interactions(self)
            self.captcha_solver = setup_solver(self)
            self.web_solver = setup_web_solver(self)
            self.webhook_manager = WebhookManager(self)
            self.log("SYS", "Initializing systems...")
            
            try:
                history = state.ht.load_history()
                state.ht.start_session(history, user_id=str(self.user_id or ""))
            except Exception as e:
                self._log_exception("Failed to start history session", e)

            self._spawn_background_task(self._process_pending_commands(), "pending_commands")
            self._spawn_background_task(self.neura_queue_worker(), "neura_queue_worker")
            self._spawn_background_task(self._track_active_time(), "track_active_time")
            # Per-bot activity reports are now handled by fleet-wide summaries in webhook_manager
            # Individual reports can still be triggered manually via webhook_manager.send_activity_report(bot)
            self.neura_scheduler_task = self._spawn_background_task(
                self.neura_scheduler_worker(), "neura_scheduler_worker"
            )
            await self._load_cogs()
        except Exception as e:
            self._log_exception("setup_hook failed", e)
            raise
    
    async def _track_active_time(self):
        if not await self._safe_wait_until_ready():
            return
        while self.active:
            if not self.paused:
                self.grind_active_time += 1.0
            await asyncio.sleep(1.0)

    # Removed _get_activity_webhook_interval_minutes() and _activity_webhook_loop()
    # Fleet-wide summary reports are now centrally scheduled in neura.py via webhook_manager
    # (Individual per-bot reports can still be manually triggered via webhook_manager.send_activity_report(bot))

    async def _process_pending_commands(self):
        await asyncio.sleep(5)
        while True:
            if not self._is_neura_ready():
                await asyncio.sleep(1)
                continue
            
            st = self.stats
            if 'pending_commands' in st and st['pending_commands']:
                pending = st['pending_commands'][:]
                for cmd_data in pending:
                    if time.time() - cmd_data['timestamp'] < 300:
                        success = await self.send_message(cmd_data['command'])
                        if success:
                            st['pending_commands'] = [
                                c for c in st['pending_commands'] 
                                if c['timestamp'] != cmd_data['timestamp']
                            ]
                    else:
                        st['pending_commands'] = [
                            c for c in st['pending_commands'] 
                            if c['timestamp'] != cmd_data['timestamp']
                        ]
            await asyncio.sleep(2)
    
    def get_startup_delay(self, offset=0):
        return random.uniform(5, 15) + offset

    async def on_ready(self):
        try:
            if getattr(self, '_already_ready', False):
                _log.info(f"Reconnected as {self.user.name}")
                return

            self.user_id = str(self.user.id)
            self.username = self.user.name
            self.display_name = self.user.display_name
            self.user_display_name = self.display_name
            
            self.identifiers = [
                self.username.lower(),
                self.display_name.lower(),
                f"<@{self.user_id}>",
                f"<@!{self.user_id}>"
            ]

            if self.user_id not in state.account_stats:
                state.account_stats[self.user_id] = state.get_empty_stats()
            
            st = state.account_stats[self.user_id]
            st['username'] = self.username
            
            self._load_config()

            from modules.web_solver import setup_web_solver
            self.web_solver = setup_web_solver(self)
            self.log("SYS", "WebSolver reinitialized with account-specific settings.")

            if not st.get('uptime_start'):
                st['uptime_start'] = time.time()
            
            for counter in ['hunt_count', 'battle_count', 'owo_count', 'total_cmd_count', 'other_count', 'captchas_solved', 'bans_detected', 'warnings_detected']:
                if counter not in st: st[counter] = 0
                
            if 'cowoncy_history' not in st: st['cowoncy_history'] = []
            
            self.log("SYS", f"Ready as {self.username} (Display: {self.display_name})")
            
            self.cmd_states.clear()
            
            for cog in self.cogs.values():
                if hasattr(cog, 'register_actions'):
                    try:
                        await cog.register_actions()
                    except Exception as e:
                        self._log_exception(f"Failed to register {type(cog).__name__} actions", e)

            active_cmds = [f"{k}({v['delay']}s)" for k, v in self.cmd_states.items()]
            self.log("DEBUG", f"Active Scheduler: {', '.join(active_cmds) if active_cmds else 'None'}")
            
            self.interactions = setup_interactions(self)
            self.web_solver = setup_web_solver(self)
            
            self.log("INFO", f"Channel: {self.channel_id}")
            
            self.neura_ready = True
            self._already_ready = True
            self.startup_state = "ready"
            self.startup_error = None
            await self._subscribe_farm_guild()
            
            if not getattr(self, "_initial_cash_sync_scheduled", False):
                self._initial_cash_sync_scheduled = True
                self._spawn_background_task(self._initial_cash_sync(), "initial_cash_sync")
            
            if self.session is None:
                http_timeout = aiohttp.ClientTimeout(total=30, connect=15, sock_connect=15, sock_read=30)
                self.session = aiohttp.ClientSession(timeout=http_timeout)
        except Exception as e:
            self.startup_state = "failed"
            self.startup_error = f"on_ready failed: {type(e).__name__}"
            self._log_exception("on_ready failed", e)

    async def _initial_cash_sync(self) -> None:
        """Queue an automatic ``owo cash`` check shortly after startup warmup if enabled."""
        try:
            cb_cfg = get_farming_cfg(self.config, "check_balance")
            if not cb_cfg.get("enabled", True) or not cb_cfg.get("sync_on_startup", True):
                return
            wait_sec = max(0.0, float(getattr(self, "warmup_until", 0.0) or 0.0) - time.time())
            wait_sec += random.uniform(1.5, 3.5)
            await asyncio.sleep(wait_sec)
            if not self.active or not self._is_neura_ready() or self.paused:
                return
            # Re-check live config after warmup sleep in case user toggled it off
            cb_cfg = get_farming_cfg(self.config, "check_balance")
            if not cb_cfg.get("enabled", True) or not cb_cfg.get("sync_on_startup", True):
                return
            st = state.account_stats.get(str(self.user_id or ""), {})
            if st.get("cash_synced"):
                return
            cmd = self._fix_command("cash")
            await self.neura_enqueue(cmd, priority=1, skip_typing=True)
            self.log("SYS", f"Startup balance check queued ({cmd})")
        except asyncio.CancelledError:
            return
        except Exception as e:
            self.log("WARN", f"Startup balance check failed: {e}")

    async def on_command_error(self, ctx, error):
        if isinstance(error, commands.CommandNotFound):
            return
        self.log("ERROR", f"Command error: {error}")
    
    async def await_deepsleep(self) -> None:
        """Pause command dispatch during a global DeepSleep window without disconnecting."""
        if not deepsleep.holding(self):
            return
        sleeping = deepsleep.sleeping()
        cycle = deepsleep.cycle()
        if sleeping:
            self.log("STEALTH", f"DeepSleep enter (cycle {cycle})")
        await deepsleep.wait_until_awake(
            self.account_index,
            captcha_active=lambda: deepsleep.captcha_in_progress(self),
        )
        self.last_activity_time = time.time()
        if sleeping and not deepsleep.sleeping() and self.deepsleep_seen_cycle != cycle:
            self.deepsleep_seen_cycle = cycle
            delay = deepsleep.wake_delay(self.account_index)
            self.log("STEALTH", f"DeepSleep exit (wake delay {delay:.1f}s)")

    async def _subscribe_farm_guild(self) -> None:
        """When gateway_lean is on, explicitly subscribe only to the farm channel's guild."""
        if not getattr(self, "gateway_lean", False):
            return
        ch = self.get_channel(self.channel_id) if self.channel_id else None
        guild = getattr(ch, "guild", None)
        if guild is not None and getattr(guild, "id", None) is not None and hasattr(self, "get_guild"):
            guild = self.get_guild(guild.id) or guild
        if guild is None or not hasattr(guild, "subscribe"):
            return
        try:
            await guild.subscribe(typing=True, activities=False, threads=False, member_updates=False)
        except Exception:
            pass

    def dispatch(self, event, /, *args, **kwargs):
        if event == "socket_raw_receive" and args and isinstance(args[0], str) and target_filter.lean_on(self):
            raw = args[0]
            frame = _FRAME_START.match(raw, 0, 300)
            if frame is not None and frame.group(1) not in _MESSAGE_EVENTS:
                return
            try:
                parsed = json.loads(raw)
                if parsed.get("t") not in _MESSAGE_EVENTS:
                    return
                if not target_filter.raw_message_wanted(self, parsed.get("d")):
                    return
            except Exception:
                pass
        elif event == "message" and args:
            if not target_filter.event_wanted(self, event, args):
                return
            message_id = getattr(args[0], "id", None)
            if message_id is not None:
                if message_id in self._recent_message_ids:
                    return
                self._recent_message_ids[message_id] = True
                if len(self._recent_message_ids) > 5000:
                    self._recent_message_ids.popitem(last=False)
        elif event in ("message_edit", "raw_message_edit") and not target_filter.event_wanted(self, event, args):
            return
        return super().dispatch(event, *args, **kwargs)

    async def _send_safe(self, content, skip_typing=False, target_channel_id=None, priority=False):
        if not content or not self._is_neura_ready():
            return False
            
        content = self._fix_command(content)

        async with self.command_lock:
            current_time = time.time()
            if current_time < self.warmup_until:
                 await asyncio.sleep(max(0.1, self.warmup_until - current_time))

            while (self.paused or time.time() < self.throttle_until) and self.active:
                if self.paused or self.throttle_until == float('inf'):
                    self.log("INFO", "Safety Pause: Paused until manually resumed or captcha solved")
                    while (self.paused or self.throttle_until == float('inf')) and self.active:
                        await asyncio.sleep(1)
                else:
                    wait_time = self.throttle_until - time.time()
                    self.log("INFO", f"Safety Pause: Resuming in {round(wait_time, 1)}s (Waiting for OwO Slow-Down)")
                    while time.time() < self.throttle_until and not self.paused and self.throttle_until != float('inf') and self.active:
                        rem = self.throttle_until - time.time()
                        if rem <= 0:
                            break
                        await asyncio.sleep(min(1.0, rem))
                    if not self.paused and self.throttle_until != float('inf') and self.active:
                        await asyncio.sleep(0.1)

            if not self.active or self.paused:
                return False

            await self.await_deepsleep()
            await NeuraHuman.check_and_run_human_break(self)
            if not self.active or self.paused:
                return False

            typing_enabled = get_typing_enabled(self.config)
            bc_raw = get_advanced(self.config, "between_commands", [1.5, 3.0])
            try:
                if isinstance(bc_raw, (list, tuple)) and len(bc_raw) >= 2:
                    bc_lo, bc_hi = sorted((max(0.0, float(bc_raw[0])), max(0.0, float(bc_raw[1]))))
                else:
                    bc_lo = bc_hi = max(0.0, float(bc_raw))
            except (TypeError, ValueError):
                bc_lo, bc_hi = 1.5, 3.0
            wait_limit = random.uniform(min(bc_lo, 0.8), min(bc_hi, 1.5)) if priority else random.uniform(bc_lo, bc_hi)

            now = time.time()
            elapsed = now - self.last_sent_time
            if elapsed < wait_limit:
                rem_wait = wait_limit - elapsed
                while rem_wait > 0 and self.active and not self.paused:
                    sleep_dur = min(1.0, rem_wait)
                    await asyncio.sleep(sleep_dur)
                    rem_wait -= sleep_dur

            # 3-commands-in-5s sliding window burst guard
            now_win = time.time()
            while self._send_times and (now_win - self._send_times[0]) >= 5.0:
                self._send_times.popleft()
            if len(self._send_times) >= 3:
                burst_wait = max(0.0, 5.0 - (now_win - self._send_times[0])) + random.uniform(0.05, 0.35)
                while burst_wait > 0 and self.active and not self.paused:
                    step = min(1.0, burst_wait)
                    await asyncio.sleep(step)
                    burst_wait -= step
                self._send_times.clear()

            if not self.active or self.paused:
                return False

            c_id = target_channel_id or self.channel_id
            channel = self.get_channel(c_id)
            if not channel:
                try:
                    channel = await self.fetch_channel(c_id)
                except Exception as e:
                    self.log("ERROR", f"Failed to fetch channel {c_id}: {e}")
                    return False
            
            if not channel or not self.active or self.paused:
                return False
            
            try:
                if typing_enabled and not skip_typing:
                    sent_ok = await NeuraHuman.neura_send(self, channel, content)
                    if not sent_ok:
                        return False
                else:
                    await channel.send(content)
                    
                self.last_sent_time = time.time()
                self._send_times.append(self.last_sent_time)
                short_cmd = content[:30] + "..." if len(content) > 30 else content
                typing_str = ""
                if getattr(self, 'last_typing_time', None):
                    typing_str = f" ({self.last_typing_time}s)"
                    self.last_typing_time = None
                self.log("CMD", f"Sent: {short_cmd}{typing_str}")
                return True
            except Exception as e:
                self.log("ERROR", f"Send failed: {str(e)}")
                return False
    
    def _fix_command(self, command):
        cmd = (command or "").strip()
        if not cmd:
            return ""
        if cmd.lower() == "owo":
            return "owo"
        if cmd.lower().startswith("owo owo"):
            cmd = cmd[4:].strip()

        known = [
            'hunt', 'battle', 'curse', 'huntbot', 'daily', 'cookie',
            'quest', 'checklist', 'cf', 'slots', 'bj', 'blackjack', 'autohunt', 'upgrade',
            'sacrifice', 'team', 'zoo', 'use', 'inv', 'sell', 'crate',
            'lootbox', 'run', 'pup', 'piku', 'pray', 'cash', 'level', 'buy', 'ab',
            'h', 'b', 's', 'hb', 'sc', 'lb', 'wc', 'fight', 'slot', 'rep', 'sac', 'shop',
        ]

        shortforms = getattr(self, "shortforms", None) or {}
        for k, sf in shortforms.items():
            if k not in known:
                known.append(k)
            if sf not in known:
                known.append(sf)

        raw_prefix = getattr(self, "prefix", "owo ")
        if raw_prefix is None:
            raw_prefix = "owo "
        has_trailing_space = bool(raw_prefix) and raw_prefix[-1].isspace()
        prefix_base = raw_prefix.rstrip()
        prefix_lower = prefix_base.lower()
        sep = " " if has_trailing_space else ""

        def _apply_shortform(token):
            tok_low = token.lower()
            if tok_low in shortforms:
                for section in ("commands", "farming", "gambling", "economy", "automation"):
                    if self.config.get(section, {}).get(tok_low, {}).get('use_shortform', False):
                        return shortforms[tok_low]
            return token

        def _format_cmd(first_tok, rest_args):
            first_out = _apply_shortform(first_tok)
            arg_str = f" {rest_args.strip()}" if rest_args and rest_args.strip() else ""
            if prefix_base:
                return f"{prefix_base}{sep}{first_out}{arg_str}"
            return f"{first_out}{arg_str}"

        cmd_lower = cmd.lower()

        # 1. Command already starts with configured prefix (spaced or unspaced)
        if prefix_lower and cmd_lower.startswith(prefix_lower) and len(cmd_lower) > len(prefix_lower):
            after = cmd[len(prefix_lower):]
            if after[0].isspace():
                rest = after.strip()
                parts = rest.split(None, 1)
                if parts and parts[0].lower() in known:
                    return _format_cmd(parts[0], parts[1] if len(parts) > 1 else "")
                return cmd
            else:
                parts = after.split(None, 1)
                if parts and parts[0].lower() in known:
                    return _format_cmd(parts[0], parts[1] if len(parts) > 1 else "")

        # 2. Internal cogs passing hardcoded "owo <cmd>" when prefix is e.g. "o" / "o " / "uwu"
        if prefix_lower and prefix_lower != "owo" and cmd_lower.startswith("owo "):
            rest = cmd[4:].strip()
            parts = rest.split(None, 1)
            if parts and parts[0].lower() in known:
                return _format_cmd(parts[0], parts[1] if len(parts) > 1 else "")

        # 3. Bare command without prefix (e.g. "h", "hunt", "b", "cf h 50", "daily")
        parts = cmd.split(None, 1)
        if parts and parts[0].lower() in known:
            return _format_cmd(parts[0], parts[1] if len(parts) > 1 else "")

        return cmd
    
    async def send_message(self, content, skip_typing=False, priority=False, target_channel_id=None):
        if not self.active:
            return False
        if self.paused:
            return False
        
        if state.checking_gems.get(self.user_id):
            cmd_clean = content.lower().strip()
            if "hunt" in cmd_clean or "battle" in cmd_clean:
                if "huntbot" not in cmd_clean and "autohunt" not in cmd_clean:
                    return False

        fixed_content = self._fix_command(content)
        self.last_sent_command = fixed_content
        
        success = await self._send_safe(fixed_content, skip_typing=skip_typing, target_channel_id=target_channel_id, priority=priority)
        return success
    
    @property
    def stats(self):
        if not hasattr(self, '_connection') or not self.user: return {}
        uid = str(self.user.id)
        if uid not in state.account_stats:
            state.account_stats[uid] = state.get_empty_stats()
            state.account_stats[uid]['username'] = self.username
        return state.account_stats[uid]

    def get_telemetry_snapshot(self) -> dict:
        """
        Collect rich per-account state telemetry for webhook account_summary embeds.
        Returns dict with keys: username, state, uptime_hhmm, stats, gems_status, quest_summary, huntbot_summary, inventory.
        """
        st = self.stats
        
        # State label
        if getattr(self, "is_on_break", False):
            state_label = "`Sleeping`"
        elif self.paused:
            state_label = "`Paused`"
        elif "captcha" in self._pause_owners:
            state_label = "`Captcha`"
        else:
            state_label = "`Farming`"
        
        # Uptime HH:MM
        start_ts = st.get("uptime_start") or state.active_session_start or time.time()
        try:
            elapsed = max(0, int(time.time() - float(start_ts)))
        except (TypeError, ValueError):
            elapsed = 0
        uptime_hhmm = f"{elapsed // 3600:02d}:{(elapsed % 3600) // 60:02d}"
        
        # Gems status
        cfg = getattr(self, "config", {}) or {}
        gems_cfg = cfg.get("commands", {}).get("gems", {})
        if isinstance(gems_cfg, dict) and not gems_cfg.get("enabled", True):
            gems_status = "Disabled"
        else:
            uid = str(getattr(self, "user_id", "") or "")
            used = int(st.get("gems_used", 0) or 0)
            missing = state.missing_gems_cache.get(uid, []) if uid else []
            if missing:
                gems_status = f"{used} used ({len(missing)} missing)"
            elif used > 0:
                gems_status = f"Active ({used} used)"
            else:
                gems_status = "Ready"
        
        # Quests summary
        quests = st.get("quest_data", [])
        if not isinstance(quests, list):
            quests = []
        quest_summary = {
            "total": len(quests),
            "completed": sum(1 for q in quests if isinstance(q, dict) and q.get("completed", False)),
        }
        
        # HuntBot summary (placeholder — will be populated by huntbot cog if active)
        huntbot_summary = {
            "enabled": bool(cfg.get("commands", {}).get("huntbot", {}).get("enabled", False)),
            "ready": False,
            "ready_in_seconds": None,
        }
        
        # Inventory (placeholder — will be populated by auto_open/response_handler tracking)
        inventory = {
            "lootboxes": st.get("lootbox_count", 0),
            "weapon_crates": st.get("weapon_crate_count", 0),
            "rings": st.get("ring_count", 0),
        }
        
        # Cash sync: unsynced until a real balance has been parsed
        cash_synced = bool(st.get("cash_synced", st.get("current_cash") is not None))

        return {
            "username": self.username or "Unknown",
            "state": state_label,
            "uptime_hhmm": uptime_hhmm,
            "stats": st,
            "cash_synced": cash_synced,
            "gems_status": gems_status,
            "quest_summary": quest_summary,
            "huntbot_summary": huntbot_summary,
            "inventory": inventory,
        }

    def log(self, log_type, message):
        neura_logger.log(self, log_type, message)

    def _desired_cog_map(self) -> dict[str, bool]:
        """Return {cog_filename_stem: should_load} based on active config."""
        cfg = self.config if isinstance(self.config, dict) else {}

        def farm_on(name: str) -> bool:
            return bool(get_farming_cfg(cfg, name).get("enabled", False))

        def social_on(name: str) -> bool:
            return bool(get_social_cfg(cfg, name).get("enabled", False))

        def gamble_on(name: str) -> bool:
            return bool(get_gambling_game_cfg(cfg, name).get("enabled", False))

        open_cfg = get_farming_cfg(cfg, "crates")
        open_on = bool(
            open_cfg.get("enabled", False)
            and (
                open_cfg.get("open_crates", (open_cfg.get("crate") or {}).get("enabled", False))
                or open_cfg.get("open_lootboxes", (open_cfg.get("lootbox") or {}).get("enabled", False))
            )
        )

        sell_sac_cfg = get_farming_cfg(cfg, "sell_sacrifice")
        sell_on = bool(sell_sac_cfg.get("sell_enabled", (sell_sac_cfg.get("sell") or {}).get("enabled", False)))
        sac_on = bool(sell_sac_cfg.get("sacrifice_enabled", (sell_sac_cfg.get("sacrifice") or {}).get("enabled", False)))

        av_cfg = dict(get_social_cfg(cfg, "auto_vote"))
        cmd_av = (cfg.get("commands") or {}).get("auto_vote")
        if isinstance(cmd_av, dict) and "enabled" in cmd_av and cmd_av["enabled"] is not None:
            av_on = bool(cmd_av["enabled"])
        else:
            av_on = bool(av_cfg.get("enabled", False))

        rb_cfg = get_reaction_bot_cfg(cfg)

        return {
            # Core / always-required cogs
            "control": True,
            "cooldown_manager": True,
            "others": True,
            "response_handler": True,
            "security": True,
            # Feature cogs (loaded only when enabled)
            "auto_open": open_on,
            "auto_vote": av_on,
            "boss": social_on("boss"),
            "c_p": social_on("curse") or social_on("pray"),
            "channelswitch": social_on("channel_switch"),
            "cookie": social_on("cookie"),
            "daily": social_on("daily"),
            "gambling": gamble_on("coinflip") or gamble_on("slots") or gamble_on("blackjack"),
            "gems": farm_on("gems"),
            "giveaway": social_on("giveaway"),
            "grinding": farm_on("hunt") or farm_on("battle") or farm_on("owo"),
            "huntbot": farm_on("huntbot"),
            "level_quotes": social_on("level_chat"),
            "quest": farm_on("quests"),
            "reactionbot": bool(rb_cfg.get("enabled", False)),
            "rpp": social_on("rpp"),
            "sell_sac": sell_on or sac_on,
            "shop": farm_on("shop") or farm_on("check_balance"),
        }

    async def _load_cogs(self):
        cogs_dir = os.path.join(self.base_dir, 'cogs')
        desired = self._desired_cog_map()
        for filename in sorted(os.listdir(cogs_dir)):
            if filename.endswith('.py'):
                cog_name = filename[:-3]
                if not desired.get(cog_name, True):
                    continue
                try:
                    await self.load_extension(f'cogs.{cog_name}')
                    self.log("SYS", f"Loaded {filename}")
                except Exception as e:
                    self._log_exception(f"Failed to load cog {filename}", e)

    async def _reconcile_cogs(self) -> list[str]:
        """Dynamically load newly enabled cogs and unload newly disabled cogs."""
        desired = self._desired_cog_map()
        loaded_now: list[str] = []
        for cog_name, should_run in desired.items():
            ext = f"cogs.{cog_name}"
            is_loaded = ext in self.extensions
            if should_run and not is_loaded:
                try:
                    await self.load_extension(ext)
                    loaded_now.append(cog_name)
                    self.log("SYS", f"Loaded {cog_name}.py (Live Sync)")
                except Exception as e:
                    self._log_exception(f"Failed to load cog {cog_name}.py", e)
            elif not should_run and is_loaded:
                try:
                    await self.unload_extension(ext)
                    self.log("SYS", f"Unloaded {cog_name}.py (Disabled)")
                except Exception as e:
                    self._log_exception(f"Failed to unload cog {cog_name}.py", e)
        return loaded_now
    
    def _collect_changed_paths(self, old, new, prefix=""):
        """Return dotted paths that differ between two config dicts."""
        changed = set()
        if not isinstance(old, dict) or not isinstance(new, dict):
            p = prefix.rstrip(".")
            if p and old != new:
                changed.add(p)
            return changed
        for key in set(old.keys()) | set(new.keys()):
            path = f"{prefix}{key}" if prefix else key
            ov, nv = old.get(key), new.get(key)
            if isinstance(ov, dict) and isinstance(nv, dict):
                sub = self._collect_changed_paths(ov, nv, f"{path}.")
                if sub:
                    changed.add(path)
                    changed.update(sub)
            elif ov != nv:
                changed.add(path)
        return changed

    def _cogs_for_config_changes(self, changed_paths):
        """Map changed config paths to cog class names that need register_actions."""
        cog_names = set()
        cmd_to_cog = {
            "owo": "Grinding", "hunt": "Grinding", "battle": "Grinding",
            "coinflip": "Gambling", "slots": "Gambling", "blackjack": "Gambling",
            "curse": "NeuraCursePray", "pray": "NeuraCursePray",
            "shop": "Shop", "check_balance": "Shop", "cash": "Shop", "huntbot": "HuntBot", "daily": "Daily",
            "quest": "Quest", "quests": "Quest", "rpp": "RPP", "cookie": "Cookie",
            "level_grind": "LevelQuotes", "level_chat": "LevelQuotes",
            "giveaway": "Giveaway", "boss": "Boss", "auto_vote": "AutoVote",
            "channel_switch": "ChannelSwitch",
            "gems": "NeuraGems", "crates": "AutoOpen", "auto_open": "AutoOpen",
        }
        top_to_cog = {
            "reactionBot": "ReactionBot",
            "security": "Security",
            "webhook": "Security",
            "captcha_and_security": "Security",
            "boss": "Boss",
            "utilities": "ChannelSwitch",
            "level_grind": "LevelQuotes",
            "auto_vote": "AutoVote",
            "giveaway": "Giveaway",
            "gambling": "Gambling",
        }
        for path in changed_paths:
            parts = path.split(".")
            top = parts[0]
            if top in ("commands", "farming", "social_and_routines"):
                if len(parts) >= 2:
                    cog_names.add(cmd_to_cog.get(parts[1], "Grinding"))
                else:
                    cog_names.update(cmd_to_cog.values())
            elif top == "general" and len(parts) >= 2 and parts[1] == "reaction_bot":
                cog_names.add("ReactionBot")
            elif top in top_to_cog:
                cog_names.add(top_to_cog[top])
        return cog_names

    def _prune_disabled_scheduler_cmds(self):
        """Remove scheduler entries for commands that are now disabled."""
        def farm_on(name):
            return bool(get_farming_cfg(self.config, name).get("enabled", False))

        def social_on(name):
            return bool(get_social_cfg(self.config, name).get("enabled", False))

        def gamble_on(name):
            return bool(get_gambling_game_cfg(self.config, name).get("enabled", False))

        rules = [
            ("owo", farm_on("owo")),
            ("hunt", farm_on("hunt")),
            ("battle", farm_on("battle")),
            ("coinflip", gamble_on("coinflip")),
            ("slots", gamble_on("slots")),
            ("blackjack", gamble_on("blackjack")),
            ("cursepray", social_on("curse") or social_on("pray")),
            ("daily", social_on("daily")),
            ("quest", farm_on("quests")),
            ("rpp", social_on("rpp")),
            ("cookie", social_on("cookie")),
            ("huntbot", farm_on("huntbot")),
            ("shop_buy", farm_on("shop")),
            ("shop_cash_sync", farm_on("shop")),
            ("check_balance", farm_on("check_balance")),
            ("level_quotes", social_on("level_chat")),
            ("channelswitch", social_on("channel_switch")),
        ]
        for cmd_id, is_on in rules:
            if not is_on and cmd_id in self.cmd_states:
                del self.cmd_states[cmd_id]

    async def sync_settings(self, new_config):
        """Merge settings and only refresh scheduler modules that actually changed."""
        old_config = copy.deepcopy(self.config)
        self._load_config()
        self._deep_merge(self.config, new_config)

        self.prefix = get_prefix(self.config)
        if hasattr(self, "_connection"):
            self.command_prefix = self.prefix

        changed = self._collect_changed_paths(old_config, self.config)
        if not changed:
            self.log("SYS", "Settings saved (no changes detected).")
            return

        cogs_to_refresh = self._cogs_for_config_changes(changed)
        newly_loaded = await self._reconcile_cogs()
        if newly_loaded:
            for cog in self.cogs.values():
                if getattr(cog, "__module__", "").split(".")[-1] in newly_loaded:
                    cogs_to_refresh.add(type(cog).__name__)

        scheduler_paths = {
            p for p in changed
            if p in ("commands", "farming", "social_and_routines", "gambling", "reactionBot", "level_grind")
            or p.startswith(("commands.", "farming.", "social_and_routines.", "gambling.", "utilities.", "reactionBot.", "general.reaction_bot"))
        }

        if scheduler_paths:
            self._prune_disabled_scheduler_cmds()
            for cog in self.cogs.values():
                name = type(cog).__name__
                if name in cogs_to_refresh and hasattr(cog, "register_actions"):
                    try:
                        await cog.register_actions()
                    except Exception as e:
                        self.log("ERROR", f"Failed to refresh {name}: {e}")
            self.log("SYS", f"Settings updated ({len(changed)} change(s)). Scheduler modules refreshed: {', '.join(sorted(cogs_to_refresh)) or 'none'}")
        else:
            for cog in self.cogs.values():
                name = type(cog).__name__
                if name in cogs_to_refresh and hasattr(cog, "register_actions"):
                    try:
                        await cog.register_actions()
                    except Exception as e:
                        self.log("ERROR", f"Failed to refresh {name}: {e}")
            self.log("SYS", f"Settings updated ({len(changed)} change(s), no scheduler restart).")

        active_cmds = [f"{k}({round(v['delay'], 1)}s)" for k, v in self.cmd_states.items()]
        self.log("DEBUG", f"Active Scheduler: {', '.join(active_cmds) if active_cmds else 'None'}")

    def _deep_merge(self, base, override):
        return deep_merge_inplace(base, override)

    def _load_config(self):
        try:
            from utils.config_migrator import is_legacy_config, migrate_and_compact_account_override, migrate_to_v245_schema

            global_cfg = {}
            raw_global = get_cached_global_settings(self.config_file)
            if isinstance(raw_global, dict):
                if is_legacy_config(raw_global):
                    global_cfg = migrate_to_v245_schema(raw_global)
                else:
                    global_cfg = raw_global

            uid = getattr(self, 'user_id', None)
            if not uid and hasattr(self, '_connection') and self.user:
                uid = str(self.user.id)

            # Auto-detect mode: if <uid>_settings.json exists, use per-account; else shared
            user_override = {}
            if uid:
                user_config_file = os.path.join(state.CONFIG_DIR, f'{uid}_settings.json')
                if os.path.exists(user_config_file):
                    # Per-account mode: file exists for this account
                    try:
                        with open(user_config_file, 'r', encoding='utf-8') as f:
                            raw_user = json.load(f)
                        if isinstance(raw_user, dict):
                            if is_legacy_config(raw_user):
                                user_override = migrate_and_compact_account_override(
                                    build_effective_config(global_cfg), raw_user
                                )
                            else:
                                user_override = raw_user
                        if user_override:
                            self.log("SYS", f"[per_account mode] Loaded sparse overrides: {uid}_settings.json")
                        else:
                            self.log("SYS", f"[per_account mode] Inheriting global settings: {uid}_settings.json empty")
                    except Exception as e:
                        self.log("ERROR", f"[per_account mode] Failed to load {uid}_settings.json: {e}")
                else:
                    # Shared mode (default): no per-account file
                    self.log("SYS", f"[shared mode] Using global settings for all accounts: global_settings.json")
            else:
                self.log("SYS", f"[shared mode] Using global settings: global_settings.json")

            # Layering: core/defaults.py <- config/global_settings.json <- config/<uid>_settings.json (if file exists)
            self.config = build_effective_config(global_cfg, user_override)

            account_file = os.path.join(self.base_dir, 'config', 'accounts.json')
            self.accounts = get_cached_accounts(account_file)

            if self.accounts:
                current_acc = None
                if uid:
                    current_acc = next((a for a in self.accounts if str(a.get('id', a.get('user_id', ''))) == uid), None)
                if not current_acc and self.token:
                    current_acc = next((a for a in self.accounts if a.get('token') == self.token), None)
                
                if current_acc:
                    new_channels = current_acc.get('channels', [])
                    if new_channels != self.channels:
                        self.channels = new_channels
                        if self.channels:
                            if str(self.channel_id) not in [str(c) for c in self.channels]:
                                self.channel_id = int(self.channels[0])
                                self.log("SYS", f"Channel rotated to {self.channel_id} (Config Update)")
                        self.log("SYS", f"Channels updated from accounts.json: {len(self.channels)} available")
                
                elif not self.channels:
                    primary = self.accounts[0]
                    self.channels = primary.get('channels', [])
                    self.channel_id = int(self.channels[0]) if self.channels else None

            self.shortforms = get_shortforms(state.CONFIG_DIR)
            self.prefix = get_prefix(self.config)
            if hasattr(self, '_connection'):
                self.command_prefix = self.prefix

        except Exception as e:
            print(f"Error loading config: {e}")
            self.config = build_effective_config({})


    def pause(self, owner: str = "manual") -> None:
        """Pause this bot on behalf of ``owner``."""
        self._pause_owners.add(str(owner or "manual"))

    def resume(self, owner: str | None = None, *, force: bool = False) -> bool:
        """Clear pause ownership and return True if no pause owners remain."""
        if force:
            self._pause_owners.clear()
        elif owner is not None:
            self._pause_owners.discard(str(owner))
        else:
            self._pause_owners.discard("manual")
            self._pause_owners.discard("legacy")

        # Infinite throttle is ONLY valid while a captcha pause is held.
        # Clearing the captcha owner must immediately release the inf throttle.
        import math
        if "captcha" not in self._pause_owners and math.isinf(getattr(self, "throttle_until", 0.0)):
            self.throttle_until = 0.0

        return not bool(self._pause_owners)

    def unpause(self, owner: str | None = None, *, force: bool = False) -> bool:
        """Alias of :meth:`resume` kept for readability at call sites."""
        return self.resume(owner, force=force)

    MAX_TRANSIENT_THROTTLE = 45.0

    def apply_transient_throttle(self, seconds: float) -> float:
        """Apply a bounded global throttle (never exceeds MAX_TRANSIENT_THROTTLE)."""
        capped = min(max(0.0, float(seconds)), self.MAX_TRANSIENT_THROTTLE)
        self.throttle_until = time.time() + capped
        return capped

    def is_paused_by(self, owner: str) -> bool:
        """Return True when ``owner`` currently holds a pause on this bot."""
        return str(owner) in self._pause_owners

    @property
    def paused(self) -> bool:
        return bool(self._pause_owners)

    @paused.setter
    def paused(self, value: bool) -> None:
        if value:
            self.pause("legacy")
        else:
            self.resume("legacy")
            self._pause_owners.discard("manual")

    def get_http_proxy_kwargs(self) -> dict:
        """Return aiohttp request proxy kwargs for HTTP/HTTPS proxies; {} for SOCKS/direct."""
        if self.proxy_url and str(self.proxy_url).startswith(("http://", "https://")):
            kwargs = {"proxy": self.proxy_url}
            if self.proxy_auth is not None:
                kwargs["proxy_auth"] = self.proxy_auth
            return kwargs
        return {}

    # --- Response-gated command progression helpers ---

    _TRACKED_RESPONSE_CMDS = frozenset([
        "hunt", "battle", "owo", "daily", "cookie", "cursepray",
        "coinflip", "slots", "blackjack",
    ])

    def mark_awaiting_response(self, cmd_key: str, channel_id: int = 0) -> None:
        """Record that *cmd_key* was just dispatched and OwO reply is expected."""
        if cmd_key not in self._TRACKED_RESPONSE_CMDS:
            return
        self.pending_responses[cmd_key] = {
            "sent_at": time.time(),
            "channel_id": channel_id or self.channel_id,
            "attempts": 0,
            "acknowledged": False,
        }
        self.last_activity_time = time.time()

    def acknowledge_response(self, cmd_key: str | None = None) -> None:
        """Mark pending command as acknowledged when OwO replies."""
        if cmd_key and cmd_key in self.pending_responses:
            entry = self.pending_responses.pop(cmd_key)
            if cmd_key in self.cmd_states:
                self.cmd_states[cmd_key]["last_ran"] = time.time()
        elif cmd_key is None and self.pending_responses:
            # Acknowledge the oldest un-acked pending command
            oldest_key = min(
                self.pending_responses,
                key=lambda k: self.pending_responses[k]["sent_at"],
            )
            self.pending_responses.pop(oldest_key, None)
            if oldest_key in self.cmd_states:
                self.cmd_states[oldest_key]["last_ran"] = time.time()
        self.last_activity_time = time.time()

    def _run_stall_watchdog(self) -> None:
        """Self-healing: clear stuck flags when no activity for stall_recovery_seconds."""
        now = time.time()
        stall_seconds = float(get_advanced(self.config, "stall_recovery_seconds", 90.0))
        if now - self._last_stall_check < 15.0:
            return
        self._last_stall_check = now

        on_break = getattr(self, "is_on_break", False) is True
        if not self._is_neura_ready() or self.paused or on_break or deepsleep.holding(self):
            if self.paused or on_break or deepsleep.holding(self):
                self.last_activity_time = now
            return
        # Need at least one enabled command
        if not self.cmd_states:
            return
        if now - self.last_activity_time < stall_seconds:
            return

        # Stall detected
        self.log("RECOVERY", f"No activity for {int(now - self.last_activity_time)}s — clearing stuck state")
        self.pending_responses.clear()

        for cmd_id, st in self.cmd_states.items():
            if st.get("in_queue"):
                st["in_queue"] = False

        uid = getattr(self, "user_id", None)
        if uid:
            state.checking_gems[uid] = False

        # Reset finite stale throttle (but never clear inf — that's captcha-only)
        import math
        if not math.isinf(self.throttle_until) and self.throttle_until > 0 and now > self.throttle_until:
            self.throttle_until = 0.0

        self.last_activity_time = now

    async def _startup_watchdog(self, timeout_seconds: float = 30.0) -> None:
        """Alert CLI and errors.jsonl if Discord login/gateway handshake stalls beyond timeout."""
        try:
            await asyncio.sleep(max(1.0, float(timeout_seconds)))
            if not self._is_neura_ready() and self.startup_error is None and self.active:
                route = f"via {self.proxy_label}" if self.proxy_label != "direct" else "direct connection"
                msg = (
                    f"[ERR] Startup watchdog timeout ({int(timeout_seconds)}s): "
                    f"Account '{self.username}' did not finish Discord login/gateway handshake ({route}) - "
                    "check network connectivity, proxy health, or Discord API status."
                )
                self.log("ERROR", msg)
                write_log_event(
                    level="ERROR",
                    message=msg,
                    account=self.username,
                    category="STARTUP_WATCHDOG",
                )
        except asyncio.CancelledError:
            return

    async def run_bot(self):
        route = f"via {self.proxy_label}" if self.proxy_label != "direct" else "direct connection"
        self.startup_state = "connecting"
        self.startup_error = None

        if not self.token or not isinstance(self.token, str) or not self.token.strip():
            self.startup_state = "failed"
            self.startup_error = "Missing or empty Discord token"
            self.active = False
            self.log("ERROR", "[ERR] Cannot start account: missing or empty Discord token.")
            return

        self.log("SYS", f"Starting bot ({route})...")
        watchdog_timeout = float(get_advanced(self.config, "startup_watchdog_seconds", 30.0))
        watchdog_task = asyncio.create_task(
            self._startup_watchdog(timeout_seconds=watchdog_timeout),
            name=f"{self.username}:startup_watchdog",
        )
        try:
            await self.start(self.token.strip())
        except discord.LoginFailure as e:
            self.startup_state = "failed"
            self.startup_error = "Invalid or expired Discord token (401 Unauthorized)"
            self.active = False
            self._log_exception(
                "Discord login failed (invalid/expired token - update token in Account Manager / config/accounts.json)",
                e,
            )
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
            self.startup_state = "failed"
            self.startup_error = f"Network/proxy connection failed: {type(e).__name__}"
            self.active = False
            self._log_exception(f"Discord connection/handshake failed ({route})", e)
        except asyncio.CancelledError:
            self.startup_state = "stopped"
            raise
        except Exception as e:
            self.startup_state = "failed"
            self.startup_error = f"{type(e).__name__}: {redact_secrets(str(e))}"
            self.active = False
            self._log_exception("Unhandled bot startup/runtime exception", e)
        finally:
            if not watchdog_task.done():
                watchdog_task.cancel()
                try:
                    await watchdog_task
                except asyncio.CancelledError:
                    pass
            if self.session and not self.session.closed:
                try:
                    await self.session.close()
                except Exception:
                    pass

    def set_cooldown(self, cmd, seconds):
        self.cmd_cooldowns[cmd.lower()] = time.time() + seconds

    def get_cooldown(self, cmd):
        return max(0, self.cmd_cooldowns.get(cmd.lower(), 0) - time.time())

    def get_cmd_priority(self, cmd_id, default=3):
        """Load priority from built-in defaults (with optional config/cmd_priorities.json override)."""
        try:
            priorities = get_cmd_priorities(state.CONFIG_DIR)
            return priorities.get(cmd_id, default)
        except Exception:
            return default

    def get_command_id_from_content(self, content):
        if not content:
            return None
        cmd_clean = content.lower().strip()
        prefix = self.prefix.lower().strip()
        base = state._extract_cmd_token(cmd_clean)
        if not base or (prefix and prefix not in state._PREFIX_CANDIDATES and cmd_clean.startswith(prefix)):
            if prefix and cmd_clean.startswith(prefix):
                rest = cmd_clean[len(prefix):].strip()
                base = rest.split()[0] if rest.split() else "owo"

        if not base:
            return "owo"

        alias_map = {
            "h": "hunt",
            "hunt": "hunt",
            "b": "battle",
            "battle": "battle",
            "fight": "battle",
            "pray": "cursepray",
            "curse": "cursepray",
            "cookie": "cookie",
            "rep": "cookie",
            "cf": "coinflip",
            "coinflip": "coinflip",
            "slots": "slots",
            "slot": "slots",
            "s": "slots",
            "bj": "blackjack",
            "blackjack": "blackjack",
            "daily": "daily",
            "rpp": "rpp",
            "owo": "owo"
        }
        return alias_map.get(base, base)


    def get_full_content(self, message):
        if not message: return ""
        content = message.content or ""
        embed_texts = []
        if message.embeds:
            for em in message.embeds:
                parts = [
                    em.title or "",
                    em.author.name if em.author else "",
                    em.description or "",
                    "\n".join([f"{f.name}: {f.value}" for f in em.fields])
                ]
                embed_texts.append("\n".join([p for p in parts if p]))
        raw_components = getattr(message, "_raw_components", None)
        if raw_components is None:
            raw_components = getattr(message, "raw_components", None)
        if raw_components:
            try:
                from component_v2_neura.parser import parse_v2_message, get_flattened_text
                comps = parse_v2_message({"components": raw_components})
                v2_text = get_flattened_text(comps)
                if v2_text:
                    embed_texts.append(v2_text)
            except Exception:
                pass
        return (content + "\n" + "\n".join(embed_texts)).lower()


    def is_message_for_me(self, message, role="any", keyword=None):
        return self.identity.is_message_for_me(message, role, keyword)

    _CRITICAL_WEBHOOK_EVENTS = frozenset({"captcha"})

    def _resolve_webhook_target_url(self, event_id: str, explicit_url: str | None = None) -> str:
        if explicit_url and str(explicit_url).strip():
            return str(explicit_url).strip()
        from modules.webhook_manager import resolve_webhook_config
        return resolve_webhook_config(getattr(self, "config", None))["url"]

    def _resolve_webhook_ping_ids(self, event_id: str, explicit_pingid: str | None = None) -> list[str]:
        ping_ids: list[str] = []
        if explicit_pingid and str(explicit_pingid).strip().isdigit():
            ping_ids.append(str(explicit_pingid).strip())
            return ping_ids
        if event_id == "captcha":
            from modules.webhook_manager import resolve_webhook_config
            wh_cfg = resolve_webhook_config(getattr(self, "config", None))
            if wh_cfg.get("ping_on_captcha"):
                uid = str(wh_cfg.get("ping_user_id") or "").strip()
                if uid.isdigit():
                    ping_ids.append(uid)
        return ping_ids

    async def _deliver_webhook_payload(
        self,
        payload: dict,
        webhook_url: str,
        *,
        priority: int = 1,
        image_bytes: bytes | None = None,
        filename: str = "captcha.png",
        event_id: str = "",
    ) -> None:
        from modules.webhook_manager import rate_limiter
        try:
            await rate_limiter.acquire()
            await self.webhook_manager.enqueue(
                payload,
                url=webhook_url,
                priority=priority,
                image_bytes=image_bytes,
                filename=filename,
            )
        except Exception as e:
            self.log("WARN", f"[Webhook] Failed to enqueue event '{event_id}': {e}")

    async def _send_webhook_after_ready(
        self,
        payload: dict,
        webhook_url: str,
        *,
        priority: int = 1,
        image_bytes: bytes | None = None,
        filename: str = "captcha.png",
        event_id: str = "",
    ) -> None:
        from modules.webhook_manager import await_all_ready
        await await_all_ready(timeout=30.0)
        await self._deliver_webhook_payload(
            payload,
            webhook_url,
            priority=priority,
            image_bytes=image_bytes,
            filename=filename,
            event_id=event_id,
        )

    async def stop_account(self, reason: str) -> None:
        """Stop this account alone cleanly without emitting purged legacy webhooks."""
        self.pause("stopped")
        self.active = False
        self.log("ALARM", f"Account stopped: {reason}")

    async def send_webhook(
        self,
        event_id: str,
        *,
        webhook_url: str | None = None,
        pingid: str | None = None,
        **kwargs,
    ):
        """
        Send a template-driven Neura-Self Discord webhook event through the shared rate-limited sender.

        Supports only the 1 mandatory startup notice (``system_startup``) + 6 toggleable events
        (``rare_pet``, ``captcha``, ``daily``, ``boss``, ``rare_boxes``, ``vote``).
        """
        from datetime import datetime
        from modules.webhook_manager import (
            ALL_WEBHOOK_EVENTS,
            PRIORITY_CRITICAL,
            PRIORITY_HIGH,
            PRIORITY_LOW,
            RARE_BOX_EMOJIS,
            RARE_PET_RANK_META,
            WEBHOOK_AVATAR_URL,
            WEBHOOK_USERNAME,
            all_ready_event,
            build_template_payload,
            is_valid_webhook_url,
            normalize_pet_rank_code,
            resolve_webhook_config,
        )

        if event_id not in ALL_WEBHOOK_EVENTS:
            return

        wh_cfg = resolve_webhook_config(getattr(self, "config", None))
        if not wh_cfg["enabled"]:
            return
        if event_id != "system_startup" and not wh_cfg["events"].get(event_id, True):
            return

        target_url = self._resolve_webhook_target_url(event_id, webhook_url)
        if not is_valid_webhook_url(target_url):
            return

        template_path = os.path.join(state.CONFIG_DIR, "webhook_templates.json")
        templates_data = _load_webhook_templates(template_path)
        if not templates_data:
            self.log("WARN", "[Webhook] Failed to load webhook_templates.json")
            return
        template = templates_data.get("templates", {}).get(event_id)
        if not template:
            self.log("WARN", f"[Webhook] Template not found for event_id: {event_id}")
            return

        user_obj = getattr(self, "user", None)
        raw_uid = (
            kwargs.get("userid")
            or kwargs.get("user_id")
            or getattr(self, "user_id", None)
            or (getattr(user_obj, "id", None) if user_obj else None)
            or "0"
        )
        uid_str = str(raw_uid)

        raw_username = (
            kwargs.get("username")
            or (getattr(user_obj, "name", None) if user_obj else None)
            or getattr(self, "username", None)
            or "Unknown"
        )
        username_str = str(raw_username)

        now_dt = datetime.now()
        now_epoch = int(time.time())
        current_time_str = str(kwargs.get("current_time") or now_dt.strftime("%H:%M:%S • %d/%m/%Y"))

        # Rare pet metadata normalization
        raw_rank_code = kwargs.get("rank_code") or kwargs.get("best_rank") or kwargs.get("rank") or "L"
        rank_code = normalize_pet_rank_code(raw_rank_code) or "L"
        default_emoji, default_label = RARE_PET_RANK_META.get(rank_code, ("🐉", "Legendary"))
        rank_emoji = str(kwargs.get("rank_emoji") or default_emoji)
        rank_label = str(kwargs.get("rank_label") or default_label)
        pet_name = str(kwargs.get("pet_name") or kwargs.get("best_catch") or kwargs.get("best_animal") or "Unknown Pet").strip()

        raw_animal_url = str(kwargs.get("animal_image_url") or "").strip()
        animal_image_url = raw_animal_url if raw_animal_url.startswith(("http://", "https://")) else ""

        # Rare boxes normalization
        item_name = str(kwargs.get("item_name") or "Lootbox").strip()
        item_emoji = str(kwargs.get("item_emoji") or RARE_BOX_EMOJIS.get(item_name, "🎁"))
        drop_source = str(kwargs.get("drop_source") or "Hunt / Sự kiện").strip()

        # Captcha normalization
        captcha_type = str(kwargs.get("captcha_type") or "Verification").strip()
        captcha_url = str(kwargs.get("captcha_url") or "https://owobot.com/captcha").strip()
        action_detail = str(kwargs.get("action_detail") or captcha_url).strip()

        # Vote normalization
        vote_epoch = int(kwargs.get("vote_epoch") or now_epoch)
        vote_time = str(kwargs.get("vote_time") or datetime.fromtimestamp(vote_epoch).strftime("%H:%M:%S • %d/%m/%Y"))
        vote_number = str(kwargs.get("vote_number") if kwargs.get("vote_number") is not None else "1")

        # Startup normalization
        start_epoch = int(kwargs.get("start_epoch") or now_epoch)
        start_time = str(kwargs.get("start_time") or now_dt.strftime("%H:%M:%S • %d/%m/%Y"))
        active_count = str(kwargs.get("active_count") if kwargs.get("active_count") is not None else 1)
        account_names = str(kwargs.get("account_names") or username_str)

        # Daily normalization
        daily_reward = str(kwargs.get("daily_reward") or "Đã nhận phần thưởng Daily").strip()

        format_kwargs = {
            "username": username_str,
            "userid": uid_str,
            "user_id": uid_str,
            "current_time": current_time_str,
            "active_count": active_count,
            "account_names": account_names,
            "start_time": start_time,
            "start_epoch": str(start_epoch),
            "rank_code": rank_code,
            "rank_emoji": rank_emoji,
            "rank_label": rank_label,
            "pet_name": pet_name,
            "animal_image_url": animal_image_url,
            "captcha_type": captcha_type,
            "captcha_url": captcha_url,
            "action_detail": action_detail,
            "daily_reward": daily_reward,
            "item_name": item_name,
            "item_emoji": item_emoji,
            "drop_source": drop_source,
            "vote_number": vote_number,
            "vote_time": vote_time,
            "vote_epoch": str(vote_epoch),
        }
        for k, v in kwargs.items():
            if k not in format_kwargs and v is not None:
                format_kwargs[k] = v

        image_bytes = kwargs.get("image_bytes", None)
        filename = kwargs.get("image_filename", "captcha.png")
        ping_ids = self._resolve_webhook_ping_ids(event_id, pingid)

        payload = build_template_payload(
            template,
            format_kwargs,
            username=WEBHOOK_USERNAME,
            avatar_url=WEBHOOK_AVATAR_URL,
            ping_user_ids=ping_ids,
            image_bytes=image_bytes,
            include_timestamp=True,
        )

        default_prio = (
            PRIORITY_CRITICAL
            if event_id == "captcha"
            else (PRIORITY_HIGH if event_id in ("system_startup", "rare_pet", "rare_boxes") else PRIORITY_LOW)
        )
        priority = kwargs.get("webhook_priority", default_prio)

        if not all_ready_event.is_set() and event_id not in self._CRITICAL_WEBHOOK_EVENTS and event_id != "system_startup":
            asyncio.create_task(
                self._send_webhook_after_ready(
                    payload,
                    target_url,
                    priority=priority,
                    image_bytes=image_bytes,
                    filename=filename,
                    event_id=event_id,
                )
            )
            return

        await self._deliver_webhook_payload(
            payload,
            target_url,
            priority=priority,
            image_bytes=image_bytes,
            filename=filename,
            event_id=event_id,
        )

    async def neura_enqueue(self, content, priority=3, skip_typing=None, _cmd_id=None, target_channel_id=None):
        options = {"skip_typing": skip_typing, "_cmd_id": _cmd_id, "target_channel_id": target_channel_id}
        item = (priority, time.time(), content, options)
        await self.neura_queue.put(item)

    async def neura_queue_worker(self):
        if not await self._safe_wait_until_ready():
            return
        self.log("SYS", "NeuraQueue Worker started.")
        while self.active:
            try:
                await self.await_deepsleep()
                priority, ts, content, options = await self.neura_queue.get()
                await self.await_deepsleep()
                cmd_id = options.get("_cmd_id")
                target_channel_id = options.get("target_channel_id")

                ran_successfully = False
                
                try:
                    if content == "":
                        if cmd_id == "channelswitch":
                            cog = self.get_cog("ChannelSwitch")
                            if cog: cog.trigger_switch()
                        
                        if cmd_id and cmd_id in self.cmd_states:
                           self.cmd_states[cmd_id]['last_ran'] = time.time()
                        
                        ran_successfully = True
                        continue
                    
                    if self.paused:
                        continue

                    gem_check_val = state.checking_gems.get(self.user_id)
                    if gem_check_val:
                        timestamp = gem_check_val.get("time") if isinstance(gem_check_val, dict) else (time.time() if isinstance(gem_check_val, bool) else gem_check_val)
                        
                        if timestamp and time.time() - timestamp > 20:
                            self.log("WARN", "NeuraGems check timed out. Resuming queue.")
                            state.checking_gems[self.user_id] = False
                            gem_check_val = False
                    
                    if gem_check_val:
                        cmd_clean = content.lower().strip()
                        if "hunt" in cmd_clean or "battle" in cmd_clean:
                             if "huntbot" not in cmd_clean and "autohunt" not in cmd_clean:
                                continue

                    skip_typing = options.get("skip_typing")
                    if skip_typing is None:
                        skip_typing = priority <= 1 or content.lower().strip() == "owo"

                    if not cmd_id and content:
                        cmd_id = self.get_command_id_from_content(content)

                    if cmd_id and cmd_id in self.cmd_states:
                        state_info = self.cmd_states[cmd_id]
                        elapsed = time.time() - state_info['last_ran']
                        if elapsed < state_info['delay']:
                            remaining = state_info['delay'] - elapsed
                            if priority >= 4 and remaining > 60:
                                self.log("WARN", f"Quest Engine: Skipping '{content}' because '{cmd_id}' has a long remaining cooldown of {round(remaining, 1)}s")
                                continue
                            elif remaining <= 60:
                                self.log("INFO", f"Quest Engine: Deferring '{content}' for {round(remaining, 1)}s (Waiting for '{cmd_id}' cooldown)")
                                await asyncio.sleep(remaining + 0.5)

                    self.last_sent_command = content
                    sent_ok = await self._send_safe(content, skip_typing=skip_typing, target_channel_id=target_channel_id, priority=(priority <= 1))
                    ran_successfully = True
                    if sent_ok:
                        self.last_activity_time = time.time()
                    
                    if cmd_id and cmd_id in self.cmd_states:
                        self.cmd_states[cmd_id]['last_ran'] = time.time()

                    # Mark pending response for tracked commands
                    if cmd_id and sent_ok is True:
                        self.mark_awaiting_response(cmd_id, target_channel_id or self.channel_id)
                    
                    if cmd_id and cmd_id in self.cmd_states:
                        if cmd_id in ["rpp", "quest", "level_quotes", "huntbot", "daily", "cookie", "coinflip", "slots", "blackjack"]:
                            class_map = {
                                "rpp": "RPP", "quest": "Quest", "level_quotes": "LevelQuotes", 
                                "huntbot": "HuntBot", "daily": "Daily", "cookie": "Cookie",
                                "coinflip": "Gambling", "slots": "Gambling", "blackjack": "Gambling"
                            }
                            
                            cog = self.get_cog(class_map[cmd_id])
                            if cog:
                                if cmd_id == "coinflip": getattr(cog, "trigger_coinflip")()
                                elif cmd_id == "slots": getattr(cog, "trigger_slots")()
                                elif cmd_id == "blackjack": getattr(cog, "trigger_blackjack")()
                                else: getattr(cog, "trigger_action")()
                
                finally:
                    if cmd_id and cmd_id in self.cmd_states:
                        self.cmd_states[cmd_id]['in_queue'] = False
                    self.neura_queue.task_done()

            except Exception as e:
                self.log("ERROR", f"Queue worker error: {e}")
                await asyncio.sleep(1)

    async def neura_register_command(self, cmd_id, content, priority, delay, initial_offset=0):
        existing = self.cmd_states.get(cmd_id, {})
        now = time.time()

        if existing and "last_ran" in existing:
            last_ran = existing["last_ran"]
            in_queue = existing.get("in_queue", False)
            old_delay = existing.get("delay", delay)
            if old_delay > 0 and abs(delay - old_delay) > 0.01:
                elapsed = max(0, now - last_ran)
                remaining_ratio = min(1.0, max(0, 1.0 - (elapsed / old_delay)))
                last_ran = now - (delay * (1.0 - remaining_ratio))
        else:
            last_ran = now - delay + initial_offset
            in_queue = False

        self.cmd_states[cmd_id] = {
            "content": content,
            "priority": priority,
            "delay": delay,
            "last_ran": last_ran,
            "in_queue": in_queue
        }

    async def neura_scheduler_worker(self):
        if not await self._safe_wait_until_ready():
            return
        self.log("SYS", "NeuraScheduler started.")
        _resp_timeout = float(get_advanced(self.config, "owo_response_timeout_seconds", 12.0))
        _resp_retries = int(get_advanced(self.config, "max_response_retries", 2))
        while self.active:
            try:
                await self.await_deepsleep()
                if self.paused:
                    await asyncio.sleep(1)
                    continue

                # Stall watchdog (~every 15s)
                self._run_stall_watchdog()

                now = time.time()
                for cmd_id, st_entry in list(self.cmd_states.items()):
                    if st_entry["in_queue"]:
                        continue

                    # Response-gate: hold if awaiting OwO reply
                    pending = self.pending_responses.get(cmd_id)
                    if pending and not pending["acknowledged"]:
                        elapsed_wait = now - pending["sent_at"]
                        if elapsed_wait < _resp_timeout:
                            continue  # still waiting for OwO
                        # Timeout — retry or give up
                        pending["attempts"] += 1
                        if pending["attempts"] <= _resp_retries:
                            self.log("WARN", f"No OwO response for {cmd_id} after {_resp_timeout}s — retrying ({pending['attempts']}/{_resp_retries})")
                            jitter = random.uniform(2.5, 6.0)
                            st_entry["last_ran"] = now - st_entry["delay"] + jitter
                            self.pending_responses.pop(cmd_id, None)
                        else:
                            self.log("WARN", f"No OwO response for {cmd_id} after {pending['attempts']} retries — resuming normal schedule")
                            self.pending_responses.pop(cmd_id, None)
                            st_entry["last_ran"] = now
                        continue

                    if now - st_entry["last_ran"] >= st_entry["delay"]:
                        st_entry["in_queue"] = True
                        actual_content = st_entry["content"]
                        if callable(actual_content):
                            if asyncio.iscoroutinefunction(actual_content):
                                actual_content = await actual_content()
                            else:
                                actual_content = actual_content()
                        
                        if actual_content is not None:
                            asyncio.create_task(self.neura_enqueue(actual_content, priority=st_entry["priority"], _cmd_id=cmd_id))
                        else:
                            st_entry["in_queue"] = False
                            st_entry["last_ran"] = time.time()

                await asyncio.sleep(1)
            except Exception as e:
                self.log("ERROR", f"Scheduler error: {e}")
                import traceback
                traceback.print_exc()
                await asyncio.sleep(1)