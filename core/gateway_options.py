# This file is part of NeuraSelf-UwU.
# Copyright (c) 2025-Present Routo
#
# Portions adapted from owo-dusk (EchoQuill, GPL-3.0).
#
# NeuraSelf-UwU is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Lean Discord gateway options for multi-account self-bot efficiency."""

from __future__ import annotations

import logging
import re

import discord

_log = logging.getLogger(__name__)

_PARAM = re.compile(r"^\s*([a-z_][a-z0-9_]*):(?=\s)", re.MULTILINE)
_documented: frozenset[str] | None = None


def library_options(doc: str | None = None) -> frozenset[str]:
    """Return option names documented by the installed ``discord.Client``."""
    global _documented
    if doc is not None:
        return frozenset(_PARAM.findall(doc))
    if _documented is None:
        _documented = frozenset(_PARAM.findall(discord.Client.__doc__ or ""))
    return _documented


def _cfg_val(gateway, key: str, default):
    if gateway is None:
        return default
    if isinstance(gateway, dict):
        return gateway.get(key, default)
    return getattr(gateway, key, default)


def gateway_options(gateway=None, supported=None) -> dict:
    """Build lean ``discord.Client`` keyword options when ``lean`` is enabled (default True)."""
    lean = bool(_cfg_val(gateway, "lean", True))
    if not lean:
        return {}
    names = library_options() if supported is None else frozenset(supported)
    options: dict = {}

    subscriptions = bool(_cfg_val(gateway, "guild_subscriptions", _cfg_val(gateway, "guildSubscriptions", False)))
    chunk = bool(_cfg_val(gateway, "chunk_guilds", _cfg_val(gateway, "chunkGuilds", False)))
    max_messages = _cfg_val(gateway, "max_messages", _cfg_val(gateway, "maxMessages", 0))

    if "guild_subscriptions" in names:
        options["guild_subscriptions"] = subscriptions
        if chunk and not subscriptions:
            _log.warning("gateway.chunk_guilds needs guild_subscriptions; chunking stays off")
            chunk = False
    elif "request_guilds" in names:
        options["request_guilds"] = bool(_cfg_val(gateway, "request_guilds", False))

    if "chunk_guilds_at_startup" in names:
        options["chunk_guilds_at_startup"] = chunk

    if "max_messages" in names:
        try:
            max_msg_int = int(max_messages) if max_messages is not None else 0
        except (TypeError, ValueError):
            max_msg_int = 0
        options["max_messages"] = None if max_msg_int <= 0 else max_msg_int

    return options
