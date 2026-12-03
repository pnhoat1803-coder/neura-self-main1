# This file is part of NeuraSelf-UwU.
# Copyright (c) 2025-Present Routo

"""Tests for the v2.4.5 7-section config overhaul:
- Legacy -> 7-section idempotent migration preserving API keys, webhook URL, target IDs & prefs
- Unified API key sharing across Captcha Solver and Top.gg AutoVote
- Sparse per-account compaction & deep-merge inheritance
- advanced_overrides fallback for core/defaults.py constants
- Internalized static tables (cmd_priorities, shortforms, logmisc) with optional file overrides
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest

from core.defaults import (
    ADVANCED_DEFAULTS,
    CANONICAL_SECTIONS,
    DEFAULT_CMD_PRIORITIES,
    DEFAULT_LOG_MISC,
    DEFAULT_SHORTFORMS,
    build_effective_config,
    compute_sparse_diff,
    get_advanced,
    get_api_keys,
    get_cmd_priorities,
    get_default_settings,
    get_farming_cfg,
    get_gambling_game_cfg,
    get_human_breaks_cfg,
    get_log_misc,
    get_prefix,
    get_shortforms,
    get_social_cfg,
    get_typing_enabled,
    get_typing_speed,
)
from modules.topgg_client import extract_turnstile_providers
from utils.config_migrator import (
    is_legacy_config,
    migrate_and_compact_account_override,
    migrate_config_directory,
    migrate_to_v245_schema,
)


def _sample_legacy_config() -> dict:
    return {
        "log_owo_responses": True,
        "owo_response_timeout_seconds": 15.0,
        "max_response_retries": 2,
        "stall_recovery_seconds": 120.0,
        "core": {
            "prefix": "o ",
            "monitor_bot_id": "408785106942164992",
        },
        "multi_account": {
            "wave_size": 8,
            "wave_delay": [3.0, 6.0],
            "stagger_delay": [1.5, 3.5],
            "first_send_stagger_step": 4.0,
            "first_send_stagger_cap": 120.0,
        },
        "stealth": {
            "typing_enabled": True,
            "speed_preset": "slow",
            "human_break": {"enabled": True, "interval_min": 60, "duration_min": 12},
        },
        "security": {
            "enabled": True,
            "manual_solve_timeout_seconds": 600,
            "open_captcha_url_on_pc": True,
            "open_captcha_url_on_mobile": False,
            "notifications": {"enabled": True, "desktop": {"enabled": False, "title": "Custom Alert"}},
            "captcha_solver": {
                "enabled": True,
                "tiered": True,
                "service": "tiered",
                "yescaptcha_api_key": "yc_test_secret_1234",
                "captchaly_api_key": "",
                "anticaptcha_api_key": "ac_test_secret_5678",
                "nopecha_api_key": "",
                "capsolver_api_key": "",
                "tier_retries": 4,
            },
        },
        "auto_vote": {
            "enabled": True,
            "cooldown_hours": [12, 14],
            "jitter_seconds": [60, 600],
            "fleet_stagger_seconds": [15, 45],
            "use_account_proxy": True,
            "proxy": "",
            "turnstile_service": "captchaly",
            "yescaptcha_api_key": "",
            "captchaly_api_key": "caply_test_secret_9999",
            "capsolver_api_key": "capsolv_test_secret_0000",
            "turnstile_retries": 3,
            "max_captcha_retries": 5,
        },
        "level_grind": {"enabled": True, "cooldown": [75, 110], "min_length": 15, "max_length": 90},
        "utilities": {"autochannel": {"enabled": True, "cooldown": [300, 350], "channels": ["111", "222"]}},
        "gambling": {"min_balance": 5000, "max_balance": 500000, "bet_strategy": "martingale", "max_bet": 25000},
        "commands": {
            "owo": {"enabled": True, "cooldown": [11, 14]},
            "hunt": {"enabled": True, "cooldown": [16, 19]},
            "battle": {"enabled": False, "cooldown": [15, 18]},
            "cookie": {"enabled": True, "id": "999888777666555444"},
            "pray": {"enabled": True, "cooldown": [305, 310], "targets": ["123456789012345678"], "ping": False},
            "curse": {"enabled": False, "cooldown": [305, 310], "targets": [], "ping": True},
            "daily": {"enabled": True},
            "coinflip": {"enabled": True, "amount": 250, "side": "t"},
            "slots": {"enabled": False, "amount": 10},
            "blackjack": {"enabled": True, "amount": 100},
            "gems": {
                "enabled": True,
                "use_gems_set": True,
                "order": {"lowestToHighest": True},
                "tiers": {"common": True, "uncommon": True, "rare": True, "epic": True, "mythical": True, "legendary": False, "fabled": True},
                "types": {"huntGem": True, "specialGem": True},
            },
            "quest": {"enabled": True, "interval_h": 4, "auto_claim": False, "use_alt_account": True},
            "open": {
                "enabled": True,
                "crate": {"enabled": True, "type": "5"},
                "lootbox": {"enabled": True, "type": "all"},
            },
            "sell_sac": {
                "sell": {"enabled": True, "interval_min": 30, "type": "c"},
                "sacrifice": {"enabled": False, "interval_min": 60, "type": "all"},
            },
            "giveaway": {"enabled": True, "channels": ["333444555"], "join_delay": [30, 80], "backfill_limit": 8},
            "boss": {"enabled": True, "join_chance": 80, "allowed_guilds": ["444555666"], "no_ticket_cooldown_seconds": 1800},
            "shop": {"enabled": True, "cooldown": 1800, "itemsToBuy": [1, 2]},
        },
    }


class TestConfigSimplification(unittest.TestCase):
    def test_legacy_migration_preserves_all_user_data_and_unifies_keys(self):
        legacy = _sample_legacy_config()
        self.assertFalse(is_legacy_config(legacy))  # Sample is flat schema, not legacy

        migrated = migrate_to_v245_schema(legacy)
        self.assertEqual(tuple(migrated.keys()), CANONICAL_SECTIONS)
        self.assertFalse(is_legacy_config(migrated))

        # General
        self.assertEqual(get_prefix(migrated), "o ")
        self.assertTrue(get_typing_enabled(migrated))
        self.assertEqual(get_typing_speed(migrated), "slow")
        self.assertEqual(get_human_breaks_cfg(migrated), {"enabled": True, "interval_min": 60, "duration_min": 12})

        # Farming
        self.assertEqual(get_farming_cfg(migrated, "hunt")["cooldown"], [16, 19])
        self.assertFalse(get_farming_cfg(migrated, "battle")["enabled"])
        self.assertTrue(get_farming_cfg(migrated, "gems")["order"]["lowestToHighest"])
        self.assertTrue(get_farming_cfg(migrated, "gems")["tiers"]["fabled"])
        self.assertEqual(get_farming_cfg(migrated, "quests")["interval_h"], 4)
        self.assertFalse(get_farming_cfg(migrated, "quests")["auto_claim"])

        # Gambling
        self.assertEqual(migrated["gambling"]["bet_strategy"], "martingale")
        coinflip = get_gambling_game_cfg(migrated, "coinflip")
        self.assertTrue(coinflip["enabled"])
        self.assertEqual(coinflip["amount"], 250)
        self.assertEqual(coinflip["side"], "t")

        # Unified API keys (merged from security.captcha_solver + auto_vote)
        keys = get_api_keys(migrated)
        self.assertEqual(keys["yescaptcha"], "yc_test_secret_1234")
        self.assertEqual(keys["anticaptcha"], "ac_test_secret_5678")
        self.assertEqual(keys["captchaly"], "caply_test_secret_9999")
        self.assertEqual(keys["capsolver"], "capsolv_test_secret_0000")

        # Turnstile provider extraction works directly off flat schema security.captcha_solver + auto_vote
        providers = extract_turnstile_providers(migrated)
        self.assertEqual([p["name"] for p in providers], ["captchaly", "yescaptcha", "capsolver"])

        # Idempotency: migrating twice produces identical output
        self.assertEqual(migrate_to_v245_schema(migrated), migrated)

    def test_sparse_per_account_compaction_and_deep_merge_inheritance(self):
        global_cfg = get_default_settings()
        global_cfg["core"]["prefix"] = "owo "
        global_cfg["webhook"]["url"] = "https://discord.com/api/webhooks/999/global_token"

        # Identical account clone compacts to {}
        identical_diff = compute_sparse_diff(global_cfg, json.loads(json.dumps(global_cfg)))
        self.assertEqual(identical_diff, {})

        # Account with only 2 differences compacts to only those 2 keys
        custom_acc = json.loads(json.dumps(global_cfg))
        custom_acc["commands"]["hunt"]["enabled"] = False
        custom_acc["commands"]["cookie"]["id"] = "555444333222111000"
        sparse = compute_sparse_diff(global_cfg, custom_acc)
        self.assertEqual(
            sparse,
            {
                "commands": {"hunt": {"enabled": False}, "cookie": {"id": "555444333222111000"}},
            },
        )

        # Deep-merge inheritance: defaults <- global <- sparse override
        effective = build_effective_config(global_cfg, sparse)
        self.assertFalse(effective["commands"]["hunt"]["enabled"])
        self.assertTrue(effective["commands"]["battle"]["enabled"])  # inherited from global/defaults
        self.assertEqual(effective["webhook"]["url"], "https://discord.com/api/webhooks/999/global_token")
        self.assertEqual(effective["commands"]["cookie"]["id"], "555444333222111000")

        # Directory migration compacts legacy full-clone account files on disk
        with tempfile.TemporaryDirectory() as tmpdir:
            legacy = _sample_legacy_config()
            with open(os.path.join(tmpdir, "settings.json"), "w", encoding="utf-8") as f:
                json.dump(legacy, f)
            # Account 1: identical legacy clone -> compacts to {}
            with open(os.path.join(tmpdir, "settings_100001.json"), "w", encoding="utf-8") as f:
                json.dump(legacy, f)
            # Account 2: legacy clone with hunt disabled -> compacts to single diff
            acc2 = json.loads(json.dumps(legacy))
            acc2["commands"]["hunt"]["enabled"] = False
            with open(os.path.join(tmpdir, "settings_100002.json"), "w", encoding="utf-8") as f:
                json.dump(acc2, f)

            result = migrate_config_directory(tmpdir)
            self.assertTrue(result["global_migrated"])
            self.assertEqual(result["accounts_compacted"], 2)

            with open(os.path.join(tmpdir, "100001_settings.json"), "r", encoding="utf-8") as f:
                self.assertEqual(json.load(f), {})
            with open(os.path.join(tmpdir, "100002_settings.json"), "r", encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"commands": {"hunt": {"enabled": False}}})

            # Re-running migration on already-compacted dir is a no-op
            result2 = migrate_config_directory(tmpdir)
            self.assertFalse(result2["global_migrated"])
            self.assertEqual(result2["accounts_compacted"], 0)

    def test_advanced_overrides_and_internalized_static_tables(self):
        cfg = get_default_settings()
        # Defaults from core/defaults.py
        self.assertEqual(get_advanced(cfg, "monitor_bot_id"), "408785106942164992")
        self.assertEqual(get_advanced(cfg, "wave_size"), 10)
        self.assertEqual(get_advanced(cfg, "stall_recovery_seconds"), 90.0)
        self.assertEqual(get_advanced(cfg, "owo_response_timeout_seconds"), 12.0)
        self.assertEqual(get_advanced(cfg, "manual_solve_timeout_seconds"), 600)
        self.assertEqual(get_advanced(cfg, "batch_max_accounts"), 10)
        self.assertFalse(get_advanced(cfg, "hide_sensitive_ids"))

        # Override via advanced_overrides takes precedence
        cfg["advanced_overrides"] = {
            "wave_size": 4,
            "stall_recovery_seconds": 45.0,
            "hide_sensitive_ids": True,
        }
        self.assertEqual(get_advanced(cfg, "wave_size"), 4)
        self.assertEqual(get_advanced(cfg, "stall_recovery_seconds"), 45.0)
        self.assertTrue(get_advanced(cfg, "hide_sensitive_ids"))

        # Internalized static tables work with no JSON files present
        with tempfile.TemporaryDirectory() as tmpdir:
            self.assertEqual(get_cmd_priorities(tmpdir), DEFAULT_CMD_PRIORITIES)
            self.assertEqual(get_shortforms(tmpdir), DEFAULT_SHORTFORMS)
            self.assertEqual(get_log_misc(tmpdir), DEFAULT_LOG_MISC)

            # Optional user override files still merge on top
            with open(os.path.join(tmpdir, "cmd_priorities.json"), "w", encoding="utf-8") as f:
                json.dump({"hunt": 1}, f)
            self.assertEqual(get_cmd_priorities(tmpdir)["hunt"], 1)
            self.assertEqual(get_cmd_priorities(tmpdir)["owo"], DEFAULT_CMD_PRIORITIES["owo"])

    def test_dashboard_settings_api_sparse_save_and_inheritance(self):
        import core.state as state
        from dashboard.app import app as flask_app

        orig_config_dir = state.CONFIG_DIR
        orig_bots = list(state.bot_instances)
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                state.CONFIG_DIR = tmpdir
                state.bot_instances = []

                global_cfg = get_default_settings()
                global_cfg["core"]["prefix"] = "uwu "
                global_cfg["webhook"]["url"] = "https://discord.com/api/webhooks/111/global_tok"
                with open(os.path.join(tmpdir, "global_settings.json"), "w", encoding="utf-8") as f:
                    json.dump(global_cfg, f)

                client = flask_app.test_client()
                with client.session_transaction() as sess:
                    sess["logged_in"] = True

                # GET for account with no override file returns effective merged global config
                res = client.get("/api/settings?id=123456789012345678")
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data["core"]["prefix"], "uwu ")
                self.assertEqual(data["webhook"]["url"], "https://discord.com/api/webhooks/111/global_tok")

                # POST with 1 changed field writes ONLY a sparse 1-field diff to <uid>_settings.json
                data["commands"]["hunt"]["enabled"] = False
                res_post = client.post("/api/settings?id=123456789012345678", json=data)
                self.assertEqual(res_post.status_code, 200)

                acc_path = os.path.join(tmpdir, "123456789012345678_settings.json")
                with open(acc_path, "r", encoding="utf-8") as f:
                    saved_sparse = json.load(f)
                self.assertEqual(saved_sparse, {"commands": {"hunt": {"enabled": False}}})

                # POST with all=true updates global and resets per-account sparse overrides to {}
                data["stealth"]["speed_preset"] = "fast"
                res_all = client.post("/api/settings?id=123456789012345678&all=true", json=data)
                self.assertEqual(res_all.status_code, 200)
                with open(acc_path, "r", encoding="utf-8") as f:
                    self.assertEqual(json.load(f), {})
                with open(os.path.join(tmpdir, "global_settings.json"), "r", encoding="utf-8") as f:
                    self.assertEqual(json.load(f)["stealth"]["speed_preset"], "fast")
        finally:
            state.CONFIG_DIR = orig_config_dir
            state.bot_instances = orig_bots


if __name__ == "__main__":
    unittest.main()
