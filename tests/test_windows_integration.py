"""Offline tests for Windows app integration invariants (no GUI required)."""

from __future__ import annotations

import contextlib
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

# avatar_ui imports psutil/webview at module import; tests run headless.
if "psutil" not in sys.modules:
    sys.modules["psutil"] = types.ModuleType("psutil")
if "webview" not in sys.modules:
    sys.modules["webview"] = types.ModuleType("webview")

import avatar_ui as au  # noqa: E402
import ouc_common as oc  # noqa: E402


@contextlib.contextmanager
def _noop_lock(*args, **kwargs):
    yield


class WindowsIntegrationInvariantTests(unittest.TestCase):
    def test_worker_files_include_runtime_modules(self) -> None:
        self.assertIn("opencode_db.py", au._WORKER_FILES)
        self.assertIn("opencode_integration.py", au._WORKER_FILES)
        self.assertIn("auto_resume.py", au._WORKER_FILES)
        self.assertIn("zen_lane.py", au._WORKER_FILES)

    def test_clear_blacklist_never_deletes_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "state.json"
            state_file.write_text(
                json.dumps({"blacklist": ["2606:4700:10::"]}), encoding="utf-8"
            )
            api = object.__new__(au.AvatarControlApi)
            with mock.patch.object(au, "GUARD_STATE_FILE", state_file):
                res = api.clear_blacklist()
            self.assertTrue(res["ok"])
            self.assertIn("preserved", res["message"].lower())
            saved = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["blacklist"], ["2606:4700:10::"])

    def test_deep_reset_preserves_blacklist_and_uses_fresh_hop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "guard" / "state.json"
            state_file.parent.mkdir(parents=True)
            state_file.write_text(
                json.dumps({"blacklist": ["2606:4700:10::"], "hops": 7}),
                encoding="utf-8",
            )
            api = object.__new__(au.AvatarControlApi)
            api.set_edge_override = lambda edge: {"ok": True, "message": "ok"}
            api.repair_warp_connection = lambda: {"ok": True, "message": "ok"}
            api._clear_tor_exit_cache = lambda: None
            api._refresh_egress_async = lambda force=False: None
            api._last_tor_target = ""
            fake_hop = mock.Mock(return_value="2606:4700:20::1")
            with mock.patch.object(au, "GUARD_STATE_FILE", state_file), \
                 mock.patch.object(au, "LANE_DIR", Path(tmp) / "lane"), \
                 mock.patch.object(au, "clear_transient_opencode_caches", return_value=["cache"]), \
                 mock.patch.object(au, "find_warp_cli", return_value="warp-cli"), \
                 mock.patch.object(oc, "find_warp_cli", return_value="warp-cli"), \
                 mock.patch.object(au, "hop_fresh_once", fake_hop), \
                 mock.patch.object(au, "_clear_probe_cache", lambda: None), \
                 mock.patch.object(au, "state_file_lock", _noop_lock), \
                 mock.patch("opencode_db.strip_free_limit_errors", return_value={"cleared": 0, "deleted": 0}):
                res = api.deep_reset_identity()
            self.assertTrue(res["ok"])
            self.assertIn("blacklist preserved", res["message"])
            fake_hop.assert_called_once_with("warp-cli", max_reg_tries=5)
            saved = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["blacklist"], ["2606:4700:10::"])
            self.assertEqual(saved["hops_since_deep_reset"], 0)


if __name__ == "__main__":
    unittest.main()
