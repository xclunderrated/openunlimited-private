"""Tests for cross-platform OpenCode path discovery and plugin config integration."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import opencode_integration as oi  # noqa: E402
import ouc_common as oc  # noqa: E402


class OpenCodePathTests(unittest.TestCase):
    def test_linux_paths_use_xdg_and_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            env = {"HOME": str(home)}
            with mock.patch.dict(os.environ, env, clear=True), \
                 mock.patch.object(oc, "IS_WINDOWS", False), \
                 mock.patch.object(Path, "home", return_value=home):
                self.assertEqual(
                    oc.opencode_db_candidates(),
                    [home / ".local" / "share" / "opencode" / "opencode.db"],
                )
                self.assertEqual(
                    oc.opencode_log_candidates(),
                    [home / ".local" / "share" / "opencode" / "log" / "opencode.log"],
                )
                self.assertEqual(
                    oc.opencode_config_candidates(),
                    [
                        home / ".config" / "opencode" / "opencode.jsonc",
                        home / ".config" / "opencode" / "opencode.json",
                    ],
                )

    def test_windows_candidates_and_env_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            local = root / "AppData" / "Local"
            roaming = root / "AppData" / "Roaming"
            db_override = root / "custom" / "override.db"
            env = {
                "LOCALAPPDATA": str(local),
                "APPDATA": str(roaming),
                "OPENCODE_DB": str(db_override),
                "OPENCODE_SERVICE_FILE": str(root / "svc.json"),
                "OPENCODE_CONFIG": str(root / "cfg.jsonc"),
            }
            with mock.patch.dict(os.environ, env, clear=True), \
                 mock.patch.object(oc, "IS_WINDOWS", True), \
                 mock.patch.object(Path, "home", return_value=home):
                self.assertEqual(oc.opencode_db_path(), db_override)
                candidates = oc.opencode_db_candidates()
                self.assertEqual(candidates[0], local / "opencode" / "opencode.db")
                self.assertIn(home / ".local" / "share" / "opencode" / "opencode.db", candidates)
                self.assertEqual(
                    oc.opencode_log_candidates()[0],
                    local / "opencode" / "log" / "opencode.log",
                )
                self.assertEqual(
                    oc.opencode_service_file_candidates()[0], root / "svc.json"
                )
                self.assertIn(local / "opencode" / "service.json", oc.opencode_service_file_candidates())
                self.assertEqual(oc.opencode_config_candidates()[0], root / "cfg.jsonc")

    def test_existing_db_and_log_are_preferred(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            local = root / "local"
            legacy_db = home / ".local" / "share" / "opencode" / "opencode.db"
            legacy_db.parent.mkdir(parents=True)
            legacy_db.write_text("", encoding="utf-8")
            legacy_log = home / ".local" / "share" / "opencode" / "log" / "opencode.log"
            legacy_log.parent.mkdir(parents=True)
            legacy_log.write_text("", encoding="utf-8")
            with mock.patch.dict(
                os.environ,
                {"LOCALAPPDATA": str(local), "APPDATA": str(root / "roaming")},
                clear=True,
            ), mock.patch.object(oc, "IS_WINDOWS", True), \
                 mock.patch.object(Path, "home", return_value=home):
                self.assertEqual(oc.opencode_db_path(), legacy_db)
                self.assertEqual(oc.opencode_log_file(), legacy_log)


class PluginConfigIntegrationTests(unittest.TestCase):
    def test_upsert_preserves_plugins_comments_and_backs_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "opencode.jsonc"
            original = (
                "{\n"
                "  // existing config\n"
                '  "plugins": ["/existing/plugin"],\n'
                '  "model": "test/model",\n'
                "}\n"
            )
            config.write_text(original, encoding="utf-8")
            plugin = Path(tmp) / "plugin"
            ok, msg, used = oi.upsert_opencode_plugin(plugin, config)
            self.assertTrue(ok, msg)
            self.assertEqual(used, config)
            saved = json.loads(config.read_text(encoding="utf-8"))
            self.assertEqual(saved["plugins"], ["/existing/plugin", str(plugin)])
            self.assertEqual(saved["model"], "test/model")
            self.assertEqual((Path(tmp) / "opencode.jsonc.bak").read_text(encoding="utf-8"), original)

            # Second upsert is idempotent.
            ok2, msg2, _ = oi.upsert_opencode_plugin(plugin, config)
            self.assertTrue(ok2)
            self.assertIn("already", msg2)
            self.assertEqual(
                json.loads(config.read_text(encoding="utf-8"))["plugins"],
                ["/existing/plugin", str(plugin)],
            )

    def test_remove_only_owned_plugin_and_keep_others(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "opencode.json"
            plugin = Path(tmp) / "plugin"
            other = "/other/plugin"
            data = {"plugins": [other, str(plugin)], "theme": "x"}
            config.write_text(json.dumps(data), encoding="utf-8")
            ok, msg = oi.remove_opencode_plugin(plugin, config)
            self.assertTrue(ok, msg)
            saved = json.loads(config.read_text(encoding="utf-8"))
            self.assertEqual(saved["plugins"], [other])
            self.assertEqual(saved["theme"], "x")

    def test_corrupt_config_is_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "opencode.jsonc"
            bad = "{ not valid json"
            config.write_text(bad, encoding="utf-8")
            ok, msg, _ = oi.upsert_opencode_plugin(Path(tmp) / "plugin", config)
            self.assertFalse(ok)
            self.assertIn("could not parse", msg)
            self.assertEqual(config.read_text(encoding="utf-8"), bad)


if __name__ == "__main__":
    unittest.main()
