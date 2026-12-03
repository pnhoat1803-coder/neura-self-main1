"""
Test webhook config migration from legacy multi-URL / 16-event schema to canonical Neura-Self webhook schema.
"""

import os
import sys
import unittest

DEV_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if DEV_ROOT not in sys.path:
    sys.path.insert(0, DEV_ROOT)

from modules.webhook_manager import WEBHOOK_AVATAR_URL, WEBHOOK_USERNAME
from utils.webhook_config_migrator import migrate_legacy_webhook_config, prune_dead_keys


class TestWebhookMigration(unittest.TestCase):
    """Test legacy webhook URL migration to canonical webhook schema."""

    def test_migrates_legacy_security_webhook_url(self):
        cfg = {
            "security": {
                "webhook_url": "https://discord.com/api/webhooks/legacy123/token"
            }
        }
        result = migrate_legacy_webhook_config(cfg)
        self.assertEqual(result["webhook"]["url"], "https://discord.com/api/webhooks/legacy123/token")
        self.assertNotIn("webhook_url", result.get("security", {}))

    def test_migrates_nested_security_webhook_url(self):
        cfg = {
            "security": {
                "webhook": {
                    "enabled": True,
                    "url": "https://discord.com/api/webhooks/nested456/token"
                }
            }
        }
        result = migrate_legacy_webhook_config(cfg)
        self.assertEqual(result["webhook"]["url"], "https://discord.com/api/webhooks/nested456/token")
        self.assertTrue(result["webhook"]["enabled"])
        self.assertNotIn("webhook", result.get("security", {}))

    def test_prioritizes_nested_over_flat(self):
        cfg = {
            "security": {
                "webhook_url": "https://discord.com/api/webhooks/flat123/token",
                "webhook": {
                    "enabled": True,
                    "url": "https://discord.com/api/webhooks/nested456/token"
                }
            }
        }
        result = migrate_legacy_webhook_config(cfg)
        self.assertEqual(result["webhook"]["url"], "https://discord.com/api/webhooks/nested456/token")

    def test_initializes_canonical_6_events_and_pet_ranks(self):
        cfg = {
            "security": {
                "webhook_url": "https://discord.com/api/webhooks/test/token",
                "ping_user_id": "123456789012345678",
            }
        }
        result = migrate_legacy_webhook_config(cfg)
        wh = result["webhook"]
        self.assertNotIn("streams", wh)
        self.assertEqual(wh["username"], WEBHOOK_USERNAME)
        self.assertEqual(wh["avatar_url"], WEBHOOK_AVATAR_URL)
        self.assertEqual(wh["ping_user_id"], "123456789012345678")
        self.assertFalse(wh["ping_on_captcha"])
        self.assertEqual(wh["pet_ranks"], ["S", "L", "F", "H", "d", "B"])
        self.assertEqual(
            set(wh["events"].keys()),
            {"rare_pet", "captcha", "daily", "boss", "rare_boxes", "vote"},
        )
        for event_id, enabled in wh["events"].items():
            self.assertTrue(enabled, f"{event_id} must be enabled by default")

    def test_preserves_existing_webhook_url_and_maps_legacy_event(self):
        cfg = {
            "webhook": {
                "enabled": True,
                "url": "https://discord.com/api/webhooks/existing789/token",
                "events": {"on_hunt_catch": False}
            }
        }
        result = migrate_legacy_webhook_config(cfg)
        self.assertEqual(result["webhook"]["url"], "https://discord.com/api/webhooks/existing789/token")
        self.assertFalse(result["webhook"]["events"]["rare_pet"])
        self.assertNotIn("on_hunt_catch", result["webhook"]["events"])
        self.assertTrue(result["webhook"]["events"]["captcha"])

    def test_removes_all_legacy_keys(self):
        cfg = {
            "webhook_url": "https://discord.com/api/webhooks/top/token",
            "activity_webhook_url": "https://discord.com/api/webhooks/activity/token",
            "security_webhook_url": "https://discord.com/api/webhooks/security/token",
            "security": {
                "webhook_url": "https://discord.com/api/webhooks/sec_flat/token",
                "webhook": {
                    "enabled": True,
                    "url": "https://discord.com/api/webhooks/sec_nested/token"
                }
            }
        }
        result = migrate_legacy_webhook_config(cfg)
        self.assertNotIn("webhook_url", result)
        self.assertNotIn("activity_webhook_url", result)
        self.assertNotIn("security_webhook_url", result)
        self.assertNotIn("webhook_url", result.get("security", {}))
        self.assertNotIn("webhook", result.get("security", {}))
        self.assertEqual(result["webhook"]["url"], "https://discord.com/api/webhooks/sec_nested/token")


class TestPruneDeadKeys(unittest.TestCase):
    """Test removal of dead/unused config keys"""

    def test_removes_core_user_id(self):
        cfg = {"core": {"prefix": "owo ", "user_id": "123456789"}}
        result = prune_dead_keys(cfg)
        self.assertNotIn("user_id", result["core"])
        self.assertEqual(result["core"]["prefix"], "owo ")

    def test_preserves_mistake_rate(self):
        cfg = {
            "stealth": {
                "speed_custom": {
                    "enabled": True,
                    "reaction_min": 0.4,
                    "mistake_rate": 0.02,
                    "key_delay_min": 0.02
                }
            }
        }
        result = prune_dead_keys(cfg)
        self.assertEqual(result["stealth"]["speed_custom"]["mistake_rate"], 0.02)
        self.assertEqual(result["stealth"]["speed_custom"]["reaction_min"], 0.4)

    def test_preserves_use_shortform_keys(self):
        cfg = {
            "commands": {
                "hunt": {"enabled": True, "cooldown": [15, 18], "use_shortform": False},
                "battle": {"enabled": True, "cooldown": [15, 18], "use_shortform": False},
                "coinflip": {"enabled": False, "amount": 100, "use_shortform": False},
                "blackjack": {"enabled": False, "amount": 50, "use_shortform": False},
                "sell_sac": {
                    "sacrifice": {"enabled": False, "type": "all", "use_shortform": True}
                }
            }
        }
        result = prune_dead_keys(cfg)
        self.assertIn("use_shortform", result["commands"]["hunt"])
        self.assertIn("use_shortform", result["commands"]["battle"])
        self.assertIn("use_shortform", result["commands"]["coinflip"])
        self.assertIn("use_shortform", result["commands"]["blackjack"])
        self.assertTrue(result["commands"]["sell_sac"]["sacrifice"]["use_shortform"])

    def test_preserves_other_keys(self):
        cfg = {
            "core": {"prefix": "owo ", "monitor_bot_id": "408785106942164992", "user_id": ""},
            "stealth": {
                "typing_enabled": True,
                "speed_custom": {
                    "enabled": True,
                    "reaction_min": 0.4,
                    "mistake_rate": 0.02
                }
            },
            "commands": {
                "hunt": {"enabled": True, "cooldown": [15, 18], "use_shortform": False}
            }
        }
        result = prune_dead_keys(cfg)
        self.assertEqual(result["core"]["prefix"], "owo ")
        self.assertEqual(result["core"]["monitor_bot_id"], "408785106942164992")
        self.assertTrue(result["stealth"]["typing_enabled"])
        self.assertTrue(result["stealth"]["speed_custom"]["enabled"])
        self.assertEqual(result["stealth"]["speed_custom"]["reaction_min"], 0.4)
        self.assertTrue(result["commands"]["hunt"]["enabled"])
        self.assertEqual(result["commands"]["hunt"]["cooldown"], [15, 18])


if __name__ == "__main__":
    unittest.main()
