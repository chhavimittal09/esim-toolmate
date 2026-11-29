import copy
import json
import tempfile
import unittest
from pathlib import Path

import helpers
from core.config_manager import ConfigError, load_config, parse_config


def good():
    return json.loads((helpers.ROOT / "config" / "tools.json").read_text(encoding="utf-8"))


class ConfigTests(unittest.TestCase):
    def test_shipped_config_is_valid(self):
        tools = helpers.shipped_tools()
        self.assertEqual(set(tools), {"kicad", "ngspice"})
        self.assertFalse(tools["ngspice"].package_for("windows").supported)   # unverified -> unsupported
        self.assertEqual(tools["ngspice"].package_for("linux").package_id, "ngspice")

    def test_example_config_is_valid(self):
        data = json.loads((helpers.ROOT / "config" / "tools.example.json").read_text(encoding="utf-8"))
        self.assertIn("iverilog", parse_config(data))

    def assert_invalid(self, data, fragment):
        with self.assertRaises(ConfigError) as ctx:
            parse_config(data)
        self.assertTrue(any(fragment in e for e in ctx.exception.errors), ctx.exception.errors)

    def test_wrong_schema_version(self):
        d = good(); d["schema_version"] = 99
        self.assert_invalid(d, "schema_version")

    def test_empty_tools(self):
        self.assert_invalid({"schema_version": 1, "tools": {}}, "tools")

    def test_missing_version_block(self):
        d = good(); del d["tools"]["kicad"]["version"]
        self.assert_invalid(d, "version")

    def test_regex_without_group_or_invalid(self):
        d = good(); d["tools"]["kicad"]["version"]["pattern"] = r"\d+"
        self.assert_invalid(d, "capture group")
        d = good(); d["tools"]["kicad"]["version"]["pattern"] = "("
        self.assert_invalid(d, "invalid regular expression")

    def test_option_injection_in_package_id_rejected(self):
        d = good(); d["tools"]["ngspice"]["packages"]["linux"]["id"] = "--purge"
        self.assert_invalid(d, "id")
        d = good(); d["tools"]["ngspice"]["packages"]["linux"]["id"] = "a b"
        self.assert_invalid(d, "id")

    def test_wrong_manager_for_os(self):
        d = good(); d["tools"]["ngspice"]["packages"]["linux"]["manager"] = "winget"
        self.assert_invalid(d, "manager")

    def test_unknown_os_key(self):
        d = good(); d["tools"]["ngspice"]["executables"]["macos"] = ["ngspice"]
        self.assert_invalid(d, "unknown OS key")

    def test_bad_tool_name(self):
        d = good(); d["tools"]["Bad Name!"] = copy.deepcopy(d["tools"]["kicad"])
        self.assert_invalid(d, "tool name")

    def test_bad_minimum_version_and_timeout(self):
        d = good(); d["tools"]["kicad"]["policy"]["minimum_version"] = "latest"
        self.assert_invalid(d, "minimum_version")
        d = good(); d["tools"]["kicad"]["version"]["timeout"] = -1
        self.assert_invalid(d, "timeout")

    def test_all_errors_reported_together(self):
        d = good(); d["tools"]["kicad"]["version"]["pattern"] = "("; d["tools"]["ngspice"]["packages"]["linux"]["id"] = "-x"
        with self.assertRaises(ConfigError) as ctx:
            parse_config(d)
        self.assertGreaterEqual(len(ctx.exception.errors), 2)

    def test_load_missing_and_malformed_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError):
                load_config(Path(tmp) / "missing.json")
            bad = Path(tmp) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            with self.assertRaises(ConfigError) as ctx:
                load_config(bad)
            self.assertIn("not valid JSON", ctx.exception.errors[0])

    def test_new_tool_added_via_json_only(self):
        d = good()
        d["tools"]["mytool"] = {
            "display_name": "My Tool", "executables": {"linux": ["mytool"]},
            "version": {"args": ["-v"], "pattern": "(\\d+\\.\\d+)"},
            "packages": {"linux": {"manager": "apt", "id": "mytool"}}}
        self.assertIn("mytool", parse_config(d))


if __name__ == "__main__":
    unittest.main()
