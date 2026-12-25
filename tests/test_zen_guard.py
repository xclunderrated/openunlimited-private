"""Offline tests for zen_guard quota session parsing and auto-resume wiring."""

from __future__ import annotations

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

    def test_repeat_wall_after_auto_resume_is_not_suppressed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "opencode.log"
            log.write_text(
                "timestamp=x level=ERROR message=\"Free usage limit reached\" "
                "sessionID=ses_repeat\n",
                encoding="utf-8",
            )
            state = zg._default_state(0)
            # Legacy persisted state may still hold a future suppression window;
            # a genuine repeat wall after auto-resume must never be dropped.
            state["suppress_wall_until"] = 9_999_999_999.0
            with mock.patch.object(zg, "OPENCODE_LOG_FILE", log), \
                 mock.patch.object(zg, "_auto_resume_enabled", return_value=True):
                self.assertTrue(zg._read_new_log_bytes(state))
            self.assertEqual(state["pending_session"], "ses_repeat")

    def test_todays_free_messages_error_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "opencode.log"
            log.write_text(
                'timestamp=2026-12-21T08:35:00.000Z level=ERROR run=x message="stream error" '
                'providerID=opencode session.id=ses_abc123 error.error="AI_APICallError: '
                "You've used today's free messages. They reset at 2:00 AM\"\n",
                encoding="utf-8",
            )
            state = zg._default_state(0)
            with mock.patch.object(zg, "OPENCODE_LOG_FILE", log):
                self.assertTrue(zg._read_new_log_bytes(state))
            self.assertEqual(state["pending_session"], "ses_abc123")

    def test_permission_log_line_mentioning_free_limit_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "opencode.log"
            log.write_text(
                'timestamp=2026-12-21T08:33:56.632Z level=INFO run=x '
                'message=evaluated permission=bash pattern="grep -niE \\"free-limit|used today\\"" '
                "action.permission=* action.action=allow\n",
                encoding="utf-8",
            )
            state = zg._default_state(0)
            with mock.patch.object(zg, "OPENCODE_LOG_FILE", log):
                self.assertFalse(zg._read_new_log_bytes(state))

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

    def test_auto_deep_reset_runs_every_two_rotations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_file = root / "guard" / "state.json"
            log_file = root / "guard" / "guard.log"
            lane_dir = root / "lane"
            state = zg._default_state()
            state["blacklist"] = ["2606:4700:10::"]

            with mock.patch.object(zg, "GUARD_STATE_FILE", state_file), \
                 mock.patch.object(zg, "GUARD_LOG_FILE", log_file), \
                 mock.patch.object(zg, "LANE_DIR", lane_dir), \
                 mock.patch.object(
                     zg, "clear_transient_opencode_caches", return_value=["storage"]
                 ) as clear_caches, \
                 mock.patch.object(zg, "append_log") as append_log:
                self.assertFalse(zg._maybe_auto_deep_reset(state))
                self.assertEqual(state["hops_since_deep_reset"], 1)
                clear_caches.assert_not_called()

                self.assertTrue(zg._maybe_auto_deep_reset(state))
                clear_caches.assert_called_once_with()
                append_log.assert_called_once()
                self.assertEqual(state["hops_since_deep_reset"], 0)
                self.assertEqual(state["auto_deep_resets"], 1)
                self.assertEqual(state["blacklist"], ["2606:4700:10::"])
                self.assertEqual(
                    (lane_dir / "edge_override.txt").read_text(encoding="utf-8").strip(),
                    "auto",
                )
                saved = json.loads(state_file.read_text(encoding="utf-8"))
                self.assertEqual(saved["blacklist"], ["2606:4700:10::"])
                self.assertEqual(saved["hops_since_deep_reset"], 0)
                self.assertEqual(saved["auto_deep_resets"], 1)

    def test_rotate_queues_delayed_auto_resume_for_stopped_session(self) -> None:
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
             mock.patch.object(zg, "_clear_stored_limit_errors"), \
             mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg.time, "time", return_value=1000.0), \
             mock.patch.object(zg, "_dispatch_auto_resume") as dispatch:
            zg._rotate(state, None, "ses_quota")

        dispatch.assert_not_called()
        self.assertEqual(zg.AUTO_RESUME_DELAY_SECONDS, 10.0)
        self.assertEqual(state["resume_session"], "ses_quota")
        self.assertEqual(state["resume_due_at"], 1000.0 + 10.0)
        self.assertEqual(state["pending_session"], "")
        self.assertEqual(state["suppress_wall_until"], 0.0)
        self.assertEqual(state["hops"], 1)
        self.assertEqual(state["hops_since_deep_reset"], 1)

    def test_rotate_skips_auto_resume_queue_when_disabled(self) -> None:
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
             mock.patch.object(zg, "_clear_stored_limit_errors"), \
             mock.patch.object(zg, "_auto_resume_enabled", return_value=False), \
             mock.patch.object(zg.time, "time", return_value=1000.0), \
             mock.patch.object(zg, "_dispatch_auto_resume") as dispatch:
            zg._rotate(state, None, "ses_quota")

        dispatch.assert_not_called()
        self.assertEqual(state["resume_session"], "")
        self.assertEqual(state["resume_due_at"], 0.0)
        self.assertEqual(state["pending_session"], "")

    def test_due_auto_resume_waits_full_delay_then_dispatches_once(self) -> None:
        state = zg._default_state()
        state["resume_session"] = "ses_stopped"
        state["resume_due_at"] = 1000.0 + zg.AUTO_RESUME_DELAY_SECONDS
        with mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "_save_state") as save_state, \
             mock.patch.object(zg, "_dispatch_auto_resume") as dispatch:
            self.assertFalse(zg._dispatch_due_auto_resume(state, now=1009.0))
            dispatch.assert_not_called()
            save_state.assert_not_called()
            self.assertEqual(state["resume_session"], "ses_stopped")
            self.assertEqual(state["resume_due_at"], 1010.0)

            self.assertTrue(zg._dispatch_due_auto_resume(state, now=1010.0))
            dispatch.assert_called_once_with("ses_stopped", 1000.0)
            self.assertEqual(state["resume_session"], "")
            self.assertEqual(state["resume_due_at"], 0.0)
            self.assertEqual(state["suppress_wall_until"], 0.0)
            self.assertEqual(save_state.call_count, 1)

            self.assertFalse(zg._dispatch_due_auto_resume(state, now=2000.0))
            dispatch.assert_called_once_with("ses_stopped", 1000.0)

    def test_dispatch_auto_resume_passes_queue_time_and_skips_when_already_continued(self) -> None:
        calls = []
        fake_mod = types.ModuleType("auto_resume")

        def fake_resume(session_id: str = "", since: float = 0.0):
            calls.append((session_id, since))
            return True, "skipped auto-resume: session ses_x is already running"

        fake_mod.resume_active_session = fake_resume
        with mock.patch.dict(sys.modules, {"auto_resume": fake_mod}), \
             mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "append_log") as append_log, \
             mock.patch.object(zg.time, "sleep"):
            zg._dispatch_auto_resume("ses_x", 1000.0)

        self.assertEqual(calls, [("ses_x", 1000.0)])
        logged = " ".join(str(c.args[1]) for c in append_log.call_args_list if len(c.args) > 1)
        self.assertIn("skipped", logged)
        self.assertNotIn("Limit bypassed", logged)

    def test_due_auto_resume_discards_schedule_when_disabled(self) -> None:
        state = zg._default_state()
        state["resume_session"] = "ses_stopped"
        state["resume_due_at"] = 1010.0
        with mock.patch.object(zg, "_auto_resume_enabled", return_value=False), \
             mock.patch.object(zg, "_save_state") as save_state, \
             mock.patch.object(zg, "_dispatch_auto_resume") as dispatch:
            self.assertFalse(zg._dispatch_due_auto_resume(state, now=1010.0))
        dispatch.assert_not_called()
        save_state.assert_called_once()
        self.assertEqual(state["resume_session"], "")
        self.assertEqual(state["resume_due_at"], 0.0)

    def test_new_wall_keeps_earliest_resume_due(self) -> None:
        state = zg._default_state()
        with mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg.time, "time", return_value=1000.0):
            zg._queue_auto_resume(state, "ses_first")
        with mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg.time, "time", return_value=1005.0):
            zg._queue_auto_resume(state, "ses_second")
        self.assertEqual(state["resume_session"], "ses_second")
        # The new wall only queues ses_second for 1015; ses_first stays due 1010.
        self.assertEqual(state["resume_due_at"], 1010.0)
        self.assertEqual(
            state["resume_queued_at"],
            {"ses_first": 1000.0, "ses_second": 1005.0},
        )

    def test_per_session_resume_timers_dispatch_independently(self) -> None:
        state = zg._default_state()
        with mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg.time, "time", return_value=1000.0):
            zg._queue_auto_resume(state, "ses_first")
        with mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg.time, "time", return_value=1005.0):
            zg._queue_auto_resume(state, "ses_second")
        with mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "_save_state") as save_state, \
             mock.patch.object(zg, "_dispatch_auto_resume") as dispatch:
            self.assertTrue(zg._dispatch_due_auto_resume(state, now=1010.0))
            self.assertEqual(dispatch.call_args_list, [mock.call("ses_first", 1000.0)])
            self.assertEqual(state["resume_sessions"], ["ses_second"])
            self.assertEqual(state["resume_session"], "ses_second")
            self.assertEqual(state["resume_queued_at"], {"ses_second": 1005.0})
            self.assertEqual(state["resume_due_at"], 1015.0)
            save_state.assert_called_once()

            self.assertFalse(zg._dispatch_due_auto_resume(state, now=1014.0))
            dispatch.assert_called_once()
            self.assertTrue(zg._dispatch_due_auto_resume(state, now=1015.0))
            self.assertEqual(
                dispatch.call_args_list,
                [mock.call("ses_first", 1000.0), mock.call("ses_second", 1005.0)],
            )
            self.assertEqual(state["resume_sessions"], [])
            self.assertEqual(state["resume_session"], "")
            self.assertEqual(state["resume_queued_at"], {})
            self.assertEqual(state["resume_due_at"], 0.0)

    def test_stale_wall_during_rotation_queues_without_delaying_earlier_session(self) -> None:
        state = zg._default_state()
        state["last_hop_done_at"] = 1034.0
        state["resume_sessions"] = ["ses_d659"]
        state["resume_session"] = "ses_d659"
        state["resume_queued_at"] = {"ses_d659": 1034.0}
        state["resume_due_at"] = 1044.0
        state["pending_sessions"] = ["ses_d589"]
        state["pending_session"] = "ses_d589"
        events = [{"timestamp": 1028.654, "sessions": ["ses_d589"]}]
        with mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg.time, "time", return_value=1044.0):
            wall = zg._process_wall_events(state, events)

        self.assertFalse(wall)
        self.assertEqual(state["pending_sessions"], [])
        self.assertEqual(state["pending_session"], "")
        self.assertEqual(state["resume_sessions"], ["ses_d659", "ses_d589"])
        self.assertEqual(
            state["resume_queued_at"],
            {"ses_d659": 1034.0, "ses_d589": 1044.0},
        )
        self.assertEqual(state["resume_due_at"], 1044.0)

    def test_fresh_wall_after_completed_rotation_still_requests_rotation(self) -> None:
        state = zg._default_state()
        state["last_hop_done_at"] = 1034.0
        state["pending_sessions"] = ["ses_fresh"]
        state["pending_session"] = "ses_fresh"
        events = [{"timestamp": 1034.5, "sessions": ["ses_fresh"]}]
        with mock.patch.object(zg, "append_log"):
            wall = zg._process_wall_events(state, events)
        self.assertTrue(wall)
        self.assertEqual(state["pending_sessions"], ["ses_fresh"])
        self.assertEqual(state.get("resume_sessions"), [])

    def test_log_wall_event_preserves_line_timestamp_and_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "opencode.log"
            log.write_text(
                'timestamp=2026-12-24T09:50:28.654Z level=ERROR run=x '
                'message="Failed to drain Session" '
                'cause="AI.Error: Free usage limit reached" '
                'sessionID=ses_d589a85b7ffehrp4IFakVLnP6v\n',
                encoding="utf-8",
            )
            state = zg._default_state(0)
            with mock.patch.object(zg, "OPENCODE_LOG_FILE", log):
                events = zg._read_new_log_wall_events(state)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["sessions"], ["ses_d589a85b7ffehrp4IFakVLnP6v"])
        self.assertAlmostEqual(events[0]["timestamp"], 1798105828.654, places=3)
        self.assertEqual(state["pending_sessions"], ["ses_d589a85b7ffehrp4IFakVLnP6v"])

    def test_second_wall_keeps_prior_queued_sessions_and_dispatch_times(self) -> None:
        state = zg._default_state()
        with mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg.time, "time", return_value=1000.0):
            zg._queue_auto_resume(state, "ses_first")
        with mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg.time, "time", return_value=1005.0):
            zg._queue_auto_resume(state, "ses_second")

        self.assertEqual(state["resume_sessions"], ["ses_first", "ses_second"])
        self.assertEqual(
            state["resume_queued_at"],
            {"ses_first": 1000.0, "ses_second": 1005.0},
        )
        with mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "_save_state"), \
             mock.patch.object(zg, "_dispatch_auto_resume") as dispatch:
            self.assertTrue(zg._dispatch_due_auto_resume(state, now=1015.0))
        self.assertEqual(
            dispatch.call_args_list,
            [mock.call("ses_first", 1000.0), mock.call("ses_second", 1005.0)],
        )
        self.assertEqual(state["resume_queued_at"], {})

    def test_repeat_wall_for_queued_session_refreshes_its_queue_time(self) -> None:
        state = zg._default_state()
        with mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg.time, "time", return_value=1000.0):
            zg._queue_auto_resume(state, "ses_first")
        with mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg.time, "time", return_value=1030.0):
            zg._queue_auto_resume(state, "ses_first")
        self.assertEqual(state["resume_sessions"], ["ses_first"])
        self.assertEqual(state["resume_queued_at"], {"ses_first": 1030.0})

    def test_no_wall_suppression_when_auto_resume_is_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "opencode.log"
            log.write_text("", encoding="utf-8")
            state = zg._default_state(0)
            with mock.patch.object(zg, "OPENCODE_LOG_FILE", log), \
                 mock.patch.object(zg, "_auto_resume_enabled", return_value=False):
                self.assertEqual(zg._self_resume_suppress_until(), 0.0)
                state["suppress_wall_until"] = zg._self_resume_suppress_until()
                # A real wall right after a rotation must still be seen.
                log.write_text(
                    "level=ERROR cause=\"Free usage limit reached\"\n",
                    encoding="utf-8",
                )
                self.assertTrue(zg._read_new_log_bytes(state))

    def test_no_wall_suppression_even_when_auto_resume_is_enabled(self) -> None:
        with mock.patch.object(zg, "_auto_resume_enabled", return_value=True):
            self.assertEqual(zg._self_resume_suppress_until(), 0.0)

    def test_unexpected_rotation_error_keeps_wall_queued(self) -> None:
        state = zg._default_state()
        state["pending_session"] = "ses_quota"
        with mock.patch.object(zg, "_rotate", side_effect=RuntimeError("boom")), \
             mock.patch.object(zg, "_save_state") as save_state, \
             mock.patch.object(zg, "append_log") as append_log:
            zg._attempt_rotation(state, None, "ses_quota")

        self.assertTrue(state["pending_wall"])
        self.assertEqual(state["pending_session"], "ses_quota")
        self.assertEqual(state["wall_streak"], 1)
        self.assertGreater(state["cooldown_until"], int(zg.time.time()))
        save_state.assert_called_once()
        logged = " ".join(str(c.args[1]) for c in append_log.call_args_list if len(c.args) > 1)
        self.assertIn("boom", logged)

    def test_successful_rotation_reclears_stored_limit_errors(self) -> None:
        proxy_chain = types.ModuleType("proxy_chain")
        proxy_chain.get_egress_config = lambda: {"mode": "tor", "warp_scope": "isolated"}
        tor_manager = types.ModuleType("tor_manager")
        tor_manager.get_active_tor_target = lambda: True
        tor_manager.rotate_tor_circuit = lambda: (True, "new circuit")
        tor_manager.start_portable_tor = lambda: (True, "started")

        state = zg._default_state()
        with mock.patch.dict(
            sys.modules, {"proxy_chain": proxy_chain, "tor_manager": tor_manager}
        ), mock.patch.object(zg, "_save_state"), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg, "_maybe_auto_deep_reset"), \
             mock.patch.object(zg, "_dispatch_auto_resume"), \
             mock.patch.object(zg, "_auto_resume_enabled", return_value=False), \
             mock.patch.object(zg, "_clear_stored_limit_errors") as clear:
            zg._rotate(state, None, "")

        # Once before the hop (wall triggers cleanup) and once after it finishes.
        self.assertEqual(clear.call_count, 2)
        self.assertEqual(state["suppress_wall_until"], 0.0)

    def test_wall_chunk_records_all_stopped_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "opencode.log"
            log.write_text(
                'level=ERROR cause="Free usage limit reached" sessionID=ses_one\n'
                'level=ERROR cause="Free usage limit reached" sessionID=ses_two\n',
                encoding="utf-8",
            )
            state = zg._default_state(0)
            with mock.patch.object(zg, "OPENCODE_LOG_FILE", log):
                self.assertTrue(zg._read_new_log_bytes(state))
            self.assertEqual(state.get("pending_sessions"), ["ses_one", "ses_two"])
            self.assertEqual(state["pending_session"], "ses_two")

    def test_rotate_queues_auto_resume_for_all_stopped_sessions(self) -> None:
        proxy_chain = types.ModuleType("proxy_chain")
        proxy_chain.get_egress_config = lambda: {"mode": "tor", "warp_scope": "isolated"}
        tor_manager = types.ModuleType("tor_manager")
        tor_manager.get_active_tor_target = lambda: True
        tor_manager.rotate_tor_circuit = lambda: (True, "new circuit")
        tor_manager.start_portable_tor = lambda: (True, "started")

        state = zg._default_state()
        state["pending_session"] = "ses_two"
        state["pending_sessions"] = ["ses_one", "ses_two"]
        with mock.patch.dict(
            sys.modules, {"proxy_chain": proxy_chain, "tor_manager": tor_manager}
        ), mock.patch.object(zg, "_save_state"), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg, "_clear_stored_limit_errors"), \
             mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg.time, "time", return_value=1000.0):
            zg._rotate(state, None, "ses_two", ["ses_one", "ses_two"])

        self.assertEqual(state.get("resume_sessions"), ["ses_one", "ses_two"])
        self.assertEqual(state["resume_session"], "ses_two")
        self.assertEqual(state["resume_due_at"], 1010.0)
        self.assertEqual(state.get("pending_sessions"), [])

    def test_due_auto_resume_dispatches_all_queued_sessions(self) -> None:
        state = zg._default_state()
        state["resume_sessions"] = ["ses_one", "ses_two"]
        state["resume_session"] = "ses_two"
        state["resume_due_at"] = 1010.0
        with mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "_save_state") as save_state, \
             mock.patch.object(zg, "_dispatch_auto_resume") as dispatch:
            self.assertTrue(zg._dispatch_due_auto_resume(state, now=1010.0))

        self.assertEqual(
            dispatch.call_args_list,
            [mock.call("ses_one", 1000.0), mock.call("ses_two", 1000.0)],
        )
        self.assertEqual(state["resume_sessions"], [])
        self.assertEqual(state["resume_session"], "")
        self.assertEqual(state["resume_due_at"], 0.0)
        self.assertEqual(state["suppress_wall_until"], 0.0)
        save_state.assert_called_once()


    def test_main_dispatches_due_auto_resume_even_while_wall_is_pending(self) -> None:
        state = zg._default_state()
        state["pending_wall"] = True
        state["pending_sessions"] = ["ses_waiting"]
        state["cooldown_until"] = 2000.0

        class _StopLoop(BaseException):
            pass

        sleeps = 0

        def fake_sleep(_seconds: float) -> None:
            nonlocal sleeps
            sleeps += 1
            if sleeps >= 2:
                raise _StopLoop

        with mock.patch.object(zg, "ensure_dirs"), \
             mock.patch.object(zg, "acquire_mutex", return_value=object()), \
             mock.patch.object(zg, "find_warp_cli", return_value=None), \
             mock.patch.object(zg, "_load_state", return_value=state), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg, "_clear_stored_limit_errors"), \
             mock.patch.object(zg, "state_file_lock"), \
             mock.patch.object(zg, "_reload_shared_fields"), \
             mock.patch.object(zg, "_read_new_log_wall_events", return_value=[]), \
             mock.patch.object(zg, "_process_wall_events", return_value=True), \
             mock.patch.object(zg, "_save_state_locked"), \
             mock.patch.object(zg, "_dispatch_due_auto_resume") as dispatch, \
             mock.patch.object(zg.time, "sleep", side_effect=fake_sleep), \
             mock.patch.object(zg.time, "time", return_value=1000.0), \
             mock.patch.object(zg.time, "monotonic", return_value=0.0):
            with self.assertRaises(_StopLoop):
                zg.main()

        dispatch.assert_called_once_with(state, 1000.0)

    def test_periodic_hop_due_timing_and_fallback(self) -> None:
        state = zg._default_state()
        state["last_hop_done_at"] = 1000.0
        self.assertFalse(zg._periodic_hop_due(state, 2199.0, 0.0))
        self.assertTrue(zg._periodic_hop_due(state, 2200.0, 0.0))
        # Legacy state without last_hop_done_at falls back to last_hop.
        state["last_hop_done_at"] = 0.0
        state["last_hop"] = 1000
        self.assertFalse(zg._periodic_hop_due(state, 2199.0, 0.0))
        self.assertTrue(zg._periodic_hop_due(state, 2200.0, 0.0))
        # No hop ever recorded: due immediately.
        fresh = zg._default_state()
        self.assertTrue(zg._periodic_hop_due(fresh, 1000.0, 0.0))

    def test_periodic_hop_blocked_by_pending_wall_resume_or_cooldown(self) -> None:
        state = zg._default_state()
        state["last_hop_done_at"] = 1000.0
        state["pending_wall"] = True
        self.assertFalse(zg._periodic_hop_due(state, 2200.0, 0.0))
        state["pending_wall"] = False
        state["resume_due_at"] = 3000.0
        self.assertFalse(zg._periodic_hop_due(state, 2200.0, 0.0))
        state["resume_due_at"] = 0.0
        self.assertFalse(zg._periodic_hop_due(state, 2200.0, 2500.0))
        self.assertTrue(zg._periodic_hop_due(state, 2200.0, 2200.0))

    def test_maybe_periodic_hop_skips_when_any_session_active(self) -> None:
        state = zg._default_state()
        state["last_hop_done_at"] = 1000.0
        with mock.patch.object(zg, "_any_session_active", return_value=True), \
             mock.patch.object(zg, "_rotate") as rotate, \
             mock.patch.object(zg, "append_log") as append_log:
            self.assertFalse(zg._maybe_periodic_hop(state, None, 2200.0, 0.0))
        rotate.assert_not_called()
        append_log.assert_not_called()

    def test_maybe_periodic_hop_rotates_without_resume_on_success(self) -> None:
        state = zg._default_state()
        state["last_hop_done_at"] = 1000.0
        with mock.patch.object(zg, "_any_session_active", return_value=False), \
             mock.patch.object(zg, "_rotate") as rotate, \
             mock.patch.object(zg, "append_log"):
            self.assertTrue(zg._maybe_periodic_hop(state, None, 2200.0, 0.0))
        rotate.assert_called_once_with(state, None, "", [], queue_resume=False)

    def test_maybe_periodic_hop_failure_backs_off_without_pending_wall(self) -> None:
        state = zg._default_state()
        state["last_hop_done_at"] = 1000.0
        with mock.patch.object(zg, "_any_session_active", return_value=False), \
             mock.patch.object(zg, "_rotate", side_effect=RuntimeError("boom")), \
             mock.patch.object(zg, "_save_state"), \
             mock.patch.object(zg, "append_log"):
            self.assertTrue(zg._maybe_periodic_hop(state, None, 2200.0, 0.0))
        self.assertFalse(state["pending_wall"])
        self.assertGreater(float(state.get("cooldown_until", 0) or 0), 2200.0)

    def test_maybe_periodic_hop_internal_failure_clears_pending_wall(self) -> None:
        # _rotate failure branches do not raise: they call _mark_failed_attempt
        # (pending_wall=True). On the periodic path that flag must be cleared,
        # or the next polls would treat it as a queued wall and force a
        # phantom rotation + spurious "continue".
        state = zg._default_state()
        state["last_hop_done_at"] = 1000.0

        def fake_rotate(st, warp_bin, sid="", sids=None, queue_resume=True):
            zg._mark_failed_attempt(st, 2200.0)

        with mock.patch.object(zg, "_any_session_active", return_value=False), \
             mock.patch.object(zg, "_rotate", side_effect=fake_rotate), \
             mock.patch.object(zg, "_save_state"), \
             mock.patch.object(zg, "append_log"):
            self.assertTrue(zg._maybe_periodic_hop(state, None, 2200.0, 0.0))
        self.assertFalse(state["pending_wall"])
        self.assertGreater(float(state.get("cooldown_until", 0) or 0), 2200.0)

    def test_tor_rotate_queue_resume_false_queues_nothing_and_resets_clock(self) -> None:
        proxy_chain = types.ModuleType("proxy_chain")
        proxy_chain.get_egress_config = lambda: {"mode": "tor", "warp_scope": "isolated"}
        tor_manager = types.ModuleType("tor_manager")
        tor_manager.get_active_tor_target = lambda: True
        tor_manager.rotate_tor_circuit = lambda: (True, "new circuit")
        tor_manager.start_portable_tor = lambda: (True, "started")

        state = zg._default_state()
        with mock.patch.dict(
            sys.modules, {"proxy_chain": proxy_chain, "tor_manager": tor_manager}
        ), mock.patch.object(zg, "_save_state"), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg, "_clear_stored_limit_errors"), \
             mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "_queue_auto_resume") as queue_resume, \
             mock.patch.object(zg.time, "time", return_value=1000.0):
            zg._rotate(state, None, "", [], queue_resume=False)

        queue_resume.assert_not_called()
        self.assertEqual(state.get("resume_sessions"), [])
        self.assertEqual(state["resume_due_at"], 0.0)
        self.assertEqual(state["last_hop_done_at"], 1000.0)
        self.assertEqual(state["hops"], 1)

    def test_any_session_active_wrapper_fails_closed_on_import_error(self) -> None:
        broken = types.ModuleType("auto_resume")  # no has_active_sessions attr
        with mock.patch.dict(sys.modules, {"auto_resume": broken}):
            self.assertTrue(zg._any_session_active())
        fake = types.ModuleType("auto_resume")
        fake.has_active_sessions = lambda: False  # noqa: E731
        with mock.patch.dict(sys.modules, {"auto_resume": fake}):
            self.assertFalse(zg._any_session_active())
        fake.has_active_sessions = lambda: True  # noqa: E731
        with mock.patch.dict(sys.modules, {"auto_resume": fake}):
            self.assertTrue(zg._any_session_active())

    def test_custom_rotate_queue_resume_false_queues_nothing(self) -> None:
        proxy_chain = types.ModuleType("proxy_chain")
        proxy_chain.get_egress_config = lambda: {"mode": "custom", "warp_scope": "isolated"}
        proxy_chain.rotate_custom_proxy = lambda: (True, "next node")

        state = zg._default_state()
        with mock.patch.dict(sys.modules, {"proxy_chain": proxy_chain}), \
             mock.patch.object(zg, "_save_state"), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg, "_clear_stored_limit_errors"), \
             mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "_queue_auto_resume") as queue_resume, \
             mock.patch.object(zg.time, "time", return_value=1000.0):
            zg._rotate(state, None, "", [], queue_resume=False)

        queue_resume.assert_not_called()
        self.assertEqual(state.get("resume_sessions"), [])
        self.assertEqual(state["resume_due_at"], 0.0)
        self.assertEqual(state["last_hop_done_at"], 1000.0)
        self.assertEqual(state["hops"], 1)

    def test_warp_rotate_records_and_never_reuses_selected_prefix(self) -> None:
        proxy_chain = types.ModuleType("proxy_chain")
        proxy_chain.get_egress_config = lambda: {"mode": "warp", "warp_scope": "isolated"}

        state = zg._default_state()
        old_1 = "2a09:bac1:4180:10::3b6:d"
        selected_1 = "2a09:bac1:41a0:10::4a0:6"
        manual_hop = "2a09:bac5:4845:2c5a::46b:28"
        reused_from_guard = "2a09:bac1:41a0:10::46b:b"
        fresh = "2a09:bac5:4841:2541::3b6:6b"
        selected_prefix = zg.normalize_v6_64(selected_1)

        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict(sys.modules, {"proxy_chain": proxy_chain}), \
             mock.patch.object(zg, "_save_state"), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg, "_clear_stored_limit_errors"), \
             mock.patch.object(zg, "_maybe_auto_deep_reset"), \
             mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "_queue_auto_resume"), \
             mock.patch.object(zg, "find_warp_cli", return_value="/bin/true"), \
             mock.patch.object(zg, "warp_scope_ready", return_value=True), \
             mock.patch.object(zg, "get_egress_v6", side_effect=[old_1, manual_hop]), \
             mock.patch.object(
                 zg, "hop_once", side_effect=[selected_1, reused_from_guard, fresh]
             ) as hop_once, \
             mock.patch.object(zg, "keeper_pause_ctx", return_value=mock.MagicMock()), \
             mock.patch.dict(
                 sys.modules, {"ouc_common": sys.modules.get("ouc_common")}
             ), \
             mock.patch.object(zg.time, "time", return_value=1000.0):
            ouc = sys.modules.get("ouc_common")
            lane_patch = (
                mock.patch.object(ouc, "LANE_DIR", Path(tmp))
                if ouc is not None
                else mock.patch.object(zg, "_save_state")
            )
            with lane_patch:
                zg._rotate(state, "/bin/true", "", [], queue_resume=False)
                # The freshly selected /64 must be remembered immediately, not
                # only after it later becomes the observed old egress.
                self.assertIn(selected_prefix, state["blacklist"])

                # Simulate a manual hop changing egress behind the guard's back.
                # A candidate in the same /64 the guard just used must be
                # rejected and another registration attempted.
                zg._rotate(state, "/bin/true", "", [], queue_resume=False)

        self.assertEqual(hop_once.call_count, 3)
        for call in hop_once.call_args_list:
            self.assertEqual(call.kwargs.get("max_reg_tries"), 5)
        self.assertEqual(state["current"], fresh)
        self.assertEqual(state["hops"], 2)
        self.assertIn(selected_prefix, state["blacklist"])
        self.assertIn(zg.normalize_v6_64(fresh), state["blacklist"])

    def test_warp_rotate_queue_resume_false_queues_nothing(self) -> None:
        proxy_chain = types.ModuleType("proxy_chain")
        proxy_chain.get_egress_config = lambda: {"mode": "warp", "warp_scope": "isolated"}

        state = zg._default_state()
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict(sys.modules, {"proxy_chain": proxy_chain}), \
             mock.patch.object(zg, "_save_state"), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg, "_clear_stored_limit_errors"), \
             mock.patch.object(zg, "_maybe_auto_deep_reset"), \
             mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "_queue_auto_resume") as queue_resume, \
             mock.patch.object(zg, "find_warp_cli", return_value="/bin/true"), \
             mock.patch.object(zg, "warp_scope_ready", return_value=True), \
             mock.patch.object(zg, "get_egress_v6", return_value="2a09:bac5:4841::1:1"), \
             mock.patch.object(zg, "hop_once", return_value="2a09:bac5:4842::2:2"), \
             mock.patch.object(zg, "keeper_pause_ctx", return_value=mock.MagicMock()), \
             mock.patch.dict(
                 sys.modules, {"ouc_common": sys.modules.get("ouc_common")}
             ):
            ouc = sys.modules.get("ouc_common")
            lane_patch = (
                mock.patch.object(ouc, "LANE_DIR", Path(tmp))
                if ouc is not None
                else mock.patch.object(zg, "_save_state")
            )
            with lane_patch, mock.patch.object(zg.time, "time", return_value=1000.0):
                zg._rotate(state, "/bin/true", "", [], queue_resume=False)

        queue_resume.assert_not_called()
        self.assertEqual(state.get("resume_sessions"), [])
        self.assertEqual(state["resume_due_at"], 0.0)
        self.assertEqual(state["last_hop_done_at"], 1000.0)
        self.assertEqual(state["current"], "2a09:bac5:4842::2:2")
        self.assertEqual(state["hops"], 1)

    def test_main_wall_wins_over_periodic_hop(self) -> None:
        state = zg._default_state()
        state["last_hop_done_at"] = 0.0  # periodic would be due if wall were absent

        class _StopLoop(BaseException):
            pass

        sleeps = 0

        def fake_sleep(_seconds: float) -> None:
            nonlocal sleeps
            sleeps += 1
            if sleeps >= 2:
                raise _StopLoop

        with mock.patch.object(zg, "ensure_dirs"), \
             mock.patch.object(zg, "acquire_mutex", return_value=object()), \
             mock.patch.object(zg, "find_warp_cli", return_value=None), \
             mock.patch.object(zg, "_load_state", return_value=state), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg, "_clear_stored_limit_errors"), \
             mock.patch.object(zg, "_init_stream_incomplete_watermark"), \
             mock.patch.object(zg, "_save_state"), \
             mock.patch.object(zg, "state_file_lock"), \
             mock.patch.object(zg, "_reload_shared_fields"), \
             mock.patch.object(zg, "_read_new_log_wall_events", return_value=[]), \
             mock.patch.object(zg, "_process_wall_events", return_value=True), \
             mock.patch.object(zg, "_read_new_incomplete_stream_sessions", return_value=[]), \
             mock.patch.object(zg, "_save_state_locked"), \
             mock.patch.object(zg, "_dispatch_due_auto_resume"), \
             mock.patch.object(zg, "_maybe_periodic_hop", return_value=True) as periodic, \
             mock.patch.object(zg, "_attempt_rotation") as attempt, \
             mock.patch.object(zg.time, "sleep", side_effect=fake_sleep), \
             mock.patch.object(zg.time, "time", return_value=1000.0), \
             mock.patch.object(zg.time, "monotonic", return_value=0.0):
            with self.assertRaises(_StopLoop):
                zg.main()

        periodic.assert_not_called()
        attempt.assert_called_once_with(state, None, "", [])

    def test_main_periodic_hop_runs_when_no_wall(self) -> None:
        state = zg._default_state()

        class _StopLoop(BaseException):
            pass

        sleeps = 0

        def fake_sleep(_seconds: float) -> None:
            nonlocal sleeps
            sleeps += 1
            if sleeps >= 2:
                raise _StopLoop

        with mock.patch.object(zg, "ensure_dirs"), \
             mock.patch.object(zg, "acquire_mutex", return_value=object()), \
             mock.patch.object(zg, "find_warp_cli", return_value=None), \
             mock.patch.object(zg, "_load_state", return_value=state), \
             mock.patch.object(zg, "append_log"), \
             mock.patch.object(zg, "_clear_stored_limit_errors"), \
             mock.patch.object(zg, "_init_stream_incomplete_watermark"), \
             mock.patch.object(zg, "_save_state"), \
             mock.patch.object(zg, "state_file_lock"), \
             mock.patch.object(zg, "_reload_shared_fields"), \
             mock.patch.object(zg, "_read_new_log_wall_events", return_value=[]), \
             mock.patch.object(zg, "_process_wall_events", return_value=False), \
             mock.patch.object(zg, "_read_new_incomplete_stream_sessions", return_value=[]), \
             mock.patch.object(zg, "_save_state_locked"), \
             mock.patch.object(zg, "_dispatch_due_auto_resume"), \
             mock.patch.object(zg, "_maybe_periodic_hop", return_value=True) as periodic, \
             mock.patch.object(zg, "_attempt_rotation") as attempt, \
             mock.patch.object(zg.time, "sleep", side_effect=fake_sleep), \
             mock.patch.object(zg.time, "time", return_value=1000.0), \
             mock.patch.object(zg.time, "monotonic", return_value=0.0):
            with self.assertRaises(_StopLoop):
                zg.main()

        periodic.assert_called_once_with(state, None, 1000.0, 0.0)
        attempt.assert_not_called()

    def test_load_state_seeds_blacklist_from_guard_log_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_file = root / "state.json"
            log_file = root / "guard.log"
            state_file.write_text(
                json.dumps({"hops": 3, "blacklist": ["2a09:bac5:4847:2e6e::"]}),
                encoding="utf-8",
            )
            log_file.write_text(
                "12-25 12:27:01 rotated #125: "
                "2a09:bac5:4847:2e6e::4a0:5 -> 2a09:bac5:4843:2541::3b6:6b ✓\n"
                "12-25 13:44:21 wall detected — rotating WARP /64 "
                "(was: 2a09:bac1:41a0:10::3b6:60)\n"
                "12-25 13:46:07 rotated #129:  -> "
                "2a09:bac5:4847:2c5a::46b:51 ✓\n",
                encoding="utf-8",
            )
            with mock.patch.object(zg, "GUARD_STATE_FILE", state_file), \
                 mock.patch.object(zg, "GUARD_LOG_FILE", log_file), \
                 mock.patch.object(zg, "LANE_DIR", root / "lane"):
                state = zg._load_state()

            for prefix in (
                "2a09:bac5:4847:2e6e::",
                "2a09:bac5:4843:2541::",
                "2a09:bac1:41a0:10::",
                "2a09:bac5:4847:2c5a::",
            ):
                self.assertIn(prefix, state["blacklist"])
            saved = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertIn("2a09:bac5:4847:2c5a::", saved["blacklist"])

    def test_warp_rotate_refuses_reused_prefix_when_all_attempts_blacklisted(self) -> None:
        proxy_chain = types.ModuleType("proxy_chain")
        proxy_chain.get_egress_config = lambda: {"mode": "warp", "warp_scope": "isolated"}

        state = zg._default_state()
        old = "2a09:bac1:41a0:10::3b6:60"
        burnt_1 = "2a09:bac1:4180:10::46b:65"
        burnt_2 = "2a09:bac1:41c0:10::46b:72"
        state["current"] = old
        state["blacklist"] = [
            zg.normalize_v6_64(old),
            zg.normalize_v6_64(burnt_1),
            zg.normalize_v6_64(burnt_2),
        ]

        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict(sys.modules, {"proxy_chain": proxy_chain}), \
             mock.patch.object(zg, "_save_state"), \
             mock.patch.object(zg, "append_log") as append_log, \
             mock.patch.object(zg, "_clear_stored_limit_errors"), \
             mock.patch.object(zg, "_maybe_auto_deep_reset"), \
             mock.patch.object(zg, "_auto_resume_enabled", return_value=True), \
             mock.patch.object(zg, "_queue_auto_resume") as queue_resume, \
             mock.patch.object(zg, "find_warp_cli", return_value="/bin/true"), \
             mock.patch.object(zg, "warp_scope_ready", return_value=True), \
             mock.patch.object(zg, "get_egress_v6", return_value=old), \
             mock.patch.object(
                 zg,
                 "hop_once",
                 side_effect=[burnt_1, burnt_2] * zg.MAX_HOP_TRIES,
             ) as hop_once, \
             mock.patch.object(zg, "keeper_pause_ctx", return_value=mock.MagicMock()), \
             mock.patch.dict(
                 sys.modules, {"ouc_common": sys.modules.get("ouc_common")}
             ), \
             mock.patch.object(zg.time, "time", return_value=1000.0):
            ouc = sys.modules.get("ouc_common")
            lane_patch = (
                mock.patch.object(ouc, "LANE_DIR", Path(tmp))
                if ouc is not None
                else mock.patch.object(zg, "_save_state")
            )
            with lane_patch:
                zg._rotate(state, "/bin/true", "ses_quota", queue_resume=True)

        self.assertEqual(hop_once.call_count, zg.MAX_HOP_TRIES)
        queue_resume.assert_not_called()
        self.assertEqual(state.get("resume_sessions"), [])
        self.assertEqual(state["current"], old)
        self.assertEqual(state["hops"], 0)
        self.assertTrue(state["pending_wall"])
        self.assertEqual(state["cooldown_until"], 1075)
        logged = " ".join(str(c.args[1]) for c in append_log.call_args_list if len(c.args) > 1)
        self.assertIn("refusing to reuse a used IP", logged)


if __name__ == "__main__":
    unittest.main()
