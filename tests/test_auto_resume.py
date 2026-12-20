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


if __name__ == "__main__":
    unittest.main()
