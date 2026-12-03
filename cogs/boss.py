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
import asyncio
import time
import random
from collections import OrderedDict
from component_v2_neura import parse_v2_message, get_boss_battle_id, get_flattened_text, get_button_by_custom_id
from utils.atomic_io import atomic_update_json
import json
import os
import re


class _BoundedSet:
    """LRU-bounded set with max capacity."""
    def __init__(self, maxlen=200):
        self._data = OrderedDict()
        self._maxlen = maxlen

    def add(self, key):
        if key in self._data:
            self._data.move_to_end(key)
        else:
            self._data[key] = True
            if len(self._data) > self._maxlen:
                self._data.popitem(last=False)

    def __contains__(self, key):
        return key in self._data

    def discard(self, key):
        self._data.pop(key, None)


# Boss-defeated / ended / expired / full indicators
_BOSS_INACTIVE_KEYWORDS = [
    "has been defeated", "boss has ended", "boss expired", "already ended",
    "is no longer", "has fled", "battle is over", "already defeated",
    "is full", "max participants",
]


class Boss(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.state_file = "data/boss_state.json"
        self.last_reset = 0
        self.joined_ids = set()
        self._loaded_key = None
        self._load_state()
        self._update_settings()
        self._initial_scan_task = None  # Assigned in async context after bot ready

        # Deduplication & blacklists (per account)
        self._clicked_message_ids = _BoundedSet(maxlen=300)
        self._failed_tracking_ids = _BoundedSet(maxlen=300)

        # Out-of-tickets cooldown
        self._no_tickets_until = 0.0

    def _update_settings(self):
        from core.defaults import get_advanced, get_social_cfg
        boss_cfg = get_social_cfg(self.bot.config, "boss")
        
        self.enabled = boss_cfg.get("enabled", True)
        self.join_chance = boss_cfg.get("join_chance", 100)
        self.join_all_guilds = boss_cfg.get("join_all_guilds", False)
        self.ignore_guilds = [str(g).strip() for g in boss_cfg.get("ignore_guilds", []) if str(g).strip()]
        self.allowed_guilds = [str(g).strip() for g in boss_cfg.get("allowed_guilds", []) if str(g).strip()]

        self.all_in_enabled = boss_cfg.get("all_in_enabled", False)
        self.all_in_guilds = [str(g).strip() for g in boss_cfg.get("all_in_guilds", []) if str(g).strip()]

        # Configurable no-ticket cooldown (seconds), default 1 hour
        self._no_ticket_cooldown = boss_cfg.get(
            "no_ticket_cooldown_seconds",
            get_advanced(self.bot.config, "no_ticket_cooldown_seconds", 3600),
        )

    def _is_guild_allowed(self, guild_id):
        if not guild_id:
            return True
        if guild_id in self.ignore_guilds:
            return False
        if self.join_all_guilds:
            return True
        if self.allowed_guilds:
            return guild_id in self.allowed_guilds
        return True

    def _clean_owo_text(self, content, v2_text):
        text = v2_text if len(v2_text) >= len(content) else content
        if content and v2_text and content != v2_text:
            if content not in v2_text:
                text = f"{content} {v2_text}"
            
        text = re.sub(r'<a?:\w+:\d+>', '', text)
        text = re.sub(r'<t:\d+:[a-zA-Z]>', '', text)
        text = re.sub(r'#{1,6}\s*', '', text)
        text = re.sub(r'-\#\s*', '', text)
        text = re.sub(r'\*\*|__|~~|\*|_', '', text)
        
        return " ".join(text.split()).strip()

    async def initial_boss_scan(self):
        try:
            if hasattr(self.bot, "_safe_wait_until_ready"):
                if not await self.bot._safe_wait_until_ready():
                    return
            else:
                await self.bot.wait_until_ready()
        except RuntimeError:
            return
        await asyncio.sleep(2)
        
        if self.enabled:
            self.bot.log("SYS", "Boss Module active in PASSIVE SCAN mode (Safe Mode).")

    async def cog_load(self):
        """Create initial scan task in async context."""
        self._initial_scan_task = asyncio.create_task(self.initial_boss_scan())

    async def cog_unload(self):
        if getattr(self, "_initial_scan_task", None) and not self._initial_scan_task.done():
            self._initial_scan_task.cancel()

    async def register_actions(self):
        self._update_settings()
        self._load_state()
        self.bot.log("SYS", "Boss Module config refreshed.")

    def _account_key(self):
        user = getattr(self.bot, "user", None)
        if user and getattr(user, "id", None):
            return str(user.id)
        uid = getattr(self.bot, "user_id", None)
        return str(uid) if uid else None

    def _ensure_account_state_loaded(self):
        key = self._account_key()
        if key and key != self._loaded_key:
            self._load_state()

    def _load_state(self):
        self.last_reset = 0
        self.joined_ids = set()
        key = self._account_key()
        if os.path.exists(self.state_file):
            try:
                with open(self.state_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    if key and isinstance(data.get(key), dict):
                        acc_state = data[key]
                        self.last_reset = acc_state.get("last_reset", 0)
                        self.joined_ids = set(acc_state.get("joined_ids", []))
                        self._loaded_key = key
                    elif "joined_ids" in data or "last_reset" in data:
                        self.last_reset = data.get("last_reset", 0)
                        self.joined_ids = set(data.get("joined_ids", []))
                        self._loaded_key = key
            except Exception:
                pass

    def _save_state(self):
        key = self._account_key()
        if not key:
            return
        try:
            def _updater(data):
                cleaned = {
                    k: v for k, v in data.items()
                    if k not in ("last_reset", "joined_ids") and isinstance(v, dict)
                }
                cleaned[key] = {
                    "last_reset": self.last_reset,
                    "joined_ids": list(self.joined_ids),
                }
                return cleaned

            atomic_update_json(self.state_file, _updater)
            self._loaded_key = key
        except Exception as e:
            self.bot.log("ERROR", f"State save error: {e}")

    def _check_reset(self):
        self._ensure_account_state_loaded()
        now = time.time()
        if now - self.last_reset > 86400: 
            self.last_reset = now
            self.joined_ids.clear()
            self._save_state()

    def _is_boss_text_active(self, combined_lower):
        """Check if the boss text indicates an active/joinable state."""
        for kw in _BOSS_INACTIVE_KEYWORDS:
            if kw in combined_lower:
                return False
        return True

    def _is_no_ticket_message(self, text_lower):
        """Check if text is specifically about THIS account having no boss tickets."""
        return "don't have any boss ticket" in text_lower or "no boss ticket" in text_lower

    def _is_message_for_me(self, data, content, v2_text):
        """Check if message is relevant to this account (mention, identity match)."""
        # Check if our user is mentioned
        user_id_str = self._account_key()
        if not user_id_str:
            return False
        mentions = data.get("mentions", [])
        for m in mentions:
            if str(m.get("id")) == user_id_str:
                return True
        # Check text for username/display_name
        combined = f"{content} {v2_text}".lower()
        for ident in getattr(self.bot, "identifiers", []):
            if isinstance(ident, str) and ident.lower() in combined:
                return True
        return False

    @commands.Cog.listener()
    async def on_socket_raw_receive(self, msg):
        if not self.enabled or self.bot.paused:
            return
        if isinstance(msg, bytes):
            return
        try:
            raw_data = json.loads(msg)
        except Exception:
            return
            
        evt_type = raw_data.get("t")
        if evt_type not in ["MESSAGE_CREATE", "MESSAGE_UPDATE"]:
            return

        data = raw_data.get("d", {})
        if str(data.get("author", {}).get("id")) != self.bot.owo_bot_id:
            return

        # Check no-ticket cooldown
        if self._no_tickets_until and time.time() < self._no_tickets_until:
            return

        content = data.get("content") or ""
        components = parse_v2_message(data) or []
        v2_text = get_flattened_text(components)
        raw_combined = f"{content} {v2_text}".lower()

        # Ticket depletion detection - only for messages directed at this account
        if self._is_no_ticket_message(raw_combined):
            if self._is_message_for_me(data, content, v2_text):
                clean_txt = self._clean_owo_text(content, v2_text)
                self._no_tickets_until = time.time() + self._no_ticket_cooldown
                self.bot.log("BOSS", f"No boss tickets. Cooldown {self._no_ticket_cooldown}s. {clean_txt}")

        # Deduplication: skip messages already clicked or blacklisted
        message_id = data.get("id")
        if message_id and message_id in self._clicked_message_ids:
            return

        channel_id_raw = data.get("channel_id")
        if not channel_id_raw:
            return
        channel_id = int(channel_id_raw)
        guild_id = str(data.get("guild_id") or "")
        if not guild_id:
            channel = self.bot.get_channel(channel_id)
            if channel and hasattr(channel, "guild") and channel.guild:
                guild_id = str(channel.guild.id)

        # ==========================================
        # 1. ALL-IN TICKET (2nd confirm) — both CREATE and UPDATE
        # ==========================================
        if "already fought this boss" in raw_combined and "are you sure" in raw_combined:
            if not self.all_in_enabled:
                return
            
            if guild_id not in self.all_in_guilds:
                return

            # Find confirmation button, checking disabled state
            confirm_btn = get_button_by_custom_id(components, "guildboss_fight")
            if not confirm_btn:
                # Fallback: first button with fight/confirm in custom_id
                from component_v2_neura.parser import get_buttons
                all_btns = get_buttons(components, include_disabled=False)
                confirm_btn = next((b for b in all_btns if b.custom_id and ("fight" in b.custom_id.lower() or "confirm" in b.custom_id.lower())), None)
                if not confirm_btn:
                    confirm_btn = next((b for b in all_btns if b.custom_id), None)

            if confirm_btn and not confirm_btn.disabled:
                # Check blacklist
                tracking_key = f"{message_id}:{confirm_btn.custom_id}"
                if tracking_key in self._failed_tracking_ids:
                    return

                self.bot.log("BOSS", f"All-in enabled! Confirming 2nd ticket in guild {guild_id}...")
                await asyncio.sleep(random.uniform(1.0, 2.5))
                
                if self.bot.paused:
                    return

                ok, status, err_code, _ = await self.bot.interactions.click_button_raw(
                    custom_id=confirm_btn.custom_id,
                    message_id=message_id,
                    channel_id=channel_id,
                    author_id=data.get("author", {}).get("id"),
                    guild_id=guild_id,
                    flags=data.get("flags", 0),
                    return_detail=True,
                )
                if ok:
                    if message_id:
                        self._clicked_message_ids.add(message_id)
                    self.bot.log("SUCCESS", f"All-in Ticket used successfully in {guild_id}!")
                else:
                    if status == 400 or err_code == 50035:
                        self._failed_tracking_ids.add(tracking_key)
                        if message_id:
                            self._clicked_message_ids.add(message_id)
                    self.bot.log("ERROR", "Failed to click All-in confirm button.")
            return

        # ==========================================
        # 2. AUTO JOIN BOSS (1st fight) — both CREATE and UPDATE
        # ==========================================
        is_spawn = "runs away" in raw_combined or "guild boss" in raw_combined or "a guild boss" in raw_combined

        # Find fight button, respecting disabled state
        fight_btn = get_button_by_custom_id(components, "guildboss_fight")
        
        if not is_spawn and not fight_btn:
            return

        # Verify boss text indicates active/joinable state
        if not self._is_boss_text_active(raw_combined):
            return

        if not self._is_guild_allowed(guild_id):
            return
            
        if not fight_btn:
            return

        if fight_btn.disabled:
            return

        # Check blacklist for this specific button on this message
        tracking_key = f"{message_id}:{fight_btn.custom_id}"
        if tracking_key in self._failed_tracking_ids:
            return

        self._ensure_account_state_loaded()
        battle_id = get_boss_battle_id(components)
        if battle_id and battle_id in self.joined_ids:
            return

        tracking_id = battle_id or f"msg_{message_id}"
        self._check_reset()

        if random.randint(1, 100) > self.join_chance:
            self.joined_ids.add(tracking_id)
            return

        self.bot.log("BOSS", f"Valid Boss detected in {channel_id}! Attempting to engage...")
        
        # Natural jitter: 0.5s – 2.5s
        await asyncio.sleep(random.uniform(0.5, 2.5))
        
        if self.bot.paused:
            return
        
        ok, status, err_code, _ = await self.bot.interactions.click_button_raw(
            custom_id=fight_btn.custom_id,
            message_id=message_id,
            channel_id=channel_id,
            author_id=data.get("author", {}).get("id"),
            guild_id=guild_id,
            flags=data.get("flags", 0),
            return_detail=True,
        )

        if ok:
            if tracking_id: 
                self.joined_ids.add(tracking_id)
            if message_id:
                self._clicked_message_ids.add(message_id)
            self._save_state()
            self.bot.log("SUCCESS", f"Engaged Boss Battle! (ID: {tracking_id})")
            if (
                hasattr(self.bot, "send_webhook")
                and status != 400
                and err_code != 50035
                and not (self._no_tickets_until and time.time() < self._no_tickets_until)
            ):
                user_obj = getattr(self.bot, "user", None)
                uname = getattr(user_obj, "name", None) or getattr(self.bot, "username", "Unknown")
                uid = getattr(user_obj, "id", None) or getattr(self.bot, "user_id", "0")
                await self.bot.send_webhook("boss", username=uname, userid=uid)
        else:
            # On HTTP 400 / COMPONENT_VALIDATION_FAILED: blacklist to prevent retries
            if status == 400 or err_code == 50035:
                self._failed_tracking_ids.add(tracking_key)
                if message_id:
                    self._clicked_message_ids.add(message_id)
                self.bot.log("WARN", f"Boss click validation failed (HTTP {status}, code {err_code}). Blacklisted message {message_id}.")
            else:
                self.bot.log("ERROR", "Interaction failed for Boss Battle.")

async def setup(bot):
    await bot.add_cog(Boss(bot))
