"""Offline tests for stripping stored OpenCode free-limit errors."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import opencode_db as odb  # noqa: E402


class StripFreeLimitErrorsTests(unittest.TestCase):
    def _make_db(self, path: Path, legacy: bool = False) -> None:
        conn = sqlite3.connect(path)
        conn.executescript(
            """
            CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, data TEXT);
            CREATE TABLE session (id TEXT PRIMARY KEY, idle_outcome TEXT);
            CREATE TABLE session_inbox (id TEXT PRIMARY KEY, data TEXT);
            """
        )
        conn.execute("INSERT INTO session VALUES ('ses_1', 'failed')")
        if not legacy:
            conn.execute(
                "INSERT INTO message VALUES (?, ?, ?)",
                (
                    "msg_api",
                    "ses_1",
                    json.dumps(
                        {
                            "role": "assistant",
                            "finish": "error",
                            "error": {
                                "name": "APIError",
                                "data": {
                                    "message": "Free usage limit reached. Free models work in OpenCode"
                                },
                            },
                        }
                    ),
                ),
            )
        conn.execute(
            "INSERT INTO message VALUES (?, ?, ?)",
            (
                "msg_today",
                "ses_1",
                json.dumps(
                    {
                        "role": "assistant",
                        "error": {
                            "name": "APIError",
                            "data": {
                                "message": "You've used today's free messages. They reset at 2:00 AM"
                            },
                        },
                    }
                ),
            ),
        )
        if legacy:
            conn.execute(
                "INSERT INTO message VALUES (?, ?, ?)",
                (
                    "msg_legacy",
                    "ses_1",
                    json.dumps(
                        {
                            "type": "assistant",
                            "error": {"type": "provider.free-limit", "message": "limit"},
                            "outcome": "failed",
                            "finish": "error",
                        }
                    ),
                ),
            )
        # Unrelated error must remain untouched.
        conn.execute(
            "INSERT INTO message VALUES (?, ?, ?)",
            (
                "msg_other",
                "ses_1",
                json.dumps(
                    {
                        "role": "assistant",
                        "error": {"name": "APIError", "data": {"message": "Rate limit exceeded"}},
                    }
                ),
            ),
        )
        # Normal chat text mentioning the phrase (no error object) must remain.
        conn.execute(
            "INSERT INTO message VALUES (?, ?, ?)",
            (
                "msg_text",
                "ses_1",
                json.dumps({"role": "assistant", "content": "You've used today's free messages."}),
            ),
        )
        conn.execute(
            "INSERT INTO session_inbox VALUES ('in_1', ?)",
            (json.dumps({"error": {"type": "provider.free-limit"}}),),
        )
        conn.execute("INSERT INTO session_inbox VALUES ('in_2', ?)", (json.dumps({"ok": True}),))
        conn.commit()
        conn.close()

    def _load(self, path: Path, msg_id: str) -> dict:
        conn = sqlite3.connect(path)
        try:
            row = conn.execute("SELECT data FROM message WHERE id = ?", (msg_id,)).fetchone()
            return json.loads(row[0])
        finally:
            conn.close()

    def test_strips_current_and_legacy_errors_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "opencode.db"
            self._make_db(db, legacy=False)
            res = odb.strip_free_limit_errors(db)
            self.assertEqual(res["error"], "")
            self.assertEqual(res["cleared"], 2)
            api = self._load(db, "msg_api")
            self.assertNotIn("error", api)
            self.assertEqual(api["finish"], "stop")
            today = self._load(db, "msg_today")
            self.assertNotIn("error", today)
            other = self._load(db, "msg_other")
            self.assertIn("error", other)
            text = self._load(db, "msg_text")
            self.assertEqual(text["content"], "You've used today's free messages.")
            conn = sqlite3.connect(db)
            inbox = conn.execute("SELECT id FROM session_inbox").fetchall()
            conn.close()
            self.assertEqual(inbox, [("in_2",)])

    def test_legacy_payload_outcome_and_idle_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "opencode.db"
            self._make_db(db, legacy=True)
            res = odb.strip_free_limit_errors(db)
            self.assertEqual(res["cleared"], 2)
            self.assertGreaterEqual(res["idle_reset"], 0)
            legacy = self._load(db, "msg_legacy")
            self.assertNotIn("error", legacy)
            self.assertEqual(legacy["outcome"], "succeeded")
            self.assertEqual(legacy["finish"], "stop")
            self.assertEqual(legacy["content"], [])

    def test_dry_run_does_not_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "opencode.db"
            self._make_db(db, legacy=False)
            res = odb.strip_free_limit_errors(db, dry_run=True)
            self.assertEqual(res["cleared"], 2)
            self.assertIn("error", self._load(db, "msg_api"))

    def test_missing_db_is_noop(self):
        res = odb.strip_free_limit_errors("/nonexistent/opencode.db")
        self.assertEqual(res["cleared"], 0)
        self.assertEqual(res["error"], "")


if __name__ == "__main__":
    unittest.main()
