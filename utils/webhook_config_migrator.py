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
Webhook Configuration Migration Utility
Consolidates legacy multi-URL webhook keys into single canonical webhook.url
with the streamlined Neura-Self 6-event schema.
"""


def migrate_legacy_webhook_config(cfg: dict) -> dict:
    """
    Auto-migrate old webhook keys to the canonical Neura-Self webhook schema.

    Migrates from:
      - security.webhook_url (LEGACY flat key)
      - security.webhook.url (nested URL)
      - security.captcha_webhook_url, security.ping_user_id, security.min_animal_rank
      - activity_webhook_url, security_webhook_url, activity_url, security_url

    To:
      webhook.{enabled, url, username, avatar_url, ping_on_captcha, ping_user_id, pet_ranks, events}

    Returns modified config dict (in-place mutation + return for chaining).
    """
    from modules.webhook_manager import (
        RARE_PET_RANKS,
        WEBHOOK_AVATAR_URL,
        WEBHOOK_EVENT_IDS,
        WEBHOOK_USERNAME,
        normalize_pet_ranks,
    )

    if not isinstance(cfg, dict):
        return cfg

    if "webhook" not in cfg or not isinstance(cfg.get("webhook"), dict):
        cfg["webhook"] = {}

    wh = cfg["webhook"]
    sec = cfg.get("security", {}) or {}

    candidates = [
        wh.get("url"),
        sec.get("webhook", {}).get("url") if isinstance(sec.get("webhook"), dict) else None,
        sec.get("webhook_url"),
        cfg.get("webhook_url"),
        sec.get("captcha_webhook_url"),
        sec.get("webhook", {}).get("security_url") if isinstance(sec.get("webhook"), dict) else None,
        sec.get("webhook", {}).get("activity_url") if isinstance(sec.get("webhook"), dict) else None,
        sec.get("security_webhook_url"),
        cfg.get("security_webhook_url"),
        cfg.get("activity_webhook_url"),
    ]

    for url in candidates:
        if url and isinstance(url, str) and url.strip().startswith(("http://", "https://")):
            wh["url"] = url.strip()
            break
    if "url" not in wh:
        wh["url"] = ""

    if isinstance(sec.get("webhook"), dict):
        old_wh = sec["webhook"]
        if "enabled" in old_wh and "enabled" not in wh:
            wh["enabled"] = bool(old_wh["enabled"])

    if "enabled" not in wh:
        wh["enabled"] = True
    else:
        wh["enabled"] = bool(wh["enabled"])

    # Preserve ping_user_id
    mentions_ids = []
    if isinstance(wh.get("mentions"), dict) and isinstance(wh["mentions"].get("user_ids"), list):
        mentions_ids = [str(x).strip() for x in wh["mentions"]["user_ids"] if str(x).strip()]
    ping_uid = str(
        wh.get("ping_user_id")
        or (sec.get("ping_user_id") if isinstance(sec, dict) else "")
        or (mentions_ids[0] if mentions_ids else "")
        or ""
    ).strip()
    wh["ping_user_id"] = ping_uid
    wh["ping_on_captcha"] = bool(wh.get("ping_on_captcha", False))

    # Clean up legacy keys from security & top-level
    if isinstance(sec, dict):
        for legacy_key in (
            "webhook_url",
            "captcha_webhook_url",
            "security_webhook_url",
            "activity_webhook_url",
            "ping_user_id",
            "min_animal_rank",
        ):
            sec.pop(legacy_key, None)
        if "webhook" in sec and isinstance(sec["webhook"], dict):
            del sec["webhook"]

    for legacy_key in ("webhook_url", "activity_webhook_url", "security_webhook_url"):
        cfg.pop(legacy_key, None)

    for legacy_wh_key in ("streams", "bot_name", "mentions", "min_animal_rank", "captcha_url", "hide_sensitive_ids"):
        wh.pop(legacy_wh_key, None)

    wh["username"] = WEBHOOK_USERNAME
    wh["avatar_url"] = WEBHOOK_AVATAR_URL
    wh["pet_ranks"] = (
        normalize_pet_ranks(wh["pet_ranks"])
        if isinstance(wh.get("pet_ranks"), list)
        else list(RARE_PET_RANKS)
    )

    raw_events = wh.get("events") if isinstance(wh.get("events"), dict) else {}
    legacy_event_map = {
        "on_hunt_catch": "rare_pet",
        "on_captcha": "captcha",
        "daily_claim": "daily",
        "boss_engaged": "boss",
        "lootbox": "rare_boxes",
        "crate": "rare_boxes",
        "vote_success": "vote",
    }
    clean_events = {eid: bool(raw_events.get(eid, True)) for eid in WEBHOOK_EVENT_IDS}
    for old_eid, new_eid in legacy_event_map.items():
        if old_eid in raw_events and new_eid not in raw_events:
            clean_events[new_eid] = bool(raw_events[old_eid])
    wh["events"] = clean_events

    if isinstance(cfg.get("auto_vote"), dict):
        cfg["auto_vote"].pop("webhook_notify", None)

    return cfg


def prune_dead_keys(cfg: dict) -> dict:
    """
    Remove dead/unused keys identified in audit:
    - core.user_id (runtime-assigned, not user-configured)
    
    Returns modified config dict.
    """
    if not isinstance(cfg, dict):
        return cfg
    
    # Remove core.user_id (runtime-assigned)
    if isinstance(cfg.get("core"), dict) and "user_id" in cfg["core"]:
        del cfg["core"]["user_id"]
    
    # Note: commands.*.use_shortform is actively used by core/bot.py (_apply_shortform)
    # and cogs/sell_sac.py; stealth.speed_custom.mistake_rate is actively used by
    # modules/neura_human.py, so do NOT prune them.
    
    return cfg
