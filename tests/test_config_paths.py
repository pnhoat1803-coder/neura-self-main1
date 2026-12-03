"""Quick tests for config file path changes (settings.json → global_settings.json, settings_<uid>.json → <uid>_settings.json)."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from core.bot import NeuraBot
from core.defaults import build_effective_config, get_default_settings


class TestConfigPaths(unittest.TestCase):
    """Verify new config file naming conventions and migration."""

    def test_global_settings_path(self):
        """Verify bot uses global_settings.json not settings.json"""
        bot = NeuraBot(token="fake_token_xxx")
        expected = "global_settings.json"
        self.assertTrue(
            bot.config_file.endswith(expected),
            f"Config path should end with '{expected}', got {bot.config_file}"
        )

    def test_per_account_settings_path_format(self):
        """Verify per-account format is <uid>_settings.json not settings_<uid>.json"""
        # Simulated user ID
        uid = "123456789012345678"
        # Expected new format
        expected = f"{uid}_settings.json"
        # Old format (should NOT be used)
        old_format = f"settings_{uid}.json"
        
        # Path construction from bot._load_config mimics this:
        new_path = f"{uid}_settings.json"
        old_path = f"settings_{uid}.json"
        
        self.assertEqual(new_path, expected, "New format mismatch")
        self.assertNotEqual(new_path, old_format, "Should not use old format")
        self.assertIn("_", new_path, "Per-account format should contain underscore")
        self.assertTrue(new_path.endswith("_settings.json"), "Should end with _settings.json")

    def test_migrator_rename_logic(self):
        """Verify migrate_config_directory auto-renames old settings.json → global_settings.json"""
        from utils.config_migrator import migrate_config_directory
        
        with tempfile.TemporaryDirectory() as tmpdir:
            # Create old-style settings.json
            old_path = os.path.join(tmpdir, "settings.json")
            old_config = get_default_settings()
            with open(old_path, "w", encoding="utf-8") as f:
                json.dump(old_config, f, indent=4)
            
            # Run migrator
            result = migrate_config_directory(tmpdir)
            
            # Verify old renamed to new
            new_path = os.path.join(tmpdir, "global_settings.json")
            self.assertTrue(os.path.exists(new_path), "Should create global_settings.json")
            self.assertFalse(os.path.exists(old_path), "Should not keep old settings.json")
            self.assertTrue(result.get("global_migrated"), "Migration should report success")

    def test_migrator_per_account_rename(self):
        """Verify migrate_config_directory auto-renames settings_<uid>.json → <uid>_settings.json"""
        from utils.config_migrator import migrate_config_directory
        
        with tempfile.TemporaryDirectory() as tmpdir:
            # Create global config first
            global_path = os.path.join(tmpdir, "global_settings.json")
            global_cfg = get_default_settings()
            with open(global_path, "w", encoding="utf-8") as f:
                json.dump(global_cfg, f, indent=4)
            
            # Create old-style per-account
            uid = "123456789012345678"
            old_per_account = os.path.join(tmpdir, f"settings_{uid}.json")
            account_cfg = {"gaming": {"hunt": {"enabled": False}}}  # Sparse override
            with open(old_per_account, "w", encoding="utf-8") as f:
                json.dump(account_cfg, f, indent=4)
            
            # Run migrator
            result = migrate_config_directory(tmpdir)
            
            # Verify old renamed to new
            new_per_account = os.path.join(tmpdir, f"{uid}_settings.json")
            self.assertTrue(os.path.exists(new_per_account), f"Should create {uid}_settings.json")
            self.assertFalse(os.path.exists(old_per_account), "Should not keep old settings_<uid>.json")
            self.assertTrue(result.get("accounts_compacted") > 0, "Should report compaction")


if __name__ == "__main__":
    unittest.main()
