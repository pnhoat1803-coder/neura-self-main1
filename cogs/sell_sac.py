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
from discord.ext import commands
from core.defaults import get_farming_cfg

class SellSac(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.last_sell_time: float = 0.0
        self.last_sac_time: float = 0.0
        self.task: asyncio.Task | None = None

    async def cog_load(self):
        self.task = asyncio.create_task(self.main_loop())

    async def cog_unload(self):
        if self.task:
            self.task.cancel()

    async def main_loop(self):
        while True:
            try:
                cfg = get_farming_cfg(self.bot.config, 'sell_sacrifice')
                sell_cfg = cfg.get('sell', {}) if isinstance(cfg.get('sell'), dict) else {}
                sac_cfg = cfg.get('sacrifice', {}) if isinstance(cfg.get('sacrifice'), dict) else {}
                
                autosell_enabled = cfg.get('sell_enabled', sell_cfg.get('enabled', False))
                autosac_enabled = cfg.get('sacrifice_enabled', sac_cfg.get('enabled', False))

                if not autosell_enabled and not autosac_enabled:
                    await asyncio.sleep(60)
                    continue

                now = time.time()
                
                if autosell_enabled:
                    sell_interval = cfg.get('sell_interval_min', sell_cfg.get('interval_min', 20)) * 60
                    if now - self.last_sell_time > sell_interval:
                        sell_type = cfg.get('sell_type', sell_cfg.get('type', 'all'))
                        await self.bot.neura_enqueue(f"sell {sell_type}", priority=4)
                        self.last_sell_time = now
                        self.bot.log("SYS", "Periodic AutoSell triggered.")

                if autosac_enabled:
                    sac_interval = cfg.get('sacrifice_interval_min', sac_cfg.get('interval_min', 60)) * 60
                    if now - self.last_sac_time > sac_interval:
                        cmd = "sc" if sac_cfg.get('use_shortform', False) else "sacrifice"
                        sac_type = cfg.get('sacrifice_type', sac_cfg.get('type', 'all'))
                        await self.bot.neura_enqueue(f"{cmd} {sac_type}", priority=4)
                        self.last_sac_time = now
                        self.bot.log("SYS", "Periodic AutoSacrifice triggered.")

                await asyncio.sleep(60)
            except asyncio.CancelledError:
                break
            except Exception as e:
                self.bot.log("ERROR", f"SellSac loop error: {e}")
                await asyncio.sleep(60)

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author.id != 408785106942164992 or not self.bot.is_message_for_me(message):
            return
        
        if str(message.channel.id) not in [str(c) for c in self.bot.channels]:
            return

        content = message.content.lower()
        if "you don't have enough cowoncy" in content or "you do not have enough cowoncy" in content:
            cfg = get_farming_cfg(self.bot.config, 'sell_sacrifice')
            sell_cfg = cfg.get('sell', {}) if isinstance(cfg.get('sell'), dict) else {}
            if cfg.get('sell_enabled', sell_cfg.get('enabled', False)):
                await asyncio.sleep(2)
                sell_type = cfg.get('sell_type', sell_cfg.get('type', 'all'))
                await self.bot.neura_enqueue(f"sell {sell_type}", priority=2)
                self.last_sell_time = time.time()
                self.bot.log("SYS", "Low funds detected. Triggered AutoSell.")

async def setup(bot):
    await bot.add_cog(SellSac(bot))
