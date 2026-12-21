"""Offline tests for the lane shim Ctrl+E restart marker + supervisor loop."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import linux_lane as ll  # noqa: E402

NOW_MS = 1_700_000_000_000


def _marker(tmp: str, payload) -> Path:
    p = Path(tmp) / "restart_request.json"
    if isinstance(payload, str):
        p.write_text(payload, encoding="utf-8")
    else:
        p.write_text(json.dumps(payload), encoding="utf-8")
    return p


class ConsumeRestartMarkerTests(unittest.TestCase):
    def test_fresh_session_marker_returns_id_and_deletes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _marker(tmp, {"sessionID": "ses_abc123XYZ", "ts": NOW_MS - 1000})
            self.assertEqual(ll._consume_restart_marker(p, now_ms=NOW_MS), "ses_abc123XYZ")
            self.assertFalse(p.exists())

    def test_fresh_null_session_returns_continue_sentinel(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _marker(tmp, {"sessionID": None, "ts": NOW_MS - 500})
            self.assertEqual(ll._consume_restart_marker(p, now_ms=NOW_MS), "")
            self.assertFalse(p.exists())

    def test_stale_marker_ignored_and_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _marker(tmp, {"sessionID": "ses_old", "ts": NOW_MS - 31_000})
            self.assertIsNone(ll._consume_restart_marker(p, now_ms=NOW_MS))
            self.assertFalse(p.exists())

    def test_invalid_session_id_falls_back_to_continue(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _marker(tmp, {"sessionID": "../etc/passwd", "ts": NOW_MS})
            self.assertEqual(ll._consume_restart_marker(p, now_ms=NOW_MS), "")
            self.assertFalse(p.exists())

    def test_garbage_file_ignored_and_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _marker(tmp, "not json{{{")
            self.assertIsNone(ll._consume_restart_marker(p, now_ms=NOW_MS))
            self.assertFalse(p.exists())

    def test_missing_file_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "nope.json"
            self.assertIsNone(ll._consume_restart_marker(p, now_ms=NOW_MS))

    def test_future_timestamp_beyond_skew_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _marker(tmp, {"sessionID": "ses_future", "ts": NOW_MS + 120_000})
            self.assertIsNone(ll._consume_restart_marker(p, now_ms=NOW_MS))
            self.assertFalse(p.exists())


class ApplySessionTests(unittest.TestCase):
    def test_appends_session_flag(self):
        self.assertEqual(
            ll._apply_session(["--port", "1"], "ses_x1"),
            ["--port", "1", "--session", "ses_x1"],
        )

    def test_strips_existing_session_and_continue_forms(self):
        out = ll._apply_session(
            ["--session", "ses_old", "--continue", "-s", "ses_y", "--session=ses_z", "-c", "somedir"],
            "ses_new",
        )
        self.assertEqual(out, ["somedir", "--session", "ses_new"])

    def test_empty_session_means_continue(self):
        self.assertEqual(
            ll._apply_session(["--session", "ses_old"], ""),
            ["--continue"],
        )


class SuperviseTests(unittest.TestCase):
    def test_relaunches_once_with_session_and_returns_final_rc(self):
        calls: list[list[str]] = []
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "restart_request.json"

            def fake_run(args):
                calls.append(list(args))
                if len(calls) == 1:
                    marker.write_text(
                        json.dumps({"sessionID": "ses_loop1", "ts": NOW_MS}),
                        encoding="utf-8",
                    )
                    return 7
                return 0

            real_consume = ll._consume_restart_marker
            try:
                ll._consume_restart_marker = lambda path=None, now_ms=None, max_age_ms=30_000: (
                    real_consume(marker, now_ms=NOW_MS)
                )
                rc = ll._supervise(["somedir"], fake_run)
            finally:
                ll._consume_restart_marker = real_consume

        self.assertEqual(rc, 0)
        self.assertEqual(calls, [["somedir"], ["somedir", "--session", "ses_loop1"]])

    def test_no_marker_single_run_preserves_rc(self):
        calls: list[list[str]] = []

        def fake_run(args):
            calls.append(list(args))
            return 3

        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "restart_request.json"
            real_consume = ll._consume_restart_marker
            try:
                ll._consume_restart_marker = lambda path=None, now_ms=None, max_age_ms=30_000: (
                    real_consume(marker, now_ms=NOW_MS)
                )
                rc = ll._supervise(["somedir"], fake_run)
            finally:
                ll._consume_restart_marker = real_consume

        self.assertEqual(rc, 3)
        self.assertEqual(calls, [["somedir"]])


if __name__ == "__main__":
    unittest.main()
