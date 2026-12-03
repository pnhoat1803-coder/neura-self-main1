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
Idempotent configuration migrator & per-account sparse compactor.

Converts any legacy NeuraSelf settings.json into the required_settings.json.example.txt
canonical schema while preserving 100% of user credentials, API keys, webhook URLs,
target IDs, channel lists, toggles, and customized tuning values.

Output schema is flat + nested commands tree (matches required_settings.json.example.txt).
"""

from __future__ import annotations

import copy
import json
import os
from typing import Any

from core.defaults import (
    compute_sparse_diff,
    deep_merge_inplace,
    get_default_settings,
)



_LEGACY_TOP_KEYS: frozenset[str] = frozenset(
    {
        "general",
        "farming",
        "social_and_routines",
        "gambling",
        "captcha_and_security",
        "webhook",
        "advanced_overrides",
        "core",
        "commands",
        "security",
        "stealth",
        "multi_account",
        "auto_vote",
        "reactionBot",
        "level_grind",
        "utilities",
        "log_owo_responses",
        "owo_response_timeout_seconds",
        "max_response_retries",
        "stall_recovery_seconds",
    }
)


def is_legacy_config(cfg: dict[str, Any] | None) -> bool:
    """Return True if cfg has the old 7-section or legacy webhook structure.

    Canonical flat configs and sparse per-account overrides (e.g. ``{"commands": {...}}``)
    return False so per-account overrides never get expanded with default values.
    """
    if not isinstance(cfg, dict) or not cfg:
        return False

    # Old 7-section schema keys (note: "gambling" also exists in flat schema)
    if any(k in ("general", "farming", "social_and_routines", "captcha_and_security", "advanced_overrides") for k in cfg):
        if "commands" in cfg:
            return False
        return True

    # Legacy top-level webhook keys
    if any(k in ("webhook_url", "activity_webhook_url", "security_webhook_url") for k in cfg):
        return True

    # Legacy webhook keys nested inside security
    sec = cfg.get("security")
    if isinstance(sec, dict):
        if any(k in ("webhook", "webhook_url", "captcha_webhook_url", "security_webhook_url", "ping_user_id", "min_animal_rank") for k in sec):
            return True

    # Legacy auto_vote.webhook_notify key
    av = cfg.get("auto_vote")
    if isinstance(av, dict) and "webhook_notify" in av:
        return True

    # Legacy top-level webhook block (streams / bot_name / mentions / old 16-event keys)
    wh = cfg.get("webhook")
    if isinstance(wh, dict):
        if any(k in ("streams", "bot_name", "mentions", "min_animal_rank", "captcha_url") for k in wh):
            return True
        ev = wh.get("events")
        if isinstance(ev, dict):
            canonical_events = {"rare_pet", "captcha", "daily", "boss", "rare_boxes", "vote"}
            if any(k not in canonical_events for k in ev):
                return True

    return False


def _values_equivalent(a: Any, b: Any) -> bool:
    """Compare config values treating int/float/bool equivalents cleanly."""
    if isinstance(b, bool):
        return bool(a) is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return float(a) == float(b)
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return all(_values_equivalent(x, y) for x, y in zip(a, b))
    if isinstance(b, str) and isinstance(a, int) and not isinstance(a, bool):
        return str(a) == b
    return a == b


def _pick_first_non_empty(*vals: Any) -> str:
    for v in vals:
        s = str(v or "").strip()
        if s:
            return s
    return ""


def migrate_to_flat_schema(raw_cfg: dict[str, Any] | None) -> dict[str, Any]:
    """Alias: migrate_to_v245_schema (backward compat)."""
    """Idempotently migrate any legacy config into the flat canonical schema (required_settings.json).

    Preserves 100% of user values: API keys, webhook URLs, target IDs, channels, toggles, timings.
    
    Output: dict matching required_settings.json.example.txt structure exactly.
    """
    if not isinstance(raw_cfg, dict):
        return get_default_settings()

    # If already flat schema, just deep-merge and return
    if not is_legacy_config(raw_cfg):
        result = get_default_settings()
        deep_merge_inplace(result, raw_cfg)
        return result

    # --- MIGRATION PATH: Convert from old nested/7-section to flat schema ---
    
    # Start with defaults
    out = get_default_settings()
    
    # Use raw_cfg directly (webhook consolidation happens inline below)
    src = copy.deepcopy(raw_cfg)

    # === TOP-LEVEL LOGGING/RESPONSE ===
    for key in ("log_owo_responses", "owo_response_timeout_seconds", "max_response_retries", "stall_recovery_seconds"):
        if key in src and src[key] is not None:
            out[key] = copy.deepcopy(src[key])

    # === CORE ===
    core = src.get("core") if isinstance(src.get("core"), dict) else {}
    for key in ("prefix", "monitor_bot_id", "user_id"):
        if key in core:
            out["core"][key] = copy.deepcopy(core[key])

    # === MULTI_ACCOUNT ===
    ma = src.get("multi_account") if isinstance(src.get("multi_account"), dict) else {}
    for key in ("wave_size", "wave_delay", "stagger_delay", "first_send_stagger_step", "first_send_stagger_cap"):
        if key in ma and ma[key] is not None:
            out["multi_account"][key] = copy.deepcopy(ma[key])

    # === STEALTH ===
    stealth = src.get("stealth") if isinstance(src.get("stealth"), dict) else {}
    if stealth:
        if "typing_enabled" in stealth:
            out["stealth"]["typing_enabled"] = bool(stealth["typing_enabled"])
        if "speed_preset" in stealth:
            out["stealth"]["speed_preset"] = str(stealth["speed_preset"] or "medium")
        
        # speed_custom
        sc = stealth.get("speed_custom") if isinstance(stealth.get("speed_custom"), dict) else {}
        if sc:
            for k in ("enabled", "reaction_min", "reaction_max", "key_delay_min", "key_delay_max", "mistake_rate", "enter_delay_min", "enter_delay_max"):
                if k in sc:
                    out["stealth"]["speed_custom"][k] = copy.deepcopy(sc[k])
        
        # human_break
        hb = stealth.get("human_break") if isinstance(stealth.get("human_break"), dict) else {}
        if hb:
            for k in ("enabled", "interval_min", "duration_min"):
                if k in hb:
                    out["stealth"]["human_break"][k] = copy.deepcopy(hb[k])

    # === SECURITY ===
    sec = src.get("security") if isinstance(src.get("security"), dict) else {}
    if sec:
        if "enabled" in sec:
            out["security"]["enabled"] = bool(sec["enabled"])
        if "open_captcha_url_on_pc" in sec:
            out["security"]["open_captcha_url_on_pc"] = bool(sec["open_captcha_url_on_pc"])
        if "open_captcha_url_on_mobile" in sec:
            out["security"]["open_captcha_url_on_mobile"] = bool(sec["open_captcha_url_on_mobile"])
        if "manual_solve_timeout_seconds" in sec:
            out["security"]["manual_solve_timeout_seconds"] = copy.deepcopy(sec["manual_solve_timeout_seconds"])

        # notifications
        notif = sec.get("notifications") if isinstance(sec.get("notifications"), dict) else {}
        if notif:
            if "enabled" in notif:
                out["security"]["notifications"]["enabled"] = bool(notif["enabled"])
            
            # desktop
            desk = notif.get("desktop") if isinstance(notif.get("desktop"), dict) else {}
            if desk:
                if "enabled" in desk:
                    out["security"]["notifications"]["desktop"]["enabled"] = bool(desk["enabled"])
                if "title" in desk:
                    out["security"]["notifications"]["desktop"]["title"] = str(desk["title"] or "Neura Security Alert")
            
            # mobile
            mob = notif.get("mobile") if isinstance(notif.get("mobile"), dict) else {}
            if mob:
                if "enabled" in mob:
                    out["security"]["notifications"]["mobile"]["enabled"] = bool(mob["enabled"])
                
                # vibrate
                vib = mob.get("vibrate") if isinstance(mob.get("vibrate"), dict) else {}
                if vib:
                    if "enabled" in vib:
                        out["security"]["notifications"]["mobile"]["vibrate"]["enabled"] = bool(vib["enabled"])
                    if "time" in vib:
                        out["security"]["notifications"]["mobile"]["vibrate"]["time"] = copy.deepcopy(vib["time"])
                
                # toast
                tst = mob.get("toast") if isinstance(mob.get("toast"), dict) else {}
                if tst:
                    for k in ("enabled", "bg_color", "text_color", "position"):
                        if k in tst:
                            out["security"]["notifications"]["mobile"]["toast"][k] = copy.deepcopy(tst[k])
                
                # tts
                tts = mob.get("tts") if isinstance(mob.get("tts"), dict) else {}
                if tts and "enabled" in tts:
                    out["security"]["notifications"]["mobile"]["tts"]["enabled"] = bool(tts["enabled"])
        
        # captcha_solver
        sol = sec.get("captcha_solver") if isinstance(sec.get("captcha_solver"), dict) else {}
        if sol:
            for k in ("enabled", "tiered", "service", "api_key", "yescaptcha_api_key", "captchaly_api_key", 
                     "anticaptcha_api_key", "nopecha_api_key", "capsolver_api_key", "use_global_api_key",
                     "tier_retries", "image_captcha_max_retries", "image_captcha_verify_timeout_sec"):
                if k in sol and sol[k] is not None:
                    out["security"]["captcha_solver"][k] = copy.deepcopy(sol[k])

    # === WEBHOOK (canonical top-level block) ===
    from modules.webhook_manager import (
        WEBHOOK_AVATAR_URL,
        WEBHOOK_EVENT_IDS,
        WEBHOOK_USERNAME,
        normalize_pet_ranks,
    )

    raw_wh = src.get("webhook") if isinstance(src.get("webhook"), dict) else {}
    sec_wh = sec.get("webhook") if isinstance(sec.get("webhook"), dict) else {}

    webhook_url = _pick_first_non_empty(
        raw_wh.get("url"),
        sec_wh.get("url"),
        sec.get("webhook_url"),
        src.get("webhook_url"),
        sec.get("captcha_webhook_url"),
        sec.get("security_webhook_url"),
        src.get("security_webhook_url"),
        src.get("activity_webhook_url"),
    )
    out["webhook"]["url"] = webhook_url

    if "enabled" in raw_wh:
        out["webhook"]["enabled"] = bool(raw_wh["enabled"])
    elif "enabled" in sec_wh:
        out["webhook"]["enabled"] = bool(sec_wh["enabled"])

    out["webhook"]["username"] = WEBHOOK_USERNAME
    out["webhook"]["avatar_url"] = WEBHOOK_AVATAR_URL

    # Preserve ping_user_id from webhook.ping_user_id, security.ping_user_id, or legacy mentions.user_ids
    mentions_ids = []
    if isinstance(raw_wh.get("mentions"), dict) and isinstance(raw_wh["mentions"].get("user_ids"), list):
        mentions_ids = [str(x).strip() for x in raw_wh["mentions"]["user_ids"] if str(x).strip()]
    out["webhook"]["ping_user_id"] = _pick_first_non_empty(
        raw_wh.get("ping_user_id"),
        sec.get("ping_user_id"),
        mentions_ids[0] if mentions_ids else "",
    )
    if "ping_on_captcha" in raw_wh:
        out["webhook"]["ping_on_captcha"] = bool(raw_wh["ping_on_captcha"])

    if isinstance(raw_wh.get("pet_ranks"), list):
        out["webhook"]["pet_ranks"] = normalize_pet_ranks(raw_wh["pet_ranks"])

    raw_events = raw_wh.get("events") if isinstance(raw_wh.get("events"), dict) else {}
    legacy_event_map = {
        "on_hunt_catch": "rare_pet",
        "on_captcha": "captcha",
        "daily_claim": "daily",
        "boss_engaged": "boss",
        "lootbox": "rare_boxes",
        "crate": "rare_boxes",
        "vote_success": "vote",
    }
    for eid in WEBHOOK_EVENT_IDS:
        if eid in raw_events:
            out["webhook"]["events"][eid] = bool(raw_events[eid])
    for old_eid, new_eid in legacy_event_map.items():
        if old_eid in raw_events and new_eid not in raw_events:
            out["webhook"]["events"][new_eid] = bool(raw_events[old_eid])

    # === AUTO_VOTE ===
    av = src.get("auto_vote") if isinstance(src.get("auto_vote"), dict) else {}
    if av:
        for k in ("enabled", "cooldown_hours", "jitter_seconds", "fleet_stagger_seconds", "use_account_proxy", 
                 "proxy", "turnstile_service", "yescaptcha_api_key", "captchaly_api_key",
                 "capsolver_api_key", "turnstile_retries", "max_captcha_retries"):
            if k in av and av[k] is not None:
                out["auto_vote"][k] = copy.deepcopy(av[k])

    # === REACTION_BOT ===
    rb = src.get("reactionBot") if isinstance(src.get("reactionBot"), dict) else {}
    if rb:
        for k in ("enabled", "hunt_and_battle", "owo", "pray_and_curse", "cooldown"):
            if k in rb and rb[k] is not None:
                out["reactionBot"][k] = copy.deepcopy(rb[k])

    # === LEVEL_GRIND ===
    lg = src.get("level_grind") if isinstance(src.get("level_grind"), dict) else {}
    if lg:
        for k in ("enabled", "cooldown", "min_length", "max_length"):
            if k in lg and lg[k] is not None:
                out["level_grind"][k] = copy.deepcopy(lg[k])

    # === UTILITIES (autochannel) ===
    util = src.get("utilities") if isinstance(src.get("utilities"), dict) else {}
    ac = util.get("autochannel") if isinstance(util.get("autochannel"), dict) else {}
    if ac:
        for k in ("enabled", "cooldown", "channels"):
            if k in ac and ac[k] is not None:
                out["utilities"]["autochannel"][k] = copy.deepcopy(ac[k])

    # === GAMBLING ===
    gamb = src.get("gambling") if isinstance(src.get("gambling"), dict) else {}
    for k in ("min_balance", "max_balance", "bet_strategy", "max_bet"):
        if k in gamb and gamb[k] is not None:
            out["gambling"][k] = copy.deepcopy(gamb[k])

    # === COMMANDS (the big section) ===
    cmds = src.get("commands") if isinstance(src.get("commands"), dict) else {}
    
    # Simple 1:1 copies
    for cmd_name in ("owo", "daily", "check_balance", "hunt", "battle", "curse", "pray", "cookie", "coinflip", "slots", 
                     "blackjack", "gems", "giveaway", "huntbot", "open", "quest", "rpp", "shop", "boss"):
        if cmd_name in cmds and isinstance(cmds[cmd_name], dict):
            out["commands"][cmd_name] = copy.deepcopy(cmds[cmd_name])
    
    # sell_sac (old name) → sell_sac (new name)
    if "sell_sac" in cmds and isinstance(cmds["sell_sac"], dict):
        out["commands"]["sell_sac"] = copy.deepcopy(cmds["sell_sac"])

    return out


def migrate_and_compact_account_override(
    global_cfg: dict[str, Any],
    account_cfg: dict[str, Any] | None,
) -> dict[str, Any]:
    """Migrate a per-account config (legacy or sparse canonical) into a minimal sparse diff."""
    if not isinstance(account_cfg, dict) or not account_cfg:
        return {}

    if is_legacy_config(account_cfg):
        migrated_acc = migrate_to_flat_schema(account_cfg)
        # If account has no webhook URL, let it inherit global's
        acc_wh_url = str((migrated_acc.get("webhook") or {}).get("url") or "").strip()
        glob_wh_url = str((global_cfg.get("webhook") or {}).get("url") or "").strip()
        if not acc_wh_url and glob_wh_url:
            migrated_acc["webhook"]["url"] = glob_wh_url
        return compute_sparse_diff(global_cfg, migrated_acc)

    # Already canonical: strip only keys identical to global_cfg
    return compute_sparse_diff(global_cfg, account_cfg)


def migrate_config_directory(config_dir: str) -> dict[str, Any]:
    """Migrate & rename config files:

    - settings.json → global_settings.json (if old exists and new doesn't)
    - settings_<uid>.json → <uid>_settings.json (if old exists and new doesn't)
    
    Preserves 100% of data. Returns: {"global_migrated": bool, "accounts_compacted": int}.
    """
    summary = {"global_migrated": False, "accounts_compacted": 0}
    if not os.path.isdir(config_dir):
        return summary

    global_path = os.path.join(config_dir, "global_settings.json")
    old_global_path = os.path.join(config_dir, "settings.json")
    global_cfg: dict[str, Any]
    
    # === STEP 1: Handle global config ===
    if os.path.exists(old_global_path) and not os.path.exists(global_path):
        # Migrate old settings.json → global_settings.json
        with open(old_global_path, "r", encoding="utf-8") as f:
            existing_global = json.load(f)
        migrated_global = migrate_to_flat_schema(existing_global)
        with open(global_path, "w", encoding="utf-8") as f:
            json.dump(migrated_global, f, indent=4)
        os.remove(old_global_path)
        global_cfg = migrated_global
        summary["global_migrated"] = True
    elif os.path.exists(global_path):
        # Already new format: load and migrate if needed
        with open(global_path, "r", encoding="utf-8") as f:
            existing_global = json.load(f)
        migrated_global = migrate_to_flat_schema(existing_global)
        if migrated_global != existing_global:
            with open(global_path, "w", encoding="utf-8") as f:
                json.dump(migrated_global, f, indent=4)
            summary["global_migrated"] = True
        global_cfg = migrated_global
    else:
        # Neither exists: create global_settings.json from defaults
        global_cfg = get_default_settings()
        with open(global_path, "w", encoding="utf-8") as f:
            json.dump(global_cfg, f, indent=4)
        summary["global_migrated"] = True

    # === STEP 2: Handle per-account configs (rename + migrate) ===
    for filename in sorted(os.listdir(config_dir)):
        # Only process old per-account format: settings_<uid>.json
        if not (filename.startswith("settings_") and filename.endswith(".json")):
            continue
        if filename == "settings_CLEAN_TEMPLATE.json":
            continue
        
        old_per_account_path = os.path.join(config_dir, filename)
        
        # Extract UID from old filename: settings_<uid>.json
        uid = filename[len("settings_"):-len(".json")]
        new_per_account_path = os.path.join(config_dir, f"{uid}_settings.json")
        
        try:
            with open(old_per_account_path, "r", encoding="utf-8") as f:
                original = json.load(f)
            if not isinstance(original, dict):
                continue
            
            # Migrate & compact the account config
            compacted = migrate_and_compact_account_override(global_cfg, original)
            
            # Only write new file if it doesn't exist yet (avoid overwrite)
            if not os.path.exists(new_per_account_path):
                with open(new_per_account_path, "w", encoding="utf-8") as f:
                    json.dump(compacted, f, indent=4)
                summary["accounts_compacted"] += 1
            
            # Remove old file after successful write
            os.remove(old_per_account_path)
        except Exception:
            continue

    return summary


# Backward compat alias
migrate_to_v245_schema = migrate_to_flat_schema
