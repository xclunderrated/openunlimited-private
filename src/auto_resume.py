"""Auto-Resume module for OpenCode Unlimited.

Automatically detects when a rate limit is bypassed, and dispatches a 'continue'
action to the active OpenCode session (via a keystroke to the OpenCode GUI /
terminal when available, or through a proxied OpenCode CLI run as a fallback),
so the model continues generating autonomously while the user is away from their PC.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import time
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


def get_latest_session_info() -> tuple[str, str, str] | None:
    """Query opencode.db for the most recently active non-archived session.

    Returns (session_id, directory, title) or None.
    """
    db_path = Path.home() / ".local" / "share" / "opencode" / "opencode.db"
    if not db_path.is_file():
        return None
    conn = None
    try:
        # Read-only connection: never lock or modify the live OpenCode database.
        conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=3.0)
        cur = conn.cursor()
        cur.execute(
            "SELECT id, directory, title FROM session_v2 "
            "WHERE time_archived IS NULL "
            "ORDER BY time_updated DESC LIMIT 1"
        )
        row = cur.fetchone()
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


def _find_running_resume(session_id: str = "") -> int | None:
    """Return PID of an already-running CLI resume process, if any."""
    try:
        import psutil
        target = (session_id or "").lower()
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            if proc.info["pid"] == os.getpid():
                continue
            name = (proc.info.get("name") or "").lower()
            if "opencode" not in name and "bun" not in name and "node" not in name:
                continue
            raw_args = proc.info.get("cmdline") or []
            args = [str(a).lower() for a in raw_args]
            if "run" not in args or "continue" not in args:
                continue
            joined = " ".join(args)
            if target and target in joined and ("--session" in args or "-s" in args):
                return int(proc.info["pid"])
            if "--continue" in args or "-c" in args:
                return int(proc.info["pid"])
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


def resume_active_session() -> tuple[bool, str]:
    """Resume the active OpenCode session with a 'continue' prompt."""
    if not is_auto_resume_enabled():
        return False, "Auto-resume is disabled."

    with named_mutex_lock("OpencodeUnlimitedAutoResume", timeout=0.0) as acquired:
        if not acquired:
            return False, "auto-resume already in progress."

        wait_left = _recently_dispatched()
        if wait_left > 0.5:
            return False, f"auto-resume dispatched recently; waiting {int(wait_left)}s"

        oc = find_opencode_cli()
        sess = get_latest_session_info()
        details = []

        # 1. Preferred: send 'continue' to the visible OpenCode Desktop or
        #    terminal window so the existing session continues directly.
        if send_continue_keystroke():
            sid = sess[0] if sess else ""
            _record_dispatch("keystroke", sid)
            return True, "sent keystroke 'continue' to active OpenCode window"

        # 2. Fallback: run the CLI resume through the local WARP lane proxy.
        #    Never fall back to an unproxied CLI spawn (that only logs more quota walls).
        if not oc or not sess:
            return False, "No active OpenCode window or resumable session found."

        sess_id, directory, title = sess
        running = _find_running_resume(sess_id)
        if running:
            _record_dispatch("cli-existing", sess_id, running)
            return True, f"CLI resume already running for session {sess_id[:8]}... (PID {running})"

        cmd = [oc, "run", "--session", sess_id, "continue"]
        cwd = directory if (directory and os.path.isdir(directory)) else None
        try:
            CREATE_NO_WINDOW = 0x08000000
            DETACHED_PROCESS = 0x00000008
            proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                env=_proxy_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW | DETACHED_PROCESS,
                close_fds=True,
            )
            _record_dispatch("cli", sess_id, proc.pid)
            return True, f"dispatched proxied CLI resume to session {sess_id[:8]}... ({title or 'active'})"
        except Exception as exc:
            return False, f"CLI resume attempt failed: {exc}"
