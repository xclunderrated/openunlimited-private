"""Strip stale OpenCode free-limit error records from the local SQLite database.

OpenCode stores provider errors inside assistant message JSON records (the
"provider.free-limit" / "Free usage limit reached" / "You've used today's free
messages" class of errors) and, in some versions, in session inbox/pending
tables. Even after the network identity rotates, an old stored error can keep
the limit banner stuck in the client. This module removes only those specific
error records and leaves chats, messages, and other errors untouched.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

from ouc_common import IS_WINDOWS

# Specific phrases only: never match generic words like "free" or "limit" so
# normal assistant/tool text is never touched.
FREE_LIMIT_MARKERS = (
    "provider.free-limit",
    "provider.free_limit",
    "free-limit",
    "free_limit",
    "free usage limit",
    "free-tier usage limit",
    "free tier usage limit",
    "free message limit",
    "daily free messages",
    "used today's free messages",
    "used todays free messages",
    "used today\u2019s free messages",
    "today's free messages",
    "todays free messages",
    "today\u2019s free messages",
    "today\u2019s free messages",
)


def _matches_free_limit(text: str) -> bool:
    low = (text or "").lower()
    return any(marker in low for marker in FREE_LIMIT_MARKERS)


def is_free_limit_payload(payload: object) -> bool:
    """Return True only when a decoded message/payload carries a free-limit error."""
    if not isinstance(payload, dict):
        return False
    err = payload.get("error")
    if not err:
        return False
    if isinstance(err, str):
        return _matches_free_limit(err)
    if isinstance(err, dict):
        for key in ("type", "name", "code", "message"):
            val = err.get(key)
            if isinstance(val, str) and _matches_free_limit(val):
                return True
        try:
            return _matches_free_limit(json.dumps(err, ensure_ascii=False))
        except Exception:
            return _matches_free_limit(str(err))
    return _matches_free_limit(str(err))


def _strip_payload(payload: dict) -> bool:
    """Mutate a decoded record in place; return True if anything changed."""
    if not is_free_limit_payload(payload):
        return False
    err = payload.get("error")
    legacy = isinstance(err, dict) and (
        str(err.get("type", "")).lower() == "provider.free-limit"
        or "provider.free-limit" in json.dumps(err, ensure_ascii=False).lower()
    )
    payload.pop("error", None)
    if payload.get("outcome") == "failed":
        payload["outcome"] = "succeeded"
    if payload.get("finish") == "error":
        payload["finish"] = "stop"
    if legacy and "content" not in payload:
        payload["content"] = []
    return True


def opencode_db_path() -> Path:
    override = os.environ.get("OPENCODE_DB", "").strip()
    if override:
        return Path(override)
    if IS_WINDOWS:
        data_home = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        data_home = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    return data_home / "opencode" / "opencode.db"


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [str(row[1]) for row in conn.execute(f'PRAGMA table_info("{table}")')]


def strip_free_limit_errors(
    db_path: str | os.PathLike | None = None,
    dry_run: bool = False,
) -> dict:
    """Remove stored free-limit errors from the OpenCode database.

    Returns a summary dict with keys: db, cleared, deleted, idle_reset, skipped,
    error. Safe to call while OpenCode is running (SQLite busy timeout + one
    transaction; a client restart may still be needed to refresh an already
    rendered banner).
    """
    path = Path(db_path) if db_path else opencode_db_path()
    result = {
        "db": str(path),
        "cleared": 0,
        "deleted": 0,
        "idle_reset": 0,
        "skipped": 0,
        "error": "",
    }
    if not path.is_file():
        return result

    conn = None
    try:
        conn = sqlite3.connect(str(path), timeout=5.0, isolation_level=None)
        conn.execute("PRAGMA busy_timeout = 8000")
        tables = _table_names(conn)

        updates: list[tuple[str, str, str, str, str]] = []  # table, data col, id col, id val, new json
        deletes: list[tuple[str, int]] = []  # table, rowid
        cleaned_sessions: set[str] = set()

        # 1. Message records storing error objects.
        for table in ("message", "session_message", "messages"):
            if table not in tables:
                continue
            cols = _columns(conn, table)
            data_col = next((c for c in cols if c in ("data", "payload")), None)
            id_col = next((c for c in cols if c in ("id", "rowid")), None)
            if not data_col or not id_col:
                continue
            has_session = "session_id" in cols
            select_cols = f'rowid, "{id_col}" AS rid, "{data_col}" AS body'
            if has_session:
                select_cols += ', "session_id" AS sid'
            # Narrow SQL prefilter: records with an error key. Parsing decides
            # whether that error is actually a free-limit error.
            query = (
                f'SELECT {select_cols} FROM "{table}" '
                f"WHERE cast(\"{data_col}\" AS TEXT) LIKE '%\"error\"%'"
            )
            for row in conn.execute(query).fetchall():
                rowid, rid, body = row[0], row[1], row[2]
                sid = str(row[3] or "") if has_session else ""
                if isinstance(body, bytes):
                    body = body.decode("utf-8", errors="replace")
                try:
                    payload = json.loads(body)
                except Exception:
                    result["skipped"] += 1
                    continue
                if not _strip_payload(payload):
                    continue
                if dry_run:
                    result["cleared"] += 1
                    if sid:
                        cleaned_sessions.add(sid)
                    continue
                new_body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                updates.append((f'"{table}"', f'"{data_col}"', f'"{id_col}"', str(rid), new_body))
                result["cleared"] += 1
                if sid:
                    cleaned_sessions.add(sid)

        # 2. Older/edge schemas: queued inbox/pending rows containing limit errors.
        for table in ("session_inbox", "session_pending"):
            if table not in tables:
                continue
            cols = _columns(conn, table)
            body_cols = [c for c in cols if c in ("data", "payload", "body")]
            if not body_cols:
                continue
            for body_col in body_cols:
                like = " OR ".join(
                    f"lower(cast(\"{body_col}\" AS TEXT)) LIKE ?"
                    for _ in ("provider.free-limit", "free-limit", "free usage limit", "today's free messages")
                )
                params = ["%provider.free-limit%", "%free-limit%", "%free usage limit%", "%today's free messages%"]
                q = f'SELECT rowid FROM "{table}" WHERE {like}'
                for (rowid,) in conn.execute(q, params).fetchall():
                    deletes.append((f'"{table}"', int(rowid)))
                    result["deleted"] += 1

        # 3. Legacy session idle_outcome flags stuck on "failed".
        idle_reset_pairs: list[tuple[str, str, str]] = []
        if "session" in tables:
            scols = _columns(conn, "session")
            idle_col = next((c for c in scols if c.lower() == "idle_outcome"), None)
            if idle_col:
                rows = conn.execute(
                    f'SELECT "id" FROM "session" WHERE "{idle_col}" = \'failed\''
                ).fetchall()
                for (session_id,) in rows:
                    sid = str(session_id)
                    if sid in cleaned_sessions or dry_run:
                        # Check whether any free-limit error remains in messages.
                        remaining = 0
                        if "message" in tables:
                            remaining = conn.execute(
                                "SELECT count(*) FROM \"message\" WHERE session_id = ? "
                                "AND cast(data AS TEXT) LIKE '%free-limit%'",
                                (sid,),
                            ).fetchone()[0]
                        if not remaining:
                            idle_reset_pairs.append(('"session"', f'"{idle_col}"', sid))
                            result["idle_reset"] += 1

        if dry_run:
            return result

        if updates or deletes or idle_reset_pairs:
            conn.execute("BEGIN IMMEDIATE")
            try:
                for table, data_col, id_col, rid, new_body in updates:
                    conn.execute(
                        f'UPDATE {table} SET {data_col} = ? WHERE {id_col} = ?',
                        (new_body, rid),
                    )
                for table, rowid in deletes:
                    conn.execute(f'DELETE FROM {table} WHERE rowid = ?', (rowid,))
                for table, idle_col, sid in idle_reset_pairs:
                    conn.execute(
                        f"UPDATE {table} SET {idle_col} = 'succeeded' WHERE id = ?",
                        (sid,),
                    )
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
        return result
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        return result
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Strip stored OpenCode free-limit errors")
    parser.add_argument("--db", default="", help="path to opencode.db (default: auto-detect)")
    parser.add_argument("--dry-run", action="store_true", help="count matching records without writing")
    parser.add_argument("--json", action="store_true", help="print JSON summary")
    args = parser.parse_args(argv)

    res = strip_free_limit_errors(args.db or None, dry_run=args.dry_run)
    if args.json:
        print(json.dumps(res))
    elif res.get("error"):
        print(f"clear failed: {res['error']}", file=sys.stderr)
    else:
        action = "would clear" if args.dry_run else "cleared"
        print(
            f"{action} {res['cleared']} stored free-limit error record(s), "
            f"{res['deleted']} queued record(s), {res['idle_reset']} idle flag(s)"
            + (f" (skipped {res['skipped']})" if res.get("skipped") else "")
        )
    return 0 if not res.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
