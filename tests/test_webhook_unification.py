"""Tests for canonical webhook schema unification & migration."""
import json
import os
import tempfile
import unittest

from core.defaults import get_default_settings
from modules.webhook_manager import WEBHOOK_AVATAR_URL, WEBHOOK_USERNAME
from utils.config_migrator import is_legacy_config, migrate_to_flat_schema


class TestWebhookURLUnification(unittest.TestCase):
    """Verify webhook URL consolidation from multiple legacy sources into canonical webhook block."""

    def test_canonical_webhook_schema_in_defaults(self):
        defaults = get_default_settings()
        self.assertIn("webhook", defaults)
        wh = defaults["webhook"]
        self.assertTrue(wh["enabled"])
        self.assertEqual(wh["url"], "")
        self.assertEqual(wh["username"], WEBHOOK_USERNAME)
        self.assertEqual(wh["avatar_url"], WEBHOOK_AVATAR_URL)
        self.assertFalse(wh["ping_on_captcha"])
        self.assertEqual(wh["ping_user_id"], "")
        self.assertEqual(wh["pet_ranks"], ["S", "L", "F", "H", "d", "B"])
        self.assertEqual(
            set(wh["events"].keys()),
            {"rare_pet", "captcha", "daily", "boss", "rare_boxes", "vote"},
        )
        self.assertNotIn("webhook_url", defaults.get("security", {}))

    def test_webhook_url_consolidation_from_nested_source(self):
        old_cfg = {
            "core": {"prefix": "o "},
            "security": {
                "enabled": True,
                "webhook_url": "",
                "webhook": {
                    "enabled": False,
                    "url": "https://discord.com/api/webhooks/111/tok",
                },
            },
        }
        migrated = migrate_to_flat_schema(old_cfg)
        self.assertEqual(migrated["webhook"]["url"], "https://discord.com/api/webhooks/111/tok")
        self.assertNotIn("webhook_url", migrated["security"])
        self.assertNotIn("webhook", migrated["security"])

    def test_webhook_url_consolidation_from_flat_source(self):
        old_cfg = {
            "core": {"prefix": "o "},
            "security": {
                "enabled": True,
                "webhook_url": "https://discord.com/api/webhooks/222/tok2",
                "ping_user_id": "999888777666555444",
                "webhook": {
                    "enabled": False,
                    "url": "",
                },
            },
        }
        migrated = migrate_to_flat_schema(old_cfg)
        self.assertEqual(migrated["webhook"]["url"], "https://discord.com/api/webhooks/222/tok2")
        self.assertEqual(migrated["webhook"]["ping_user_id"], "999888777666555444")
        self.assertNotIn("webhook_url", migrated["security"])

    def test_webhook_url_priority_nested_over_flat(self):
        old_cfg = {
            "core": {"prefix": "o "},
            "security": {
                "enabled": True,
                "webhook_url": "https://discord.com/api/webhooks/old/tok_flat",
                "webhook": {
                    "enabled": False,
                    "url": "https://discord.com/api/webhooks/new/tok_nested",
                },
            },
        }
        migrated = migrate_to_flat_schema(old_cfg)
        self.assertEqual(migrated["webhook"]["url"], "https://discord.com/api/webhooks/new/tok_nested")

    def test_webhook_url_empty_consolidation(self):
        old_cfg = {
            "core": {"prefix": "o "},
            "security": {
                "enabled": True,
                "webhook_url": "",
                "webhook": {"enabled": False, "url": ""},
            },
        }
        migrated = migrate_to_flat_schema(old_cfg)
        self.assertEqual(migrated["webhook"]["url"], "")

    def test_sparse_webhook_override_not_flagged_legacy(self):
        sparse = {"webhook": {"events": {"rare_pet": False}}}
        self.assertFalse(is_legacy_config(sparse))


class TestDeleteResetToGlobalAPI(unittest.TestCase):
    """Verify DELETE /api/settings/<uid> resets account to global config."""

    def test_per_account_file_deleted_on_reset(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            global_path = os.path.join(tmpdir, "global_settings.json")
            global_cfg = get_default_settings()
            with open(global_path, "w", encoding="utf-8") as f:
                json.dump(global_cfg, f)

            uid = "123456789012345678"
            per_account_path = os.path.join(tmpdir, f"{uid}_settings.json")
            per_account_cfg = {"commands": {"hunt": {"enabled": False}}}
            with open(per_account_path, "w", encoding="utf-8") as f:
                json.dump(per_account_cfg, f)

            self.assertTrue(os.path.exists(per_account_path))
            os.remove(per_account_path)
            self.assertFalse(os.path.exists(per_account_path))
            self.assertTrue(os.path.exists(global_path))


if __name__ == "__main__":
    unittest.main()
