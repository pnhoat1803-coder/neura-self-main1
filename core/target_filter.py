# This file is part of NeuraSelf-UwU.
# Copyright (c) 2025-Present Routo
#
# Portions adapted from owo-dusk (EchoQuill, GPL-3.0).
#
# NeuraSelf-UwU is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Pre-dispatch gateway event filter for multi-account efficiency."""

from __future__ import annotations

from core.defaults import get_advanced, get_farming_cfg, get_reaction_bot_cfg, get_social_cfg

OWO_BOT_ID = 408785106942164992
REACTION_BOT_ID = 519287796549156864


def lean_on(bot) -> bool:
    return bool(getattr(bot, "gateway_lean", True))


def _as_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _monitor_bot_id(bot) -> int:
    cfg = getattr(bot, "config", None)
    raw = get_advanced(cfg, "monitor_bot_id", OWO_BOT_ID)
    return _as_int(raw) or OWO_BOT_ID


def _spam_ids(bot) -> set[int]:
    ids: set[int] = set()
    cid = _as_int(getattr(bot, "channel_id", None))
    if cid is not None:
        ids.add(cid)
    for ch in getattr(bot, "channels", None) or []:
        parsed = _as_int(ch)
        if parsed is not None:
            ids.add(parsed)
    return ids


def _feature_ids(bot) -> set[int]:
    ids: set[int] = set()
    cfg = getattr(bot, "config", None)
    if not isinstance(cfg, dict):
        return ids

    gw_cfg = get_social_cfg(cfg, "giveaway")
    if gw_cfg.get("enabled", False):
        for key in ("channels_to_join", "channelsToJoin", "channels"):
            raw = gw_cfg.get(key)
            if isinstance(raw, (list, tuple, set)):
                for item in raw:
                    cid = _as_int(item)
                    if cid is not None:
                        ids.add(cid)

    boss_cfg = get_social_cfg(cfg, "boss")
    if boss_cfg.get("enabled", False) and boss_cfg.get("enable_boss_channel", False):
        for item in boss_cfg.get("boss_channel", []) or []:
            cid = _as_int(item)
            if cid is not None:
                ids.add(cid)

    return ids


def _boss_on(bot) -> bool:
    cfg = getattr(bot, "config", None)
    if not isinstance(cfg, dict):
        return False
    return bool(get_social_cfg(cfg, "boss").get("enabled", False))


def _reaction_bot_on(bot) -> bool:
    cfg = getattr(bot, "config", None)
    if not isinstance(cfg, dict):
        return False
    return bool(get_reaction_bot_cfg(cfg).get("enabled", False))


def _self_ids(bot) -> set[int]:
    ids: set[int] = set()
    uid = _as_int(getattr(getattr(bot, "user", None), "id", None))
    if uid is not None:
        ids.add(uid)
    uid2 = _as_int(getattr(bot, "user_id", None))
    if uid2 is not None:
        ids.add(uid2)
    return ids


def wanted(bot, channel_id, in_guild: bool, author_id) -> bool:
    """Return True when an event should be dispatched to cog listeners."""
    if not lean_on(bot):
        return True
    cid = _as_int(channel_id)
    aid = _as_int(author_id)
    if cid is None:
        return True
    if cid in _spam_ids(bot) or cid in _feature_ids(bot):
        return True
    if aid is None:
        return not in_guild
    if aid in _self_ids(bot):
        return True
    owo_id = _monitor_bot_id(bot)
    if not in_guild:
        return aid == owo_id or aid in _self_ids(bot)
    if aid == owo_id:
        return _boss_on(bot)
    if aid == REACTION_BOT_ID:
        return _reaction_bot_on(bot)
    return False


def raw_message_wanted(bot, data) -> bool:
    if not lean_on(bot) or not isinstance(data, dict):
        return True
    author = data.get("author")
    author_id = author.get("id") if isinstance(author, dict) else None
    return wanted(bot, data.get("channel_id"), data.get("guild_id") is not None, author_id)


def message_wanted(bot, message) -> bool:
    if not lean_on(bot):
        return True
    cid = getattr(getattr(message, "channel", None), "id", None)
    if cid is None:
        cid = getattr(message, "channel_id", None)
    in_guild = getattr(message, "guild", None) is not None or getattr(message, "guild_id", None) is not None
    return wanted(bot, cid, in_guild, getattr(getattr(message, "author", None), "id", None))


def event_wanted(bot, event: str, args) -> bool:
    if not lean_on(bot) or not args:
        return True
    if event == "message":
        return message_wanted(bot, args[0])
    if event == "message_edit":
        return message_wanted(bot, args[-1])
    if event == "raw_message_edit":
        payload = args[0]
        guild_id = getattr(payload, "guild_id", None)
        return wanted(bot, getattr(payload, "channel_id", None), guild_id is not None, None)
    return True
