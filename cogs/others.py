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
import os
import threading
import time
import re
import json
import random
import core.state as state
from discord.ext import commands

_EMOJIS_CACHE_LOCK = threading.Lock()
_EMOJIS_CACHE: dict[str, tuple[float, dict]] = {}


def _load_emojis_cached(path: str = "utils/emojis.json") -> dict:
    if not os.path.exists(path):
        return {}
    mtime = os.path.getmtime(path)
    with _EMOJIS_CACHE_LOCK:
        cached = _EMOJIS_CACHE.get(path)
        if cached is not None and cached[0] == mtime:
            return cached[1]
    with open(path, 'r', encoding="utf-8") as file:
        data = json.load(file)
    if isinstance(data, dict):
        with _EMOJIS_CACHE_LOCK:
            _EMOJIS_CACHE[path] = (mtime, data)
        return data
    return {}


class Others(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.zoo = False
        self.emoji_dict = {}
        
        try:
            self.emoji_dict = _load_emojis_cached("utils/emojis.json")
        except Exception:
            pass

    def get_emoji_names(self, text):
        pattern = re.compile(r"<a:[a-zA-Z0-9_]+:[0-9]+>|:[a-zA-Z0-9_]+:|[\U0001F300-\U0001F6FF\U0001F700-\U0001F77F]")
        emojis = pattern.findall(text)
        return [self.emoji_dict[char]["name"] for char in emojis if char in self.emoji_dict]

    async def _auto_accept_rules(self, message):
        all_channels = [str(c) for c in self.bot.channels]
        if str(message.channel.id) not in all_channels:
            return

        content = message.content.lower()
        if "**you must accept these rules to use the bot!**" in content:
            if message.components:
                await asyncio.sleep(random.uniform(0.6, 1.7))
                try:
                    comp = message.components[0]
                    if hasattr(comp, 'children'):
                        btn = comp.children[0]
                        if not btn.disabled:
                            await btn.click()
                            self.bot.log("SUCCESS", "Auto-Accepted OwO Rules")
                except Exception as e:
                    self.bot.log("ERROR", f"Failed to accept rules: {e}")

    @commands.Cog.listener()
    async def on_message(self, message):
        await self._auto_accept_rules(message)

        from core.defaults import get_advanced
        monitor_id = str(get_advanced(self.bot.config, 'monitor_bot_id', '408785106942164992'))
        if str(message.author.id) != monitor_id:
            return
        
        if self.bot.owo_user is None:
            self.bot.owo_user = message.author
        
        all_channels = [str(c) for c in self.bot.channels]
        if str(message.channel.id) not in all_channels:
            return

        content = message.content.lower()
        
        if "you currently have" in content and "cowoncy" in content:
            # ResponseHandler owns canonical cash parsing (content + embeds + Components V2) when loaded.
            if not (hasattr(self.bot, "get_cog") and self.bot.get_cog("ResponseHandler")):
                if not self.bot.is_message_for_me(message):
                    return
                try:
                    from cogs.response_handler import ResponseHandler
                    full_text = ResponseHandler.build_owo_preview(message, max_len=4000) or (message.content or "")
                    amount = ResponseHandler.extract_cowoncy_balance(full_text)
                    if amount is not None:
                        uid = str(getattr(self.bot, "user_id", None) or getattr(getattr(self.bot, "user", None), "id", "") or "")
                        if uid:
                            is_initial = not bool(state.account_stats.get(uid, {}).get("cash_synced", False))
                            state.update_account_cash(uid, amount, record_history=True, save=True)
                            if is_initial:
                                self.bot.log("SYS", f"Initial Cash Balance synced: {amount:,} cowoncy")
                            else:
                                self.bot.log("INFO", f"Cash Updated: {amount:,} cowoncy")
                except Exception:
                    pass


        elif "you do not have an active battle team" in content:
            if not self.bot.is_message_for_me(message):
                return
            self.zoo = True
            await self.bot.neura_enqueue("zoo", priority=2)
            self.bot.log("SYS", "Zoo triggered")

        elif "'s zoo! **" in content and self.zoo:
            if not self.bot.is_message_for_me(message, role="header"):
                return
            animals = self.get_emoji_names(message.content)
            animals.reverse()
            self.zoo = False
            
            for i in range(min(len(animals), 3)):
                await self.bot.neura_enqueue(f"team add {animals[i]}", priority=2)
                self.bot.log("CMD", f"Added animal: {animals[i]}")

    async def register_actions(self):
        pass

async def setup(bot):
    cog = Others(bot)
    await bot.add_cog(cog)
