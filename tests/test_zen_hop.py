"""Offline tests for manual fresh-only Zen Hop behavior."""

from __future__ import annotations

import contextlib
import json
import sys
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import zen_hop as zh  # noqa: E402
import ouc_common as oc  # noqa: E402


@contextlib.contextmanager
def _noop_lock(*args, **kwargs):
    yield


class ZenHopTests(unittest.TestCase):
    def test_main_records_old_prefix_and_fails_closed_without_fresh(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "guard" / "state.json"
            state_file.parent.mkdir(parents=True)
            state_file.write_text(json.dumps({"blacklist": []}), encoding="utf-8")
            out = StringIO()
            with mock.patch.object(oc, "GUARD_STATE_FILE", state_file), \
                 mock.patch.object(zh, "remember_used_prefixes", wraps=oc.remember_used_prefixes), \
                 mock.patch.object(zh, "find_warp_cli", return_value="warp-cli"), \
                 mock.patch.object(zh, "get_egress_v6", return_value="2606:4700:10::1"), \
                 mock.patch.object(zh, "get_warp_local_v6", return_value=""), \
                 mock.patch.object(zh, "hop_fresh_once", return_value="") as hop, \
                 mock.patch.object(zh, "keeper_pause_ctx", _noop_lock), \
                 mock.patch.object(oc, "state_file_lock", _noop_lock), \
                 mock.patch("sys.stdout", out):
                rc = zh.main()
            self.assertEqual(rc, 1)
            hop.assert_called_once_with("warp-cli", max_reg_tries=5)
            saved = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["blacklist"], ["2606:4700:10::"])
            self.assertIn("no fresh /64", out.getvalue())

    def test_main_returns_zero_for_fresh_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "guard" / "state.json"
            state_file.parent.mkdir(parents=True)
            state_file.write_text(
                json.dumps({"blacklist": ["2606:4700:10::"]}), encoding="utf-8"
            )
            out = StringIO()
            with mock.patch.object(oc, "GUARD_STATE_FILE", state_file), \
                 mock.patch.object(zh, "find_warp_cli", return_value="warp-cli"), \
                 mock.patch.object(zh, "get_egress_v6", return_value="2606:4700:10::1"), \
                 mock.patch.object(zh, "get_warp_local_v6", return_value=""), \
                 mock.patch.object(zh, "hop_fresh_once", return_value="2606:4700:20::9"), \
                 mock.patch.object(zh, "keeper_pause_ctx", _noop_lock), \
                 mock.patch.object(oc, "state_file_lock", _noop_lock), \
                 mock.patch("opencode_db.strip_free_limit_errors", return_value={"cleared": 0, "deleted": 0}), \
                 mock.patch("sys.stdout", out):
                rc = zh.main()
            self.assertEqual(rc, 0)
            self.assertIn("FRESH /64", out.getvalue())


if __name__ == "__main__":
    unittest.main()
