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

import discord
from discord.ext import commands

from utils import history_tracker as ht


DEFAULT_JOIN_DELAY: tuple[float, float] = (40.0, 100.0)
DEFAULT_BACKFILL_LIMIT: int = 6
DEFAULT_STARTUP_STAGGER: tuple[float, float] = (5.0, 20.0)
DEFAULT_BACKFILL_SPACING: tuple[float, float] = (2.5, 6.0)
OWO_GIVEAWAY_MARKER: str = "a new giveaway appeared!"


def _parse_positive_int(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    text = str(value).strip()
    if text.isdigit():
        num = int(text)
        return num if num > 0 else None
    return None


def _normalize_channel_ids(raw) -> list[int]:
    """Normalize list/tuple/set, comma string, or single int to deduplicated channel IDs."""
    candidates = []
    if raw is None:
        return []
    if isinstance(raw, str):
        candidates = [part.strip() for part in raw.split(",") if part.strip()]
    elif isinstance(raw, (list, tuple, set)):
        candidates = list(raw)
    else:
        candidates = [raw]

    seen: set[int] = set()
    result: list[int] = []
    for item in candidates:
        cid = _parse_positive_int(item)
        if cid is not None and cid not in seen:
            seen.add(cid)
            result.append(cid)
    return result


class Giveaway(commands.Cog):
    """Multi-account safe OwO Bot main-server giveaway auto-joiner."""

    def __init__(
        self,
        bot,
        db_path: str | None = None,
        startup_stagger: tuple[float, float] = DEFAULT_STARTUP_STAGGER,
        backfill_spacing: tuple[float, float] = DEFAULT_BACKFILL_SPACING,
    ):
        self.bot = bot
        self._db_path = db_path
        self._startup_stagger = startup_stagger
        self._backfill_spacing = backfill_spacing
        self._pending_tasks: dict[str, asyncio.Task] = {}
        self._backfill_task: asyncio.Task | None = None
        self._backfilled_channels: set[int] = set()
        self._ended_ids: set[str] = set()

    def _get_cfg(self) -> dict:
        from core.defaults import get_social_cfg
        social = (self.bot.config.get("social_and_routines") or {}).get("giveaway")
        commands_cfg = self.bot.config.get("commands", {}) or {}
        base = commands_cfg.get("giveaway", {}) or {}
        top = self.bot.config.get("giveaway", {}) or {}
        merged = {}
        for part in (base, social if isinstance(social, dict) else {}, top):
            if isinstance(part, dict):
                merged.update(part)
        return merged

    def _is_enabled(self) -> bool:
        return bool(self._get_cfg().get("enabled", False))

    def _is_paused(self) -> bool:
        if getattr(self.bot, "paused", False):
            return True
        is_paused_by = getattr(self.bot, "is_paused_by", None)
        if callable(is_paused_by) and is_paused_by("captcha"):
            return True
        return False

    def _is_bot_ready(self) -> bool:
        if getattr(self.bot, "neura_ready", False):
            return True
        ready_attr = getattr(self.bot, "is_ready", False)
        return bool(ready_attr() if callable(ready_attr) else ready_attr)

    def _get_uid(self) -> str:
        user = getattr(self.bot, "user", None)
        if user and getattr(user, "id", None):
            return str(user.id)
        return str(getattr(self.bot, "user_id", "") or "")

    def _get_target_channels(self) -> list[int]:
        cfg = self._get_cfg()
        for key in ("channels_to_join", "channelsToJoin", "channels"):
            if key in cfg and cfg[key] is not None:
                return _normalize_channel_ids(cfg[key])
        return []

    def _get_join_delay(self) -> tuple[float, float]:
        cfg = self._get_cfg()
        raw = cfg.get("join_delay")
        if raw is not None:
            if isinstance(raw, (list, tuple)) and len(raw) >= 2:
                try:
                    lo = max(0.0, float(raw[0]))
                    hi = max(lo, float(raw[1]))
                    return (lo, hi)
                except (TypeError, ValueError):
                    pass
            elif isinstance(raw, (int, float)) and not isinstance(raw, bool):
                val = max(0.0, float(raw))
                return (val, val)

        legacy_cd = cfg.get("cooldown")
        if isinstance(legacy_cd, (list, tuple)) and len(legacy_cd) >= 2:
            try:
                lo = max(0.0, float(legacy_cd[0]))
                hi = max(lo, float(legacy_cd[1]))
                return (lo, hi)
            except (TypeError, ValueError):
                pass
        return DEFAULT_JOIN_DELAY

    def _get_backfill_limit(self) -> int:
        cfg = self._get_cfg()
        raw = cfg.get("backfill_limit", cfg.get("messageRangeToCheck", DEFAULT_BACKFILL_LIMIT))
        try:
            limit = int(raw)
        except (TypeError, ValueError):
            limit = DEFAULT_BACKFILL_LIMIT
        return max(1, min(50, limit))

    def _is_valid_author(self, message) -> bool:
        from core.defaults import get_advanced
        monitor_id = str(get_advanced(self.bot.config, "monitor_bot_id", "408785106942164992") or "").strip()
        author = getattr(message, "author", None)
        author_id = getattr(author, "id", None)
        if monitor_id and author_id is not None:
            return str(author_id) == monitor_id
        return True

    def _has_giveaway_embed(self, message) -> bool:
        embeds = getattr(message, "embeds", None) or []
        for embed in embeds:
            author = getattr(embed, "author", None)
            author_name = getattr(author, "name", None)
            if isinstance(author_name, str) and OWO_GIVEAWAY_MARKER in author_name.lower():
                return True
        return False

    def _iter_buttons(self, message):
        for comp in getattr(message, "components", None) or []:
            children = getattr(comp, "children", None)
            items = children if children is not None else [comp]
            for child in items:
                if callable(getattr(child, "click", None)) and not getattr(child, "url", None):
                    yield child

    def _find_join_button(self, message):
        for child in self._iter_buttons(message):
            if not getattr(child, "disabled", False):
                return child
        return None

    def _has_only_disabled_buttons(self, message) -> bool:
        saw_button = False
        for child in self._iter_buttons(message):
            saw_button = True
            if not getattr(child, "disabled", False):
                return False
        return saw_button

    async def _delayed_join(self, message, delay: float | None = None) -> bool:
        uid = self._get_uid()
        msg_id = str(getattr(message, "id", "") or "")
        if not uid or not msg_id:
            return False

        if not self._is_enabled() or self._is_paused():
            return False
        if msg_id in self._ended_ids or ht.has_joined_giveaway(uid, msg_id, db_path=self._db_path):
            return False

        if self._find_join_button(message) is None:
            if self._has_only_disabled_buttons(message):
                self._ended_ids.add(msg_id)
            return False

        sleep_for = random.uniform(*self._get_join_delay()) if delay is None else max(0.0, float(delay))
        if sleep_for > 0:
            await asyncio.sleep(sleep_for)

        if not self._is_enabled() or self._is_paused():
            self.bot.log("INFO", f"Giveaway: Aborted join for {msg_id} (paused or disabled during jitter).")
            return False

        channel_id = _parse_positive_int(getattr(getattr(message, "channel", None), "id", None))
        if channel_id is None or channel_id not in set(self._get_target_channels()):
            return False

        if msg_id in self._ended_ids or ht.has_joined_giveaway(uid, msg_id, db_path=self._db_path):
            return False

        button = self._find_join_button(message)
        if button is None:
            if self._has_only_disabled_buttons(message):
                self._ended_ids.add(msg_id)
            return False

        channel_name = getattr(getattr(message, "channel", None), "name", str(channel_id))
        try:
            await button.click()
            ht.record_joined_giveaway(uid, msg_id, db_path=self._db_path)
            self.bot.log("SUCCESS", f"Joined giveaway ({msg_id}) in #{channel_name}")
            return True
        except discord.InvalidData:
            # discord.py-self raises InvalidData when the 204 interaction has no gateway ack.
            ht.record_joined_giveaway(uid, msg_id, db_path=self._db_path)
            self.bot.log("SUCCESS", f"Joined giveaway ({msg_id}) in #{channel_name}")
            return True
        except discord.HTTPException as e:
            status = getattr(e, "status", None)
            code = getattr(e, "code", None)
            self.bot.log("WARN", f"Giveaway: Skipped {msg_id} in #{channel_name} (HTTP {status}, code={code})")
            if status != 429 and (status is None or status < 500):
                self._ended_ids.add(msg_id)
            return False
        except asyncio.CancelledError:
            raise
        except Exception as e:
            err_str = str(e)
            if "Did not receive a response" in err_str or "Didn't receive a response" in err_str:
                ht.record_joined_giveaway(uid, msg_id, db_path=self._db_path)
                self.bot.log("SUCCESS", f"Joined giveaway ({msg_id}) in #{channel_name}")
                return True
            self.bot.log("ERROR", f"Giveaway: Failed to join {msg_id}: {e}")
            return False

    async def _backfill_recent_giveaways(self, *, stagger: bool = True) -> None:
        try:
            if stagger:
                lo, hi = self._startup_stagger
                if hi > 0:
                    await asyncio.sleep(random.uniform(max(0.0, lo), max(0.0, hi)))

            if not self._is_bot_ready() and hasattr(self.bot, "wait_until_ready"):
                await self.bot.wait_until_ready()

            if not self._is_enabled() or self._is_paused():
                return

            uid = self._get_uid()
            channels = [c for c in self._get_target_channels() if c not in self._backfilled_channels]
            limit = self._get_backfill_limit()
            if not uid or not channels:
                return

            self.bot.log("SYS", f"Giveaway: Scanning {len(channels)} channel(s) (limit={limit}) for missed giveaways...")

            for channel_id in channels:
                if not self._is_enabled() or self._is_paused():
                    return

                channel = self.bot.get_channel(channel_id)
                if not channel:
                    try:
                        channel = await self.bot.fetch_channel(channel_id)
                    except Exception as e:
                        self.bot.log("WARN", f"Giveaway: Unable to access channel {channel_id}: {e}")
                        self._backfilled_channels.add(channel_id)
                        continue

                guild = getattr(channel, "guild", None)
                me = getattr(guild, "me", None) if guild is not None else None
                if me is not None and hasattr(channel, "permissions_for"):
                    try:
                        perms = channel.permissions_for(me)
                        if not perms.read_messages or not perms.read_message_history:
                            self._backfilled_channels.add(channel_id)
                            continue
                    except Exception:
                        pass

                try:
                    async for msg in channel.history(limit=limit):
                        if not self._is_enabled() or self._is_paused():
                            return
                        if not self._is_valid_author(msg) or not self._has_giveaway_embed(msg):
                            continue

                        msg_id = str(getattr(msg, "id", "") or "")
                        if not msg_id or msg_id in self._ended_ids:
                            continue
                        if msg_id in self._pending_tasks and not self._pending_tasks[msg_id].done():
                            continue
                        if ht.has_joined_giveaway(uid, msg_id, db_path=self._db_path):
                            continue

                        if self._find_join_button(msg) is None:
                            if self._has_only_disabled_buttons(msg):
                                self._ended_ids.add(msg_id)
                            continue

                        lo, hi = self._backfill_spacing
                        spacing = random.uniform(max(0.0, lo), max(0.0, hi))
                        await self._delayed_join(msg, delay=spacing)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    self.bot.log("WARN", f"Giveaway: History scan error in channel {channel_id}: {e}")

                self._backfilled_channels.add(channel_id)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.bot.log("ERROR", f"Giveaway backfill failed: {e}")

    async def _cancel_all_tasks(self) -> int:
        cancelled_tasks: list[asyncio.Task] = []
        current = asyncio.current_task()

        if self._backfill_task is not None and not self._backfill_task.done():
            self._backfill_task.cancel()
            cancelled_tasks.append(self._backfill_task)
        self._backfill_task = None

        for task in list(self._pending_tasks.values()):
            if not task.done():
                task.cancel()
                cancelled_tasks.append(task)
        self._pending_tasks.clear()

        awaitable = [t for t in cancelled_tasks if t is not current]
        if awaitable:
            await asyncio.gather(*awaitable, return_exceptions=True)
        return len(cancelled_tasks)

    @commands.Cog.listener()
    async def on_message(self, message):
        if not self._is_bot_ready():
            return
        if not self._is_valid_author(message):
            return

        if getattr(self.bot, "owo_user", None) is None and getattr(message, "author", None) is not None:
            self.bot.owo_user = message.author

        if not self._is_enabled() or self._is_paused():
            return

        channel_id = _parse_positive_int(getattr(getattr(message, "channel", None), "id", None))
        if channel_id is None or channel_id not in set(self._get_target_channels()):
            return

        if not self._has_giveaway_embed(message):
            return

        uid = self._get_uid()
        msg_id = str(getattr(message, "id", "") or "")
        if not uid or not msg_id or msg_id in self._ended_ids:
            return

        existing = self._pending_tasks.get(msg_id)
        if existing is not None and not existing.done():
            return

        if self._find_join_button(message) is None:
            if self._has_only_disabled_buttons(message):
                self._ended_ids.add(msg_id)
            return

        if ht.has_joined_giveaway(uid, msg_id, db_path=self._db_path):
            return

        delay = random.uniform(*self._get_join_delay())
        task = asyncio.create_task(self._delayed_join(message, delay=delay))
        self._pending_tasks[msg_id] = task

        def _cleanup(done_task: asyncio.Task, mid: str = msg_id) -> None:
            if self._pending_tasks.get(mid) is done_task:
                self._pending_tasks.pop(mid, None)

        task.add_done_callback(_cleanup)

    async def register_actions(self):
        if not self._is_enabled():
            cancelled = await self._cancel_all_tasks()
            self._backfilled_channels.clear()
            if cancelled:
                self.bot.log("SYS", "Giveaway disabled — pending tasks cancelled.")
            return

        allowed = set(self._get_target_channels())
        for mid, task in list(self._pending_tasks.items()):
            if task.done():
                self._pending_tasks.pop(mid, None)

        # Reset backfill cache for removed channels so re-adding later triggers scan.
        self._backfilled_channels &= allowed

        pending_channels = [c for c in allowed if c not in self._backfilled_channels]
        if pending_channels and (self._backfill_task is None or self._backfill_task.done()):
            self._backfill_task = asyncio.create_task(self._backfill_recent_giveaways())

    async def cog_load(self):
        if self._is_bot_ready():
            await self.register_actions()

    async def cog_unload(self):
        await self._cancel_all_tasks()
        self._backfilled_channels.clear()


async def setup(bot):
    cog = Giveaway(bot)
    await bot.add_cog(cog)
