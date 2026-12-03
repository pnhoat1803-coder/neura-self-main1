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
from core import state

class Control(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message):
        if str(message.author.id) != str(self.bot.user_id):
            return
            
        content = message.content.lower().strip()
        
        if content == '.stop':
            if not self.bot.is_paused_by("manual"):
                self.bot.pause("manual")
                self.bot.log("SYS", "Bot PAUSED via Chat cmd")
                
        elif content == '.start' or content == '.resume':
            if self.bot.is_paused_by("captcha"):
                self.bot.log("WARN", "Cannot resume via chat cmd: captcha pause is still active.")
            elif self.bot.paused:
                resumed = self.bot.resume("manual")
                if resumed:
                    self.bot.throttle_until = 0
                    self.bot.log("SYS", "Bot RESUMED via Chat cmd")
                else:
                    self.bot.log("WARN", "Manual pause cleared, but another pause owner is still active.")


        elif content == '.status':
            status = "PAUSED " if self.bot.paused else "RUNNING "

            uptime = time.time() - state.stats['uptime_start']
            hours = int(uptime // 3600)
            minutes = int((uptime % 3600) // 60)
            status += f"| Uptime: {hours}h {minutes}m"
            self.bot.log("SYS", status)

async def setup(bot):
    cog = Control(bot)
    await bot.add_cog(cog)