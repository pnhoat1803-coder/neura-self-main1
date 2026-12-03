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
import time

from core.defaults import (
    DEFAULT_SPEED_PRESETS,
    get_human_breaks_cfg,
    get_typing_enabled,
    get_typing_speed,
)
from utils.misspell import misspell_command

SPEED_PRESETS = DEFAULT_SPEED_PRESETS


def normalize_time(val):
    """Normalize configured delay values in seconds (never divide >= 2s by 1000)."""
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        return 0.1
    if val < 0:
        return 0.0
    return float(val)


def normalize_mistake(val):
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        return 0.0
    if val < 0:
        return 0.0
    if val > 1:
        return min(1.0, float(val) / 100.0)
    return float(val)


def validate_pair(min_val, max_val):
    min_val = normalize_time(min_val)
    max_val = normalize_time(max_val)
    if min_val > max_val:
        min_val, max_val = max_val, min_val
    return min_val, max_val


def _resolve_break_minutes(hb_cfg: dict) -> tuple[bool, float, float]:
    enabled = bool(hb_cfg.get("enabled", True))
    raw_interval = hb_cfg.get("interval_min")
    if raw_interval is None:
        raw_interval = hb_cfg.get("every_minutes", 45)
    raw_duration = hb_cfg.get("duration_min")
    if raw_duration is None:
        raw_duration = hb_cfg.get("duration_minutes", 10)
    try:
        interval_sec = max(0.0, float(raw_interval)) * 60.0
    except (TypeError, ValueError):
        interval_sec = 45.0 * 60.0
    try:
        duration_sec = max(0.0, float(raw_duration)) * 60.0
    except (TypeError, ValueError):
        duration_sec = 10.0 * 60.0
    return enabled, interval_sec, duration_sec


async def _simulate_typing(channel, text: str, key_delay_min: float, key_delay_max: float, enter_delay_min: float, enter_delay_max: float, bot) -> float:
    typing_start = time.time()
    async with channel.typing():
        for char in str(text):
            if getattr(bot, "paused", False) or not getattr(bot, "active", True):
                return -1.0
            delay = random.uniform(key_delay_min, key_delay_max)
            if char in ".,!?;":
                delay += random.uniform(0.1, 0.2)
            if delay > 0:
                await asyncio.sleep(delay)

        enter_delay = random.uniform(enter_delay_min, enter_delay_max)
        if enter_delay > 0:
            await asyncio.sleep(enter_delay)

        await channel.send(text)
    return round(time.time() - typing_start, 2)


class NeuraHuman:
    @staticmethod
    async def check_and_run_human_break(bot) -> bool:
        """Run scheduled human break independently of typing_enabled/skip_typing.

        Returns True if a break was executed during this call.
        """
        if getattr(bot, "is_on_break", False):
            bot.log("STEALTH", "Waiting for existing break to finish...")
            while getattr(bot, "is_on_break", False) and getattr(bot, "active", True):
                await asyncio.sleep(1)
            return False

        hb_cfg = get_human_breaks_cfg(getattr(bot, "config", None))
        hb_enabled, hb_interval, hb_duration = _resolve_break_minutes(hb_cfg)

        grind_active = float(getattr(bot, "grind_active_time", 0.0) or 0.0)
        last_check = float(getattr(bot, "last_break_check", 0.0) or 0.0)
        runtime = grind_active - last_check

        if not (hb_enabled and hb_interval > 0 and hb_duration > 0 and runtime >= hb_interval):
            return False

        break_lock = getattr(bot, "break_lock", None)
        if break_lock is None:
            break_lock = asyncio.Lock()
            try:
                bot.break_lock = break_lock
            except Exception:
                pass

        async with break_lock:
            cur_runtime = float(getattr(bot, "grind_active_time", 0.0) or 0.0) - float(getattr(bot, "last_break_check", 0.0) or 0.0)
            if cur_runtime < hb_interval or getattr(bot, "is_on_break", False):
                return False

            bot.is_on_break = True
            start_break_time = time.time()
            mins_label = round(hb_duration / 60.0, 1)
            bot.log("STEALTH", f"Break started – pausing for {mins_label:g} min")
            try:
                while bot.is_on_break and getattr(bot, "active", True):
                    curr_hb = get_human_breaks_cfg(getattr(bot, "config", None))
                    curr_enabled, _, curr_duration = _resolve_break_minutes(curr_hb)
                    if not curr_enabled:
                        bot.log("STEALTH", "Break interrupted – disabled in settings")
                        break
                    if time.time() - start_break_time >= curr_duration:
                        break
                    await asyncio.sleep(min(1.0, max(0.05, curr_duration - (time.time() - start_break_time))))
            finally:
                bot.last_break_check = float(getattr(bot, "grind_active_time", 0.0) or 0.0)
                bot.is_on_break = False
                bot.last_activity_time = time.time()
                bot.log("STEALTH", "Break finished – resuming")
            return True

    @staticmethod
    async def neura_send(bot, channel, content):
        await NeuraHuman.check_and_run_human_break(bot)

        typing_enabled = get_typing_enabled(bot.config)
        if not typing_enabled:
            try:
                await channel.send(content)
                return True
            except Exception:
                return False

        speed_preset_name = get_typing_speed(bot.config)
        adv_overrides = bot.config.get("advanced_overrides", {}) if isinstance(bot.config, dict) else {}
        stealth_cfg = bot.config.get("stealth", {}) if isinstance(bot.config, dict) else {}
        adv_sc = adv_overrides.get("speed_custom") if isinstance(adv_overrides, dict) else None
        stealth_sc = stealth_cfg.get("speed_custom") if isinstance(stealth_cfg, dict) else None
        if isinstance(adv_sc, dict) and adv_sc.get("enabled"):
            custom_overrides = adv_sc
        elif isinstance(stealth_sc, dict):
            custom_overrides = stealth_sc
        else:
            custom_overrides = {}
        use_custom = bool(custom_overrides.get("enabled", False)) if isinstance(custom_overrides, dict) else False

        preset = SPEED_PRESETS.get(speed_preset_name, SPEED_PRESETS["medium"]).copy()
        if use_custom:
            for key in preset:
                val = custom_overrides.get(key)
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    preset[key] = float(val)

        reaction_min, reaction_max = validate_pair(preset["reaction_min"], preset["reaction_max"])
        key_delay_min, key_delay_max = validate_pair(preset["key_delay_min"], preset["key_delay_max"])
        enter_delay_min, enter_delay_max = validate_pair(preset["enter_delay_min"], preset["enter_delay_max"])
        mistake_rate = normalize_mistake(preset.get("mistake_rate", 0.0))

        log_str = (
            f"Settings: preset={speed_preset_name}, custom={use_custom}, "
            f"reaction {reaction_min:.2f}–{reaction_max:.2f}s, "
            f"key {key_delay_min:.2f}–{key_delay_max:.2f}s, "
            f"enter {enter_delay_min:.2f}–{enter_delay_max:.2f}s, "
            f"mistake {mistake_rate:.2f}"
        )
        if getattr(bot, "last_stealth_log", None) != log_str:
            bot.log("STEALTH", log_str)
            bot.last_stealth_log = log_str

        reaction_time = random.uniform(reaction_min, reaction_max)
        if reaction_time > 0:
            await asyncio.sleep(reaction_time)

        try:
            should_typo = mistake_rate > 0.0 and len(str(content).strip()) >= 2 and random.random() < mistake_rate
            if should_typo:
                typo_msg = misspell_command(str(content))
                if typo_msg and typo_msg != str(content):
                    typo_dur = await _simulate_typing(
                        channel, typo_msg, key_delay_min, key_delay_max, enter_delay_min, enter_delay_max, bot
                    )
                    if typo_dur < 0:
                        return False
                    correction_pause = random.uniform(max(0.25, reaction_min), max(0.75, reaction_max))
                    bot.log("STEALTH", f"Typo sent ({typo_msg!r}), correcting in {correction_pause:.2f}s")
                    if correction_pause > 0:
                        await asyncio.sleep(correction_pause)

            total_time = await _simulate_typing(
                channel, str(content), key_delay_min, key_delay_max, enter_delay_min, enter_delay_max, bot
            )
            if total_time < 0:
                return False
            bot.last_typing_time = total_time
            return True

        except Exception:
            try:
                await channel.send(content)
                return True
            except Exception as final_e:
                bot.log("ERROR", f"Critical send failure: {final_e}")
                return False

    @staticmethod
    def neura_calculate_typing_speed(text, wpm=55):
        return (len(text) / 5) / wpm * 60
