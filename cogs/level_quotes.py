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
import random
import json
import os
import threading
import core.state as state
from core.defaults import get_advanced, get_social_cfg
from discord.ext import commands

_QUOTES_CACHE_LOCK = threading.Lock()
_QUOTES_CACHE: dict[str, tuple[float, tuple[str, ...]]] = {}


def _load_quotes_cached(quotes_file: str) -> tuple[str, ...]:
    if not quotes_file or not os.path.exists(quotes_file):
        return ()
    mtime = os.path.getmtime(quotes_file)
    with _QUOTES_CACHE_LOCK:
        cached = _QUOTES_CACHE.get(quotes_file)
        if cached is not None and cached[0] == mtime:
            return cached[1]
    with open(quotes_file, 'r', encoding='utf-8') as f:
        data = json.load(f)
    quotes = tuple(q['quote'] for q in data.get('quotes', []) if isinstance(q, dict) and q.get('quote'))
    with _QUOTES_CACHE_LOCK:
        _QUOTES_CACHE[quotes_file] = (mtime, quotes)
    return quotes


class LevelQuotes(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.quotes_file = os.path.join(self.bot.base_dir, 'data', 'neura_quotes.json')
        self.quotes = self._load_quotes()

    def _load_quotes(self):
        try:
            return list(_load_quotes_cached(self.quotes_file))
        except Exception as e:
            self.bot.log("ERROR", f"Failed to load quotes: {e}")
        return []

    def get_random_quote(self, min_len=10, max_len=100):
        eligible = [q for q in self.quotes if min_len <= len(q) <= max_len]
        if eligible:
            return random.choice(eligible)
        return random.choice(self.quotes) if self.quotes else "..."

    async def trigger_action_async(self):
        cfg = get_social_cfg(self.bot.config, 'level_chat')
        min_len = cfg.get('min_length', get_advanced(self.bot.config, 'quote_min_length', 10))
        max_len = cfg.get('max_length', get_advanced(self.bot.config, 'quote_max_length', 100))
        msg = self.get_random_quote(min_len, max_len)
        
        cooldown = cfg.get('cooldown', [60, 90])
        delay = random.uniform(cooldown[0], cooldown[1])
        
        uid = str(self.bot.user.id)
        if uid in state.account_stats:
            state.account_stats[uid]['level_quotes_sent'] = state.account_stats[uid].get('level_quotes_sent', 0) + 1
            
        return msg, delay

    def trigger_action(self):
        async def fetch_and_set():
            msg, delay = await self.trigger_action_async()
            if 'level_quotes' in self.bot.cmd_states:
                self.bot.cmd_states['level_quotes']['content'] = msg
                self.bot.cmd_states['level_quotes']['delay'] = delay
            
        asyncio.create_task(fetch_and_set())

    async def register_actions(self):
        cfg = get_social_cfg(self.bot.config, 'level_chat')
        if cfg.get('enabled', False):
            cooldown = cfg.get('cooldown', [60, 90])
            await self.bot.neura_register_command("level_quotes", "owo level", priority=self.bot.get_cmd_priority("level_quotes", 4), delay=random.uniform(cooldown[0], cooldown[1]), initial_offset=20)
            self.trigger_action()

async def setup(bot):
    await bot.add_cog(LevelQuotes(bot))