"""Offline tests for Windows zen_lane Ctrl+E restart marker handling."""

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

import zen_lane as zl  # noqa: E402

NOW_MS = 1_700_000_000_000


def _marker(directory: Path, payload) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    p = directory / "restart_request.json"
    p.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")
    return p


class ZenLaneMarkerTests(unittest.TestCase):
    def test_fresh_session_marker_consumed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = _marker(Path(tmp), {"sessionID": "ses_abc123XYZ", "ts": NOW_MS - 1000})
            self.assertEqual(zl._consume_restart_marker(p, now_ms=NOW_MS), "ses_abc123XYZ")
            self.assertFalse(p.exists())

    def test_invalid_session_falls_back_to_continue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = _marker(Path(tmp), {"sessionID": "../bad", "ts": NOW_MS - 500})
            self.assertEqual(zl._consume_restart_marker(p, now_ms=NOW_MS), "")
            self.assertFalse(p.exists())

    def test_stale_and_garbage_markers_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = _marker(Path(tmp), {"sessionID": "ses_old", "ts": NOW_MS - 31_000})
            self.assertIsNone(zl._consume_restart_marker(p, now_ms=NOW_MS))
            self.assertFalse(p.exists())
            p.write_text("not json{{{", encoding="utf-8")
            self.assertIsNone(zl._consume_restart_marker(p, now_ms=NOW_MS))
            self.assertFalse(p.exists())

    def test_foreign_presser_pid_left_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = _marker(Path(tmp), {"sessionID": "ses_x", "ts": NOW_MS - 1000, "presserPid": 424242})
            self.assertIsNone(zl._consume_restart_marker(p, now_ms=NOW_MS, own_pid=777))
            self.assertTrue(p.exists())
            self.assertEqual(zl._consume_restart_marker(p, now_ms=NOW_MS, own_pid=424242), "ses_x")
            self.assertFalse(p.exists())

    def test_apply_session_strips_existing_flags(self) -> None:
        self.assertEqual(
            zl._apply_session(["--standalone", "--session", "ses_a", "--continue"], "ses_b"),
            ["--standalone", "--session", "ses_b"],
        )
        self.assertEqual(zl._apply_session(["--standalone"], ""), ["--standalone", "--continue"])

    def test_supervise_relaunches_pressing_session_then_exits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lane_dir = Path(tmp) / "lane"
            runs: list[list[str]] = []
            waits: list[int] = []

            def run_once(args):
                runs.append(list(args))
                if len(runs) == 1:
                    _marker(lane_dir, {"sessionID": "ses_resume1", "ts": int(__import__("time").time() * 1000), "presserPid": os.getpid()})
                return 0 if len(runs) == 1 else 7

            def wait_fn():
                waits.append(1)

            with mock.patch.object(zl, "LANE_DIR", lane_dir):
                rc = zl._supervise(["--standalone"], run_once, wait_fn=wait_fn)
            self.assertEqual(rc, 7)
            self.assertEqual(len(runs), 2)
            self.assertEqual(runs[0], ["--standalone"])
            self.assertEqual(runs[1], ["--standalone", "--session", "ses_resume1"])
            self.assertEqual(waits, [1])
            self.assertFalse((lane_dir / "restart_request.json").exists())

    def test_supervise_with_no_marker_exits_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lane_dir = Path(tmp) / "lane"
            runs: list[list[str]] = []
            with mock.patch.object(zl, "LANE_DIR", lane_dir):
                rc = zl._supervise(["--standalone"], lambda args: runs.append(list(args)) or 3)
            self.assertEqual(rc, 3)
            self.assertEqual(runs, [["--standalone"]])


if __name__ == "__main__":
    unittest.main()
