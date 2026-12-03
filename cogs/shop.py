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
import re
import time
import core.state as state
from core.defaults import get_farming_cfg
from discord.ext import commands

class Shop(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.active = True
        self.cash_regex = r"for \*\*(\d+)\*\* <:cowoncy:\d+>"
        self.cash_required = {
            1: 10, 2: 100, 3: 1000, 4: 10000, 
            5: 100000, 6: 1000000, 7: 10000000
        }
        self._pending_cash_check = False

    async def _send_buy_command(self):
        cnf = get_farming_cfg(self.bot.config, 'shop')
        if not cnf.get('enabled', False):
            return

        items = cnf.get('items_to_buy', cnf.get('itemsToBuy', []))
        if isinstance(items, int):
            items = [items]
        valid_items = [item for item in items if item in range(1, 8)]
        if not valid_items:
            return

        st = state.account_stats.get(self.bot.user_id, {})
        current_balance = state.resolve_account_cash(st) if st.get('cash_synced') or st.get('current_cash') not in (None, 0) else None

        if current_balance is None:
            if not self._pending_cash_check:
                self.bot.log("Shop", "Balance unknown. Syncing via 'owo cash'...")
                self._pending_cash_check = True
                cash_cmd = self.bot._fix_command("cash") if hasattr(self.bot, "_fix_command") else "owo cash"
                await self.bot.neura_enqueue(cash_cmd, priority=1, skip_typing=True)
            return

        self._pending_cash_check = False
        item_id = random.choice(valid_items)
        price = self.cash_required.get(item_id, 0)
        
        if current_balance >= price:
            await self.bot.neura_enqueue(f"owo buy {item_id}", priority=3)
            self.bot.log("Shop", f"Buying item #{item_id} (price: {price}, balance: {current_balance})")
        else:
            self.bot.log("Shop", f"Not enough cowoncy to buy item #{item_id} (need {price}, have {current_balance})")

    @commands.Cog.listener()
    async def on_message(self, message):
        from core.defaults import get_advanced
        monitor_id = str(get_advanced(self.bot.config, 'monitor_bot_id', '408785106942164992'))
        if str(message.author.id) != monitor_id:
            return
            
        all_channels = [str(c) for c in self.bot.channels]
        if str(message.channel.id) not in all_channels:
            return

        if not self.bot.is_message_for_me(message):
            return

        from cogs.response_handler import ResponseHandler
        full_text = ResponseHandler.build_owo_preview(message, max_len=4000) or (message.content or "")
        content = full_text.lower()

        amount = ResponseHandler.extract_cowoncy_balance(full_text)
        if amount is not None:
            self._pending_cash_check = False
            # ResponseHandler owns canonical cash parsing when loaded; only update here if standalone
            if not (hasattr(self.bot, "get_cog") and self.bot.get_cog("ResponseHandler")):
                uid = str(getattr(self.bot, "user_id", None) or getattr(getattr(self.bot, "user", None), "id", "") or "")
                if uid:
                    state.update_account_cash(uid, amount, record_history=True, save=True)
                    self.bot.log("Shop", f"Balance synced: {amount:,} cowoncy")

        if "you bought a" in content:
            match = re.search(self.cash_regex, message.content or full_text)
            if match:
                price = int(match.group(1))
                uid = str(getattr(self.bot, "user_id", None) or getattr(getattr(self.bot, "user", None), "id", "") or "")
                st = state.account_stats.get(uid, {})
                cur_cash = state.resolve_account_cash(st) if st else None
                if cur_cash is not None and uid:
                    state.update_account_cash(uid, max(0, cur_cash - price), record_history=False, save=True)
                    self.bot.log("SUCCESS", f"Shop: Bought item. Balance updated: -{price} cowoncy")

    async def _sync_balance(self):
        """Periodically send 'owo cash' to keep the balance up to date."""
        cnf = get_farming_cfg(self.bot.config, 'shop')
        if not cnf.get('enabled', False):
            return
        self.bot.log("Shop", "Auto-syncing balance via 'owo cash'...")
        cash_cmd = self.bot._fix_command("cash") if hasattr(self.bot, "_fix_command") else "owo cash"
        await self.bot.neura_enqueue(cash_cmd, priority=3)

    @staticmethod
    def _pick_check_balance_delay(cb_cfg: dict) -> float:
        raw = cb_cfg.get("cooldown", [600, 900])
        try:
            if isinstance(raw, (list, tuple)) and len(raw) >= 2:
                lo, hi = sorted((max(30.0, float(raw[0])), max(30.0, float(raw[1]))))
                return random.uniform(lo, hi)
            return max(30.0, float(raw))
        except (TypeError, ValueError):
            return random.uniform(600.0, 900.0)

    async def _run_check_balance(self):
        """Scheduled periodic balance check controlled by commands.check_balance."""
        cb_cfg = get_farming_cfg(self.bot.config, 'check_balance')
        if not cb_cfg.get('enabled', True):
            return None
        if 'check_balance' in self.bot.cmd_states:
            self.bot.cmd_states['check_balance']['delay'] = self._pick_check_balance_delay(cb_cfg)
        cash_cmd = self.bot._fix_command("cash") if hasattr(self.bot, "_fix_command") else "owo cash"
        self.bot.log("INFO", f"Scheduled balance check queued ({cash_cmd})")
        return cash_cmd

    async def register_actions(self):
        cb_cfg = get_farming_cfg(self.bot.config, 'check_balance')
        if cb_cfg.get('enabled', True):
            cb_delay = self._pick_check_balance_delay(cb_cfg)
            await self.bot.neura_register_command(
                "check_balance",
                self._run_check_balance,
                priority=self.bot.get_cmd_priority("check_balance", 4),
                delay=cb_delay,
                initial_offset=cb_delay,
            )
        elif "check_balance" in self.bot.cmd_states:
            del self.bot.cmd_states["check_balance"]

        cnf = get_farming_cfg(self.bot.config, 'shop')
        if cnf.get('enabled', False):
            cooldown = cnf.get('cooldown', 3600)
            await self.bot.neura_register_command(
                "shop_buy", 
                self._send_buy_command, 
                priority=self.bot.get_cmd_priority("shop_buy", 3), 
                delay=cooldown, 
                initial_offset=random.randint(60, 120)
            )

            await self.bot.neura_register_command(
                "shop_cash_sync",
                self._sync_balance,
                priority=self.bot.get_cmd_priority("shop_cash_sync", 3),
                delay=7200,
                initial_offset=30
            )

async def setup(bot):
    cog = Shop(bot)
    await bot.add_cog(cog)
