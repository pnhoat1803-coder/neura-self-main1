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



from discord.ext import commands
from core.defaults import get_advanced, get_reaction_bot_cfg, get_social_cfg
import asyncio
import time
import random
import re
import json
import os
from utils.atomic_io import atomic_update_json

class NeuraCursePray(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.state_file = "data/cp_state.json"
        self.last_run = self._load_last_run()

    def _account_key(self):
        user = getattr(self.bot, "user", None)
        if user and getattr(user, "id", None):
            return str(user.id)
        uid = getattr(self.bot, "user_id", None)
        return str(uid) if uid else None

    def _load_last_run(self):
        key = self._account_key()
        if os.path.exists(self.state_file):
            try:
                with open(self.state_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    if key and isinstance(data.get(key), dict):
                        return data[key].get("cp_last_run", 0)
                    if "cp_last_run" in data and not isinstance(data.get("cp_last_run"), dict):
                        return data.get("cp_last_run", 0)
            except Exception:
                pass
        return 0

    def _save_last_run(self):
        key = self._account_key()
        if not key:
            return
        try:
            def _updater(data):
                cleaned = {
                    k: v for k, v in data.items()
                    if k != "cp_last_run" and isinstance(v, dict)
                }
                cleaned[key] = {"cp_last_run": self.last_run}
                return cleaned

            atomic_update_json(self.state_file, _updater)
        except Exception as e:
            self.bot.log("ERROR", f"Failed to save cp_state: {e}")

    def trigger_action(self):
        curse_cfg = get_social_cfg(self.bot.config, "curse")
        pray_cfg = get_social_cfg(self.bot.config, "pray")
        
        available = []
        if curse_cfg.get("enabled", False): available.append("curse")
        if pray_cfg.get("enabled", False): available.append("pray")
        
        if available:
            choice = random.choice(available)
            cfg = curse_cfg if choice == "curse" else pray_cfg
            
            raw_targets = cfg.get("targets", [])
            if not isinstance(raw_targets, list):
                raw_targets = [raw_targets]
                
            targets = [str(t).strip() for t in raw_targets if t and str(t).strip()]
                
            if targets:
                target = random.choice(targets)
                if cfg.get("ping", True):
                    full_cmd = f"{choice} <@{target}>"
                else:
                    full_cmd = f"{choice} {target}"
            else:
                full_cmd = choice
            
            self.bot.cmd_states['cursepray']['content'] = full_cmd

            cooldown_range = cfg.get("cooldown", [305, 310])
            cur_cooldown = random.uniform(cooldown_range[0], cooldown_range[1])
            self.bot.cmd_states['cursepray']['delay'] = cur_cooldown


    @commands.Cog.listener()
    async def on_message(self, message):
        await self._process_response(message)

    @commands.Cog.listener()
    async def on_message_edit(self, before, after):
        await self._process_response(after)

    async def _process_response(self, message):
        monitor_id = str(get_advanced(self.bot.config, "monitor_bot_id", "408785106942164992"))
        if str(message.author.id) != monitor_id:
            return
        if message.channel.id != self.bot.channel_id:
            return
            
        full_content = self.bot.get_full_content(message)
        
        is_for_me = self.bot.is_message_for_me(message)
        
        success_triggers = [
            "puts a curse on", "is now cursed.",
            "prays for", "prays..."
        ]
        
        if is_for_me and any(t in full_content for t in success_triggers):
            self.last_run = time.time()
            self._save_last_run()
            self.bot.log("SUCCESS", "Curse/Pray action confirmed, cooldown reset.")
            self.bot.acknowledge_response("cursepray")

    async def register_actions(self):
        self.last_run = self._load_last_run()
        if get_social_cfg(self.bot.config, "curse").get("enabled", False) or get_social_cfg(self.bot.config, "pray").get("enabled", False):
            self.bot.log("SYS", "NeuraCursePray Module configured.")
            
            delay = 305
            rb_cfg = get_reaction_bot_cfg(self.bot.config)
            if rb_cfg.get('enabled', False) and rb_cfg.get('pray_and_curse', False):
                delay += 5
                
            await self.bot.neura_register_command("cursepray", "curse", priority=self.bot.get_cmd_priority("cursepray", 3), delay=delay, initial_offset=20)
            self.trigger_action()

async def setup(bot):
    cog = NeuraCursePray(bot)
    await bot.add_cog(cog)
