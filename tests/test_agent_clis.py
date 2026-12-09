import unittest

from dashboard.agent_backend import (
    PRESET_AGENT_CLIS,
    format_env_lines,
    get_configured_clis,
    parse_env_lines,
    resolve_cli_profile,
    slugify_cli_id,
)


class TestAgentCLIs(unittest.TestCase):
    def test_defaults_when_unconfigured(self) -> None:
        clis = get_configured_clis({})
        ids = [c["id"] for c in clis]
        self.assertEqual(ids, ["pi", "hermes"])
        self.assertTrue(all(c["needs_omniroute"] for c in clis))

    def test_custom_cli_without_omniroute(self) -> None:
        cfg = {
            "agent": {
                "default_cli": "claude",
                "clis": [
                    {"id": "pi", "name": "Pi", "command": "pi", "needs_omniroute": True, "enabled": True},
                    {
                        "id": "claude",
                        "name": "Claude",
                        "command": "claude",
                        "needs_omniroute": False,
                        "workdir": "~/projects",
                        "env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:20128/v1"},
                        "enabled": True,
                    },
                    {"id": "codex", "name": "Codex", "command": "codex", "needs_omniroute": False, "enabled": False},
                ],
            }
        }
        enabled = get_configured_clis(cfg, only_enabled=True)
        self.assertEqual([c["id"] for c in enabled], ["pi", "claude"])
        prof = resolve_cli_profile(cfg, "claude")
        self.assertEqual(prof["command"], "claude")
        self.assertFalse(prof["needs_omniroute"])
        self.assertEqual(prof["env"]["ANTHROPIC_BASE_URL"], "http://127.0.0.1:20128/v1")

    def test_presets_do_not_require_omniroute(self) -> None:
        preset_ids = {p["id"] for p in PRESET_AGENT_CLIS}
        self.assertTrue({"claude", "codex", "opencode", "goose", "cursor", "antigravity"}.issubset(preset_ids))
        self.assertTrue(all(not p["needs_omniroute"] for p in PRESET_AGENT_CLIS))

    def test_env_roundtrip_and_slugify(self) -> None:
        parsed = parse_env_lines("# comment\nFOO=bar\nEMPTY=\nKEY=a=b=c\n")
        self.assertEqual(parsed, {"FOO": "bar", "EMPTY": "", "KEY": "a=b=c"})
        self.assertIn("FOO=bar", format_env_lines(parsed))
        self.assertEqual(slugify_cli_id("Claude Code", {"claude-code"}), "claude-code-2")


if __name__ == "__main__":
    unittest.main()
