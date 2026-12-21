"""Offline tests for the lane shim Ctrl+E restart marker + supervisor loop."""

from __future__ import annotations

import json
import os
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

    def test_foreign_presser_pid_ignored_and_kept_for_supervisor(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _marker(
                tmp,
                {"sessionID": "ses_foreign1", "ts": NOW_MS - 1000, "presserPid": 424242},
            )
            self.assertIsNone(
                ll._consume_restart_marker(p, now_ms=NOW_MS, own_pid=777)
            )
            self.assertTrue(p.exists())

    def test_own_presser_pid_consumed_by_supervisor(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _marker(
                tmp,
                {"sessionID": "ses_ownpid12", "ts": NOW_MS - 1000, "presserPid": 777},
            )
            self.assertEqual(
                ll._consume_restart_marker(p, now_ms=NOW_MS, own_pid=777),
                "ses_ownpid12",
            )
            self.assertFalse(p.exists())

    def test_no_presser_pid_still_consumed_by_supervisor(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _marker(tmp, {"sessionID": "ses_nopid123", "ts": NOW_MS - 1000})
            self.assertEqual(
                ll._consume_restart_marker(p, now_ms=NOW_MS, own_pid=777),
                "ses_nopid123",
            )
            self.assertFalse(p.exists())

    def test_startup_consume_applies_foreign_presser_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _marker(
                tmp,
                {"sessionID": "ses_startup1", "ts": NOW_MS - 1000, "presserPid": 424242},
            )
            self.assertEqual(ll._consume_restart_marker(p, now_ms=NOW_MS), "ses_startup1")
            self.assertFalse(p.exists())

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
                ll._consume_restart_marker = lambda path=None, now_ms=None, max_age_ms=30_000, own_pid=None: (
                    real_consume(marker, now_ms=NOW_MS, own_pid=own_pid)
                )
                rc = ll._supervise(["somedir"], fake_run, wait_fn=lambda: True)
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
                ll._consume_restart_marker = lambda path=None, now_ms=None, max_age_ms=30_000, own_pid=None: (
                    real_consume(marker, now_ms=NOW_MS, own_pid=own_pid)
                )
                rc = ll._supervise(["somedir"], fake_run, wait_fn=lambda: True)
            finally:
                ll._consume_restart_marker = real_consume

        self.assertEqual(rc, 3)
        self.assertEqual(calls, [["somedir"]])

    def test_foreign_marker_does_not_relaunch_this_supervisor(self):
        calls: list[list[str]] = []
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "restart_request.json"

            def fake_run(args):
                calls.append(list(args))
                marker.write_text(
                    json.dumps(
                        {
                            "sessionID": "ses_otherwin1",
                            "ts": NOW_MS,
                            "presserPid": os.getpid() + 999999,
                        }
                    ),
                    encoding="utf-8",
                )
                return 5

            real_consume = ll._consume_restart_marker
            try:
                ll._consume_restart_marker = lambda path=None, now_ms=None, max_age_ms=30_000, own_pid=None: (
                    real_consume(marker, now_ms=NOW_MS, own_pid=own_pid)
                )
                rc = ll._supervise(["somedir"], fake_run, wait_fn=lambda: True)
                kept = marker.exists()
            finally:
                ll._consume_restart_marker = real_consume

        self.assertEqual(rc, 5)
        self.assertEqual(calls, [["somedir"]])
        self.assertTrue(kept)


class WaitForFreshEgressTests(unittest.TestCase):
    def test_polls_until_ready(self):
        calls = {"n": 0}

        def check():
            calls["n"] += 1
            return calls["n"] >= 3

        self.assertTrue(
            ll._wait_for_fresh_egress(check=check, timeout_s=5.0, interval_s=0.01)
        )
        self.assertEqual(calls["n"], 3)

    def test_timeout_returns_false(self):
        self.assertFalse(
            ll._wait_for_fresh_egress(
                check=lambda: False, timeout_s=0.2, interval_s=0.05
            )
        )

    def test_supervise_waits_before_relaunch(self):
        events: list[str] = []
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "restart_request.json"

            def fake_run(args):
                events.append("run")
                if events.count("run") == 1:
                    marker.write_text(
                        json.dumps({"sessionID": "ses_wait123", "ts": NOW_MS}),
                        encoding="utf-8",
                    )
                    return 7
                return 0

            real_consume = ll._consume_restart_marker
            try:
                ll._consume_restart_marker = lambda path=None, now_ms=None, max_age_ms=30_000, own_pid=None: (
                    real_consume(marker, now_ms=NOW_MS, own_pid=own_pid)
                )
                rc = ll._supervise(
                    ["somedir"],
                    fake_run,
                    wait_fn=lambda: events.append("wait") or True,
                )
            finally:
                ll._consume_restart_marker = real_consume

        self.assertEqual(rc, 0)
        self.assertEqual(events, ["run", "wait", "run"])


if __name__ == "__main__":
    unittest.main()
