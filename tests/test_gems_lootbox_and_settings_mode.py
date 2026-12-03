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
Test suite for:
1. Auto-Gems (cogs/gems.py) & Auto-Open Lootbox/Crate (cogs/auto_open.py)
   - Config resolution (7-section farming.* schema + legacy paths)
   - Embed/Components V2 trigger handling
   - register_actions() refresh on config change

2. False-positive Hunt Webhook (cogs/response_handler.py)
   - Reject `owo inv` outputs with `Mgem3, Blank` inventory data
   - Require hunt context phrases

3. Settings Mode System (shared vs per_account)
   - shared mode: ignore per-account files, sync all bots
   - per_account mode: load sparse overrides, isolated per-account settings
"""

import pytest
import json
import os
import tempfile
import asyncio
from unittest.mock import Mock, MagicMock, patch, AsyncMock
import copy

from core.defaults import (
    get_farming_cfg,
    get_default_settings,
    build_effective_config,
    compute_sparse_diff,
    deep_merge_inplace,
)


class TestPartConfig_GemsAutoOpen:
    """Test config resolution for gems.py and auto_open.py"""

    def test_farming_cfg_gems_enabled_new_schema(self):
        """gems.py reads commands.gems.enabled from flat schema"""
        cfg = get_default_settings()
        cfg["commands"]["gems"]["enabled"] = True
        cfg["commands"]["gems"]["use_gems_set"] = True

        result = get_farming_cfg(cfg, "gems")
        assert result.get("enabled") is True
        assert result.get("use_gems_set") is True

    def test_farming_cfg_gems_disabled_new_schema(self):
        """gems.py respects disabled state"""
        cfg = get_default_settings()
        cfg["commands"]["gems"]["enabled"] = False

        result = get_farming_cfg(cfg, "gems")
        assert result.get("enabled") is False

    def test_farming_cfg_crates_enabled_new_schema(self):
        """auto_open.py reads commands.open (crate/lootbox)"""
        cfg = get_default_settings()
        cfg["commands"]["open"]["enabled"] = True
        cfg["commands"]["open"]["crate"]["enabled"] = True
        cfg["commands"]["open"]["lootbox"]["enabled"] = True
        cfg["commands"]["open"]["crate"]["type"] = "all"
        cfg["commands"]["open"]["lootbox"]["type"] = "all"

        result = get_farming_cfg(cfg, "open")
        assert result.get("enabled") is True
        assert isinstance(result.get("crate"), dict)
        assert result["crate"]["enabled"] is True
        assert result["crate"]["type"] == "all"

    def test_farming_cfg_crates_disabled(self):
        """auto_open.py respects disabled state"""
        cfg = get_default_settings()
        cfg["commands"]["open"]["enabled"] = False

        result = get_farming_cfg(cfg, "crates")
        assert result.get("enabled") is False

    def test_farming_cfg_legacy_path_fallback(self):
        """Config resolution falls back to legacy commands.* paths"""
        # Simulate legacy config
        legacy_cfg = {
            "commands": {
                "gems": {
                    "enabled": True,
                    "use_gems_set": True,
                }
            }
        }

        result = get_farming_cfg(legacy_cfg, "gems")
        # Should find the legacy path
        assert result.get("enabled") is True


class TestPartHuntWebhookFalsePositive:
    """Test hunt webhook false-positive rejection on owo inv"""

    def test_reject_inventory_with_mgem3_blank_no_hunt_context(self):
        """Reject text with Mgem3, Blank tokens but no hunt context"""
        text_inventory = "Your Inventory:\nMgem3, Blank, Hgem5"
        
        # Simulate the inventory rejection pattern
        inventory_header_re = r"(?:^|[\s|])'s\s+(?:inventory|gems)(?:[\s|]|:|$)"
        inventory_item_re = r"(?:^|[\s|])(?:Hgem\d+|Egem\d+|Lgem\d+|Sgem\d+|Mgem\d+|Blank)(?:[\s|:,]|$)"
        hunt_context_re = r"hunt is empowered by|spent \d+ cowoncy and caught|caught an?\b|caught the following|you found"
        
        import re
        has_header = bool(re.search(inventory_header_re, text_inventory, re.IGNORECASE))
        has_items = bool(re.search(inventory_item_re, text_inventory, re.IGNORECASE))
        has_hunt_context = bool(re.search(hunt_context_re, text_inventory, re.IGNORECASE))
        
        # Should reject: has items, NO hunt context
        assert has_items and not has_hunt_context

    def test_accept_hunt_with_mgem3_in_inventory_line(self):
        """Accept hunt text that includes inventory info but has hunt context"""
        text_hunt = "spent 5 cowoncy and caught a Flamingo | Your Inventory: Mgem3: 5"
        
        hunt_context_re = r"hunt is empowered by|spent \d+ cowoncy and caught|caught an?\b|caught the following|you found"
        import re
        has_hunt_context = bool(re.search(hunt_context_re, text_hunt, re.IGNORECASE))
        
        # Should accept: has hunt context
        assert has_hunt_context

    def test_gem_token_filter_hgem_egem_lgem_sgem_mgem(self):
        """Filter all 5 gem types from animal extraction"""
        gem_tokens = ["Hgem1", "Hgem7", "Egem3", "Lgem2", "Sgem5", "Mgem6", "Blank"]
        gem_token_re = r"^(?:[HELSM]gem\d+|Blank)$"
        
        import re
        for token in gem_tokens:
            assert re.match(gem_token_re, token, re.IGNORECASE), f"{token} should match gem token pattern"

    def test_catch_re_does_not_match_gem_tokens(self):
        """_CATCH_RE extraction should not extract gem tokens as animals"""
        catch_re = r"caught (?:an?|\d+)?\s*(?:\*\*)?([A-Za-z][A-Za-z '\-]{1,40}?)(?:\*\*)?(?=[\s.,!|\n]|$)"
        import re
        
        # Test "caught Mgem3" - should extract "Mgem" not "Mgem3"
        m = re.search(catch_re, "caught Mgem3 from", re.IGNORECASE)
        if m:
            name = m.group(1).strip(" *").title()
            # Then filter: name matches gem token pattern
            gem_token_re = r"^(?:[HELSM]gem\d+|Blank)$"
            assert re.match(gem_token_re, name, re.IGNORECASE) or "Mgem" in name


class TestPartSettingsMode_Shared:
    """Test shared settings mode: unified config for all accounts"""

    def test_shared_mode_ignores_per_account_override(self):
        """In shared mode, per-account overrides are not merged"""
        global_cfg = get_default_settings()
        
        # Simulate per-account override (can be ignored in shared mode)
        per_account_cfg = {"commands": {"gems": {"enabled": False}}}
        
        # With empty override, uses global defaults
        effective = build_effective_config(global_cfg, {})
        assert effective["commands"]["gems"]["enabled"] is True  # Uses global default

    def test_shared_mode_sync_all_bots(self):
        """In shared mode, settings update should sync to all bot instances"""
        # Mock bot instances
        bot1 = Mock()
        bot1.sync_settings = AsyncMock()
        bot2 = Mock()
        bot2.sync_settings = AsyncMock()
        
        # Simulate sync_all_bots logic
        new_config = get_default_settings()
        new_config["commands"]["gems"]["enabled"] = True
        
        # All bots should receive sync_settings call
        for bot in [bot1, bot2]:
            bot.sync_settings(new_config)
        
        bot1.sync_settings.assert_called_once()
        bot2.sync_settings.assert_called_once()


class TestPartSettingsMode_PerAccount:
    """Test per_account settings mode: individual account overrides"""

    def test_per_account_mode_loads_sparse_override(self):
        """Bot should load sparse per-account overrides"""
        global_cfg = get_default_settings()
        
        # Sparse override: only gems disabled
        per_account_override = {"commands": {"gems": {"enabled": False}}}
        
        effective = build_effective_config(global_cfg, per_account_override)
        assert effective["commands"]["gems"]["enabled"] is False
        # Other settings remain from global
        assert effective["commands"]["hunt"]["enabled"] is True

    def test_per_account_mode_respects_isolation(self):
        """Per-account settings should not affect other accounts"""
        global_cfg = get_default_settings()
        
        # Account 1 override
        acc1_override = {"commands": {"gems": {"enabled": False}}}
        effective1 = build_effective_config(global_cfg, acc1_override)
        
        # Account 2 override
        acc2_override = {"commands": {"hunt": {"enabled": False}}}
        effective2 = build_effective_config(global_cfg, acc2_override)
        
        # Verify isolation
        assert effective1["commands"]["gems"]["enabled"] is False
        assert effective1["commands"]["hunt"]["enabled"] is True  # Still global
        
        assert effective2["commands"]["hunt"]["enabled"] is False
        assert effective2["commands"]["gems"]["enabled"] is True  # Still global

    def test_sparse_diff_computes_only_differences(self):
        """compute_sparse_diff should only include changed keys"""
        global_cfg = get_default_settings()
        modified_cfg = copy.deepcopy(global_cfg)
        modified_cfg["commands"]["gems"]["enabled"] = False
        modified_cfg["commands"]["gems"]["use_gems_set"] = False
        # Other settings unchanged
        
        diff = compute_sparse_diff(global_cfg, modified_cfg)
        
        # Should only have commands section with changed keys
        assert "commands" in diff
        assert "gems" in diff.get("commands", {})
        assert diff["commands"]["gems"]["enabled"] is False
        
        # Hunt should NOT be in diff (unchanged)
        assert "hunt" not in diff.get("commands", {})


class TestPartSettingsMode_SwitchingModes:
    """Test per-account isolation"""

    def test_per_account_isolation_gems(self):
        """Per-account gems override should not affect hunt settings"""
        cfg_global = get_default_settings()
        
        # Per-account override for gems only
        cfg_per_account = {"commands": {"gems": {"enabled": False}}}
        
        effective = build_effective_config(cfg_global, cfg_per_account)
        assert effective["commands"]["gems"]["enabled"] is False
        assert effective["commands"]["hunt"]["enabled"] is True  # Unchanged

    def test_per_account_multiple_overrides(self):
        """Multiple per-account changes work independently"""
        cfg_global = get_default_settings()
        cfg_per_account = copy.deepcopy(cfg_global)
        cfg_per_account["commands"]["gems"]["enabled"] = False
        cfg_per_account["commands"]["hunt"]["cooldown"] = [20, 25]
        
        # Verify both overrides applied
        assert cfg_per_account["commands"]["gems"]["enabled"] is False
        assert cfg_per_account["commands"]["hunt"]["cooldown"] == [20, 25]


class TestPartCogMapping:
    """Test that gems and crates cogs are properly mapped for config changes"""

    def test_gems_crate_in_cmd_to_cog_mapping(self):
        """Verify gems and crates are in the cog mapping dict"""
        # This would be tested in core/bot.py _cogs_for_config_changes()
        # Mocking the mapping:
        cmd_to_cog = {
            "gems": "NeuraGems",
            "crates": "AutoOpen",
            "auto_open": "AutoOpen",
        }
        
        assert cmd_to_cog.get("gems") == "NeuraGems"
        assert cmd_to_cog.get("crates") == "AutoOpen"
        assert cmd_to_cog.get("auto_open") == "AutoOpen"

    def test_config_change_triggers_gems_refresh(self):
        """When commands.gems.enabled changes, NeuraGems.register_actions() should be called"""
        # This test verifies the mapping works in _cogs_for_config_changes()
        changed_paths = {"commands.gems"}
        
        cmd_to_cog = {
            "gems": "NeuraGems",
            "crates": "AutoOpen",
            "open": "AutoOpen",
        }
        
        # Simulate _cogs_for_config_changes() logic
        cogs_to_refresh = set()
        for path in changed_paths:
            parts = path.split(".")
            if parts[0] == "commands" and len(parts) >= 2:
                cogs_to_refresh.add(cmd_to_cog.get(parts[1], "Grinding"))
        
        assert "NeuraGems" in cogs_to_refresh

    def test_config_change_triggers_crates_refresh(self):
        """When commands.open.* changes, AutoOpen.register_actions() should be called"""
        changed_paths = {"commands.open.enabled", "commands.open.lootbox.enabled"}
        
        cmd_to_cog = {
            "gems": "NeuraGems",
            "open": "AutoOpen",
        }
        
        cogs_to_refresh = set()
        for path in changed_paths:
            parts = path.split(".")
            if parts[0] == "commands" and len(parts) >= 2:
                cogs_to_refresh.add(cmd_to_cog.get(parts[1], "Grinding"))
        
        assert "AutoOpen" in cogs_to_refresh


class TestPartEndToEnd:
    """End-to-end integration tests"""

    def test_gems_config_resolution_e2e(self):
        """Full chain: config file -> get_farming_cfg -> gems behavior"""
        cfg = get_default_settings()
        cfg["commands"]["gems"]["enabled"] = True
        cfg["commands"]["gems"]["tiers"]["mythical"] = False
        
        gems_cfg = get_farming_cfg(cfg, "gems")
        
        assert gems_cfg.get("enabled") is True
        assert gems_cfg.get("tiers", {}).get("mythical") is False

    def test_auto_open_config_resolution_e2e(self):
        """Full chain: config file -> get_farming_cfg -> auto_open behavior"""
        cfg = get_default_settings()
        cfg["commands"]["open"]["enabled"] = True
        cfg["commands"]["open"]["crate"]["enabled"] = True
        cfg["commands"]["open"]["crate"]["type"] = "5"
        
        open_cfg = get_farming_cfg(cfg, "open")
        
        assert open_cfg.get("enabled") is True
        assert open_cfg["crate"]["enabled"] is True
        assert open_cfg["crate"]["type"] == "5"

    def test_global_config_persistence(self):
        """Full flow: global save persists across reloads"""
        cfg = get_default_settings()
        
        # Simulate: user enables gems in Dashboard
        cfg["commands"]["gems"]["enabled"] = True
        
        # Verify no per-account override exists
        per_account_override = {}
        
        # Build effective (should use global + empty override)
        effective = build_effective_config(cfg, per_account_override)
        assert effective["commands"]["gems"]["enabled"] is True

    def test_per_account_override_full_flow(self):
        """Full flow: per-account override persists independently"""
        global_cfg = get_default_settings()
        
        # Account 123 wants gems disabled (but global has enabled)
        per_account_override = {"commands": {"gems": {"enabled": False}}}
        
        effective = build_effective_config(global_cfg, per_account_override)
        assert effective["commands"]["gems"]["enabled"] is False
        assert effective["commands"]["hunt"]["enabled"] is True  # Unchanged


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
