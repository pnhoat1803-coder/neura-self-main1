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
Built-in defaults, internalized static tables, sparse-override helpers,
and unified config resolvers for NeuraSelf-UwU.

Layering order at runtime:
    core/defaults.py  <-  config/global_settings.json  <-  config/<user_id>_settings.json  <-  advanced_overrides
"""

from __future__ import annotations

import copy
import json
import os
import threading
from typing import Any


# ---------------------------------------------------------------------------
# 1. Internalized Static Tables (formerly cmd_priorities.json, shortform.json, logmisc.json)
# ---------------------------------------------------------------------------

DEFAULT_CMD_PRIORITIES: dict[str, int] = {
    "owo": 1,
    "hunt": 2,
    "battle": 2,
    "coinflip": 4,
    "slots": 4,
    "blackjack": 4,
    "cursepray": 4,
    "daily": 3,
    "cookie": 4,
    "quest": 4,
    "huntbot": 4,
    "level_quotes": 4,
    "channelswitch": 5,
    "shop_buy": 3,
    "shop_cash_sync": 3,
    "check_balance": 4,
    "sell": 4,
    "sacrifice": 4,
}

DEFAULT_SHORTFORMS: dict[str, str] = {
    "hunt": "h",
    "battle": "b",
    "coinflip": "cf",
    "slots": "s",
    "huntbot": "hb",
    "sacrifice": "sc",
    "inventory": "inv",
    "lootbox": "lb",
    "crate": "wc",
}

DEFAULT_LOG_MISC: dict[str, dict[str, str]] = {
    "colors": {
        "SYS": "#00ffff",
        "CMD": "#00ff00",
        "INFO": "#0099ff",
        "SUCCESS": "#00ff00",
        "COOLDOWN": "#ffff00",
        "ALARM": "#ff0000",
        "ERROR": "#ff0000",
        "SECURITY": "#ff0000",
        "AutoHunt": "#00ffff",
    },
    "commands": {
        "hunt": "#ff1f1f",
        "battle": "#3b82f6",
        "curse": "#9b59b6",
        "huntbot": "#00ff88",
        "daily": "#f1c40f",
        "cookie": "#e91e63",
        "owo": "#ffffff",
        "cf": "#3498db",
        "slots": "#e74c3c",
        "rpp": "#1abc9c",
    },
}

DEFAULT_SPEED_PRESETS: dict[str, dict[str, float]] = {
    "fast": {
        "reaction_min": 0.1,
        "reaction_max": 0.4,
        "key_delay_min": 0.01,
        "key_delay_max": 0.03,
        "mistake_rate": 0.0,
        "enter_delay_min": 0.2,
        "enter_delay_max": 0.4,
    },
    "medium": {
        "reaction_min": 0.4,
        "reaction_max": 1.0,
        "key_delay_min": 0.02,
        "key_delay_max": 0.05,
        "mistake_rate": 0.02,
        "enter_delay_min": 0.3,
        "enter_delay_max": 0.6,
    },
    "slow": {
        "reaction_min": 1.0,
        "reaction_max": 2.2,
        "key_delay_min": 0.04,
        "key_delay_max": 0.08,
        "mistake_rate": 0.05,
        "enter_delay_min": 0.5,
        "enter_delay_max": 1.0,
    },
}


# ---------------------------------------------------------------------------
# 2. Built-in Engineering / Low-Level Tuning Defaults (overridable via advanced_overrides)
# ---------------------------------------------------------------------------

ADVANCED_DEFAULTS: dict[str, Any] = {
    "typing_speed_presets": copy.deepcopy(DEFAULT_SPEED_PRESETS),
    "between_commands": [1.5, 3.0],
    "batch_max_accounts": 10,
    "hide_sensitive_ids": False,
}


# ---------------------------------------------------------------------------
# 3. Canonical Schema: matches required_settings.json.example.txt EXACTLY
# ---------------------------------------------------------------------------

CANONICAL_SECTIONS: tuple[str, ...] = (
    "log_owo_responses",
    "owo_response_timeout_seconds",
    "max_response_retries",
    "stall_recovery_seconds",
    "core",
    "multi_account",
    "stealth",
    "security",
    "webhook",
    "auto_vote",
    "reactionBot",
    "level_grind",
    "utilities",
    "gambling",
    "commands",
)

DEFAULT_SETTINGS: dict[str, Any] = {
    # Top-level logging/response handling
    "log_owo_responses": True,
    "owo_response_timeout_seconds": 12.0,
    "max_response_retries": 2,
    "stall_recovery_seconds": 90.0,
    
    # Core bot configuration
    "core": {
        "prefix": "owo ",
        "monitor_bot_id": "408785106942164992",
        "user_id": "",
    },
    
    # Multi-account settings
    "multi_account": {
        "wave_size": 10,
        "wave_delay": [3.0, 6.0],
        "stagger_delay": [1.5, 3.5],
        "first_send_stagger_step": 4.0,
        "first_send_stagger_cap": 120.0,
    },
    
    # Stealth/typing settings
    "stealth": {
        "typing_enabled": False,
        "speed_preset": "medium",
        "speed_custom": {
            "enabled": False,
            "reaction_min": 0.4,
            "reaction_max": 1.0,
            "key_delay_min": 0.02,
            "key_delay_max": 0.05,
            "mistake_rate": 0.02,
            "enter_delay_min": 0.3,
            "enter_delay_max": 0.6,
        },
        "human_break": {
            "enabled": True,
            "interval_min": 45,
            "duration_min": 10,
        },
    },
    
    # Security & captcha
    "security": {
        "enabled": True,
        "open_captcha_url_on_pc": False,
        "open_captcha_url_on_mobile": False,
        "manual_solve_timeout_seconds": 600,
        "notifications": {
            "enabled": True,
            "desktop": {
                "enabled": True,
                "title": "Neura Security Alert",
            },
            "mobile": {
                "enabled": True,
                "vibrate": {
                    "enabled": True,
                    "time": 0.5,
                },
                "toast": {
                    "enabled": True,
                    "bg_color": "black",
                    "text_color": "white",
                    "position": "middle",
                },
                "tts": {
                    "enabled": False,
                },
            },
        },
        "captcha_solver": {
            "enabled": True,
            "tiered": True,
            "service": "tiered",
            "api_key": "",
            "yescaptcha_api_key": "",
            "captchaly_api_key": "",
            "anticaptcha_api_key": "",
            "nopecha_api_key": "",
            "capsolver_api_key": "",
            "use_global_api_key": True,
            "tier_retries": 3,
            "image_captcha_max_retries": 2,
            "image_captcha_verify_timeout_sec": 25,
        },
    },

    # Discord Webhook
    "webhook": {
        "enabled": True,
        "url": "",
        "username": "Neura-Self",
        "avatar_url": "https://i.pinimg.com/736x/83/8c/82/838c82f5f0020a98490053c34a6548f4.jpg",
        "ping_on_captcha": False,
        "ping_user_id": "",
        "pet_ranks": ["S", "L", "F", "H", "d", "B"],
        "events": {
            "rare_pet": True,
            "captcha": True,
            "daily": True,
            "boss": True,
            "rare_boxes": True,
            "vote": True,
        },
    },

    # Auto-vote
    "auto_vote": {
        "enabled": False,
        "cooldown_hours": [12, 14],
        "jitter_seconds": [60, 600],
        "fleet_stagger_seconds": [15, 45],
        "use_account_proxy": True,
        "proxy": "",
        "turnstile_service": "",
        "yescaptcha_api_key": "",
        "captchaly_api_key": "",
        "capsolver_api_key": "",
        "turnstile_retries": 3,
        "max_captcha_retries": 5,
    },
    
    # Reaction bot
    "reactionBot": {
        "enabled": False,
        "hunt_and_battle": False,
        "owo": False,
        "pray_and_curse": False,
        "cooldown": [0.5, 1.0],
    },
    
    # Level grind
    "level_grind": {
        "enabled": False,
        "cooldown": [60, 90],
        "min_length": 10,
        "max_length": 100,
    },
    
    # Utilities (channel auto-switch)
    "utilities": {
        "autochannel": {
            "enabled": False,
            "cooldown": [300, 350],
            "channels": [],
        },
    },
    
    # Gambling
    "gambling": {
        "min_balance": 0,
        "max_balance": 1000000,
        "bet_strategy": "flat",
        "max_bet": 10000,
    },
    
    # Commands
    "commands": {
        "owo": {
            "enabled": True,
            "cooldown": [10, 13],
        },
        "hunt": {
            "enabled": True,
            "cooldown": [15, 18],
            "use_shortform": False,
        },
        "battle": {
            "enabled": True,
            "cooldown": [15, 18],
            "use_shortform": False,
        },
        "curse": {
            "enabled": False,
            "cooldown": [305, 310],
            "targets": [],
            "ping": True,
        },
        "pray": {
            "enabled": False,
            "cooldown": [305, 310],
            "targets": [],
            "ping": True,
        },
        "cookie": {
            "enabled": False,
            "id": "",
        },
        "daily": {
            "enabled": True,
        },
        "check_balance": {
            "enabled": True,
            "sync_on_startup": True,
            "cooldown": [600, 900],
        },
        "coinflip": {
            "enabled": False,
            "amount": 100,
            "side": "h",
            "use_shortform": False,
        },
        "slots": {
            "enabled": False,
            "amount": 10,
        },
        "blackjack": {
            "enabled": False,
            "amount": 50,
            "use_shortform": False,
        },
        "sell_sac": {
            "sell": {
                "enabled": False,
                "interval_min": 20,
                "type": "all",
            },
            "sacrifice": {
                "enabled": False,
                "interval_min": 60,
                "type": "all",
                "use_shortform": False,
            },
        },
        "gems": {
            "enabled": True,
            "use_gems_set": False,
            "order": {
                "lowestToHighest": False,
            },
            "tiers": {
                "common": True,
                "uncommon": True,
                "rare": True,
                "epic": True,
                "mythical": True,
                "legendary": False,
                "fabled": False,
            },
            "types": {
                "huntGem": True,
                "empoweredGem": True,
                "luckyGem": True,
                "specialGem": False,
            },
        },
        "giveaway": {
            "enabled": False,
            "channels": [],
            "join_delay": [40, 100],
            "backfill_limit": 6,
        },
        "huntbot": {
            "enabled": False,
            "cash_to_spend": 15000,
            "upgrade": {
                "enabled": False,
                "priorities": {
                    "efficiency": 8,
                    "duration": 4,
                    "cost": 10,
                    "gain": 8,
                    "exp": 3,
                    "radar": 1,
                },
            },
        },
        "open": {
            "enabled": False,
            "crate": {
                "enabled": False,
                "type": "all",
            },
            "lootbox": {
                "enabled": False,
                "type": "all",
            },
        },
        "quest": {
            "enabled": True,
            "interval_h": 6,
            "auto_claim": True,
            "use_alt_account": False,
        },
        "rpp": {
            "enabled": False,
            "interval_s": 60,
            "active_commands": ["run", "pup", "piku"],
        },
        "shop": {
            "enabled": False,
            "cooldown": 3600,
            "itemsToBuy": [],
        },
        "boss": {
            "enabled": True,
            "join_chance": 100,
            "join_all_guilds": False,
            "ignore_all_guilds": False,
            "allowed_guilds": [],
            "ignore_guilds": [],
            "enable_boss_channel": False,
            "boss_channel": [],
            "all_in_enabled": False,
            "all_in_guilds": [],
            "no_ticket_cooldown_seconds": 3600,
        },
    },
}


def get_default_settings() -> dict[str, Any]:
    """Return a fresh deep copy of the 7-section default settings schema."""
    return copy.deepcopy(DEFAULT_SETTINGS)


# ---------------------------------------------------------------------------
# 4. Static Table Loaders (internal defaults + optional user-created override file)
# ---------------------------------------------------------------------------

_JSON_CACHE_LOCK = threading.Lock()
_JSON_MTIME_CACHE: dict[str, tuple[float, Any]] = {}


def _load_optional_json(path: str) -> dict[str, Any] | None:
    if path and os.path.exists(path):
        try:
            mtime = os.path.getmtime(path)
            with _JSON_CACHE_LOCK:
                cached = _JSON_MTIME_CACHE.get(path)
                if cached is not None and cached[0] == mtime:
                    return copy.deepcopy(cached[1])
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                with _JSON_CACHE_LOCK:
                    _JSON_MTIME_CACHE[path] = (mtime, copy.deepcopy(data))
                return data
        except Exception:
            pass
    return None


def get_cached_global_settings(path: str) -> dict[str, Any] | None:
    """Return mtime-cached raw global settings dict without re-reading unchanged files."""
    return _load_optional_json(path)


def get_cached_accounts(path: str) -> list[dict[str, Any]]:
    """Return mtime-cached accounts list from accounts.json."""
    data = _load_optional_json(path)
    if isinstance(data, dict):
        accounts = data.get("accounts", [])
        if isinstance(accounts, list):
            return accounts
    return []


def clear_json_cache() -> None:
    """Clear shared JSON mtime cache (for tests)."""
    with _JSON_CACHE_LOCK:
        _JSON_MTIME_CACHE.clear()


def get_cmd_priorities(config_dir: str | None = None) -> dict[str, int]:
    result = dict(DEFAULT_CMD_PRIORITIES)
    if config_dir:
        override = _load_optional_json(os.path.join(config_dir, "cmd_priorities.json"))
        if override:
            result.update(override)
    return result


def get_shortforms(config_dir: str | None = None) -> dict[str, str]:
    result = dict(DEFAULT_SHORTFORMS)
    if config_dir:
        override = _load_optional_json(os.path.join(config_dir, "shortform.json"))
        if override:
            result.update(override)
    return result


def get_log_misc(config_dir: str | None = None) -> dict[str, dict[str, str]]:
    result = copy.deepcopy(DEFAULT_LOG_MISC)
    if config_dir:
        override = _load_optional_json(os.path.join(config_dir, "logmisc.json"))
        if override:
            deep_merge_inplace(result, override)
    return result


# ---------------------------------------------------------------------------
# 5. Deep-Merge & Sparse Per-Account Override Utilities
# ---------------------------------------------------------------------------

def deep_merge_inplace(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge ``override`` into ``base`` in place and return ``base``."""
    if not isinstance(override, dict):
        return base
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            deep_merge_inplace(base[key], value)
        else:
            base[key] = copy.deepcopy(value)
    return base


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Return a new dict representing ``base`` overridden by ``override``."""
    merged = copy.deepcopy(base) if isinstance(base, dict) else {}
    return deep_merge_inplace(merged, override or {})


def compute_sparse_diff(global_cfg: dict[str, Any], account_cfg: dict[str, Any]) -> dict[str, Any]:
    """Return minimal nested dict containing ONLY keys in ``account_cfg`` that differ from ``global_cfg``.

    If ``account_cfg`` is identical to ``global_cfg``, returns ``{}``.
    """
    if not isinstance(account_cfg, dict):
        return {}
    if not isinstance(global_cfg, dict):
        return copy.deepcopy(account_cfg)

    diff: dict[str, Any] = {}
    for key, acc_val in account_cfg.items():
        if key not in global_cfg:
            diff[key] = copy.deepcopy(acc_val)
        else:
            glob_val = global_cfg[key]
            if isinstance(acc_val, dict) and isinstance(glob_val, dict):
                nested = compute_sparse_diff(glob_val, acc_val)
                if nested:
                    diff[key] = nested
            elif acc_val != glob_val:
                diff[key] = copy.deepcopy(acc_val)
    return diff


def build_effective_config(
    global_cfg: dict[str, Any] | None,
    account_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Merge ``DEFAULT_SETTINGS <- global_cfg <- account_override``."""
    effective = get_default_settings()
    if isinstance(global_cfg, dict):
        deep_merge_inplace(effective, global_cfg)
    if isinstance(account_override, dict):
        deep_merge_inplace(effective, account_override)
    return effective


# ---------------------------------------------------------------------------
# 6. Dual-Path Config Resolvers (7-section schema + seamless legacy fallback)
# ---------------------------------------------------------------------------

def _dig(cfg: dict[str, Any] | None, path: str) -> tuple[bool, Any]:
    cur: Any = cfg
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return False, None
        cur = cur[part]
    return True, cur


def get_config_value(
    cfg: dict[str, Any] | None,
    *paths: str,
    default: Any = None,
) -> Any:
    """Return the first present value across one or more dot-separated paths."""
    if not isinstance(cfg, dict):
        return default
    for path in paths:
        found, val = _dig(cfg, path)
        if found and val is not None:
            return val
    return default


_ADVANCED_LEGACY_PATHS: dict[str, tuple[str, ...]] = {}


def get_advanced(cfg: dict[str, Any] | None, key: str, default: Any = None) -> Any:
    """Resolve engineering/tuning parameter. Priority:

    1. ``cfg["advanced_overrides"][key]`` (explicit user override)
    2. Nested path in cfg (e.g., core.monitor_bot_id, multi_account.wave_size, security.captcha_solver.tier_retries)
    3. Direct top-level key in cfg (e.g., log_owo_responses, owo_response_timeout_seconds)
    4. ADVANCED_DEFAULTS[key] (for typing_speed_presets)
    5. default
    """
    if not isinstance(cfg, dict):
        if key in ADVANCED_DEFAULTS:
            return copy.deepcopy(ADVANCED_DEFAULTS[key])
        return default
    
    # 1. Check advanced_overrides first (explicit override takes precedence)
    adv = cfg.get("advanced_overrides")
    if isinstance(adv, dict) and key in adv and adv[key] is not None:
        return copy.deepcopy(adv[key])
    
    # 2. Try common nested paths
    nested_map = {
        "monitor_bot_id": "core.monitor_bot_id",
        "prefix": "core.prefix",
        "user_id": "core.user_id",
        "wave_size": "multi_account.wave_size",
        "wave_delay": "multi_account.wave_delay",
        "stagger_delay": "multi_account.stagger_delay",
        "first_send_stagger_step": "multi_account.first_send_stagger_step",
        "first_send_stagger_cap": "multi_account.first_send_stagger_cap",
        "quote_min_length": "level_grind.min_length",
        "quote_max_length": "level_grind.max_length",
        "tier_retries": "security.captcha_solver.tier_retries",
        "image_captcha_max_retries": "security.captcha_solver.image_captcha_max_retries",
        "image_captcha_verify_timeout_sec": "security.captcha_solver.image_captcha_verify_timeout_sec",
        "turnstile_retries": "auto_vote.turnstile_retries",
        "max_captcha_retries": "auto_vote.max_captcha_retries",
        "manual_solve_timeout_seconds": "security.manual_solve_timeout_seconds",
        "no_ticket_cooldown_seconds": "commands.boss.no_ticket_cooldown_seconds",
        "fleet_stagger_seconds": "auto_vote.fleet_stagger_seconds",
        "notification_title": "security.notifications.desktop.title",
    }
    
    if key in nested_map:
        found, val = _dig(cfg, nested_map[key])
        if found and val is not None:
            return val
    
    # 3. Try direct top-level key
    if key in cfg and cfg[key] is not None:
        return cfg[key]
    
    # 4. Check ADVANCED_DEFAULTS
    if key in ADVANCED_DEFAULTS:
        return copy.deepcopy(ADVANCED_DEFAULTS[key])
    
    # 5. Return default
    return default


def get_api_keys(cfg: dict[str, Any] | None, *, prefer_auto_vote: bool = False) -> dict[str, str]:
    """Return unified captcha/turnstile API keys from new or legacy config locations."""
    keys = {
        "yescaptcha": "",
        "captchaly": "",
        "capsolver": "",
        "anticaptcha": "",
        "nopecha": "",
    }
    if not isinstance(cfg, dict):
        return keys

    vote_cfg = cfg.get("auto_vote") if isinstance(cfg.get("auto_vote"), dict) else {}
    sec_solver = (cfg.get("security") or {}).get("captcha_solver") if isinstance(cfg.get("security"), dict) else None
    if not isinstance(sec_solver, dict):
        sec_solver = {}

    active_service = str(sec_solver.get("service") or "").lower().strip()
    generic_key = str(sec_solver.get("api_key") or "").strip()

    for name in keys:
        legacy_field = f"{name}_api_key"
        if prefer_auto_vote:
            primary = vote_cfg.get(legacy_field)
            secondary = sec_solver.get(legacy_field)
        else:
            primary = sec_solver.get(legacy_field)
            secondary = vote_cfg.get(legacy_field)
        val = str(
            primary
            or secondary
            or (generic_key if active_service == name else "")
            or ""
        ).strip()
        if val:
            keys[name] = val

    # When service == "tiered" (or unset) and only generic security.captcha_solver.api_key is set,
    # map it cleanly instead of dropping it silently.
    if generic_key and active_service in ("", "tiered"):
        if generic_key.startswith("CAP-") and not keys["capsolver"]:
            keys["capsolver"] = generic_key
        elif prefer_auto_vote:
            pref = str(vote_cfg.get("turnstile_service") or "").lower().strip()
            if pref in keys and not keys[pref]:
                keys[pref] = generic_key
            elif not any(keys.values()):
                keys["yescaptcha"] = generic_key
        elif not any(keys.values()):
            keys["yescaptcha"] = generic_key

    return keys


def get_prefix(cfg: dict[str, Any] | None) -> str:
    """Get bot prefix (from core.prefix)."""
    val = get_config_value(cfg, "core.prefix", default="owo ")
    return str(val) if val is not None else "owo "


def get_typing_enabled(cfg: dict[str, Any] | None) -> bool:
    """Get stealth/typing enabled flag."""
    val = get_config_value(cfg, "stealth.typing_enabled", default=False)
    return bool(val)


def get_typing_speed(cfg: dict[str, Any] | None) -> str:
    """Get typing speed preset (fast/medium/slow)."""
    val = get_config_value(cfg, "stealth.speed_preset", default="medium")
    return str(val or "medium").lower()


def get_human_breaks_cfg(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """Get human break settings from stealth.human_break."""
    if not isinstance(cfg, dict):
        return {"enabled": True, "interval_min": 45, "duration_min": 10}
    stealth = cfg.get("stealth") if isinstance(cfg.get("stealth"), dict) else {}
    hb = stealth.get("human_break") if isinstance(stealth.get("human_break"), dict) else {}
    if not hb and isinstance(cfg.get("general"), dict):
        hb = cfg.get("general", {}).get("human_breaks") or {}
    if isinstance(hb, dict) and hb:
        interval = hb.get("interval_min")
        if interval is None:
            interval = hb.get("every_minutes", 45)
        duration = hb.get("duration_min")
        if duration is None:
            duration = hb.get("duration_minutes", 10)
        return {
            "enabled": bool(hb.get("enabled", True)),
            "interval_min": interval,
            "duration_min": duration,
        }
    return {"enabled": True, "interval_min": 45, "duration_min": 10}


def get_reaction_bot_cfg(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """Get reaction bot settings."""
    val = get_config_value(cfg, "reactionBot", default={})
    return val if isinstance(val, dict) else {}


# Caller name -> dot path in the required_settings schema.
_FARMING_PATHS: dict[str, str] = {
    "hunt": "commands.hunt",
    "battle": "commands.battle",
    "owo": "commands.owo",
    "huntbot": "commands.huntbot",
    "gems": "commands.gems",
    "quests": "commands.quest",
    "quest": "commands.quest",
    "crates": "commands.open",
    "open": "commands.open",
    "sell_sacrifice": "commands.sell_sac",
    "sell_sac": "commands.sell_sac",
    "shop": "commands.shop",
    "check_balance": "commands.check_balance",
    "cash": "commands.check_balance",
}

_SOCIAL_PATHS: dict[str, str] = {
    "daily": "commands.daily",
    "cookie": "commands.cookie",
    "pray": "commands.pray",
    "curse": "commands.curse",
    "rpp": "commands.rpp",
    "boss": "commands.boss",
    "giveaway": "commands.giveaway",
    "level_chat": "level_grind",
    "level_grind": "level_grind",
    "auto_vote": "auto_vote",
    "channel_switch": "utilities.autochannel",
}


def get_farming_cfg(cfg: dict[str, Any] | None, name: str) -> dict[str, Any]:
    """Get a farming sub-config from the required_settings ``commands`` tree."""
    path = _FARMING_PATHS.get(name, f"commands.{name}")
    val = get_config_value(cfg, path, default={})
    return val if isinstance(val, dict) else {}


def get_social_cfg(cfg: dict[str, Any] | None, name: str) -> dict[str, Any]:
    """Get a social/routine sub-config from the required_settings schema."""
    path = _SOCIAL_PATHS.get(name, f"commands.{name}")
    val = get_config_value(cfg, path, default={})
    return val if isinstance(val, dict) else {}


def get_gambling_game_cfg(cfg: dict[str, Any] | None, game: str) -> dict[str, Any]:
    """Get coinflip / slots / blackjack config (lives under ``commands`` in the required schema)."""
    val = get_config_value(cfg, f"commands.{game}", default={})
    return val if isinstance(val, dict) else {}


def get_captcha_security_cfg(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """Return security.captcha_solver config (normalized)."""
    if not isinstance(cfg, dict):
        return copy.deepcopy((get_default_settings()).get("security", {}).get("captcha_solver", {}))
    
    sec = cfg.get("security") if isinstance(cfg.get("security"), dict) else {}
    sol = sec.get("captcha_solver") if isinstance(sec.get("captcha_solver"), dict) else {}
    
    # Merge with defaults
    merged = copy.deepcopy((get_default_settings()).get("security", {}).get("captcha_solver", {}))
    if isinstance(sol, dict):
        deep_merge_inplace(merged, sol)
    
    return merged
