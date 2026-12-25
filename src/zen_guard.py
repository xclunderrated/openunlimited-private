"""Zen Guard for Windows: watches OpenCode's log for quota walls and rotates egress identity."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from ouc_common import (
    GUARD_LOG_FILE,
    GUARD_STATE_FILE,
    LANE_DIR,
    OPENCODE_LOG_FILE,
    acquire_mutex,
    append_log,
    clear_transient_opencode_caches,
    ensure_dirs,
    find_warp_cli,
    get_egress_v6,
    get_warp_local_v6,
    hop_once,
    keeper_pause_ctx,
    normalize_v6_64,
    state_file_lock,
    warp_scope_ready,
    write_json_atomic,
)

POLL_SECONDS = 10
COOLDOWN_SECONDS = 75
MAX_COOLDOWN_SECONDS = 600
QUIET_RESET_SECONDS = 900
MAX_HOP_TRIES = 8
BLACKLIST_MAX = 200
MAX_READ_BYTES = 50_000_000
SELF_RESUME_SUPPRESS_SECONDS = 0.0
AUTO_RESUME_DELAY_SECONDS = 10.0
PERIODIC_HOP_SECONDS = 1200
STREAM_INCOMPLETE_MARKER = "OpenAI Chat stream ended without finish_reason"
AUTO_DEEP_RESET_EVERY = 2
STORED_CLEANUP_INTERVAL_SECONDS = 120
_SESSION_ID_RE = re.compile(
    r"""(?:sessionID|session\.id)["']?\s*[:=]\s*["']?(ses_[A-Za-z0-9]+)"""
)
_LOG_TIMESTAMP_RE = re.compile(r"(?:^|\s)timestamp=([^\s]+)")


def _default_state(offset: int = 0) -> dict:
    return {
        "blacklist": [],
        "offset": offset,
        "last_hop": 0,
        "last_hop_done_at": 0.0,
        "hops": 0,
        "hops_since_deep_reset": 0,
        "auto_deep_resets": 0,
        "current": "",
        "pending_wall": False,
        "last_attempt": 0,
        "cooldown_until": 0,
        "wall_streak": 0,
        "suppress_wall_until": 0.0,
        "pending_session": "",
        "pending_sessions": [],
        "resume_due_at": 0.0,
        "resume_session": "",
        "resume_sessions": [],
        "resume_queued_at": {},
        "stream_incomplete_ms": 0,
        "stream_incomplete_id": "",
        "stream_incomplete_init": False,
    }


def _unique_session_ids(values: object) -> list[str]:
    """Normalize one or many session IDs into an ordered, deduplicated list."""
    if isinstance(values, str):
        raw: list[object] = [values]
    elif isinstance(values, (list, tuple)):
        raw = list(values)
    else:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        sid = str(item or "").strip()
        if sid and sid not in seen:
            seen.add(sid)
            out.append(sid)
    return out


def _log_size() -> int:
    try:
        return OPENCODE_LOG_FILE.stat().st_size if OPENCODE_LOG_FILE.is_file() else 0
    except OSError:
        return 0


def _save_state_locked(state: dict) -> None:
    """Persist state while the caller already owns state_file_lock()."""
    try:
        write_json_atomic(GUARD_STATE_FILE, state)
    except Exception:
        pass


def _merge_disk_shared(state: dict) -> None:
    """Merge concurrent UI-owned hop/blacklist updates without losing them."""
    try:
        disk = json.loads(GUARD_STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return
    if not isinstance(disk, dict):
        return
    merged: list[str] = []
    seen: set[str] = set()
    for src in (state.get("blacklist", []), disk.get("blacklist", [])):
        if not isinstance(src, list):
            continue
        for item in src:
            prefix = normalize_v6_64(str(item))
            if prefix and prefix not in seen:
                seen.add(prefix)
                merged.append(prefix)
    if merged or "blacklist" in disk or "blacklist" in state:
        state["blacklist"] = merged[-BLACKLIST_MAX:]
    try:
        state_hops = int(state.get("hops", 0) or 0)
        disk_hops = int(disk.get("hops", 0) or 0)
        state_last = int(state.get("last_hop", 0) or 0)
        disk_last = int(disk.get("last_hop", 0) or 0)
    except Exception:
        return
    state["hops"] = max(state_hops, disk_hops)
    if disk_last > state_last:
        state["last_hop"] = disk_last
        if disk.get("current"):
            state["current"] = disk.get("current")
        try:
            disk_done = float(disk.get("last_hop_done_at", 0) or 0)
        except Exception:
            disk_done = 0.0
        if disk_done:
            state["last_hop_done_at"] = disk_done
    elif not state.get("current") and disk.get("current"):
        state["current"] = disk.get("current")


def _save_state(state: dict) -> None:
    try:
        with state_file_lock():
            _merge_disk_shared(state)
            _save_state_locked(state)
    except Exception:
        pass


_HISTORY_ROTATE_RE = re.compile(r"rotated #\d+:\s*(\S*)\s*->\s*(\S+)")
_HISTORY_WALL_RE = re.compile(r"wall detected — rotating WARP /64 \(was:\s*([^\s)]+)\)")


def _seed_blacklist_from_history(state: dict) -> int:
    """Import every /64 ever seen in the guard log into the used-IP blacklist.

    The state file may have lost history across older deep resets or reinstall;
    the guard log retains all previously rotated/observed prefixes.  Seeding
    here guarantees Cloudflare-assigned used blocks are never accepted again.
    """
    try:
        text = GUARD_LOG_FILE.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return 0
    before = {normalize_v6_64(str(x)) for x in state.get("blacklist", []) if x}
    found = 0
    for line in text.splitlines():
        match = _HISTORY_ROTATE_RE.search(line)
        if match:
            for addr in match.groups():
                prefix = normalize_v6_64(addr)
                if prefix and prefix not in before:
                    _blacklist_add(state, prefix)
                    before.add(prefix)
                    found += 1
            continue
        match = _HISTORY_WALL_RE.search(line)
        if match:
            prefix = normalize_v6_64(match.group(1))
            if prefix and prefix not in before:
                _blacklist_add(state, prefix)
                before.add(prefix)
                found += 1
    return found


def _load_state() -> dict:
    if not GUARD_STATE_FILE.is_file():
        state = _default_state(_log_size())
        _seed_blacklist_from_history(state)
        _save_state(state)
        return state
    try:
        data = json.loads(GUARD_STATE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            state = {**_default_state(), **data}
            if _seed_blacklist_from_history(state):
                _save_state(state)
            return state
    except Exception:
        pass
    # Corrupt/unreadable state: start at the current end of the log so old
    # quota errors do not trigger an immediate spurious rotation.
    state = _default_state(_log_size())
    _seed_blacklist_from_history(state)
    _save_state(state)
    return state


def _reload_shared_fields(state: dict) -> None:
    """Merge UI-owned fields (blacklist, hop stats) before each poll."""
    try:
        disk = json.loads(GUARD_STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return
    if isinstance(disk, dict):
        for key in (
            "blacklist",
            "last_hop",
            "last_hop_done_at",
            "hops",
            "hops_since_deep_reset",
            "auto_deep_resets",
            "current",
            "pending_wall",
            "pending_session",
            "pending_sessions",
        ):
            if key in disk:
                state[key] = disk[key]


def _maybe_auto_deep_reset(state: dict) -> bool:
    """Run a cache/edge deep reset after every AUTO_DEEP_RESET_EVERY rotations.

    The quota-wall rotation itself has already completed, so this only performs
    the local cleanup and edge-pin reset (no second network hop).  Never clear
    the /64 blacklist here: doing so lets the guard rotate back onto a prefix
    that was just rate-limited, causing immediate repeat quota walls.
    """
    count = int(state.get("hops_since_deep_reset", 0) or 0) + 1
    state["hops_since_deep_reset"] = count
    if count < AUTO_DEEP_RESET_EVERY:
        _save_state(state)
        return False

    cleared: list[str] = []
    try:
        cleared = clear_transient_opencode_caches()
    except Exception as exc:
        append_log(GUARD_LOG_FILE, f"auto deep reset cache cleanup note: {exc}")
    _clear_stored_limit_errors()

    try:
        LANE_DIR.mkdir(parents=True, exist_ok=True)
        (LANE_DIR / "edge_override.txt").write_text("auto\n", encoding="utf-8")
    except Exception:
        pass

    auto_count = int(state.get("auto_deep_resets", 0) or 0) + 1
    state["hops_since_deep_reset"] = 0
    state["auto_deep_resets"] = auto_count
    try:
        with state_file_lock():
            try:
                disk = json.loads(GUARD_STATE_FILE.read_text(encoding="utf-8"))
                if not isinstance(disk, dict):
                    disk = {}
            except Exception:
                disk = {}
            try:
                state_hops = int(state.get("hops", 0) or 0)
                disk_hops = int(disk.get("hops", 0) or 0)
                state_last = int(state.get("last_hop", 0) or 0)
                disk_last = int(disk.get("last_hop", 0) or 0)
            except Exception:
                state_hops = disk_hops = state_last = disk_last = 0
            for key in ("offset", "suppress_wall_until"):
                if key in state:
                    disk[key] = state[key]
            disk["hops"] = max(state_hops, disk_hops)
            if state_last >= disk_last:
                disk["last_hop"] = state_last
                if state.get("current"):
                    disk["current"] = state["current"]
            elif not disk.get("current") and state.get("current"):
                disk["current"] = state["current"]
            merged_blacklist: list[str] = []
            seen_prefixes: set[str] = set()
            for src in (disk.get("blacklist", []), state.get("blacklist", [])):
                if not isinstance(src, list):
                    continue
                for item in src:
                    prefix = normalize_v6_64(str(item))
                    if prefix and prefix not in seen_prefixes:
                        seen_prefixes.add(prefix)
                        merged_blacklist.append(prefix)
            # Preserve both GUI-owned and guard-selected /64 prefixes.
            disk["blacklist"] = merged_blacklist[-BLACKLIST_MAX:]
            disk["hops_since_deep_reset"] = 0
            disk["auto_deep_resets"] = auto_count
            write_json_atomic(GUARD_STATE_FILE, disk)
    except Exception as exc:
        append_log(GUARD_LOG_FILE, f"auto deep reset state note: {exc}")

    append_log(
        GUARD_LOG_FILE,
        f"auto deep reset #{auto_count} after {AUTO_DEEP_RESET_EVERY} rotations "
        f"(caches: {', '.join(cleared) or 'clean'}; edge pin reset; blacklist preserved)",
    )
    return True


def _clear_stored_limit_errors() -> int:
    """Strip stale provider.free-limit error records from OpenCode's SQLite DB."""
    try:
        from opencode_db import strip_free_limit_errors
        res = strip_free_limit_errors()
        n = int(res.get("cleared", 0) or 0) + int(res.get("deleted", 0) or 0)
        if res.get("error"):
            append_log(GUARD_LOG_FILE, f"stored free-limit cleanup note: {res['error']}")
        elif n:
            append_log(
                GUARD_LOG_FILE,
                f"cleared {n} stored free-limit error record(s) from opencode.db",
            )
        return n
    except Exception as exc:
        append_log(GUARD_LOG_FILE, f"stored free-limit cleanup error: {exc}")
        return 0


def _auto_resume_enabled() -> bool:
    try:
        from auto_resume import is_auto_resume_enabled
        return bool(is_auto_resume_enabled())
    except Exception:
        return False


def _any_session_active() -> bool:
    """Fail-closed wrapper: True means real work may be running somewhere."""
    try:
        from auto_resume import has_active_sessions
        return bool(has_active_sessions())
    except Exception:
        return True


def _self_resume_suppress_until() -> float:
    """Only ignore wall lines for the window in which auto-resume emits them.

    With auto-resume disabled (Linux default) no self-generated 'continue'
    request exists, so suppressing a real wall in the seconds after a rotation
    would drop it and leave the user stuck at the limit banner.
    """
    return 0.0


def _dispatch_auto_resume(session_id: str = "", queued_at: float = 0.0) -> None:
    """Dispatch 'continue' to the active OpenCode session after a successful rotation."""
    try:
        from auto_resume import resume_active_session
        if not _auto_resume_enabled():
            return
        last_msg = ""
        # Retry a couple of times in case the local OpenCode service is still
        # busy cleaning up the failed request (retries are idempotent). The
        # first API attempt runs immediately so one slow session cannot delay
        # the rest of a multi-session batch.
        for attempt in range(1, 3):
            if attempt > 1:
                time.sleep(1.0)
            ok, res_msg = resume_active_session(session_id, since=queued_at)
            if ok:
                if res_msg.lower().startswith("skipped"):
                    append_log(GUARD_LOG_FILE, f"[auto-resume] skipped: {res_msg}")
                else:
                    append_log(GUARD_LOG_FILE, f"[auto-resume] resumed -> {res_msg}")
                return
            last_msg = res_msg
        append_log(GUARD_LOG_FILE, f"[auto-resume] resume failed: {last_msg}")
    except Exception as exc:
        append_log(GUARD_LOG_FILE, f"[auto-resume] note: {exc}")


def _queue_auto_resume(
    state: dict,
    session_id: str = "",
    session_ids: list[str] | None = None,
) -> None:
    """Schedule 'continue' for every stopped session after the post-limit wait."""
    if not _auto_resume_enabled():
        state["resume_due_at"] = 0.0
        state["resume_session"] = ""
        state["resume_sessions"] = []
        state["resume_queued_at"] = {}
        return
    now = time.time()
    sid = str(session_id or "").strip()
    source = session_ids if session_ids is not None else state.get("pending_sessions")
    new_targets = _unique_session_ids(source)
    if sid:
        if sid in new_targets:
            new_targets = [existing for existing in new_targets if existing != sid]
        new_targets.append(sid)

    try:
        previous_due = float(state.get("resume_due_at", 0) or 0)
    except Exception:
        previous_due = 0.0
    previous_targets: list[str] = []
    previous_times: dict[str, float] = {}
    if previous_due > 0:
        previous_targets = _unique_session_ids(state.get("resume_sessions"))
        legacy = str(state.get("resume_session", "") or "").strip()
        if legacy:
            previous_targets = _unique_session_ids(previous_targets + [legacy])
        raw_times = state.get("resume_queued_at")
        if isinstance(raw_times, dict):
            for key, value in raw_times.items():
                try:
                    stamp = float(value)
                except (TypeError, ValueError):
                    continue
                if stamp > 0:
                    previous_times[str(key)] = stamp
        fallback_time = max(0.0, previous_due - AUTO_RESUME_DELAY_SECONDS)
        if fallback_time > 0:
            for target in previous_targets:
                previous_times.setdefault(target, fallback_time)

    # A second wall while a resume batch is waiting must not drop sessions
    # from the first batch or push back an earlier session's timer. Keep each
    # session's own queue time and refresh it only for sessions that just hit
    # a new wall.
    targets = _unique_session_ids(previous_targets + new_targets)
    queued_at: dict[str, float] = {}
    for target in targets:
        if target in new_targets:
            queued_at[target] = now
        else:
            try:
                stamp = float(previous_times.get(target, 0) or 0)
            except (TypeError, ValueError):
                stamp = 0.0
            queued_at[target] = stamp or now
    state["resume_sessions"] = targets
    state["resume_queued_at"] = queued_at
    if not targets:
        if previous_targets:
            state["resume_due_at"] = min(
                stamp + AUTO_RESUME_DELAY_SECONDS for stamp in queued_at.values()
            )
            return
        state["resume_session"] = ""
        state["resume_due_at"] = now + AUTO_RESUME_DELAY_SECONDS
        target = "latest session"
    else:
        primary = sid or (
            new_targets[-1] if new_targets else (targets[-1] if targets else "")
        )
        state["resume_session"] = primary
        state["resume_due_at"] = min(
            stamp + AUTO_RESUME_DELAY_SECONDS for stamp in queued_at.values()
        )
        if len(targets) > 1:
            target = f"{len(targets)} sessions ({', '.join(targets)})"
        else:
            target = f"session {targets[0]}"
    append_log(
        GUARD_LOG_FILE,
        f"[auto-resume] waiting {int(AUTO_RESUME_DELAY_SECONDS)}s before sending 'continue' to {target}",
    )


def _dispatch_due_auto_resume(state: dict, now: float | None = None) -> bool:
    """Dispatch every session whose own post-limit wait has elapsed.

    Each session keeps its own queue timestamp, so a new wall for one session
    can never delay an earlier session's resume timer. Sessions still waiting
    remain queued with an updated earliest due time.
    """
    at = time.time() if now is None else float(now)
    try:
        due = float(state.get("resume_due_at", 0) or 0)
    except Exception:
        due = 0.0
    if due <= 0 or at < due:
        return False
    session_id = str(state.get("resume_session", "") or "").strip()
    targets = _unique_session_ids(state.get("resume_sessions"))
    if session_id and session_id not in targets:
        targets.append(session_id)
    if not targets:
        # No session ID was captured: resume the latest session.
        targets = [""]
    raw_queued_at = state.get("resume_queued_at")
    queue_times: dict[str, float] = {}
    if isinstance(raw_queued_at, dict):
        for key, value in raw_queued_at.items():
            try:
                stamp = float(value)
            except (TypeError, ValueError):
                continue
            if stamp > 0:
                queue_times[str(key)] = stamp
    fallback_queued_at = max(0.0, due - AUTO_RESUME_DELAY_SECONDS)
    timed_targets: list[tuple[str, float]] = []
    for target in targets:
        stamp = queue_times.get(target, 0.0) or fallback_queued_at
        timed_targets.append((target, stamp))
    due_targets = [
        (target, stamp)
        for target, stamp in timed_targets
        if stamp + AUTO_RESUME_DELAY_SECONDS <= at + 1e-6
    ]
    if not due_targets:
        next_due = min(
            stamp + AUTO_RESUME_DELAY_SECONDS for _, stamp in timed_targets
        )
        if next_due > due:
            state["resume_due_at"] = next_due
            _save_state(state)
        return False
    remaining = [
        (target, stamp)
        for target, stamp in timed_targets
        if not (stamp + AUTO_RESUME_DELAY_SECONDS <= at + 1e-6)
    ]
    state["suppress_wall_until"] = 0.0
    enabled = _auto_resume_enabled()
    if not enabled:
        state["resume_due_at"] = 0.0
        state["resume_session"] = ""
        state["resume_sessions"] = []
        state["resume_queued_at"] = {}
        _save_state(state)
        return False
    state["resume_sessions"] = [target for target, _ in remaining]
    state["resume_session"] = remaining[-1][0] if remaining else ""
    state["resume_queued_at"] = {target: stamp for target, stamp in remaining}
    state["resume_due_at"] = (
        min(stamp + AUTO_RESUME_DELAY_SECONDS for _, stamp in remaining)
        if remaining
        else 0.0
    )
    _save_state(state)
    for target, stamp in due_targets:
        _dispatch_auto_resume(target, stamp)
    return True


def _blacklist_add(state: dict, addr: str) -> None:
    prefix = normalize_v6_64(addr)
    if not prefix:
        return
    bl = [x for x in state.get("blacklist", []) if x and normalize_v6_64(x) != prefix]
    bl.append(prefix)
    state["blacklist"] = bl[-BLACKLIST_MAX:]


def _is_burnt(state: dict, addr: str) -> bool:
    prefix = normalize_v6_64(addr)
    if not prefix:
        return False
    return any(x and normalize_v6_64(x) == prefix for x in state.get("blacklist", []))


def _parse_log_timestamp(line: str) -> float:
    match = _LOG_TIMESTAMP_RE.search(line)
    if not match:
        return 0.0
    raw = match.group(1)
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        parsed = datetime.fromisoformat(raw)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (TypeError, ValueError):
        return 0.0


def _read_new_log_wall_events(state: dict) -> list[dict]:
    """Read new quota wall log lines with their original line timestamps.

    Updates pending session fields and offset, leaving persistence to the
    caller (which holds state_file_lock) so read + offset commit stay atomic.
    """
    if not OPENCODE_LOG_FILE.is_file():
        return []
    try:
        size = OPENCODE_LOG_FILE.stat().st_size
    except OSError:
        return []

    offset = int(state.get("offset", 0) or 0)
    if size < offset:
        offset = 0

    delta = size - offset
    events: list[dict] = []
    if delta > 0:
        # Cap the scan window on the newest bytes if the log jumped a lot.
        read_start = offset if delta <= MAX_READ_BYTES else max(0, size - MAX_READ_BYTES)
        try:
            with OPENCODE_LOG_FILE.open("rb") as fh:
                fh.seek(read_start)
                chunk = fh.read(size - read_start).decode("utf-8", errors="replace")
            wall_patterns = (
                "quotaexceeded",
                "quota exceeded",
                "quota_exceeded",
                "free usage limit",
                "usage limit reached",
                "free usage exceeded",
                "rate limit exceeded",
                "rate_limit_exceeded",
                "429 too many requests",
                "free-tier usage limit",
                "free tier usage limit",
                "provider.free-limit",
                "provider.free_limit",
                "free-limit",
                # Specific UI/API wording; avoid bare "free messages" so normal
                # conversation/tool text in logs cannot trigger false rotations.
                "used today's free messages",
                "used todays free messages",
                "used today\u2019s free messages",
                "today's free messages",
                "todays free messages",
                "today\u2019s free messages",
                "free message limit",
                "daily free messages",
            )
            wall_sessions: list[str] = []
            for line in chunk.splitlines():
                line_lower = line.lower()
                # Permission-evaluation log lines echo arbitrary shell commands
                # (which may mention "free-limit" while grepping logs); they are
                # never provider errors and must not trigger a rotation.
                if "evaluated permission" in line_lower:
                    continue
                if not any(p in line_lower for p in wall_patterns):
                    continue
                sessions = [m.group(1) for m in _SESSION_ID_RE.finditer(line)]
                events.append(
                    {
                        "timestamp": _parse_log_timestamp(line),
                        "sessions": sessions,
                    }
                )
                wall_sessions.extend(sessions)
            if events:
                new_sessions = _unique_session_ids(wall_sessions)
                if not new_sessions:
                    matches = _SESSION_ID_RE.findall(chunk)
                    if matches:
                        new_sessions = [matches[-1]]
                        events[-1]["sessions"] = new_sessions
                existing = _unique_session_ids(state.get("pending_sessions"))
                legacy = str(state.get("pending_session", "") or "").strip()
                if legacy and state.get("pending_wall"):
                    existing = _unique_session_ids(existing + [legacy])
                # A second wall arriving before the queued rotation runs must
                # keep every stopped session, not overwrite earlier ones.
                merged = _unique_session_ids(existing + new_sessions)
                state["pending_sessions"] = merged
                if merged:
                    state["pending_session"] = merged[-1]
        except OSError:
            pass

    state["offset"] = size
    return events


def _stream_incomplete_db_path() -> Path | None:
    """Return the OpenCode SQLite path, or None when it is unavailable."""
    try:
        from opencode_db import opencode_db_path
        path = Path(opencode_db_path())
    except Exception:
        return None
    return path if path.is_file() else None


def _query_stream_incomplete_rows(
    path: Path, since_ms: int
) -> list[tuple[int, str, str]]:
    """Return (time_created, message_id, session_id) for early-ended streams."""
    import sqlite3

    rows: list[tuple[int, str, str]] = []
    conn = None
    try:
        conn = sqlite3.connect(
            f"file:{path.as_posix()}?mode=ro", uri=True, timeout=3.0
        )
        pattern = f"%{STREAM_INCOMPLETE_MARKER.lower()}%"
        for table in ("session_message", "message"):
            try:
                found = conn.execute(
                    f"SELECT time_created, id, session_id FROM {table} "
                    "WHERE time_created >= ? AND lower(data) LIKE ? "
                    "ORDER BY time_created ASC, id ASC LIMIT 50",
                    (int(since_ms), pattern),
                ).fetchall()
            except sqlite3.Error:
                continue
            rows.extend(
                (int(row[0]), str(row[1]), str(row[2]))
                for row in found
                if row and row[1]
            )
    except Exception:
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    rows.sort()
    return rows


def _init_stream_incomplete_watermark(state: dict) -> None:
    """Start watching after the newest existing error so old history is ignored."""
    path = _stream_incomplete_db_path()
    if path is not None:
        rows = _query_stream_incomplete_rows(path, 0)
        if rows:
            ts, mid, _ = rows[-1]
            state["stream_incomplete_ms"] = ts
            state["stream_incomplete_id"] = mid
    state["stream_incomplete_init"] = True


def _read_new_incomplete_stream_sessions(state: dict) -> list[str]:
    """Detect sessions that stopped with 'OpenAI Chat stream ended without finish_reason'.

    OpenCode marks these messages as provider.invalid-output and does not retry
    them, so the session stays stopped until a 'continue' prompt is sent.
    """
    path = _stream_incomplete_db_path()
    if path is None:
        return []
    try:
        since_ms = int(state.get("stream_incomplete_ms", 0) or 0)
    except (TypeError, ValueError):
        since_ms = 0
    seen_id = str(state.get("stream_incomplete_id", "") or "")
    rows = _query_stream_incomplete_rows(path, since_ms)
    new_rows = [
        (ts, mid, sid) for ts, mid, sid in rows if (ts, mid) > (since_ms, seen_id)
    ]
    if not new_rows:
        return []
    state["stream_incomplete_ms"] = new_rows[-1][0]
    state["stream_incomplete_id"] = new_rows[-1][1]
    return _unique_session_ids([sid for _, _, sid in new_rows])


def _read_new_log_bytes(state: dict) -> bool:
    """Return True if a new QuotaExceeded wall error appeared since the last offset."""
    return bool(_read_new_log_wall_events(state))


def _process_wall_events(state: dict, events: list[dict]) -> bool:
    """Classify wall events against the last completed rotation.

    A wall line whose own timestamp predates the completed rotation was
    produced by a request already in flight on the old identity. That session
    only needs its auto-resume queued on the fresh identity; forcing another
    rotation/cooldown for it would delay every already-queued session.
    Returns True only when a genuinely fresh wall still needs rotation.
    """
    if not events:
        return False
    try:
        cutoff = float(state.get("last_hop_done_at", 0) or 0)
    except (TypeError, ValueError):
        cutoff = 0.0
    if cutoff <= 0:
        try:
            cutoff = float(state.get("last_hop", 0) or 0)
        except (TypeError, ValueError):
            cutoff = 0.0

    stale_any = False
    fresh_any = False
    stale_sessions: list[str] = []
    fresh_sessions: list[str] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        try:
            timestamp = float(event.get("timestamp", 0) or 0)
        except (TypeError, ValueError):
            timestamp = 0.0
        sessions = _unique_session_ids(event.get("sessions"))
        if cutoff > 0 and timestamp > 0 and timestamp <= cutoff:
            stale_any = True
            stale_sessions.extend(sessions)
        else:
            fresh_any = True
            fresh_sessions.extend(sessions)
    stale = _unique_session_ids(stale_sessions)
    fresh = _unique_session_ids(fresh_sessions)

    if stale_any:
        if stale:
            pending = _unique_session_ids(state.get("pending_sessions"))
            keep = [sid for sid in pending if sid not in stale or sid in fresh]
            state["pending_sessions"] = keep
            legacy = str(state.get("pending_session", "") or "").strip()
            if legacy in stale and legacy not in fresh:
                state["pending_session"] = keep[-1] if keep else ""
            elif not legacy and keep:
                state["pending_session"] = keep[-1]
            _queue_auto_resume(state, "", stale)
            append_log(
                GUARD_LOG_FILE,
                "[auto-resume] wall logged before rotation completed — "
                f"queued continue on current identity for {', '.join(stale)}",
            )
        elif not fresh_any:
            # Stale wall line had no session ID: fall back to latest session.
            _queue_auto_resume(state, "", [])
            append_log(
                GUARD_LOG_FILE,
                "[auto-resume] stale wall without session ID — queued latest session on current identity",
            )
    return fresh_any


def _next_cooldown(state: dict, now: float) -> int:
    prev = max(int(state.get("last_attempt", 0) or 0), int(state.get("last_hop", 0) or 0))
    if prev and now - prev > QUIET_RESET_SECONDS:
        streak = 0
    else:
        streak = int(state.get("wall_streak", 0) or 0)
    streak += 1
    cooldown = min(COOLDOWN_SECONDS * (2 ** max(0, streak - 1)), MAX_COOLDOWN_SECONDS)
    state["wall_streak"] = streak
    state["last_attempt"] = int(now)
    state["cooldown_until"] = int(now + cooldown)
    state["pending_wall"] = False
    return int(cooldown)


def _mark_failed_attempt(state: dict, now: float) -> int:
    cooldown = _next_cooldown(state, now)
    state["pending_wall"] = True
    _save_state(state)
    return cooldown


def _rotate(
    state: dict,
    warp_bin: str | None,
    session_id: str = "",
    session_ids: list[str] | None = None,
    queue_resume: bool = True,
) -> None:
    now = time.time()
    if session_ids is not None:
        targets = _unique_session_ids(session_ids)
    else:
        targets = _unique_session_ids(state.get("pending_sessions"))
        legacy = str(state.get("pending_session", "") or "").strip()
        if legacy and (state.get("pending_wall") or not targets):
            targets = _unique_session_ids(targets + [legacy])
    sid = str(session_id or "").strip()
    if sid:
        if sid in targets:
            targets = [existing for existing in targets if existing != sid]
        targets.append(sid)

    # A stored limit error can keep the UI banner stuck even after the network
    # identity rotates; strip those records as soon as a wall triggers.
    _clear_stored_limit_errors()

    # Detect active egress mode and scope.
    mode = "warp"
    scope = "isolated"
    try:
        from proxy_chain import get_egress_config
        cfg = get_egress_config()
        mode = str(cfg.get("mode", "warp") or "warp").lower()
        scope = str(cfg.get("warp_scope", "isolated") or "isolated").lower()
    except Exception:
        pass
    if scope not in ("isolated", "tun"):
        scope = "isolated"

    # 1. Tor Network mode: rotate Tor circuit to get a fresh exit node IP
    if mode == "tor":
        append_log(GUARD_LOG_FILE, "wall detected in Tor mode — rotating circuit for fresh exit identity")
        try:
            from tor_manager import get_active_tor_target, rotate_tor_circuit, start_portable_tor
            if not get_active_tor_target():
                ok_start, msg_start = start_portable_tor()
                append_log(GUARD_LOG_FILE, f"Tor was not running — start: {msg_start}")
                if not ok_start:
                    cd = _mark_failed_attempt(state, now)
                    append_log(GUARD_LOG_FILE, f"Tor start failed; retry in {cd}s")
                    return
            ok, msg = rotate_tor_circuit()
        except Exception as exc:
            append_log(GUARD_LOG_FILE, f"Tor rotation error: {exc}")
            cd = _mark_failed_attempt(state, now)
            append_log(GUARD_LOG_FILE, f"Tor rotation failed; retry in {cd}s")
            return
        if not ok:
            cd = _mark_failed_attempt(state, now)
            append_log(GUARD_LOG_FILE, f"Tor rotation failed: {msg} (retry in {cd}s)")
            return
        done_at = time.time()
        cd = _next_cooldown(state, done_at)
        state["last_hop"] = int(now)
        state["last_hop_done_at"] = done_at
        state["hops"] = int(state.get("hops", 0) or 0) + 1
        state["suppress_wall_until"] = 0.0
        state["pending_session"] = ""
        state["pending_sessions"] = []
        if queue_resume:
            _queue_auto_resume(state, sid, targets)
        _save_state(state)
        append_log(GUARD_LOG_FILE, f"Tor rotated #{state['hops']}: {msg} (next cooldown {cd}s)")
        # A client retry can store a fresh limit error while the hop is in flight.
        _clear_stored_limit_errors()
        _maybe_auto_deep_reset(state)
        return

    # 2. Custom Proxy mode: cycle proxy node in pool
    if mode == "custom":
        append_log(GUARD_LOG_FILE, "wall detected in Custom Proxy mode — cycling proxy node")
        try:
            from proxy_chain import rotate_custom_proxy
            ok, msg = rotate_custom_proxy()
        except Exception as exc:
            append_log(GUARD_LOG_FILE, f"Custom proxy rotation error: {exc}")
            cd = _mark_failed_attempt(state, now)
            append_log(GUARD_LOG_FILE, f"Custom proxy rotation failed; retry in {cd}s")
            return
        if not ok:
            cd = _mark_failed_attempt(state, now)
            append_log(GUARD_LOG_FILE, f"Custom proxy rotation failed: {msg} (retry in {cd}s)")
            return
        done_at = time.time()
        cd = _next_cooldown(state, done_at)
        state["last_hop"] = int(now)
        state["last_hop_done_at"] = done_at
        state["hops"] = int(state.get("hops", 0) or 0) + 1
        state["suppress_wall_until"] = 0.0
        state["pending_session"] = ""
        state["pending_sessions"] = []
        if queue_resume:
            _queue_auto_resume(state, sid, targets)
        _save_state(state)
        append_log(GUARD_LOG_FILE, f"Custom proxy rotated #{state['hops']}: {msg} (next cooldown {cd}s)")
        _clear_stored_limit_errors()
        _maybe_auto_deep_reset(state)
        return

    # 3. WARP / Clean Endpoint mode: verify WARP health before rotating its /64
    if not warp_bin or not Path(warp_bin).is_file():
        warp_bin = find_warp_cli()
    if not warp_bin:
        cd = _mark_failed_attempt(state, now)
        append_log(GUARD_LOG_FILE, f"wall detected but warp-cli is not installed for WARP rotation (retry in {cd}s)")
        return

    if not warp_scope_ready(warp_bin, scope, check_socks=True):
        # Try a single guarded repair; persistent failures are handled by keeper
        # backoff, so do not rotate/blacklist while WARP itself is unhealthy.
        try:
            from warp_keeper import ensure_connected
            ensure_connected(warp_bin, force=False)
        except Exception:
            pass
        if not warp_scope_ready(warp_bin, scope, check_socks=True):
            cd = _mark_failed_attempt(state, now)
            append_log(
                GUARD_LOG_FILE,
                f"wall seen but WARP ({scope}) tunnel is not ready — skipping rotation (retry in {cd}s)",
            )
            return

    old_v6 = get_egress_v6(timeout=8.0) or (get_warp_local_v6() or "")
    append_log(GUARD_LOG_FILE, f"wall detected — rotating WARP /64 (was: {old_v6 or '?'})")
    # Remember both the last guard-selected /64 (in case a manual hop changed
    # egress since) and the current observed one before selecting a new prefix.
    _blacklist_add(state, str(state.get("current") or ""))
    _blacklist_add(state, old_v6)
    _save_state(state)

    new_v6 = ""
    tunnel_failed = False
    with keeper_pause_ctx("zen-guard", seconds=300):
        for attempt in range(1, MAX_HOP_TRIES + 1):
            # Same primitives/registration retry depth as the manual
            # opencode-unlimited-hop (zen_hop.py) command.
            cand = hop_once(warp_bin, max_reg_tries=5)
            if not cand:
                # Stop immediately on a tunnel/registration failure instead of
                # hammering WARP with repeated re-registration attempts.
                append_log(
                    GUARD_LOG_FILE,
                    f"try {attempt}: tunnel/registration repair failed — stopping this rotation cycle",
                )
                tunnel_failed = True
                break
            if _is_burnt(state, cand):
                append_log(
                    GUARD_LOG_FILE,
                    f"try {attempt}: cloudflare returned a blacklisted /64 ({cand}) — again",
                )
                continue
            new_v6 = cand
            break

        if not new_v6 and not tunnel_failed:
            append_log(
                GUARD_LOG_FILE,
                "all attempts returned blacklisted /64s — refusing to reuse a used IP; wall stays queued",
            )

    if new_v6:
        done_at = time.time()
        cd = _next_cooldown(state, done_at)
        state["last_hop"] = int(now)
        state["last_hop_done_at"] = done_at
        state["current"] = new_v6
        state["hops"] = int(state.get("hops", 0) or 0) + 1
        state["suppress_wall_until"] = 0.0
        state["pending_session"] = ""
        state["pending_sessions"] = []
        if queue_resume:
            _queue_auto_resume(state, sid, targets)
        _blacklist_add(state, new_v6)
        _save_state(state)
        append_log(
            GUARD_LOG_FILE,
            f"rotated #{state['hops']}: {old_v6} -> {new_v6} ✓ (next cooldown {cd}s)",
        )
        try:
            from ouc_common import LANE_DIR
            (LANE_DIR / "edge_reroll").write_text(str(time.time()), encoding="utf-8")
        except Exception:
            pass
        # A client retry can store a fresh limit error while the hop is in flight.
        _clear_stored_limit_errors()
        _maybe_auto_deep_reset(state)
    else:
        cd = _mark_failed_attempt(state, time.time())
        append_log(
            GUARD_LOG_FILE,
            f"rotation failed — keeper will keep the tunnel alive, retrying after {cd}s cooldown",
        )


def _attempt_rotation(
    state: dict,
    warp_bin: str | None,
    session_id: str = "",
    session_ids: list[str] | None = None,
) -> None:
    """Rotate once; if anything unexpected raises, keep the wall queued for retry."""
    try:
        if session_ids is None:
            _rotate(state, warp_bin, session_id)
        else:
            _rotate(state, warp_bin, session_id, session_ids)
    except Exception as exc:
        append_log(GUARD_LOG_FILE, f"rotation error: {exc}")
        cd = _mark_failed_attempt(state, time.time())
        append_log(
            GUARD_LOG_FILE,
            f"rotation failed unexpectedly — wall stays queued; retrying after {cd}s cooldown",
        )


def _periodic_hop_due(state: dict, now: float, cooldown_until: float) -> bool:
    """True when the 20-minute periodic hop interval has elapsed cleanly.

    Blocked by: a queued wall rotation, a pending auto-resume, or an active
    cooldown. Any successful hop (wall or periodic) resets the clock via
    `last_hop_done_at`/`last_hop`.
    """
    if state.get("pending_wall"):
        return False
    try:
        resume_due = float(state.get("resume_due_at", 0) or 0)
    except (TypeError, ValueError):
        resume_due = 0.0
    if resume_due > 0:
        return False
    if now < cooldown_until:
        return False
    try:
        done_at = float(state.get("last_hop_done_at", 0) or 0)
    except (TypeError, ValueError):
        done_at = 0.0
    try:
        last_hop = float(state.get("last_hop", 0) or 0)
    except (TypeError, ValueError):
        last_hop = 0.0
    last = max(done_at, last_hop)
    return last <= 0 or now - last >= PERIODIC_HOP_SECONDS


def _maybe_periodic_hop(
    state: dict,
    warp_bin: str | None,
    now: float,
    cooldown_until: float,
) -> bool:
    """Run the periodic 20-minute hop when due and nothing is running.

    Returns True when this poll has been handled (hop ran, or failed with
    backoff) and the caller should skip wall-rotation handling this round.
    Blocked-by-activity stays silent — it recurs every poll while work runs.
    A failed periodic hop backs off like a wall failure but never sets
    pending_wall: nothing is waiting on a limit, so no phantom wall rotation
    follows when the cooldown ends; the interval simply retries later.
    """
    if not _periodic_hop_due(state, now, cooldown_until):
        return False
    if _any_session_active():
        return False
    append_log(
        GUARD_LOG_FILE,
        "periodic hop due (20m since last hop) — nothing running, rotating",
    )
    try:
        _rotate(state, warp_bin, "", [], queue_resume=False)
    except Exception as exc:
        append_log(GUARD_LOG_FILE, f"periodic rotation error: {exc}")
        cd = _mark_failed_attempt(state, now)
        state["pending_wall"] = False
        _save_state(state)
        append_log(
            GUARD_LOG_FILE,
            f"periodic hop failed — retrying after {cd}s cooldown",
        )
        return True
    # _rotate failure branches back off via _mark_failed_attempt instead of
    # raising, leaving pending_wall set. Success clears it via _next_cooldown,
    # so a still-set flag here means the hop failed: clear it so no phantom
    # wall rotation (or spurious continue) follows when the cooldown ends.
    if state.get("pending_wall"):
        state["pending_wall"] = False
        _save_state(state)
        append_log(
            GUARD_LOG_FILE,
            "periodic hop failed — retrying after cooldown",
        )
    return True


def main() -> int:
    ensure_dirs()
    mutex = acquire_mutex("OpencodeUnlimitedGuard")
    if mutex is None:
        return 0

    warp_bin = find_warp_cli()
    state = _load_state()
    append_log(
        GUARD_LOG_FILE,
        f"guard up (poll {POLL_SECONDS}s, cooldown {COOLDOWN_SECONDS}s, warp={'found' if warp_bin else 'none'})",
    )
    # Clean any stale stored free-limit errors left from before this start.
    _clear_stored_limit_errors()
    if not state.get("stream_incomplete_init"):
        try:
            _init_stream_incomplete_watermark(state)
            _save_state(state)
        except Exception as exc:
            append_log(GUARD_LOG_FILE, f"stream resume init note: {exc}")
    last_stored_cleanup = time.monotonic()

    while True:
        time.sleep(POLL_SECONDS)
        try:
            # Re-detect warp-cli if it was uninstalled/reinstalled while the
            # guard was already running (do not stay stuck with warp=none).
            if not warp_bin or not Path(warp_bin).is_file():
                fresh_warp = find_warp_cli()
                if fresh_warp != warp_bin:
                    warp_bin = fresh_warp
                    append_log(
                        GUARD_LOG_FILE,
                        f"warp-cli re-detected: {warp_bin or 'not found'}",
                    )
            # Even if log detection was missed (truncated log, restart), strip
            # stale stored limit errors periodically so the banner cannot stick.
            if time.monotonic() - last_stored_cleanup >= STORED_CLEANUP_INTERVAL_SECONDS:
                _clear_stored_limit_errors()
                last_stored_cleanup = time.monotonic()
            with state_file_lock():
                _reload_shared_fields(state)
                wall_events = _read_new_log_wall_events(state)
                wall = _process_wall_events(state, wall_events)
                stream_sessions = _read_new_incomplete_stream_sessions(state)
                if stream_sessions and _auto_resume_enabled():
                    append_log(
                        GUARD_LOG_FILE,
                        "[auto-resume] stream ended without finish_reason — queued "
                        f"continue for {', '.join(stream_sessions)}",
                    )
                    _queue_auto_resume(state, "", stream_sessions)
                _save_state_locked(state)
            now = time.time()
            # Per-session resume timers are independent of wall/cooldown state:
            # a wall for another session must never hold back a due continue.
            _dispatch_due_auto_resume(state, now)
            cooldown_until = float(state.get("cooldown_until", 0) or 0)
            # Respect both adaptive cooldown and the minimum interval since the
            # last hop (including manual UI hops that only update last_hop).
            last_hop = float(state.get("last_hop", 0) or 0)
            if last_hop > 0:
                cooldown_until = max(cooldown_until, last_hop + COOLDOWN_SECONDS)
            # Periodic 20m hop: only on a wall-free poll (a real wall this
            # round takes the normal resume path below and resets the clock).
            if not wall and _maybe_periodic_hop(state, warp_bin, now, cooldown_until):
                continue
            # A wall logged during cooldown stays queued until rotation is allowed.
            if not wall and state.get("pending_wall") and now >= cooldown_until:
                wall = True
            if not wall:
                continue
            if now < cooldown_until:
                if not state.get("pending_wall"):
                    state["pending_wall"] = True
                    _save_state(state)
                    append_log(
                        GUARD_LOG_FILE,
                        f"wall seen but in cooldown ({int(cooldown_until - now)}s left) — will rotate when cooldown ends",
                    )
                continue
            pending_session = str(state.get("pending_session", "") or "").strip()
            pending_sessions = _unique_session_ids(state.get("pending_sessions"))
            if pending_session and pending_session not in pending_sessions:
                pending_sessions.append(pending_session)
            if not pending_session and pending_sessions:
                pending_session = pending_sessions[-1]
            state["pending_wall"] = False
            _save_state(state)
            _attempt_rotation(state, warp_bin, pending_session, pending_sessions)
        except Exception as exc:
            append_log(GUARD_LOG_FILE, f"guard error: {exc}")


if __name__ == "__main__":
    raise SystemExit(main())
