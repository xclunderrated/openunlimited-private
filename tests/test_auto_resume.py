"""Offline tests for focus-independent auto-resume and /goal resumption."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import auto_resume as ar  # noqa: E402


@contextlib.contextmanager
def _fake_mutex_lock(name, timeout=0.0):
    yield True


class AutoResumeTests(unittest.TestCase):
    def test_goal_storage_key_matches_opencode_plugin_storage(self) -> None:
        self.assertEqual(
            ar._goal_storage_key("ses_abc"),
            "plugin:006f00700065006e0063006f00640065002e0067006f0061006c"
            ":session:ses_abc",
        )

    def test_failed_paused_goal_should_resume(self) -> None:
        self.assertTrue(
            ar._goal_should_auto_resume(
                {"status": "paused", "reason": "The session failed: Free usage limit reached."}
            )
        )
        self.assertTrue(
            ar._goal_should_auto_resume(
                {"status": "paused", "reason": "The server restarted while the goal was active"}
            )
        )
        self.assertTrue(
            ar._goal_should_auto_resume(
                {"status": "paused", "reason": "The goal stopped after an error"}
            )
        )

    def test_user_paused_and_active_goals_are_not_forced(self) -> None:
        self.assertFalse(
            ar._goal_should_auto_resume({"status": "paused", "reason": "Stopped by the user"})
        )
        self.assertFalse(
            ar._goal_should_auto_resume({"status": "paused", "reason": "Paused by the user"})
        )
        self.assertFalse(
            ar._goal_should_auto_resume(
                {"status": "paused", "reason": "User asked to stop because of an error in the plan"}
            )
        )
        self.assertFalse(
            ar._goal_should_auto_resume(
                {"status": "paused", "reason": "Reached the limit of 50 rounds"}
            )
        )
        self.assertFalse(ar._goal_should_auto_resume({"status": "active"}))
        self.assertFalse(ar._goal_should_auto_resume({"status": "complete"}))

    def test_get_goal_state_reads_plugin_kv_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "opencode.db"
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT)")
            goal = {"id": "g1", "status": "paused", "reason": "The session failed: quota"}
            conn.execute(
                "INSERT INTO kv (key, value) VALUES (?, ?)",
                (ar._goal_storage_key("ses_test"), json.dumps(goal)),
            )
            conn.commit()
            conn.close()
            with mock.patch.object(ar, "_opencode_db_path", return_value=db):
                self.assertEqual(ar.get_goal_state("ses_test"), goal)
                self.assertIsNone(ar.get_goal_state("ses_missing"))

    def test_resume_uses_local_service_api_and_resumes_paused_goal(self) -> None:
        calls = []

        def fake_api_request(service, method, path, payload=None, timeout=5.0):
            calls.append((method, path, payload))
            return 204, None, ""

        service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}
        with mock.patch.object(ar, "discover_opencode_service", return_value=service), \
             mock.patch.object(ar, "is_auto_resume_enabled", return_value=True), \
             mock.patch.object(ar, "get_latest_session_via_api", return_value=(
                 "ses_target", "C:/work", "Target"
             )), \
             mock.patch.object(ar, "get_latest_session_info", return_value=None), \
             mock.patch.object(ar, "get_goal_state", return_value={
                 "id": "g1",
                 "status": "paused",
                 "reason": "The session failed: Free usage limit reached.",
             }), \
             mock.patch.object(ar, "list_goal_states", return_value=[]), \
             mock.patch.object(ar, "_api_request", side_effect=fake_api_request), \
             mock.patch.object(ar, "_get_or_create_message_id", return_value="msg_testid"), \
             mock.patch.object(ar, "_clear_pending_message"), \
             mock.patch.object(ar, "_recently_dispatched", return_value=0.0), \
             mock.patch.object(ar, "_record_dispatch") as record, \
             mock.patch.object(ar, "named_mutex_lock", side_effect=_fake_mutex_lock), \
             mock.patch.object(ar, "send_continue_keystroke") as keystroke:
            ok, msg = ar.resume_active_session()

        self.assertTrue(ok)
        self.assertIn("sent API 'continue'", msg)
        self.assertIn("resumed /goal", msg)
        self.assertTrue(any("/prompt" in path for _, path, _ in calls))
        self.assertTrue(any("/command" in path for _, path, _ in calls))
        prompt_payload = next(
            payload for _, path, payload in calls if "/prompt" in path
        )
        self.assertEqual(prompt_payload["text"], "continue")
        self.assertTrue(prompt_payload["id"].startswith("msg_"))
        self.assertTrue(prompt_payload["resume"])
        command_payload = next(
            payload for _, path, payload in calls if "/command" in path
        )
        self.assertEqual(command_payload["name"], "goal")
        self.assertEqual(command_payload["text"], "resume")
        record.assert_called_once_with("api", "ses_target")
        keystroke.assert_not_called()

    def test_prompt_success_clears_pending_message(self) -> None:
        service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}
        with mock.patch.object(ar, "_get_or_create_message_id", return_value="msg_abc"), \
             mock.patch.object(ar, "_api_request", return_value=(
                 200, {"data": {"id": "msg_abc"}}, ""
             )), \
             mock.patch.object(ar, "_clear_pending_message") as clear:
            outcome, msg = ar._prompt_session_via_api(service, "ses_target")

        self.assertEqual(outcome, "ok")
        self.assertIn("sent API 'continue'", msg)
        clear.assert_called_once_with("msg_abc")

    def test_goal_command_no_paused_goal_checks_current_state(self) -> None:
        service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}
        body = {
            "_tag": "CommandExecutionError",
            "command": "goal",
            "message": "No paused goal to resume.",
        }
        with mock.patch.object(ar, "_api_request", return_value=(500, body, body["message"])), \
             mock.patch.object(ar, "get_goal_state", return_value={"status": "active"}):
            ok, msg = ar.resume_goal_via_api(service, "ses_target")
        self.assertTrue(ok)
        self.assertIn("already active", msg)

        with mock.patch.object(ar, "_api_request", return_value=(500, body, body["message"])), \
             mock.patch.object(ar, "get_goal_state", return_value={"status": "paused"}):
            ok, msg = ar.resume_goal_via_api(service, "ses_target")
        self.assertFalse(ok)
        self.assertIn("not paused", msg)

    def test_goal_command_retries_other_500_responses(self) -> None:
        service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}
        responses = [
            (500, {"message": "temporary failure"}, "temporary failure"),
            (204, None, ""),
        ]
        with mock.patch.object(ar, "_api_request", side_effect=responses) as req, \
             mock.patch.object(ar.time, "monotonic", side_effect=[0.0, 1.0]), \
             mock.patch.object(ar.time, "sleep"):
            ok, msg = ar.resume_goal_via_api(service, "ses_target")

        self.assertTrue(ok)
        self.assertEqual(req.call_count, 2)
        self.assertIn("resumed /goal", msg)

    def test_list_goal_states_finds_every_session_goal_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "opencode.db"
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT)")
            rows = [
                (ar._goal_storage_key("ses_one"), {"id": "g1", "status": "paused", "reason": "The session failed: quota"}),
                (ar._goal_storage_key("ses_two"), {"id": "g2", "status": "active"}),
                ("plugin:deadbeef:session:ses_other", {"id": "g3", "status": "paused"}),
                (ar._goal_storage_key("ses_bad"), "not json"),
            ]
            conn.executemany(
                "INSERT INTO kv (key, value) VALUES (?, ?)",
                [(key, json.dumps(value) if not isinstance(value, str) else value) for key, value in rows],
            )
            conn.commit()
            conn.close()
            with mock.patch.object(ar, "_opencode_db_path", return_value=db):
                goals = ar.list_goal_states()
        self.assertEqual(
            goals,
            [
                ("ses_one", {"id": "g1", "status": "paused", "reason": "The session failed: quota"}),
                ("ses_two", {"id": "g2", "status": "active"}),
            ],
        )

    def test_resume_all_paused_goals_resumes_every_safe_goal_and_skips_others(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "opencode.db"
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT)")
            rows = [
                ("ses_one", {"status": "paused", "reason": "The session failed: Free usage limit reached."}),
                ("ses_two", {"status": "paused", "reason": "The server restarted while the goal was active"}),
                ("ses_three", {"status": "paused", "reason": "Stopped by the user"}),
                ("ses_four", {"status": "paused", "reason": "Paused by the user"}),
                ("ses_five", {"status": "paused", "reason": "The goal stopped after an error"}),
                ("ses_six", {"status": "active"}),
                ("ses_seven", {"status": "complete"}),
                ("ses_eight", {"status": "paused", "reason": "Reached the limit of 50 rounds"}),
            ]
            conn.executemany(
                "INSERT INTO kv (key, value) VALUES (?, ?)",
                [(ar._goal_storage_key(sid), json.dumps(goal)) for sid, goal in rows],
            )
            conn.commit()
            conn.close()
            resumed = []

            def fake_resume(service, sid):
                resumed.append(sid)
                return True, f"resumed /goal for session {sid[:8]}..."

            service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}
            with mock.patch.object(ar, "_opencode_db_path", return_value=db), \
                 mock.patch.object(ar, "resume_goal_via_api", side_effect=fake_resume):
                note = ar.resume_all_paused_goals(service)

        self.assertEqual(set(resumed), {"ses_one", "ses_two", "ses_five"})
        self.assertEqual(len(resumed), 3)
        self.assertIn("resumed /goal", note)
        self.assertNotIn("ses_three", note)
        self.assertNotIn("ses_eight", note)

    def test_resume_active_session_resumes_paused_goals_from_other_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "opencode.db"
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT)")
            goal = {"id": "g_other", "status": "paused", "reason": "The session failed: quota"}
            conn.execute(
                "INSERT INTO kv (key, value) VALUES (?, ?)",
                (ar._goal_storage_key("ses_other"), json.dumps(goal)),
            )
            conn.commit()
            conn.close()
            calls = []

            def fake_api_request(service, method, path, payload=None, timeout=5.0):
                calls.append((method, path, payload))
                return 204, None, ""

            service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}
            with mock.patch.object(ar, "_opencode_db_path", return_value=db), \
                 mock.patch.object(ar, "discover_opencode_service", return_value=service), \
                 mock.patch.object(ar, "is_auto_resume_enabled", return_value=True), \
                 mock.patch.object(ar, "get_latest_session_via_api", return_value=(
                     "ses_target", "/tmp", "Target"
                 )), \
                 mock.patch.object(ar, "get_latest_session_info", return_value=None), \
                 mock.patch.object(ar, "_api_request", side_effect=fake_api_request), \
                 mock.patch.object(ar, "_get_or_create_message_id", return_value="msg_testid"), \
                 mock.patch.object(ar, "_clear_pending_message"), \
                 mock.patch.object(ar, "_recently_dispatched", return_value=0.0), \
                 mock.patch.object(ar, "_record_dispatch") as record, \
                 mock.patch.object(ar, "named_mutex_lock", side_effect=_fake_mutex_lock):
                ok, msg = ar.resume_active_session("ses_target")

        self.assertTrue(ok)
        self.assertIn("resumed /goal", msg)
        goal_calls = [
            (path, payload) for _, path, payload in calls
            if "/api/session/ses_other/command" in path
        ]
        self.assertEqual(len(goal_calls), 1)
        self.assertEqual(goal_calls[0][1], {"name": "goal", "text": "resume", "delivery": "steer"})
        record.assert_called_once_with("api", "ses_target")

    def test_keystroke_fallback_also_resumes_paused_goals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "opencode.db"
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT)")
            goal = {"id": "g1", "status": "paused", "reason": "The session failed: quota"}
            conn.execute(
                "INSERT INTO kv (key, value) VALUES (?, ?)",
                (ar._goal_storage_key("ses_target"), json.dumps(goal)),
            )
            conn.commit()
            conn.close()
            calls = []

            def fake_api_request(service, method, path, payload=None, timeout=5.0):
                calls.append((method, path, payload))
                return 204, None, ""

            service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}
            with mock.patch.object(ar, "_opencode_db_path", return_value=db), \
                 mock.patch.object(ar, "discover_opencode_service", return_value=service), \
                 mock.patch.object(ar, "is_auto_resume_enabled", return_value=True), \
                 mock.patch.object(ar, "get_latest_session_via_api", return_value=(
                     "ses_target", "/tmp", "Target"
                 )), \
                 mock.patch.object(ar, "get_latest_session_info", return_value=None), \
                 mock.patch.object(ar, "_prompt_session_via_api", return_value=(
                     "permanent", "OpenCode API rejected 'continue'"
                 )), \
                 mock.patch.object(ar, "_api_request", side_effect=fake_api_request), \
                 mock.patch.object(ar, "send_continue_keystroke", return_value=True), \
                 mock.patch.object(ar, "_recently_dispatched", return_value=0.0), \
                 mock.patch.object(ar, "_record_dispatch") as record, \
                 mock.patch.object(ar, "named_mutex_lock", side_effect=_fake_mutex_lock):
                ok, msg = ar.resume_active_session("ses_target")

        self.assertTrue(ok)
        self.assertIn("keystroke", msg)
        self.assertIn("resumed /goal", msg)
        self.assertTrue(any("/api/session/ses_target/command" in path for _, path, _ in calls))
        record.assert_called_once_with("keystroke", "ses_target")

    def test_cli_fallback_also_resumes_paused_goals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "opencode.db"
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT)")
            goal = {"id": "g1", "status": "paused", "reason": "The session failed: quota"}
            conn.execute(
                "INSERT INTO kv (key, value) VALUES (?, ?)",
                (ar._goal_storage_key("ses_target"), json.dumps(goal)),
            )
            conn.commit()
            conn.close()
            calls = []

            def fake_api_request(service, method, path, payload=None, timeout=5.0):
                calls.append((method, path, payload))
                return 204, None, ""

            class FakeProc:
                pid = 4321

            service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}
            with mock.patch.object(ar, "_opencode_db_path", return_value=db), \
                 mock.patch.object(ar, "discover_opencode_service", return_value=service), \
                 mock.patch.object(ar, "is_auto_resume_enabled", return_value=True), \
                 mock.patch.object(ar, "get_latest_session_via_api", return_value=(
                     "ses_target", "/tmp", "Target"
                 )), \
                 mock.patch.object(ar, "get_latest_session_info", return_value=None), \
                 mock.patch.object(ar, "_prompt_session_via_api", return_value=(
                     "unreachable", "OpenCode API error"
                 )), \
                 mock.patch.object(ar, "_api_request", side_effect=fake_api_request), \
                 mock.patch.object(ar, "send_continue_keystroke", return_value=False), \
                 mock.patch.object(ar, "find_opencode_cli", return_value="/usr/bin/opencode"), \
                 mock.patch.object(ar, "_find_running_resume", return_value=None), \
                 mock.patch.object(ar.subprocess, "Popen", return_value=FakeProc()) as popen, \
                 mock.patch.object(ar, "_recently_dispatched", return_value=0.0), \
                 mock.patch.object(ar, "_record_dispatch") as record, \
                 mock.patch.object(ar, "named_mutex_lock", side_effect=_fake_mutex_lock):
                ok, msg = ar.resume_active_session("ses_target")

        self.assertTrue(ok)
        self.assertIn("dispatched proxied CLI resume", msg)
        self.assertIn("resumed /goal", msg)
        popen.assert_called_once()
        self.assertTrue(any("/api/session/ses_target/command" in path for _, path, _ in calls))
        record.assert_called_once_with("cli", "ses_target", 4321)

    def test_discover_service_prefers_credentials_from_same_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            config = Path(tmp) / "config.json"
            state.write_text(
                json.dumps({"url": "http://127.0.0.1:28894", "password": "statepw", "pid": 12}),
                encoding="utf-8",
            )
            config.write_text(
                json.dumps({"password": "configpw", "env": {}}),
                encoding="utf-8",
            )
            with mock.patch.object(ar, "_opencode_service_files", return_value=[state, config]):
                service = ar.discover_opencode_service()

        self.assertIsNotNone(service)
        self.assertEqual(service["url"], "http://127.0.0.1:28894")
        self.assertEqual(service["password"], "statepw")
        self.assertEqual(service["pid"], 12)

    def test_preferred_session_id_is_tried_first(self) -> None:
        paths = []

        def fake_api_request(service, method, path, payload=None, timeout=5.0):
            paths.append(path)
            if "ses_preferred" in path:
                return 404, {"message": "SessionNotFoundError"}, "SessionNotFoundError"
            return 204, None, ""

        service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}
        with mock.patch.object(ar, "discover_opencode_service", return_value=service), \
             mock.patch.object(ar, "is_auto_resume_enabled", return_value=True), \
             mock.patch.object(ar, "get_latest_session_via_api", return_value=(
                 "ses_latest", "C:/work", "Latest"
             )), \
             mock.patch.object(ar, "get_latest_session_info", return_value=None), \
             mock.patch.object(ar, "get_goal_state", return_value=None), \
             mock.patch.object(ar, "list_goal_states", return_value=[]), \
             mock.patch.object(ar, "_api_request", side_effect=fake_api_request), \
             mock.patch.object(ar, "_get_or_create_message_id", return_value="msg_testid"), \
             mock.patch.object(ar, "_clear_pending_message"), \
             mock.patch.object(ar, "_recently_dispatched", return_value=0.0), \
             mock.patch.object(ar, "_record_dispatch") as record, \
             mock.patch.object(ar, "named_mutex_lock", side_effect=_fake_mutex_lock):
            ok, msg = ar.resume_active_session("ses_preferred")

        self.assertTrue(ok)
        self.assertIn("/api/session/ses_preferred/prompt", paths[0])
        self.assertTrue(any("/api/session/ses_latest/prompt" in p for p in paths))
        record.assert_called_once_with("api", "ses_latest")

    def test_manual_continue_after_queue_skips_duplicate_api_prompt(self) -> None:
        calls = []

        def fake_api_request(service, method, path, payload=None, timeout=5.0):
            calls.append((method, path, payload))
            if path == "/api/session/active":
                return 200, {"data": {}}, ""
            if path.endswith("/message"):
                return 200, {
                    "data": [
                        {
                            "id": "msg_user_continue",
                            "type": "user",
                            "time": {"created": 1798099056635},
                        }
                    ]
                }, ""
            if path.endswith("/prompt"):
                return 204, None, ""
            return 200, {"data": []}, ""

        service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}
        with mock.patch.object(ar, "discover_opencode_service", return_value=service), \
             mock.patch.object(ar, "is_auto_resume_enabled", return_value=True), \
             mock.patch.object(ar, "get_latest_session_via_api", return_value=(
                 "ses_target", "/tmp", "Target"
             )), \
             mock.patch.object(ar, "get_latest_session_info", return_value=None), \
             mock.patch.object(ar, "get_goal_state", return_value=None), \
             mock.patch.object(ar, "list_goal_states", return_value=[]), \
             mock.patch.object(ar, "_api_request", side_effect=fake_api_request), \
             mock.patch.object(ar, "_get_or_create_message_id", return_value="msg_testid"), \
             mock.patch.object(ar, "_clear_pending_message"), \
             mock.patch.object(ar, "_recently_dispatched", return_value=0.0), \
             mock.patch.object(ar, "_record_dispatch") as record, \
             mock.patch.object(ar, "named_mutex_lock", side_effect=_fake_mutex_lock), \
             mock.patch.object(ar, "send_continue_keystroke") as keystroke:
            ok, msg = ar.resume_active_session("ses_target", since=1798098984.0)

        self.assertTrue(ok)
        self.assertIn("skipped", msg)
        self.assertFalse(any(path.endswith("/prompt") for _, path, _ in calls))
        record.assert_not_called()
        keystroke.assert_not_called()

    def test_running_session_after_queue_skips_duplicate_api_prompt(self) -> None:
        calls = []

        def fake_api_request(service, method, path, payload=None, timeout=5.0):
            calls.append((method, path, payload))
            if path == "/api/session/active":
                return 200, {"data": {"ses_target": {"type": "running"}}}, ""
            if path.endswith("/message"):
                return 200, {"data": []}, ""
            return 204, None, ""

        service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}
        with mock.patch.object(ar, "discover_opencode_service", return_value=service), \
             mock.patch.object(ar, "is_auto_resume_enabled", return_value=True), \
             mock.patch.object(ar, "get_latest_session_via_api", return_value=(
                 "ses_target", "/tmp", "Target"
             )), \
             mock.patch.object(ar, "get_latest_session_info", return_value=None), \
             mock.patch.object(ar, "get_goal_state", return_value=None), \
             mock.patch.object(ar, "list_goal_states", return_value=[]), \
             mock.patch.object(ar, "_api_request", side_effect=fake_api_request), \
             mock.patch.object(ar, "_get_or_create_message_id", return_value="msg_testid"), \
             mock.patch.object(ar, "_clear_pending_message"), \
             mock.patch.object(ar, "_recently_dispatched", return_value=0.0), \
             mock.patch.object(ar, "_record_dispatch") as record, \
             mock.patch.object(ar, "named_mutex_lock", side_effect=_fake_mutex_lock), \
             mock.patch.object(ar, "send_continue_keystroke") as keystroke:
            ok, msg = ar.resume_active_session("ses_target", since=1798098984.0)

        self.assertTrue(ok)
        self.assertIn("skipped", msg)
        self.assertFalse(any(path.endswith("/prompt") for _, path, _ in calls))
        record.assert_not_called()
        keystroke.assert_not_called()

    def test_no_activity_after_queue_still_dispatches_continue(self) -> None:
        calls = []

        def fake_api_request(service, method, path, payload=None, timeout=5.0):
            calls.append((method, path, payload))
            if path == "/api/session/active":
                return 200, {"data": {}}, ""
            if path.endswith("/message"):
                return 200, {
                    "data": [
                        {
                            "id": "msg_old",
                            "type": "user",
                            "time": {"created": 1798000000000},
                        }
                    ]
                }, ""
            if path.endswith("/prompt"):
                return 204, None, ""
            return 200, {"data": []}, ""

        service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}
        with mock.patch.object(ar, "discover_opencode_service", return_value=service), \
             mock.patch.object(ar, "is_auto_resume_enabled", return_value=True), \
             mock.patch.object(ar, "get_latest_session_via_api", return_value=(
                 "ses_target", "/tmp", "Target"
             )), \
             mock.patch.object(ar, "get_latest_session_info", return_value=None), \
             mock.patch.object(ar, "get_goal_state", return_value=None), \
             mock.patch.object(ar, "list_goal_states", return_value=[]), \
             mock.patch.object(ar, "_api_request", side_effect=fake_api_request), \
             mock.patch.object(ar, "_get_or_create_message_id", return_value="msg_testid"), \
             mock.patch.object(ar, "_clear_pending_message"), \
             mock.patch.object(ar, "_recently_dispatched", return_value=0.0), \
             mock.patch.object(ar, "_record_dispatch") as record, \
             mock.patch.object(ar, "named_mutex_lock", side_effect=_fake_mutex_lock), \
             mock.patch.object(ar, "send_continue_keystroke") as keystroke:
            ok, msg = ar.resume_active_session("ses_target", since=1798098984.0)

        self.assertTrue(ok)
        self.assertIn("sent API 'continue'", msg)
        prompt_calls = [path for _, path, _ in calls if path.endswith("/prompt")]
        self.assertEqual(prompt_calls, ["/api/session/ses_target/prompt"])
        record.assert_called_once_with("api", "ses_target")
        keystroke.assert_not_called()

    def test_since_ignores_non_user_messages_after_queue(self) -> None:
        service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}

        def fake_api_request(svc, method, path, payload=None, timeout=5.0):
            if path == "/api/session/active":
                return 200, {"data": {}}, ""
            if path.endswith("/message"):
                return 200, {
                    "data": [
                        {
                            "id": "msg_assistant",
                            "type": "assistant",
                            "time": {"created": 1798099056635},
                        },
                        {
                            "id": "msg_idle",
                            "type": "idle",
                            "time": {"created": 1798099057635},
                        },
                    ]
                }, ""
            return 200, {"data": []}, ""

        with mock.patch.object(ar, "_api_request", side_effect=fake_api_request):
            self.assertEqual(
                ar._session_activity_since(service, "ses_target", 1798098984.0),
                "",
            )
            fake_api_request_data = {
                "data": [
                    {
                        "id": "msg_user",
                        "type": "user",
                        "time": {"created": 1798099056635},
                    }
                ]
            }

            def fake_user_request(svc, method, path, payload=None, timeout=5.0):
                if path == "/api/session/active":
                    return 200, {"data": {}}, ""
                if path.endswith("/message"):
                    return 200, fake_api_request_data, ""
                return 200, {"data": []}, ""

            with mock.patch.object(ar, "_api_request", side_effect=fake_user_request):
                self.assertEqual(
                    ar._session_activity_since(service, "ses_target", 1798098984.0),
                    "has newer session activity",
                )

    def test_since_ignores_recent_dispatch_interval_for_multi_session_batch(self) -> None:
        service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}
        with mock.patch.object(ar, "discover_opencode_service", return_value=service), \
             mock.patch.object(ar, "is_auto_resume_enabled", return_value=True), \
             mock.patch.object(ar, "get_latest_session_via_api", return_value=(
                 "ses_target", "/tmp", "Target"
             )), \
             mock.patch.object(ar, "get_latest_session_info", return_value=None), \
             mock.patch.object(ar, "get_goal_state", return_value=None), \
             mock.patch.object(ar, "list_goal_states", return_value=[]), \
             mock.patch.object(ar, "_session_activity_since", return_value=""), \
             mock.patch.object(ar, "_api_request", return_value=(204, None, "")), \
             mock.patch.object(ar, "_get_or_create_message_id", return_value="msg_testid"), \
             mock.patch.object(ar, "_clear_pending_message"), \
             mock.patch.object(ar, "_recently_dispatched", return_value=11.0), \
             mock.patch.object(ar, "_record_dispatch") as record, \
             mock.patch.object(ar, "named_mutex_lock", side_effect=_fake_mutex_lock), \
             mock.patch.object(ar, "send_continue_keystroke") as keystroke:
            ok, msg = ar.resume_active_session("ses_target", since=1000.0)

        self.assertTrue(ok)
        self.assertIn("sent API 'continue'", msg)
        record.assert_called_once_with("api", "ses_target")
        keystroke.assert_not_called()

    def test_any_active_session_root_running(self) -> None:
        service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}
        with mock.patch.object(ar, "discover_opencode_service", return_value=service), \
             mock.patch.object(
                 ar, "_api_request",
                 return_value=(200, {"data": {"ses_root": {"type": "running"}}}, ""),
             ):
            self.assertTrue(ar.has_active_sessions())

    def test_any_active_session_child_only_busy(self) -> None:
        # Subagent children appear in /api/session/active even when the parent
        # root session is idle/absent — any busy child must block the hop.
        service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}
        with mock.patch.object(ar, "discover_opencode_service", return_value=service), \
             mock.patch.object(
                 ar, "_api_request",
                 return_value=(200, {"data": {"ses_child": {"type": "busy"}}}, ""),
             ):
            self.assertTrue(ar.has_active_sessions())

    def test_any_active_session_none_running(self) -> None:
        service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}
        with mock.patch.object(ar, "discover_opencode_service", return_value=service), \
             mock.patch.object(ar, "_api_request", return_value=(200, {"data": {}}, "")):
            self.assertFalse(ar.has_active_sessions())

    def test_any_active_session_fail_closed_on_malformed_entries(self) -> None:
        service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}
        with mock.patch.object(ar, "discover_opencode_service", return_value=service), \
             mock.patch.object(
                 ar, "_api_request", return_value=(200, {"data": {"ses_x": {}}}, "")
             ):
            self.assertTrue(ar.has_active_sessions())
        with mock.patch.object(ar, "discover_opencode_service", return_value=service), \
             mock.patch.object(
                 ar, "_api_request",
                 return_value=(200, {"data": {"ses_x": {"type": 7}}}, ""),
             ):
            self.assertTrue(ar.has_active_sessions())
        # A recognized non-active string type is still treated as inactive.
        with mock.patch.object(ar, "discover_opencode_service", return_value=service), \
             mock.patch.object(
                 ar, "_api_request",
                 return_value=(200, {"data": {"ses_x": {"type": "idle"}}}, ""),
             ):
            self.assertFalse(ar.has_active_sessions())

    def test_any_active_session_fail_closed_on_errors(self) -> None:
        service = {"url": "http://127.0.0.1:12345", "password": "pw", "pid": 1}
        with mock.patch.object(ar, "discover_opencode_service", return_value=service), \
             mock.patch.object(ar, "_api_request", return_value=(401, None, "unauthorized")):
            self.assertTrue(ar.has_active_sessions())
        with mock.patch.object(ar, "discover_opencode_service", return_value=service), \
             mock.patch.object(ar, "_api_request", side_effect=RuntimeError("boom")):
            self.assertTrue(ar.has_active_sessions())
        with mock.patch.object(ar, "discover_opencode_service", return_value=None):
            self.assertTrue(ar.has_active_sessions())


if __name__ == "__main__":
    unittest.main()
