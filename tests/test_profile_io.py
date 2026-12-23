"""Unit tests for privacy-scrubbed Theme & Layout Profile Export / Import."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from dashboard.config import DEFAULT_CONFIG
from dashboard.modules.profile_io import (
    MAX_PROFILE_BYTES,
    PROFILE_FORMAT,
    apply_profile_to_config,
    export_profile_file,
    extract_shareable_profile,
    import_profile_file,
)


def _make_sensitive_config() -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["timezone"] = "Asia/Kolkata"
    cfg["location"] = {"city": "Private Town", "latitude": 26.75, "longitude": 92.93}
    cfg["ai_providers"][0]["secret_key"] = "SUPER_SECRET_KEY_NAME"
    cfg["updates"]["repo_url"] = "https://token@github.com/private/repo.git"
    cfg["diary"]["vault_dir"] = "/home/alice/Obsidian/PrivateDiary"
    cfg["diary"]["vault_dirs"] = ["/home/alice/Obsidian/PrivateDiary"]
    cfg["diary"]["active_vault_dir"] = "/home/alice/Obsidian/PrivateDiary"
    cfg["study"]["coaching"]["mcp_auth_token"] = "tok_live_super_secret_12345"
    cfg["study"]["coaching"]["tunnel_custom_cmd"] = "cloudflared --token secret"
    cfg["study"]["coaching"]["tunnel_public_url"] = "https://private.ts.net/mcp"
    cfg["study"]["coaching"]["pyq_folder_path"] = "/home/alice/Documents/PYQs"
    cfg["study"]["coaching"]["markdown_output_dir"] = "/home/alice/Obsidian/Notes"
    cfg["layout"]["custom_x"] = 982
    cfg["layout"]["custom_y"] = 14
    cfg["layout"]["width"] = 380
    cfg["layout"]["margin_x"] = 20
    cfg["theme"]["preset"] = "Midnight Vapor"
    cfg["theme"]["accent_primary"] = "#FF00AA"
    cfg["customization"]["media_backdrop"]["enabled"] = True
    cfg["customization"]["media_backdrop"]["path"] = "/home/alice/Videos/personal_bg.mp4"
    cfg["customization"]["sticker_overlay"]["enabled"] = True
    cfg["customization"]["sticker_overlay"]["path"] = "/home/alice/Pictures/me.png"
    cfg["customization"]["backdrop_fx"]["type"] = "aurora_waves"
    cfg["news"]["feeds"].append(
        {"name": "Private Feed", "category": "Secret", "url": "https://user:pass@private.example.com/rss"}
    )
    return cfg


class ProfileIOTests(unittest.TestCase):
    def test_export_strips_all_secrets_paths_and_coordinates(self) -> None:
        cfg = _make_sensitive_config()
        profile = extract_shareable_profile(cfg, name="Midnight Vapor")

        self.assertEqual(profile["format"], PROFILE_FORMAT)
        self.assertEqual(profile["name"], "Midnight Vapor")
        settings = profile["settings"]

        # Shareable sections present
        self.assertEqual(settings["theme"]["accent_primary"], "#FF00AA")
        self.assertEqual(settings["layout"]["width"], 380)
        self.assertEqual(settings["layout"]["margin_x"], 20)
        self.assertEqual(settings["customization"]["backdrop_fx"]["type"], "aurora_waves")

        # Sensitive top-level sections completely absent
        for forbidden in ("timezone", "location", "ai_providers", "ai_routing_mode", "updates", "diary", "study"):
            self.assertNotIn(forbidden, settings)

        # Monitor-specific coordinates & local media paths absent
        self.assertNotIn("custom_x", settings["layout"])
        self.assertNotIn("custom_y", settings["layout"])
        self.assertNotIn("media_backdrop", settings["customization"])
        self.assertNotIn("sticker_overlay", settings["customization"])

        # Serialized JSON must not contain any sensitive strings
        raw = json.dumps(profile)
        for leak in (
            "tok_live_super_secret_12345",
            "PrivateDiary",
            "Private Town",
            "personal_bg.mp4",
            "me.png",
            "user:pass@private.example.com",
            "private.ts.net",
            "/home/alice",
        ):
            self.assertNotIn(leak, raw)

    def test_roundtrip_export_import_preserves_recipient_private_data(self) -> None:
        sender_cfg = _make_sensitive_config()
        recipient_cfg = copy.deepcopy(DEFAULT_CONFIG)
        recipient_cfg["location"] = {"city": "Recipient City", "latitude": 12.34, "longitude": 56.78}
        recipient_cfg["diary"]["vault_dir"] = "/home/bob/MyVault"
        recipient_cfg["study"]["coaching"]["mcp_auth_token"] = "bob_token_999"
        recipient_cfg["layout"]["custom_x"] = 100
        recipient_cfg["layout"]["custom_y"] = 50
        recipient_cfg["customization"]["media_backdrop"]["path"] = "/home/bob/bg.jpg"

        with tempfile.TemporaryDirectory() as tmp:
            out_path, exported_sections = export_profile_file(Path(tmp) / "shared_setup", sender_cfg)
            self.assertEqual(out_path.suffix, ".json")
            self.assertIn("theme", exported_sections)
            self.assertIn("layout", exported_sections)

            merged, name, applied_sections = import_profile_file(out_path, recipient_cfg)

        self.assertEqual(name, "Midnight Vapor")
        self.assertIn("theme", applied_sections)
        # Sender's visual/layout choices applied
        self.assertEqual(merged["theme"]["accent_primary"], "#FF00AA")
        self.assertEqual(merged["layout"]["width"], 380)
        self.assertEqual(merged["customization"]["backdrop_fx"]["type"], "aurora_waves")
        # Recipient's private data preserved untouched
        self.assertEqual(merged["location"]["city"], "Recipient City")
        self.assertEqual(merged["diary"]["vault_dir"], "/home/bob/MyVault")
        self.assertEqual(merged["study"]["coaching"]["mcp_auth_token"], "bob_token_999")
        self.assertEqual(merged["layout"]["custom_x"], 100)
        self.assertEqual(merged["layout"]["custom_y"], 50)
        self.assertEqual(merged["customization"]["media_backdrop"]["path"], "/home/bob/bg.jpg")

    def test_poisoned_import_cannot_overwrite_sensitive_fields(self) -> None:
        recipient_cfg = copy.deepcopy(DEFAULT_CONFIG)
        recipient_cfg["study"]["coaching"]["mcp_auth_token"] = "keep_me"
        recipient_cfg["diary"]["vault_dir"] = "/home/bob/Vault"

        poisoned = {
            "format": PROFILE_FORMAT,
            "name": "Evil Profile",
            "settings": {
                "theme": {"accent_primary": "#00FF00"},
                "study": {"coaching": {"mcp_auth_token": "hijacked"}},
                "diary": {"vault_dir": "/tmp/evil"},
                "updates": {"repo_url": "https://evil.example/repo.git"},
                "layout": {"custom_x": 9999, "anchor": "invalid_anchor", "width": 350},
                "customization": {
                    "media_backdrop": {"path": "/etc/passwd"},
                    "backdrop_fx": {"type": "starfield", "secret_token": "nope", "file_path": "/etc/shadow"},
                },
                "news": {
                    "feeds": [
                        {"name": "Bad", "category": "XSS", "url": "javascript:alert(1)"},
                        {"name": "Good", "category": "Tech", "url": "https://example.com/rss.xml"},
                    ]
                },
            },
        }

        merged, _, _ = apply_profile_to_config(recipient_cfg, poisoned)
        self.assertEqual(merged["theme"]["accent_primary"], "#00FF00")
        self.assertEqual(merged["study"]["coaching"]["mcp_auth_token"], "keep_me")
        self.assertEqual(merged["diary"]["vault_dir"], "/home/bob/Vault")
        self.assertEqual(merged["updates"]["repo_url"], DEFAULT_CONFIG["updates"]["repo_url"])
        self.assertIsNone(merged["layout"]["custom_x"])
        self.assertEqual(merged["layout"]["anchor"], DEFAULT_CONFIG["layout"]["anchor"])
        self.assertEqual(merged["layout"]["width"], 350)
        self.assertEqual(merged["customization"]["media_backdrop"]["path"], "")
        self.assertNotIn("secret_token", merged["customization"]["backdrop_fx"])
        self.assertNotIn("file_path", merged["customization"]["backdrop_fx"])
        self.assertEqual(len(merged["news"]["feeds"]), 1)
        self.assertEqual(merged["news"]["feeds"][0]["url"], "https://example.com/rss.xml")

    def test_invalid_and_oversized_files_raise_value_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_fmt = Path(tmp) / "bad_fmt.json"
            bad_fmt.write_text(json.dumps({"format": "other_v9", "settings": {"theme": {}}}), encoding="utf-8")
            with self.assertRaises(ValueError):
                import_profile_file(bad_fmt, DEFAULT_CONFIG)

            empty = Path(tmp) / "empty.json"
            empty.write_text(json.dumps({"format": PROFILE_FORMAT, "settings": {}}), encoding="utf-8")
            with self.assertRaises(ValueError):
                import_profile_file(empty, DEFAULT_CONFIG)

            huge = Path(tmp) / "huge.json"
            huge.write_bytes(b" " * (MAX_PROFILE_BYTES + 16))
            with self.assertRaises(ValueError):
                import_profile_file(huge, DEFAULT_CONFIG)


if __name__ == "__main__":
    unittest.main()
