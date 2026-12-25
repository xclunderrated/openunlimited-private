"""Auto-Resume module for OpenCode Unlimited.

Automatically detects when a rate limit is bypassed, and dispatches a 'continue'
action to the active OpenCode session (via a keystroke to the OpenCode GUI /
terminal when available, or through a proxied OpenCode CLI run as a fallback),
so the model continues generating autonomously while the user is away from their PC.
"""

from __future__ import annotations

import base64
import json
import os
import sqlite3
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from ouc_common import (
    LANE_DIR,
    SERVICE_PROXY_PORT,
    find_opencode_cli,
    named_mutex_lock,
    state_file_lock,
    write_json_atomic,
)

AUTO_RESUME_FLAG = LANE_DIR / "auto_resume.flag"
AUTO_RESUME_STATE_FILE = LANE_DIR / "auto_resume_state.json"
AUTO_RESUME_MIN_INTERVAL = 12.0
AUTO_RESUME_API_RETRY_SECONDS = 7.0
AUTO_RESUME_PENDING_TTL_SECONDS = 300.0


def _opencode_home() -> Path:
    return Path.home()


def _opencode_db_path() -> Path:
    data_home = Path(os.environ.get("XDG_DATA_HOME") or (_opencode_home() / ".local" / "share"))
    return data_home / "opencode" / "opencode.db"


def _opencode_service_files() -> list[Path]:
    """Candidate OpenCode service registration files, newest format first."""
    files: list[Path] = []
    env_file = os.environ.get("OPENCODE_SERVICE_FILE", "").strip()
    if env_file:
        files.append(Path(env_file))
    home = _opencode_home()
    state_home = Path(os.environ.get("XDG_STATE_HOME") or (home / ".local" / "state"))
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
    data_home = Path(os.environ.get("XDG_DATA_HOME") or (home / ".local" / "share"))
    files.extend(
        [
            state_home / "opencode" / "service.json",
            data_home / "opencode" / "service.json",
            config_home / "opencode" / "service.json",
        ]
    )
    seen: set[str] = set()
    unique: list[Path] = []
    for path in files:
        key = str(path).lower()
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def is_auto_resume_enabled() -> bool:
    """Return True if auto-resume is enabled (default is enabled)."""
    if AUTO_RESUME_FLAG.is_file():
        try:
            return AUTO_RESUME_FLAG.read_text(encoding="utf-8").strip() != "0"
        except Exception:
            return True
    return True


def set_auto_resume(enable: bool) -> None:
    """Enable or disable the auto-resume feature."""
    LANE_DIR.mkdir(parents=True, exist_ok=True)
    AUTO_RESUME_FLAG.write_text("1\n" if enable else "0\n", encoding="utf-8")


def _query_session_db(where: str, params: tuple = ()) -> tuple[str, str, str] | None:
    db_path = _opencode_db_path()
    if not db_path.is_file():
        return None
    conn = None
    try:
        # Read-only connection: never lock or modify the live OpenCode database.
        conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=3.0)
        cur = conn.cursor()
        row = None
        for table in ("session_v2", "session"):
            try:
                cur.execute(
                    f"SELECT id, directory, title FROM {table} {where} LIMIT 1",
                    params,
                )
                row = cur.fetchone()
                if row:
                    break
            except sqlite3.Error:
                continue
        if row and row[0]:
            return str(row[0]), str(row[1] or ""), str(row[2] or "")
    except Exception:
        pass
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return None


def get_latest_session_info() -> tuple[str, str, str] | None:
    """Query opencode.db for the most recently active non-archived root session.

    Returns (session_id, directory, title) or None.
    """
    # Prefer root sessions; fall back to any session for older schemas/data.
    info = _query_session_db(
        "WHERE time_archived IS NULL AND parent_id IS NULL "
        "ORDER BY time_updated DESC"
    )
    if info:
        return info
    return _query_session_db(
        "WHERE time_archived IS NULL ORDER BY time_updated DESC"
    )


def get_session_info(session_id: str) -> tuple[str, str, str] | None:
    """Look up a specific session's (id, directory, title) in opencode.db."""
    if not session_id:
        return None
    return _query_session_db("WHERE id = ?", (session_id,))


def discover_opencode_service() -> dict | None:
    """Read the local OpenCode server registration (URL, password, PID)."""
    best: dict | None = None
    fallback_password = ""
    fallback_pid = 0
    fallback_version = ""
    for path in _opencode_service_files():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        candidate_url = (
            data.get("url")
            or data.get("serverURL")
            or data.get("server_url")
            or data.get("baseUrl")
            or ""
        )
        candidate_pw = data.get("password") or data.get("token") or ""
        candidate_pw = candidate_pw if isinstance(candidate_pw, str) else ""
        candidate_pid = 0
        try:
            candidate_pid = int(data.get("pid") or 0)
        except Exception:
            pass
        candidate_version = str(data.get("version") or "")
        if candidate_pw and not fallback_password:
            fallback_password = candidate_pw
        if candidate_pid and not fallback_pid:
            fallback_pid = candidate_pid
        if candidate_version and not fallback_version:
            fallback_version = candidate_version
        if not isinstance(candidate_url, str) or not candidate_url.strip():
            continue
        candidate_url = candidate_url.strip()
        if not candidate_url.lower().startswith(("http://", "https://")):
            candidate_url = "http://" + candidate_url
        record = {
            "url": candidate_url.rstrip("/"),
            "password": candidate_pw,
            "pid": candidate_pid,
            "version": candidate_version,
        }
        if record["password"]:
            return record
        if best is None:
            best = record
    if best is None:
        return None
    if not best["password"]:
        best["password"] = fallback_password
    if not best["pid"]:
        best["pid"] = fallback_pid
    if not best["version"]:
        best["version"] = fallback_version
    return best


def _api_request(
    service: dict,
    method: str,
    path: str,
    payload: dict | None = None,
    timeout: float = 5.0,
) -> tuple[int, object, str]:
    """Call the local OpenCode HTTP API without going through any HTTP proxy."""
    base = str(service.get("url") or "").rstrip("/")
    if not base:
        return 0, None, "OpenCode service URL is missing"
    url = base + path
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    password = str(service.get("password") or "")
    if password:
        token = base64.b64encode(f"opencode:{password}".encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {token}"

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    last_error = ""
    for auth_try in range(2):
        req = urllib.request.Request(url, data=data, headers=dict(headers), method=method.upper())
        try:
            with opener.open(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            try:
                raw = exc.read()
            except Exception:
                raw = b""
            if status == 401 and auth_try == 0 and password:
                # Older builds accepted a bearer token instead of basic auth.
                headers["Authorization"] = f"Bearer {password}"
                continue
            body = _decode_api_body(raw)
            message = ""
            if isinstance(body, dict):
                message = str(body.get("message") or body.get("_tag") or "")
            return status, body, message or f"HTTP {status}"
        except Exception as exc:
            last_error = str(exc)
            return 0, None, last_error
        body = _decode_api_body(raw)
        return status, body, ""
    return 0, None, last_error or "request failed"


def _decode_api_body(raw: bytes) -> object:
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8", errors="replace"))
    except Exception:
        return raw.decode("utf-8", errors="replace")


def get_latest_session_via_api(service: dict) -> tuple[str, str, str] | None:
    """Ask the running OpenCode service for the newest active root session."""
    try:
        status, body, _ = _api_request(
            service,
            "GET",
            "/api/session?limit=10&order=desc&parentID=null&archived=false",
            timeout=3.0,
        )
    except Exception:
        return None
    if status != 200 or not isinstance(body, dict):
        return None
    items = body.get("data")
    if not isinstance(items, list):
        return None
    for item in items:
        if not isinstance(item, dict):
            continue
        sid = item.get("id")
        if not isinstance(sid, str) or not sid.startswith("ses_"):
            continue
        location = item.get("location")
        directory = ""
        if isinstance(location, dict):
            directory = str(location.get("directory") or "")
        title = str(item.get("title") or "")
        return sid, directory, title
    return None


def _load_dispatch_state() -> dict:
    try:
        if AUTO_RESUME_STATE_FILE.is_file():
            data = json.loads(AUTO_RESUME_STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _record_dispatch(method: str, session_id: str = "", pid: int = 0) -> None:
    try:
        with state_file_lock():
            st = _load_dispatch_state()
            st.update(
                {
                    "last_dispatch": time.time(),
                    "last_method": method,
                    "last_session": session_id,
                    "last_pid": int(pid or 0),
                }
            )
            st.pop("pending_message", None)
            write_json_atomic(AUTO_RESUME_STATE_FILE, st)
    except Exception:
        pass


def _recently_dispatched() -> float:
    st = _load_dispatch_state()
    try:
        last = float(st.get("last_dispatch", 0) or 0)
    except Exception:
        last = 0.0
    return max(0.0, AUTO_RESUME_MIN_INTERVAL - (time.time() - last))


def _get_or_create_message_id(session_id: str) -> str:
    """Reuse an idempotent prompt ID until it succeeds so retries never duplicate."""
    try:
        with state_file_lock():
            st = _load_dispatch_state()
            pending = st.get("pending_message")
            if isinstance(pending, dict):
                try:
                    age = time.time() - float(pending.get("created", 0) or 0)
                except Exception:
                    age = AUTO_RESUME_PENDING_TTL_SECONDS + 1
                if (
                    pending.get("session_id") == session_id
                    and pending.get("id")
                    and age < AUTO_RESUME_PENDING_TTL_SECONDS
                ):
                    return str(pending["id"])
            message_id = f"msg_{uuid.uuid4().hex}"
            st["pending_message"] = {
                "session_id": session_id,
                "id": message_id,
                "created": time.time(),
            }
            write_json_atomic(AUTO_RESUME_STATE_FILE, st)
            return message_id
    except Exception:
        return f"msg_{uuid.uuid4().hex}"


def _clear_pending_message(message_id: str = "") -> None:
    try:
        with state_file_lock():
            st = _load_dispatch_state()
            pending = st.get("pending_message")
            if not isinstance(pending, dict):
                return
            if not message_id or pending.get("id") == message_id:
                st.pop("pending_message", None)
                write_json_atomic(AUTO_RESUME_STATE_FILE, st)
    except Exception:
        pass


def _prompt_session_via_api(service: dict, session_id: str) -> tuple[str, str]:
    """POST 'continue' to a session via the OpenCode API with safe retries.

    Returns (outcome, message) where outcome is one of:
    ok, not_found, permanent, unreachable, error.
    """
    if not session_id:
        return "not_found", "No OpenCode session to resume."
    if not service or not service.get("url"):
        return "unreachable", "OpenCode local service not found."
    path = f"/api/session/{urllib.parse.quote(session_id, safe='')}/prompt"
    message_id = _get_or_create_message_id(session_id)
    payload = {
        "id": message_id,
        "text": "continue",
        "resume": True,
        "delivery": "steer",
    }
    deadline = time.monotonic() + AUTO_RESUME_API_RETRY_SECONDS
    attempt = 0
    last_msg = "OpenCode API request failed"
    while True:
        attempt += 1
        status, body, error = _api_request(
            service,
            "POST",
            path,
            payload=payload,
            timeout=4.0,
        )
        if status in (200, 201, 202, 204):
            _clear_pending_message(message_id)
            return "ok", f"sent API 'continue' to session {session_id[:8]}..."
        if status == 404:
            _clear_pending_message(message_id)
            return "not_found", f"session {session_id[:8]}... not found in OpenCode service"
        if status in (400, 401, 403, 409, 422):
            _clear_pending_message(message_id)
            return "permanent", f"OpenCode API rejected 'continue' for {session_id[:8]}...: {error or status}"
        last_msg = f"OpenCode API error for {session_id[:8]}...: {error or status}"
        if time.monotonic() >= deadline:
            outcome = "unreachable" if status == 0 else "error"
            return outcome, last_msg
        time.sleep(min(0.5 * attempt, 1.5))


def send_continue_via_api(
    session_id: str,
    service: dict | None = None,
) -> tuple[bool, str]:
    """Send 'continue' directly through the shared local OpenCode service API."""
    svc = service or discover_opencode_service()
    if not svc:
        return False, "OpenCode local service not found."
    outcome, msg = _prompt_session_via_api(svc, session_id)
    return outcome == "ok", msg


_GOAL_KEY_PREFIX = f"plugin:{'opencode.goal'.encode('utf-16-be').hex()}:session:"


def _goal_storage_key(session_id: str) -> str:
    # OpenCode's built-in goal plugin stores state under
    # plugin:<utf16be hex of plugin id>:session:<sessionID>.
    return f"{_GOAL_KEY_PREFIX}{session_id}"


def get_goal_state(session_id: str) -> dict | None:
    """Read the session's /goal state from OpenCode's storage table (read-only)."""
    if not session_id:
        return None
    db_path = _opencode_db_path()
    if not db_path.is_file():
        return None
    conn = None
    try:
        conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=3.0)
        cur = conn.cursor()
        row = cur.execute(
            "SELECT value FROM kv WHERE key = ?",
            (_goal_storage_key(session_id),),
        ).fetchone()
        if not row or not row[0]:
            return None
        value = row[0]
        if isinstance(value, bytes):
            value = value.decode("utf-8", errors="replace")
        data = json.loads(value)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return None


def list_goal_states() -> list[tuple[str, dict]]:
    """Read every /goal state row from OpenCode's storage table (read-only)."""
    db_path = _opencode_db_path()
    if not db_path.is_file():
        return []
    conn = None
    rows: list[tuple[object, object]] = []
    try:
        conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=3.0)
        cur = conn.cursor()
        rows = cur.execute(
            "SELECT key, value FROM kv WHERE substr(key, 1, ?) = ?",
            (len(_GOAL_KEY_PREFIX), _GOAL_KEY_PREFIX),
        ).fetchall()
    except Exception:
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    goals: list[tuple[str, dict]] = []
    for key, value in rows or []:
        try:
            if isinstance(key, bytes):
                key = key.decode("utf-8", errors="replace")
            if not isinstance(key, str) or not key.startswith(_GOAL_KEY_PREFIX):
                continue
            session_id = key[len(_GOAL_KEY_PREFIX):]
            if not session_id:
                continue
            if isinstance(value, bytes):
                value = value.decode("utf-8", errors="replace")
            data = json.loads(value)
            if isinstance(data, dict):
                goals.append((session_id, data))
        except Exception:
            continue
    goals.sort(key=lambda item: item[0])
    return goals


def _goal_should_auto_resume(goal: dict | None) -> bool:
    """Resume goals that were paused because the session failed or restarted."""
    if not isinstance(goal, dict):
        return False
    if str(goal.get("status") or "").lower() != "paused":
        return False
    reason = str(goal.get("reason") or "").strip().lower()
    if not reason:
        return True
    # Only auto-resume reasons the goal plugin itself emits for infrastructure
    # failures. Explicit user pauses and goal-reviewer verdicts (which may
    # contain arbitrary text such as "error") must never be overridden.
    if reason.startswith("the session failed"):
        return True
    if "server restarted" in reason:
        return True
    if reason.startswith("the goal stopped after an error"):
        return True
    return False


def resume_goal_via_api(service: dict, session_id: str) -> tuple[bool, str]:
    """Run `/goal resume` on a paused goal through the OpenCode service API."""
    if not service or not service.get("url") or not session_id:
        return False, "OpenCode service unavailable for goal resume."
    path = f"/api/session/{urllib.parse.quote(session_id, safe='')}/command"
    payload = {"name": "goal", "text": "resume", "delivery": "steer"}
    deadline = time.monotonic() + 4.0
    attempt = 0
    last_error = ""
    while True:
        attempt += 1
        status, body, error = _api_request(
            service,
            "POST",
            path,
            payload=payload,
            timeout=4.0,
        )
        if status in (200, 201, 202, 204):
            return True, f"resumed /goal for session {session_id[:8]}..."
        if status in (400, 401, 403, 404, 409, 422):
            return False, f"/goal resume not applied for {session_id[:8]}...: {error or status}"
        if status == 500:
            message = ""
            if isinstance(body, dict):
                message = str(body.get("message") or "")
            # Typical when the goal is no longer paused (already resumed).
            if "no paused goal" in (message or error).lower():
                current = get_goal_state(session_id)
                if isinstance(current, dict) and str(current.get("status") or "").lower() == "active":
                    return True, f"/goal already active for session {session_id[:8]}..."
                return False, f"/goal not paused for session {session_id[:8]}...: {message or error or status}"
            last_error = message or error or str(status)
        else:
            last_error = error or str(status)
        if time.monotonic() >= deadline:
            return False, f"/goal resume failed for {session_id[:8]}...: {last_error}"
        time.sleep(min(0.5 * attempt, 1.5))


def resume_goal_if_needed(service: dict, session_id: str) -> str:
    """Resume a failure-paused /goal for this session, returning a log suffix."""
    try:
        goal = get_goal_state(session_id)
        if not _goal_should_auto_resume(goal):
            return ""
        ok, msg = resume_goal_via_api(service, session_id)
        return f"; {msg}" if ok else f"; note: {msg}"
    except Exception as exc:
        return f"; goal resume note: {exc}"


def resume_all_paused_goals(service: dict, primary_session_id: str = "") -> str:
    """Resume every safe-to-resume paused /goal across all OpenCode sessions."""
    if not service or not service.get("url"):
        return ""
    notes: list[str] = []
    seen: set[str] = set()

    def attempt(session_id: str, goal: dict | None) -> None:
        sid = str(session_id or "")
        if not sid or sid in seen or not _goal_should_auto_resume(goal):
            return
        seen.add(sid)
        try:
            ok, msg = resume_goal_via_api(service, sid)
        except Exception as exc:
            ok, msg = False, f"/goal resume error for {sid[:8]}...: {exc}"
        notes.append(msg if ok else f"goal note: {msg}")

    try:
        if primary_session_id:
            attempt(primary_session_id, get_goal_state(primary_session_id))
    except Exception as exc:
        notes.append(f"goal state note: {exc}")
    try:
        for sid, goal in list_goal_states():
            attempt(sid, goal)
    except Exception as exc:
        notes.append(f"goal scan note: {exc}")
    return ("; " + "; ".join(notes)) if notes else ""


def _find_running_resume(session_id: str = "") -> int | None:
    """Return PID of an already-running CLI resume process, if any."""
    target = (session_id or "").lower()

    def _matches(pid: int, name: str, raw_args: list) -> bool:
        if pid == os.getpid():
            return False
        if "opencode" not in name and "bun" not in name and "node" not in name:
            return False
        args = [str(a).lower() for a in raw_args]
        if "run" not in args or "continue" not in args:
            return False
        joined = " ".join(args)
        if target and target in joined and ("--session" in args or "-s" in args):
            return True
        return "--continue" in args or "-c" in args

    try:
        import psutil
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            if _matches(
                int(proc.info["pid"]),
                (proc.info.get("name") or "").lower(),
                proc.info.get("cmdline") or [],
            ):
                return int(proc.info["pid"])
        return None
    except Exception:
        pass

    if os.name != "nt":
        try:
            for entry in Path("/proc").iterdir():
                if not entry.name.isdigit():
                    continue
                pid = int(entry.name)
                try:
                    cmdline = (entry / "cmdline").read_bytes().split(b"\0")
                    raw_args = [a.decode("utf-8", errors="ignore") for a in cmdline if a]
                    if not raw_args:
                        continue
                    name = Path(raw_args[0]).name.lower()
                    if _matches(pid, name, raw_args):
                        return pid
                except Exception:
                    continue
        except Exception:
            pass
    return None


def _proxy_env() -> dict[str, str]:
    """Environment forcing OpenCode CLI traffic through the local WARP lane proxy."""
    proxy_url = f"http://127.0.0.1:{SERVICE_PROXY_PORT}"
    env = os.environ.copy()
    for key in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
        env[key] = proxy_url
    for key in ("NO_PROXY", "no_proxy"):
        env[key] = "127.0.0.1,localhost,::1"
    for key in ("ALL_PROXY", "all_proxy"):
        env.pop(key, None)
    return env


def send_continue_keystroke() -> bool:
    """Send 'continue{ENTER}' to any active OpenCode Desktop or terminal window."""
    # 1. Native Windows Win32 API window focus and key dispatch
    try:
        import ctypes
        from ctypes import wintypes

        from ouc_common import BRAND

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.BringWindowToTop.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        target_hwnds: list[tuple[int, str, str, int]] = []
        brand_key = BRAND.replace("-", "").replace(" ", "")
        browser_names = (
            "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe",
            "opera.exe", "vivaldi.exe", "explorer.exe",
        )

        def _matches_brand(text: str) -> bool:
            return brand_key in text.lower().replace("-", "").replace(" ", "")

        def _enum_cb(hwnd, _):
            if user32.IsWindowVisible(hwnd):
                length = user32.GetWindowTextLengthW(hwnd)
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value
                low_title = title.lower()
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                pname = ""
                pexe = ""
                try:
                    import psutil
                    proc = psutil.Process(pid.value)
                    pname = proc.name().lower()
                    pexe = (proc.exe() or "").lower()
                except Exception:
                    pass
                # Never send keystrokes to our own control center or unrelated apps.
                if (
                    pid.value == os.getpid()
                    or pname in browser_names
                    or _matches_brand(title)
                    or _matches_brand(pname)
                    or _matches_brand(pexe)
                ):
                    return True
                if "opencode" in pname or "opencode" in low_title:
                    target_hwnds.append((hwnd, title, pname, pid.value))
            return True

        CB_TYPE = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows(CB_TYPE(_enum_cb), 0)

        ps_send = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "[System.Windows.Forms.SendKeys]::SendWait('continue{ENTER}')"
        )

        for hwnd, title, pname, pid in target_hwnds:
            # Bring the OpenCode window to the foreground and verify it worked
            # before typing, so keystrokes can never leak into another window.
            try:
                fg = user32.GetForegroundWindow()
                fg_thread = user32.GetWindowThreadProcessId(fg, None) if fg else 0
                cur_thread = kernel32.GetCurrentThreadId()
                attached = False
                if fg_thread and fg_thread != cur_thread:
                    attached = bool(user32.AttachThreadInput(fg_thread, cur_thread, True))
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
                if attached:
                    user32.AttachThreadInput(fg_thread, cur_thread, False)
            except Exception:
                pass
            time.sleep(0.3)
            try:
                if user32.GetForegroundWindow() != hwnd:
                    continue
            except Exception:
                continue
            try:
                res = subprocess.run(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_send],
                    capture_output=True,
                    creationflags=0x08000000,
                    timeout=4.0,
                )
                if res.returncode == 0:
                    return True
            except Exception:
                continue
        return False
    except Exception:
        return False


def _session_activity_since(service: dict, session_id: str, since: float) -> str:
    """Return why the target session no longer needs auto-resume, if any.

    A manual user `continue` (or any other user message) after the wall was
    queued makes the pending auto-resume redundant. Assistant output, error,
    and idle marker rows alone do not prove the session was resumed. API/network
    hiccups are treated as "no evidence" so real resumes are never blocked by
    a failed probe.
    """
    if since <= 0:
        return ""
    try:
        status, body, _ = _api_request(service, "GET", "/api/session/active", timeout=3.0)
        if status == 200 and isinstance(body, dict):
            active = body.get("data")
            if isinstance(active, dict):
                entry = active.get(session_id)
                state = entry.get("type") if isinstance(entry, dict) else entry
                if isinstance(state, str) and state.strip().lower() in (
                    "running",
                    "busy",
                    "working",
                ):
                    return "is already running"
    except Exception:
        pass
    try:
        path = f"/api/session/{urllib.parse.quote(session_id, safe='')}/message"
        status, body, _ = _api_request(service, "GET", path, timeout=5.0)
        if status == 200 and isinstance(body, dict):
            messages = body.get("data")
            if isinstance(messages, list):
                cutoff_ms = since * 1000.0
                for item in messages:
                    if not isinstance(item, dict):
                        continue
                    if str(item.get("type") or "").strip().lower() != "user":
                        continue
                    meta = item.get("time")
                    created = meta.get("created") if isinstance(meta, dict) else None
                    if isinstance(created, (int, float)) and created > cutoff_ms:
                        return "has newer session activity"
    except Exception:
        pass
    return ""


def has_active_sessions() -> bool:
    """Return True when any session (root or subagent child) is running.

    `/api/session/active` lists child sessions too, so any entry with an
    active type means real work is in flight somewhere. Fail-closed: an
    undiscoverable service, a non-200 response, or any exception returns
    True so callers never treat "could not check" as "safe to interrupt".
    Entry shapes mirror `_session_activity_since`.
    """
    try:
        service = discover_opencode_service()
        if not service:
            return True
        status, body, _ = _api_request(service, "GET", "/api/session/active", timeout=3.0)
        if status != 200 or not isinstance(body, dict):
            return True
        active = body.get("data")
        if not isinstance(active, dict):
            return True
        for entry in active.values():
            state = entry.get("type") if isinstance(entry, dict) else entry
            if not isinstance(state, str):
                # Malformed entry shape: cannot prove it is inactive, so
                # fail closed rather than risk hopping under unknown work.
                return True
            if state.strip().lower() in (
                "running",
                "busy",
                "working",
            ):
                return True
        return False
    except Exception:
        return True


def resume_active_session(preferred_session_id: str = "", since: float = 0.0) -> tuple[bool, str]:
    """Resume the active OpenCode session with a 'continue' prompt.

    `preferred_session_id` is the session that actually hit the quota wall when
    known (parsed from OpenCode's log); otherwise the newest session is used.
    When `since` is set, skip the prompt if that session was already continued
    or became active after the wall was queued.
    """
    if not is_auto_resume_enabled():
        return False, "Auto-resume is disabled."

    with named_mutex_lock("OpencodeUnlimitedAutoResume", timeout=0.0) as acquired:
        if not acquired:
            return False, "auto-resume already in progress."

        # Guard-dispatched batches pass the queue timestamp (`since`) and must
        # reach every stopped session immediately. The interval throttle only
        # protects legacy callers that do not identify a specific batch.
        if since <= 0:
            wait_left = _recently_dispatched()
            if wait_left > 0.5:
                return False, f"auto-resume dispatched recently; waiting {int(wait_left)}s"

        oc = find_opencode_cli()
        service = discover_opencode_service()
        api_sess = get_latest_session_via_api(service) if service else None
        db_sess = get_latest_session_info()
        preferred = (preferred_session_id or "").strip()

        # Build ordered unique target IDs: the exact session that hit the wall
        # first, then the newest session reported by the service/database.
        target_ids: list[str] = []
        for candidate in (
            preferred,
            api_sess[0] if api_sess else "",
            db_sess[0] if db_sess else "",
        ):
            if candidate and candidate not in target_ids:
                target_ids.append(candidate)

        details: list[str] = []

        # 1. Primary: send 'continue' directly through the local OpenCode
        #    service API. This works for Desktop and CLI clients regardless of
        #    which window is focused (or whether the UI is open at all), and
        #    queues the message into the exact session.
        if service and target_ids:
            for sid in target_ids:
                if since > 0:
                    activity = _session_activity_since(service, sid, since)
                    if activity:
                        return True, f"skipped auto-resume: session {sid[:8]}... {activity}"
                outcome, msg = _prompt_session_via_api(service, sid)
                details.append(msg)
                if outcome == "ok":
                    goal_note = resume_all_paused_goals(service, sid)
                    _record_dispatch("api", sid)
                    return True, f"{msg}{goal_note}"
                if outcome == "not_found":
                    # Try the next candidate session.
                    continue
                # Service unreachable, auth/permission rejection, or another
                # hard error: no point spamming other session IDs here.
                break

        # Resolve metadata for fallback methods.
        sess = None
        for sid in target_ids:
            info = get_session_info(sid) or (api_sess if api_sess and api_sess[0] == sid else None) or (
                db_sess if db_sess and db_sess[0] == sid else None
            )
            if info:
                sess = info
                break
        if not sess and (api_sess or db_sess):
            sess = api_sess or db_sess

        # 2. Fallback: send keystroke to a visible/focused OpenCode window.
        if send_continue_keystroke():
            sid = sess[0] if sess else (target_ids[0] if target_ids else "")
            goal_note = resume_all_paused_goals(service, sid) if service else ""
            _record_dispatch("keystroke", sid)
            return True, f"sent keystroke 'continue' to active OpenCode window{goal_note}"

        # 3. Fallback: run the CLI resume through the local WARP lane proxy.
        #    Never fall back to an unproxied CLI spawn (that only logs more quota walls).
        if not oc or not sess:
            reason = details[-1] if details else "No active OpenCode session found."
            return False, f"No OpenCode API/window/CLI resume available: {reason}"

        sess_id, directory, title = sess
        running = _find_running_resume(sess_id)
        if running:
            _record_dispatch("cli-existing", sess_id, running)
            return True, f"CLI resume already running for session {sess_id[:8]}... (PID {running})"

        cmd = [oc, "run", "--session", sess_id, "continue"]
        cwd = directory if (directory and os.path.isdir(directory)) else None
        try:
            popen_kwargs: dict = {
                "cwd": cwd,
                "env": _proxy_env(),
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
                "close_fds": True,
            }
            if os.name == "nt":
                CREATE_NO_WINDOW = 0x08000000
                DETACHED_PROCESS = 0x00000008
                popen_kwargs["creationflags"] = CREATE_NO_WINDOW | DETACHED_PROCESS
            else:
                popen_kwargs["start_new_session"] = True
            proc = subprocess.Popen(cmd, **popen_kwargs)
            goal_note = resume_all_paused_goals(service, sess_id) if service else ""
            _record_dispatch("cli", sess_id, proc.pid)
            return True, f"dispatched proxied CLI resume to session {sess_id[:8]}... ({title or 'active'}){goal_note}"
        except Exception as exc:
            return False, f"CLI resume attempt failed: {exc}"
