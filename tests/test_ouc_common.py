"""Offline tests for shared cache cleanup helpers."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import ouc_common as oc  # noqa: E402


class OucCommonTests(unittest.TestCase):
    def test_clear_transient_caches_preserves_state_and_tool_binaries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            appdata = root / "appdata"

            share = home / ".local" / "share" / "opencode"
            storage = share / "storage"
            storage.mkdir(parents=True)
            (storage / "blob").write_text("x", encoding="utf-8")
            fingerprint = share / "olliecode-fingerprint.json"
            fingerprint.write_text("{}", encoding="utf-8")
            state_file = home / ".local" / "state" / "opencode" / "service.json"
            state_file.parent.mkdir(parents=True)
            state_file.write_text("{}", encoding="utf-8")

            tool_bin = home / ".cache" / "opencode" / "bin" / "rg.exe"
            tool_bin.parent.mkdir(parents=True)
            tool_bin.write_text("bin", encoding="utf-8")
            stale_cache = home / ".cache" / "opencode" / "stale.tmp"
            stale_cache.write_text("old", encoding="utf-8")
            app_cache = appdata / "opencode" / "cache"
            app_cache.mkdir(parents=True)
            (app_cache / "entry").write_text("old", encoding="utf-8")

            cleared = oc.clear_transient_opencode_caches(home, appdata)

            self.assertFalse(storage.exists())
            self.assertFalse(fingerprint.exists())
            self.assertFalse(stale_cache.exists())
            self.assertFalse(app_cache.exists())
            self.assertTrue(tool_bin.exists())
            self.assertTrue(state_file.exists())
            self.assertIn("storage", cleared)
            self.assertIn("stale.tmp", cleared)


if __name__ == "__main__":
    unittest.main()
