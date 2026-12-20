"""Offline tests for zen_guard quota session parsing and auto-resume wiring."""

from __future__ import annotations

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

import zen_guard as zg  # noqa: E402


class ZenGuardTests(unittest.TestCase):
    def test_quota_line_captures_pending_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "opencode.log"
            log.write_text(
                'timestamp=2026-12-19T19:32:28.867Z level=WARN '
                'message="background compaction failed" '
                'sessionID=ses_d7651d235ffeOqP1PL2GOdoVEb '
                'cause="Free usage limit reached."\n',
                encoding="utf-8",
            )
            state = zg._default_state(0)
            with mock.patch.object(zg, "OPENCODE_LOG_FILE", log):
                self.assertTrue(zg._read_new_log_bytes(state))
            self.assertEqual(state["pending_session"], "ses_d7651d235ffeOqP1PL2GOdoVEb")
            self.assertGreater(state["offset"], 0)

    def test_wall_during_suppression_clears_pending_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "opencode.log"
            log.write_text(
                "timestamp=x level=ERROR message=\"Free usage limit reached\" "
                "sessionID=ses_old\n",
                encoding="utf-8",
            )
            state = zg._default_state(0)
            state["suppress_wall_until"] = 9_999_999_999.0
            with mock.patch.object(zg, "OPENCODE_LOG_FILE", log):
                self.assertFalse(zg._read_new_log_bytes(state))
            self.assertEqual(state["pending_session"], "")

    def test_reload_shared_fields_includes_pending_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "guard_state.json"
            state_file.write_text(
                '{"pending_session": "ses_shared", "pending_wall": true}',
                encoding="utf-8",
            )
            state = zg._default_state()
            with mock.patch.object(zg, "GUARD_STATE_FILE", state_file):
                zg._reload_shared_fields(state)
            self.assertEqual(state["pending_session"], "ses_shared")
            self.assertTrue(state["pending_wall"])

    def test_rotate_passes_pending_session_to_auto_resume(self) -> None:
        proxy_chain = types.ModuleType("proxy_chain")
        proxy_chain.get_egress_config = lambda: {"mode": "tor", "warp_scope": "isolated"}
        tor_manager = types.ModuleType("tor_manager")
        tor_manager.get_active_tor_target = lambda: True
        tor_manager.rotate_tor_circuit = lambda: (True, "new circuit")
        tor_manager.start_portable_tor = lambda: (True, "started")

        state = zg._default_state()
        state["pending_session"] = "ses_quota"
        with mock.patch.dict(
            sys.modules, {"proxy_chain": proxy_chain, "tor_manager": tor_manager}
        ), mock.patch.object(zg, "_save_state"), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg, "_dispatch_auto_resume") as dispatch:
            zg._rotate(state, None, "ses_quota")

        dispatch.assert_called_once_with("ses_quota")
        self.assertEqual(state["pending_session"], "")
        self.assertEqual(state["hops"], 1)


if __name__ == "__main__":
    unittest.main()
