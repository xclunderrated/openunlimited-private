"""Opencode Unlimited — Control Center GUI (Made by cluWu)."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

# PyInstaller exposes its onefile extraction variables in this process's
# environment. Strip them so external children (OpenCode Desktop, terminals,
# shims) never inherit a stale _MEI path after this process exits or updates.
for _pyi_key in [k for k in os.environ if k.startswith("_PYI_") or k in ("_MEIPASS2", "PYINSTALLER_RESET_ENVIRONMENT")]:
    os.environ.pop(_pyi_key, None)

# Support frozen PyInstaller bundle as well as direct execution from windows/
def _bundle_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent


_BUNDLE = _bundle_dir()
if str(_BUNDLE) not in sys.path:
    sys.path.insert(0, str(_BUNDLE))

import psutil
import webview

from ouc_common import (
    BIN_DIR,
    BRAND,
    CREATE_NO_WINDOW,
    DEST_DIR,
    GUARD_LOG_FILE,
    GUARD_STATE_FILE,
    KEEPER_LOG_FILE,
    LANE_DIR,
    OPENCODE_LOG_FILE,
    SCRIPTS_DIR,
    SERVICE_PROXY_PORT,
    TASK_GUARD,
    TASK_KEEPER,
    append_log,
    clear_transient_opencode_caches,
    ensure_dirs,
    fetch_opencode_aaaa_pool,
    find_opencode_cli,
    find_opencode_desktop,
    find_opencode_service_file,
    find_warp_cli,
    opencode_db_path,
    opencode_service_file_candidates,
    get_egress_v6,
    get_warp_local_v6,
    hop_fresh_once,
    hop_once,
    is_admin,
    is_cloudflare_v6,
    is_keeper_paused,
    keeper_pause_ctx,
    named_mutex_lock,
    normalize_v6_64,
    remember_used_prefixes,
    reregister_fresh_locked,
    run_hidden,
    run_warp,
    state_file_lock,
    warp_apply_scope,
    warp_reregister,
    warp_scope_ready,
    warp_status,
    write_json_atomic,
)
from ouc_firewall import install_killswitch, is_killswitch_installed, remove_killswitch
from opencode_integration import remove_opencode_plugin, upsert_opencode_plugin
from warp_installer import ensure_warp_client, get_warp_install_status

WINDOW_TITLE = "Opencode Unlimited v2.5.0 — Made by cluWu"
DETACHED_PROCESS = 0x00000008
_WORKER_FILES = (
    "ouc_common.py",
    "warp_installer.py",
    "ouc_firewall.py",
    "zen_proxy.py",
    "zen_lane.py",
    "warp_keeper.py",
    "zen_guard.py",
    "zen_hop.py",
    "doctor.py",
    "tor_manager.py",
    "proxy_chain.py",
    "clean_endpoint.py",
    "auto_resume.py",
    "opencode_db.py",
    "opencode_integration.py",
)
_SERVICE_ENV_KEYS = (
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "https_proxy",
    "http_proxy",
    "NO_PROXY",
    "no_proxy",
)


def _warp_install_busy(detail: str) -> bool:
    return "already in progress" in (detail or "").lower()


def _warp_install_busy_message() -> str:
    return (
        "Cloudflare WARP installation is already in progress. Approve the Windows UAC prompt "
        "if shown; the app will connect automatically when it finishes."
    )


def _ensure_warp_client_available(force: bool = False) -> tuple[str | None, str]:
    """Return (warp-cli path, detail), auto-installing WARP when it is missing."""
    warp = find_warp_cli()
    if warp:
        return warp, warp
    try:
        ok, detail = ensure_warp_client(force=force)
    except Exception as exc:
        ok, detail = False, str(exc)
    warp = find_warp_cli()
    if ok and warp:
        _clear_probe_cache()
        return warp, detail
    return None, detail


def _opencode_desktop_running() -> bool:
    """Return True only when an OpenCode Desktop GUI process is actually running."""
    try:
        import psutil
        for p in psutil.process_iter(["name", "exe"]):
            try:
                name = (p.info.get("name") or "").lower()
                exe = (p.info.get("exe") or "").lower()
                if BRAND in exe:
                    continue
                if "opencode-desktop" in name:
                    return True
                if name == "opencode.exe" and "ai.opencode.desktop" in exe:
                    return True
            except Exception:
                continue
    except Exception:
        pass
    return False


def _find_existing_window() -> int:
    """Find the control-center window; use c_void_p restype so 64-bit HWNDs are not truncated."""
    try:
        user32 = ctypes.windll.user32
        user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        user32.FindWindowW.restype = ctypes.c_void_p
        return int(user32.FindWindowW(None, WINDOW_TITLE) or 0)
    except Exception:
        return 0


def _focus_existing_window(hwnd: int) -> None:
    try:
        user32 = ctypes.windll.user32
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.ShowWindow(ctypes.c_void_p(hwnd), 9)  # SW_RESTORE
        user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
    except Exception:
        pass


def _enable_dark_titlebar() -> None:
    """Apply native Windows 10/11 dark mode to the PyWebView window frame."""
    try:
        hwnd = _find_existing_window()
        if not hwnd:
            return
        val = ctypes.c_int(1)
        for attr in (20, 19):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(attr),
                ctypes.byref(val),
                ctypes.sizeof(val),
            )
    except Exception:
        pass


def _is_mutex_held(name: str) -> bool:
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenMutexW.restype = ctypes.c_void_p
    handle = kernel32.OpenMutexW(0x00100000, False, f"Local\\{name}")
    if handle:
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        return True
    return False


def _task_exists(task_name: str) -> bool:
    try:
        res = run_hidden(["schtasks", "/Query", "/TN", task_name], timeout=5.0)
        return res.returncode == 0
    except Exception:
        return False


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.6):
            return True
    except OSError:
        return False


def _tail_lines(path: Path, count: int = 75) -> list[str]:
    if not path.is_file():
        return []
    try:
        size = path.stat().st_size
        read_bytes = min(size, 131_072)
        with path.open("rb") as fh:
            if size > read_bytes:
                fh.seek(size - read_bytes)
            text = fh.read(read_bytes).decode("utf-8", errors="replace")
        lines = text.splitlines()
        return lines[-count:]
    except Exception:
        return []


def _read_db_stats() -> dict[str, int]:
    db_path = opencode_db_path()
    out = {"projects": 0, "sessions": 0, "messages": 0}
    if not db_path.is_file():
        return out
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1.0)
        try:
            for key, table in (("projects", "project"), ("sessions", "session_v2"), ("messages", "session_message")):
                row = conn.execute(f"SELECT count(*) FROM {table}").fetchone()
                if row:
                    out[key] = int(row[0])
        finally:
            conn.close()
    except Exception:
        pass
    return out


def _find_pythonw() -> str | None:
    if not getattr(sys, "frozen", False):
        exe = Path(sys.executable)
        pw = exe.with_name("pythonw.exe")
        return str(pw if pw.is_file() else exe)
    # The frozen bundle ships psutil and every worker module. Never prefer an
    # arbitrary system Python here: it may lack dependencies. Callers fall
    # back to `sys.executable --worker <name>` when this returns None.
    return None


# Short-lived TTL cache for slow, read-only probes used by the 3s status poll.
_PROBE_LOCK = threading.Lock()
_PROBE_CACHE: dict[str, tuple[float, object]] = {}


def _cached_probe(key: str, ttl: float, fn, force: bool = False):
    now = time.time()
    if not force:
        with _PROBE_LOCK:
            hit = _PROBE_CACHE.get(key)
            if hit is not None and (now - hit[0]) < ttl:
                return hit[1]
    value = fn()
    with _PROBE_LOCK:
        _PROBE_CACHE[key] = (time.time(), value)
    return value


def _clear_probe_cache() -> None:
    with _PROBE_LOCK:
        _PROBE_CACHE.clear()


def _plugin_source_dir(src_dir: Path) -> Path | None:
    candidates = [
        _BUNDLE / "plugin",
        _BUNDLE.parent / "plugin",
        src_dir.parent / "plugin",
        Path(__file__).resolve().parent.parent / "plugin",
        Path(__file__).resolve().parent / "plugin",
    ]
    seen: set[Path] = set()
    for candidate in candidates:
        resolved = candidate.resolve() if candidate.exists() else candidate
        if resolved in seen:
            continue
        seen.add(resolved)
        if (candidate / "package.json").is_file():
            return candidate
    return None


def _plugin_fingerprint(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if "node_modules" in rel.parts:
            continue
        if not path.is_file():
            continue
        digest.update(rel.as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _deploy_bundled_plugin(src_dir: Path) -> tuple[bool, str, Path]:
    plugin_dest = Path(DEST_DIR) / "plugin"
    plugin_src = _plugin_source_dir(src_dir)
    if plugin_src is None:
        return False, "bundled plugin source not found", plugin_dest
    try:
        marker = plugin_dest / ".ouc-plugin.sha256"
        fingerprint = _plugin_fingerprint(plugin_src)
        up_to_date = (
            marker.is_file()
            and (plugin_dest / "package.json").is_file()
            and marker.read_text(encoding="utf-8").strip() == fingerprint
        )
        if not up_to_date:
            plugin_dest.mkdir(parents=True, exist_ok=True)
            shutil.copytree(
                plugin_src,
                plugin_dest,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("node_modules"),
            )
            src_nm = plugin_src / "node_modules"
            if src_nm.is_dir():
                shutil.copytree(src_nm, plugin_dest / "node_modules", dirs_exist_ok=True)
            marker.write_text(fingerprint + "\n", encoding="utf-8")
    except Exception as exc:
        return False, f"failed deploying plugin files: {exc}", plugin_dest
    ok, msg, _cfg = upsert_opencode_plugin(plugin_dest)
    return ok, msg, plugin_dest


def _deploy_scripts_and_shims() -> dict[str, object]:
    ensure_dirs()
    src_dir = _BUNDLE
    for candidate in (_BUNDLE / "src", _BUNDLE / "windows", _BUNDLE, Path(__file__).resolve().parent):
        if (candidate / "ouc_common.py").is_file():
            src_dir = candidate
            break
    for fname in _WORKER_FILES:
        src = src_dir / fname
        if src.is_file():
            shutil.copy2(src, SCRIPTS_DIR / fname)

    if getattr(sys, "frozen", False):
        # Self-contained frozen install: wrappers re-enter this executable so
        # they never depend on a system Python or external script files.
        exe = sys.executable
        wrappers = {
            "opencode.cmd": f'@echo off\r\n"{exe}" --lane %*\r\nexit /b %ERRORLEVEL%\r\n',
            "opencode-desktop.cmd": f'@echo off\r\nstart "" "{exe}" --lane --ouc-desktop %*\r\n',
            "opencode-unlimited-hop.cmd": f'@echo off\r\n"{exe}" --hop %*\r\nexit /b %ERRORLEVEL%\r\n',
            "opencode-unlimited-clear.cmd": f'@echo off\r\n"{exe}" --clear %*\r\nexit /b %ERRORLEVEL%\r\n',
            "opencode-unlimited-doctor.cmd": f'@echo off\r\n"{exe}" --doctor %*\r\nexit /b %ERRORLEVEL%\r\n',
            "opencode-unlimited-keeper.cmd": f'@echo off\r\n"{exe}" --worker keeper\r\nexit /b %ERRORLEVEL%\r\n',
            "opencode-unlimited-guard.cmd": f'@echo off\r\n"{exe}" --worker guard\r\nexit /b %ERRORLEVEL%\r\n',
        }
        for name, content in wrappers.items():
            (BIN_DIR / name).write_text(content, encoding="ascii")
    else:
        # CLI wrappers need a console interpreter; pythonw.exe would hide all output.
        console = Path(sys.executable).with_name("python.exe")
        py_exe = str(console) if console.is_file() else sys.executable
        pyw_candidate = str(Path(py_exe).with_name("pythonw.exe"))
        pyw_exe = pyw_candidate if Path(pyw_candidate).is_file() else py_exe
        app_script = Path(__file__).resolve()
        wrappers = {
            "opencode.cmd": f'@echo off\r\n"{py_exe}" "{SCRIPTS_DIR / "zen_lane.py"}" %*\r\nexit /b %ERRORLEVEL%\r\n',
            "opencode-desktop.cmd": f'@echo off\r\nstart "" "{pyw_exe}" "{SCRIPTS_DIR / "zen_lane.py"}" --ouc-desktop %*\r\n',
            "opencode-unlimited-hop.cmd": f'@echo off\r\n"{py_exe}" "{SCRIPTS_DIR / "zen_hop.py"}" %*\r\nexit /b %ERRORLEVEL%\r\n',
            "opencode-unlimited-clear.cmd": f'@echo off\r\n"{py_exe}" "{app_script}" --clear %*\r\nexit /b %ERRORLEVEL%\r\n',
            "opencode-unlimited-doctor.cmd": f'@echo off\r\n"{py_exe}" "{SCRIPTS_DIR / "doctor.py"}" %*\r\nexit /b %ERRORLEVEL%\r\n',
            "opencode-unlimited-keeper.cmd": f'@echo off\r\n"{py_exe}" "{SCRIPTS_DIR / "warp_keeper.py"}" %*\r\nexit /b %ERRORLEVEL%\r\n',
            "opencode-unlimited-guard.cmd": f'@echo off\r\n"{py_exe}" "{SCRIPTS_DIR / "zen_guard.py"}" %*\r\nexit /b %ERRORLEVEL%\r\n',
        }
        for name, content in wrappers.items():
            (BIN_DIR / name).write_text(content, encoding="ascii")

    plugin_ok, plugin_msg, plugin_dest = _deploy_bundled_plugin(src_dir)
    flag_error = ""
    try:
        flag = Path(LANE_DIR) / "auto_resume.flag"
        if not flag.exists():
            flag.parent.mkdir(parents=True, exist_ok=True)
            flag.write_text("1\n", encoding="utf-8")
    except Exception as exc:
        flag_error = f"failed enabling auto-resume: {exc}"
    result: dict[str, object] = {
        "scripts_dir": str(SCRIPTS_DIR),
        "bin_dir": str(BIN_DIR),
        "plugin_dir": str(plugin_dest),
        "plugin_config_ok": plugin_ok,
        "plugin_config_message": plugin_msg,
    }
    if flag_error:
        result["auto_resume_error"] = flag_error
    return result


def _update_user_path(add: bool) -> bool:
    import winreg

    target = str(BIN_DIR).rstrip("\\")
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            try:
                cur, reg_type = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                cur, reg_type = "", winreg.REG_EXPAND_SZ
            parts = [p for p in str(cur).split(";") if p and p.rstrip("\\").lower() != target.lower()]
            if add:
                new_parts = [target, *parts]
            else:
                new_parts = parts
            winreg.SetValueEx(key, "Path", 0, reg_type, ";".join(new_parts))
        return True
    except Exception:
        return False


def _user_path_has_bin() -> bool:
    import winreg

    target = str(BIN_DIR).rstrip("\\").lower()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_READ) as key:
            cur, _ = winreg.QueryValueEx(key, "Path")
            parts = [p.rstrip("\\").lower() for p in str(cur).split(";") if p]
            return bool(parts and parts[0] == target)
    except Exception:
        return False


class AvatarControlApi:
    """Backend controller exposed to the Control Center WebView2 UI."""

    def __init__(self, background: bool = True) -> None:
        ensure_dirs()
        self._background = background
        self._egress_lock = threading.Lock()
        self._egress_v6 = ""
        self._egress_checking = False
        self._last_egress_ts = 0.0
        self._last_local_v6 = ""
        self._tor_exit = {"ip": "", "family": "", "target": "", "error": ""}
        self._tor_exit_checking = False
        self._last_tor_ts = 0.0
        self._last_tor_target = ""
        self._edge_pool: list[str] = []
        self._action_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._state_cache: dict | None = None
        self._local_proxy_srv = None
        if background:
            self._refresh_egress_async(force=True)
            self._refresh_pool_async()
            self._auto_heal_warp_startup()

    def _ensure_service_proxy(self) -> bool:
        """Make sure the local desktop/service proxy is listening on port 41987."""
        if _port_open(SERVICE_PROXY_PORT):
            return True
        if self._local_proxy_srv is None:
            self.toggle_worker("keeper", True)
            for _ in range(24):
                time.sleep(0.25)
                if _port_open(SERVICE_PROXY_PORT):
                    return True
            # Fallback: host the service proxy inside the UI process if the
            # background keeper could not start (keeps Desktop wired & working).
            try:
                from zen_proxy import start_proxy_server
                srv, port, _edge = start_proxy_server(SERVICE_PROXY_PORT)
                self._local_proxy_srv = srv
                if port == SERVICE_PROXY_PORT and _port_open(SERVICE_PROXY_PORT):
                    return True
            except Exception:
                pass
        return _port_open(SERVICE_PROXY_PORT)

    def _auto_heal_warp_startup(self) -> None:
        def _check_and_heal() -> None:
            time.sleep(2.5)
            emode = "warp"
            scope = "isolated"
            try:
                from proxy_chain import get_egress_config
                cfg = get_egress_config()
                emode = str(cfg.get("mode", "warp") or "warp").lower()
                scope = "tun" if str(cfg.get("warp_scope", "isolated")).strip().lower() == "tun" else "isolated"
            except Exception:
                pass
            if emode == "tor":
                try:
                    from tor_manager import ensure_portable_tor_healthy
                    ensure_portable_tor_healthy()
                except Exception:
                    pass
                _clear_probe_cache()
                self._refresh_egress_async(force=True)
                return
            if emode not in ("warp", "clean"):
                return
            wb = find_warp_cli()
            install_detail = ""
            if not wb:
                # First launch on a clean PC: download and install the official
                # Cloudflare WARP client automatically, then continue healing.
                wb, install_detail = _ensure_warp_client_available(force=False)
                _clear_probe_cache()
                self._refresh_egress_async(force=True)
                if not wb:
                    append_log(
                        KEEPER_LOG_FILE,
                        f"automatic Cloudflare WARP install not completed: {install_detail}",
                    )
                    return
            try:
                conn, _warp_mode, raw = warp_status(wb)
                ready = bool(warp_scope_ready(wb, scope, check_socks=True))
                raw_lower = (raw or "").lower()
                if (
                    (not ready)
                    or ("unstable" in raw_lower)
                    or ("mitm" in raw_lower)
                    or ("unable" in raw_lower)
                ):
                    from warp_keeper import ensure_connected
                    ensure_connected(wb, force=True)
                    _clear_probe_cache()
                    self._refresh_egress_async(force=True)
            except Exception:
                pass

        threading.Thread(target=_check_and_heal, daemon=True).start()

    def _refresh_pool_async(self) -> None:
        def _run() -> None:
            try:
                from proxy_chain import get_egress_config
                m = str(get_egress_config().get("mode", "warp") or "warp").lower()
                if m not in ("warp", "clean"):
                    return
            except Exception:
                pass
            pool = fetch_opencode_aaaa_pool()
            if pool:
                self._edge_pool = pool

        threading.Thread(target=_run, daemon=True).start()

    def _clear_tor_exit_cache(self, error: str = "") -> None:
        with self._egress_lock:
            self._tor_exit = {"ip": "", "family": "", "target": "", "error": error}
            self._tor_exit_checking = False
            self._last_tor_ts = 0.0

    def _refresh_egress_async(self, force: bool = False) -> None:
        mode = "warp"
        try:
            from proxy_chain import get_egress_config
            mode = str(get_egress_config().get("mode", "warp") or "warp").lower()
        except Exception:
            pass
        with self._egress_lock:
            if mode == "tor":
                if self._tor_exit_checking:
                    return
                since_tor = time.time() - self._last_tor_ts
                has_ip = bool(self._tor_exit.get("ip"))
                if not force and ((has_ip and since_tor < 30.0) or (not has_ip and since_tor < 6.0)):
                    return
                self._tor_exit_checking = True
            else:
                if self._egress_checking:
                    return
                if not force and (time.time() - self._last_egress_ts) < 25.0:
                    return
                self._egress_checking = True

        def _run() -> None:
            try:
                if mode == "tor":
                    try:
                        from tor_manager import get_active_tor_target, get_tor_exit_info
                        target = get_active_tor_target()
                        if target:
                            info = get_tor_exit_info(target, timeout=5.0)
                        else:
                            info = {"ip": "", "family": "", "target": "", "error": "Tor is not running"}
                    except Exception as exc:
                        info = {"ip": "", "family": "", "target": "", "error": str(exc)}
                    with self._egress_lock:
                        self._tor_exit = {
                            "ip": str(info.get("ip", "") or ""),
                            "family": str(info.get("family", "") or ""),
                            "target": str(info.get("target", "") or ""),
                            "error": str(info.get("error", "") or ""),
                        }
                        self._last_tor_ts = time.time()
                elif mode in ("warp", "clean"):
                    v6 = get_egress_v6(timeout=6.0)
                    with self._egress_lock:
                        self._egress_v6 = v6
                        self._last_egress_ts = time.time()
                else:
                    # Custom proxy mode: never run a direct egress probe; the UI
                    # shows the active custom proxy node instead.
                    with self._egress_lock:
                        self._egress_v6 = ""
                        self._last_egress_ts = time.time()
            finally:
                with self._egress_lock:
                    if mode == "tor":
                        self._tor_exit_checking = False
                    else:
                        self._egress_checking = False

        threading.Thread(target=_run, daemon=True).start()

    def get_state(self, force_egress: bool = False) -> dict:
        """Return a UI snapshot; overlapping poll calls reuse the last result."""
        if not self._state_lock.acquire(blocking=False):
            # Coalesce overlapping background polls, but let explicit refreshes wait.
            if not force_egress:
                cached = self._state_cache
                if cached is not None:
                    return cached
            self._state_lock.acquire()
        try:
            result = self._collect_state(force_egress)
            self._state_cache = result
            return result
        finally:
            self._state_lock.release()

    def _collect_state(self, force_egress: bool = False) -> dict:
        force = bool(force_egress)
        emode = "warp"
        scope = "isolated"
        try:
            from proxy_chain import get_egress_config
            cfg = get_egress_config()
            emode = str(cfg.get("mode", "warp") or "warp").strip().lower()
            raw_scope = str(cfg.get("warp_scope", "isolated") or "isolated").strip().lower()
            scope = "tun" if raw_scope == "tun" else "isolated"
        except Exception:
            pass
        warp_mode = emode in ("warp", "clean")

        warp_bin = find_warp_cli()
        tor_target: tuple[str, int] | tuple = ()
        tor_running = False
        if warp_mode:
            connected, mode, status_text = _cached_probe(
                "warp_status",
                4.0,
                lambda: warp_status(warp_bin) if warp_bin else (False, "", "Not Installed"),
                force,
            )
            local_v6 = _cached_probe("warp_local_v6", 4.0, lambda: get_warp_local_v6() or "", force)
        else:
            connected, mode, status_text = False, "off", "Standby (not active)"
            local_v6 = ""

        if emode == "tor":
            try:
                from tor_manager import get_active_tor_target, is_portable_tor_running
                tor_probe = _cached_probe(
                    "tor_probe",
                    4.0,
                    lambda: {
                        "target": get_active_tor_target() or (),
                        "running": bool(is_portable_tor_running()),
                    },
                    force,
                )
                tor_target = tuple(tor_probe.get("target") or ())
                tor_running = bool(tor_probe.get("running"))
            except Exception:
                tor_target = ()
                tor_running = False
            target_key = f"{tor_target[0]}:{tor_target[1]}" if tor_target else ""
            if target_key != self._last_tor_target:
                self._last_tor_target = target_key
                self._clear_tor_exit_cache(error="" if target_key else "Tor is not running")
                self._refresh_egress_async(force=True)
            elif force:
                self._refresh_egress_async(force=True)
            else:
                self._refresh_egress_async(force=False)
        elif warp_mode:
            if local_v6 != self._last_local_v6:
                self._last_local_v6 = local_v6
                if local_v6:
                    self._refresh_egress_async(force=True)
                else:
                    with self._egress_lock:
                        self._egress_v6 = ""
                    # In app-only mode there is no TUN adapter IPv6 to trigger a
                    # refresh, so probe the WARP SOCKS5 egress directly.
                    if scope == "isolated" and connected:
                        self._refresh_egress_async(force=True)
            elif force:
                self._refresh_egress_async(force=True)
            elif scope == "isolated" and connected:
                self._refresh_egress_async(force=False)
        else:
            # Custom proxy mode: never run direct/WARP probes.
            self._last_local_v6 = ""
            if force:
                self._refresh_egress_async(force=True)

        with self._egress_lock:
            egress_v6 = self._egress_v6 if warp_mode else ""
            checking_egress = self._egress_checking if warp_mode else False
            if emode == "tor":
                tor_exit = dict(self._tor_exit)
                checking_tor = self._tor_exit_checking
            else:
                tor_exit = {"ip": "", "family": "", "target": "", "error": ""}
                checking_tor = False

        guard_state = {"blacklist": [], "hops": 0, "last_hop": 0, "current": ""}
        if GUARD_STATE_FILE.is_file():
            try:
                guard_state.update(json.loads(GUARD_STATE_FILE.read_text(encoding="utf-8")))
            except Exception:
                pass

        blacklist = [x for x in guard_state.get("blacklist", []) if x]
        pinned_edge = ""
        last_edge_file = LANE_DIR / "last_edge.txt"
        if last_edge_file.is_file():
            pinned_edge = last_edge_file.read_text(encoding="utf-8").strip()

        edge_override = "auto"
        override_file = LANE_DIR / "edge_override.txt"
        if override_file.is_file():
            val = override_file.read_text(encoding="utf-8").strip()
            if val:
                edge_override = val

        svc_cfg = find_opencode_service_file() or opencode_service_file_candidates()[0]
        svc_wired = False
        if svc_cfg.is_file():
            try:
                cfg = json.loads(svc_cfg.read_text(encoding="utf-8"))
                env_map = cfg.get("env", {}) if isinstance(cfg.get("env"), dict) else {}
                svc_wired = f"127.0.0.1:{SERVICE_PROXY_PORT}" in str(env_map.get("HTTPS_PROXY", ""))
            except Exception:
                pass

        cli_path = _cached_probe("cli_path", 30.0, lambda: find_opencode_cli() or "", force)
        desktop_path = _cached_probe("desktop_path", 30.0, lambda: find_opencode_desktop() or "", force)
        keeper_task = _cached_probe("task_keeper", 12.0, lambda: _task_exists(TASK_KEEPER), force)
        guard_task = _cached_probe("task_guard", 12.0, lambda: _task_exists(TASK_GUARD), force)
        proxy_listening = _cached_probe("proxy_listening", 4.0, lambda: _port_open(SERVICE_PROXY_PORT), force)
        firewall_installed = _cached_probe("firewall_installed", 15.0, is_killswitch_installed, force)
        db_stats = _cached_probe("db_stats", 20.0, _read_db_stats, force)
        path_wired = _cached_probe("path_wired", 20.0, _user_path_has_bin, force)
        log_size = OPENCODE_LOG_FILE.stat().st_size if OPENCODE_LOG_FILE.is_file() else 0

        return {
            "warp_auto_install": get_warp_install_status(),
            "warp": {
                "installed": bool(warp_bin),
                "bin": warp_bin or "",
                "connected": connected,
                "mode": mode or "unknown",
                "status_text": status_text or ("Connected" if connected else "Disconnected"),
                "adapter_v6": local_v6,
                "egress_v6": egress_v6,
                "egress_prefix": normalize_v6_64(egress_v6) if egress_v6 else "",
                "is_cf": is_cloudflare_v6(egress_v6) if egress_v6 else False,
                "checking_egress": checking_egress,
                "rotating": is_keeper_paused(),
            },
            "services": {
                "keeper_running": _is_mutex_held("OpencodeUnlimitedKeeper"),
                "guard_running": _is_mutex_held("OpencodeUnlimitedGuard"),
                "keeper_task": keeper_task,
                "guard_task": guard_task,
                "proxy_listening": proxy_listening,
                "proxy_port": SERVICE_PROXY_PORT,
                "firewall_installed": firewall_installed,
                "is_admin": is_admin(),
                "auto_resume": self._is_auto_resume_active(),
            },
            "lane": {
                "pinned_edge": pinned_edge,
                "edge_override": edge_override,
                "edge_pool": self._edge_pool,
                "strict_mode": (LANE_DIR / "strict_proxy.flag").is_file(),
                "cli_path": cli_path,
                "desktop_path": desktop_path,
                "path_wired": path_wired,
                "desktop_service_wired": svc_wired,
                "scripts_installed": (SCRIPTS_DIR / "warp_keeper.py").is_file(),
            },
            "stats": {
                "hops": int(guard_state.get("hops", 0) or 0),
                "blacklist_count": len(blacklist),
                "blacklist": list(reversed(blacklist)),
                "last_hop": int(guard_state.get("last_hop", 0) or 0),
                "db": db_stats,
                "log_size_bytes": log_size,
            },
            "logs": {
                "guard": _tail_lines(GUARD_LOG_FILE, 75),
                "keeper": _tail_lines(KEEPER_LOG_FILE, 75),
                "opencode": _tail_lines(OPENCODE_LOG_FILE, 55),
            },
            "egress": self._get_egress_state(emode, scope, tor_target, tor_running),
        }

    def _get_egress_state(
        self,
        emode: str | None = None,
        scope: str | None = None,
        tor_target: tuple[str, int] | None = None,
        tor_running: bool | None = None,
    ) -> dict:
        try:
            from proxy_chain import get_egress_config, get_current_custom_proxy
            from clean_endpoint import KNOWN_CLEAN_ENDPOINTS
            cfg = get_egress_config()
            if emode is None:
                emode = str(cfg.get("mode", "warp") or "warp").lower()
            if scope is None:
                raw_scope = str(cfg.get("warp_scope", "isolated") or "isolated").strip().lower()
                scope = "tun" if raw_scope == "tun" else "isolated"
            if tor_target is None and tor_running is None and emode == "tor":
                from tor_manager import get_active_tor_target, is_portable_tor_running
                tor_target = get_active_tor_target()
                tor_running = is_portable_tor_running()
            if tor_running is None:
                tor_running = False
            cur_h, cur_p, cur_i, cur_total = get_current_custom_proxy()
            if emode == "tor":
                with self._egress_lock:
                    tor_exit = dict(self._tor_exit)
                    tor_checking = self._tor_exit_checking
            else:
                tor_exit = {"ip": "", "family": "", "target": "", "error": ""}
                tor_checking = False
            return {
                "mode": emode,
                "warp_scope": scope,
                "custom_proxy": cfg.get("custom_proxy", "127.0.0.1:10808"),
                "custom_type": cfg.get("custom_type", "socks5"),
                "custom_pool_count": cur_total,
                "custom_current_node": f"{cur_h}:{cur_p} (#{cur_i + 1}/{cur_total})",
                "tor_active": bool(tor_target),
                "tor_target": f"{tor_target[0]}:{tor_target[1]}" if tor_target else "Not running",
                "tor_running": bool(tor_running),
                "tor_managed": bool(tor_running),
                "tor_exit_ip": tor_exit.get("ip", ""),
                "tor_exit_family": tor_exit.get("family", ""),
                "tor_exit_target": tor_exit.get("target", ""),
                "tor_exit_error": tor_exit.get("error", ""),
                "tor_checking": bool(tor_checking),
                "clean_endpoints": list(KNOWN_CLEAN_ENDPOINTS),
            }
        except Exception as exc:
            return {
                "mode": "warp",
                "warp_scope": "isolated",
                "error": str(exc),
                "clean_endpoints": [],
                "tor_active": False,
                "tor_target": "Not running",
                "tor_running": False,
                "tor_managed": False,
                "tor_exit_ip": "",
                "tor_exit_family": "",
                "tor_exit_target": "",
                "tor_exit_error": "",
                "tor_checking": False,
                "custom_pool_count": 0,
                "custom_current_node": "",
                "custom_proxy": "",
                "custom_type": "socks5",
            }

    def set_warp_scope(self, scope: str) -> dict:
        from proxy_chain import get_egress_config, set_egress_config
        cfg = get_egress_config()
        mode = str(cfg.get("mode", "warp") or "warp").strip().lower()
        clean_scope = "tun" if scope.lower().strip() == "tun" else "isolated"
        set_egress_config(
            mode=mode,
            custom_proxy=cfg.get("custom_proxy", "127.0.0.1:10808"),
            custom_type=cfg.get("custom_type", "socks5"),
            warp_scope=clean_scope,
        )
        label = "App-Only (Isolated Proxy)" if clean_scope == "isolated" else "Full System TUN"
        if mode not in ("warp", "clean"):
            _clear_probe_cache()
            self._refresh_egress_async(force=True)
            return {
                "ok": True,
                "scope": clean_scope,
                "ready": True,
                "message": f"WARP scope saved as: {label} (applies whenever WARP mode is active).",
            }
        warp, install_detail = _ensure_warp_client_available(force=True)
        if not warp:
            if _warp_install_busy(install_detail):
                return {
                    "ok": True,
                    "scope": clean_scope,
                    "ready": False,
                    "message": f"WARP scope saved as {label}. {_warp_install_busy_message()}",
                }
            return {
                "ok": False,
                "scope": clean_scope,
                "message": (
                    f"WARP scope saved as {label}, but automatic Cloudflare WARP installation failed: "
                    f"{install_detail}"
                ),
            }
        ready = False
        try:
            from warp_keeper import ensure_connected
            ready = bool(ensure_connected(warp, force=True))
        except Exception as exc:
            _clear_probe_cache()
            self._refresh_egress_async(force=True)
            return {"ok": False, "scope": clean_scope, "message": f"WARP scope saved, but switch failed: {exc}"}
        _clear_probe_cache()
        self._refresh_egress_async(force=True)
        if ready:
            msg = f"WARP scope set to: {label} and connected."
        else:
            msg = f"WARP scope set to: {label}; WARP is still reconnecting in background."
        return {"ok": True, "scope": clean_scope, "ready": ready, "message": msg}

    def set_egress_mode(self, mode: str, custom_proxy: str = "127.0.0.1:10808", custom_type: str = "socks5") -> dict:
        from proxy_chain import get_egress_config, set_egress_config
        prev = get_egress_config()
        clean_mode = str(mode or "").strip().lower()
        if clean_mode != "custom":
            # Switching between WARP / Tor / Clean lanes must not overwrite
            # the user's saved custom proxy pool with default arguments.
            custom_proxy = str(prev.get("custom_proxy") or custom_proxy or "127.0.0.1:10808")
            custom_type = str(prev.get("custom_type") or custom_type or "socks5")
        cfg = set_egress_config(
            mode,
            custom_proxy,
            custom_type,
            warp_scope=prev.get("warp_scope", "isolated"),
        )
        clean_mode = str(cfg.get("mode", "warp") or "warp").strip().lower()
        _clear_probe_cache()
        self._last_local_v6 = ""
        self._last_tor_target = ""
        with self._egress_lock:
            self._egress_v6 = ""
            self._last_egress_ts = 0.0
            self._tor_exit = {"ip": "", "family": "", "target": "", "error": ""}
            self._tor_exit_checking = False
            self._last_tor_ts = 0.0
        if clean_mode == "tor":
            from tor_manager import get_active_tor_target, ensure_portable_tor_healthy
            if not get_active_tor_target():
                def _ensure_tor_then_refresh() -> None:
                    try:
                        ensure_portable_tor_healthy()
                    except Exception:
                        pass
                    _clear_probe_cache()
                    self._refresh_egress_async(force=True)
                threading.Thread(target=_ensure_tor_then_refresh, daemon=True).start()
            else:
                self._refresh_egress_async(force=True)
        elif clean_mode in ("warp", "clean"):
            wb = find_warp_cli()

            def _heal_warp() -> None:
                nonlocal wb
                try:
                    if not wb:
                        wb, _detail = _ensure_warp_client_available(force=True)
                    if wb:
                        from warp_keeper import ensure_connected
                        ensure_connected(wb, force=True)
                except Exception:
                    pass
                _clear_probe_cache()
                self._refresh_egress_async(force=True)

            threading.Thread(target=_heal_warp, daemon=True).start()
            self._refresh_egress_async(force=True)
        else:
            self._refresh_egress_async(force=True)
        return {"ok": True, "config": cfg, "message": f"Active egress switched to: {clean_mode.upper()}"}

    def rotate_tor_circuit(self) -> dict:
        from tor_manager import rotate_tor_circuit
        self._clear_tor_exit_cache()
        _clear_probe_cache()
        ok, msg = rotate_tor_circuit()
        self._last_tor_target = ""
        self._refresh_egress_async(force=True)
        return {"ok": ok, "message": msg}

    def toggle_tor_service(self, enable: bool) -> dict:
        from tor_manager import start_portable_tor, stop_portable_tor
        ok, msg = start_portable_tor() if enable else stop_portable_tor()
        _clear_probe_cache()
        self._last_tor_target = ""
        self._clear_tor_exit_cache(error="" if enable else "Tor is not running")
        if enable and not ok:
            self._clear_tor_exit_cache(msg or "Tor start failed")
        self._refresh_egress_async(force=True)
        return {"ok": ok, "message": msg}

    def rotate_custom_proxy(self) -> dict:
        from proxy_chain import rotate_custom_proxy
        ok, msg = rotate_custom_proxy()
        _clear_probe_cache()
        return {"ok": ok, "message": msg}

    def set_clean_endpoint(self, endpoint: str) -> dict:
        from clean_endpoint import set_custom_endpoint
        ok, msg = set_custom_endpoint(endpoint)
        return {"ok": ok, "message": msg}

    def reset_clean_endpoint(self) -> dict:
        from clean_endpoint import reset_custom_endpoint
        ok, msg = reset_custom_endpoint()
        return {"ok": ok, "message": msg}

    def test_clean_endpoints(self, timeout: float = 1.2) -> dict:
        import concurrent.futures
        from clean_endpoint import KNOWN_CLEAN_ENDPOINTS, test_endpoint_latency

        def _check(ep: str) -> dict:
            lat = test_endpoint_latency(ep, timeout=timeout)
            return {"endpoint": ep, "latency": lat}

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
            res = list(ex.map(_check, KNOWN_CLEAN_ENDPOINTS))
        return {"ok": True, "endpoints": res}

    def warp_connect(self) -> dict:
        warp, detail = _ensure_warp_client_available(force=True)
        if not warp:
            if _warp_install_busy(detail):
                return {"ok": True, "message": _warp_install_busy_message()}
            return {
                "ok": False,
                "message": (
                    "Cloudflare WARP is not installed and automatic installation failed: "
                    f"{detail}. Approve the Windows UAC prompt and try again."
                ),
            }
        scope = "isolated"
        try:
            from proxy_chain import get_egress_config
            scope = get_egress_config().get("warp_scope", "isolated")
        except Exception:
            pass
        try:
            from warp_keeper import ensure_connected
            ok = bool(ensure_connected(warp, force=True))
        except Exception as exc:
            return {"ok": False, "message": f"WARP connect failed: {exc}"}
        _clear_probe_cache()
        self._refresh_egress_async(force=True)
        label = "App-Only proxy" if scope == "isolated" else "Full TUN"
        if ok:
            return {"ok": True, "message": f"WARP connected ({label})."}
        return {"ok": False, "message": "WARP connect/repair is still in progress; try again in a moment."}

    def warp_disconnect(self) -> dict:
        warp = find_warp_cli()
        if not warp:
            return {"ok": False, "message": "warp-cli.exe not found."}
        rc, msg = run_warp(["disconnect"], warp_bin=warp)
        _clear_probe_cache()
        with self._egress_lock:
            self._egress_v6 = ""
            self._last_egress_ts = 0.0
        return {"ok": rc == 0, "message": "WARP disconnected." if rc == 0 else msg}

    def hop_now(self) -> dict:
        if not self._action_lock.acquire(blocking=False):
            return {"ok": False, "message": "Another rotation or setup action is already running."}
        try:
            emode = "warp"
            try:
                from proxy_chain import get_egress_config
                emode = str(get_egress_config().get("mode", "warp") or "warp").strip().lower()
            except Exception:
                pass
            if emode == "tor":
                return {"ok": False, "message": "WARP is not the active egress (Tor mode). Use Rotate Tor Circuit instead."}
            if emode == "custom":
                return {"ok": False, "message": "WARP is not the active egress (Custom Proxy mode). Use Rotate Proxy Node instead."}
            warp, install_detail = _ensure_warp_client_available(force=True)
            if not warp:
                if _warp_install_busy(install_detail):
                    return {"ok": False, "message": _warp_install_busy_message()}
                return {"ok": False, "message": f"Cloudflare WARP could not be installed automatically: {install_detail}"}
            with self._egress_lock:
                cached_egress = self._egress_v6
            old_v6 = cached_egress or get_egress_v6(timeout=5.0) or (get_warp_local_v6() or "")
            if normalize_v6_64(old_v6):
                remember_used_prefixes(old_v6)
            with keeper_pause_ctx("avatar-ui-hop", seconds=180):
                new_v6 = hop_fresh_once(warp, max_reg_tries=5)
            if not new_v6:
                return {
                    "ok": False,
                    "message": "No fresh /64 obtained — used prefixes are never reused; keeper will retry automatically.",
                }
            remember_used_prefixes(new_v6)
            with self._egress_lock:
                self._egress_v6 = new_v6
                self._last_egress_ts = time.time()
            # Trigger edge re-roll on persistent proxy
            if (LANE_DIR / "edge_override.txt").is_file():
                ov = (LANE_DIR / "edge_override.txt").read_text(encoding="utf-8").strip().lower()
            else:
                ov = "auto"
            if ov == "auto":
                (LANE_DIR / "edge_reroll").write_text(str(time.time()), encoding="utf-8")
            # Record hop in state.json (guarded against concurrent guard writes)
            with state_file_lock():
                st: dict = {}
                if GUARD_STATE_FILE.is_file():
                    try:
                        loaded = json.loads(GUARD_STATE_FILE.read_text(encoding="utf-8"))
                        if isinstance(loaded, dict):
                            st = loaded
                    except Exception:
                        st = {}
                st["hops"] = int(st.get("hops", 0) or 0) + 1
                st["last_hop"] = int(time.time())
                st["current"] = new_v6
                st["pending_wall"] = False
                try:
                    write_json_atomic(GUARD_STATE_FILE, st)
                except Exception:
                    pass
            old_p = normalize_v6_64(old_v6) or "?"
            new_p = normalize_v6_64(new_v6) or new_v6
            return {"ok": True, "message": f"Rotated /64: {old_p} -> {new_p}"}
        finally:
            self._action_lock.release()

    def toggle_worker(self, name: str, enable: bool) -> dict:
        if name not in ("keeper", "guard"):
            return {"ok": False, "message": "Unknown worker."}
        script_name = "warp_keeper.py" if name == "keeper" else "zen_guard.py"
        task_name = TASK_KEEPER if name == "keeper" else TASK_GUARD
        worker_flag = name

        if not enable:
            killed = 0
            for proc in psutil.process_iter(["pid", "name", "cmdline"]):
                try:
                    pname = (proc.info.get("name") or "").lower()
                    cmd = " ".join(proc.info.get("cmdline") or []).lower()
                    if pname in ("python.exe", "pythonw.exe") and script_name in cmd:
                        proc.kill()
                        killed += 1
                    elif f"--worker {worker_flag}" in cmd and proc.info["pid"] != os.getpid():
                        proc.kill()
                        killed += 1
                except Exception:
                    pass
            return {"ok": True, "message": f"Stopped {name} ({killed} process{'es' if killed != 1 else ''})."}

        _deploy_scripts_and_shims()
        # Stop any running instance of this worker so the freshly deployed
        # script is loaded instead of keeping stale code alive in memory.
        stopped = 0
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                if proc.info["pid"] == os.getpid():
                    continue
                pname = (proc.info.get("name") or "").lower()
                cmd = " ".join(proc.info.get("cmdline") or []).lower()
                if (pname in ("python.exe", "pythonw.exe") and script_name in cmd) or (
                    f"--worker {worker_flag}" in cmd
                ):
                    proc.kill()
                    stopped += 1
            except Exception:
                pass
        if stopped:
            time.sleep(0.5)
        if _task_exists(task_name):
            res = run_hidden(["schtasks", "/Run", "/TN", task_name], timeout=8.0)
            if res.returncode == 0:
                time.sleep(1.0)
                return {"ok": True, "message": f"Started {name} via Scheduled Task."}

        pyw = _find_pythonw()
        if pyw and (SCRIPTS_DIR / script_name).is_file():
            subprocess.Popen(
                [pyw, str(SCRIPTS_DIR / script_name)],
                creationflags=CREATE_NO_WINDOW | DETACHED_PROCESS,
                close_fds=True,
            )
            time.sleep(1.0)
            return {"ok": True, "message": f"Started {name} background daemon."}

        if getattr(sys, "frozen", False):
            subprocess.Popen(
                [sys.executable, "--worker", worker_flag],
                creationflags=CREATE_NO_WINDOW | DETACHED_PROCESS,
                close_fds=True,
            )
            time.sleep(1.0)
            return {"ok": True, "message": f"Started bundled {name} daemon."}

        return {"ok": False, "message": f"Could not launch {name}."}

    def toggle_desktop_service_proxy(self, enable: bool) -> dict:
        proxy_url = f"http://127.0.0.1:{SERVICE_PROXY_PORT}"
        cfg_file = find_opencode_service_file() or opencode_service_file_candidates()[0]

        # 1. If enabling, ensure the keeper/service proxy is live on port 41987.
        if enable and not self._ensure_service_proxy():
            return {
                "ok": False,
                "message": f"Service proxy is not listening on 127.0.0.1:{SERVICE_PROXY_PORT}; cannot wire Desktop safely.",
            }

        # 2. Update service.json directly in Python (100% reliable, zero CLI dependencies)
        try:
            cfg = {}
            if cfg_file.is_file():
                try:
                    cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
                except Exception:
                    pass
            if not isinstance(cfg.get("env"), dict):
                cfg["env"] = {}

            if enable:
                for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
                    cfg["env"][k] = proxy_url
                for k in ("NO_PROXY", "no_proxy"):
                    cfg["env"][k] = "127.0.0.1,localhost,::1"
            else:
                for k in _SERVICE_ENV_KEYS:
                    cfg["env"].pop(k, None)
                if not cfg["env"]:
                    cfg.pop("env", None)

            cfg_file.parent.mkdir(parents=True, exist_ok=True)
            cfg_file.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        except Exception as exc:
            return {"ok": False, "message": f"Failed updating service.json: {exc}"}

        # 3. If opencode CLI is present, mirror env in the official config
        oc = find_opencode_cli()
        if oc:
            try:
                if enable:
                    for key, val in (
                        ("HTTPS_PROXY", proxy_url),
                        ("HTTP_PROXY", proxy_url),
                        ("https_proxy", proxy_url),
                        ("http_proxy", proxy_url),
                        ("NO_PROXY", "127.0.0.1,localhost,::1"),
                        ("no_proxy", "127.0.0.1,localhost,::1"),
                    ):
                        run_hidden([oc, "service", "set", "env", key, val], timeout=4.0)
                else:
                    for k in _SERVICE_ENV_KEYS:
                        run_hidden([oc, "service", "unset", "env", k], timeout=4.0)
            except Exception:
                pass

        # 4. Kill stale opencode-cli daemons before restarting, so the
        #    restarted service is not immediately killed afterwards.
        try:
            import psutil
            if not _opencode_desktop_running():
                stale = []
                for p in psutil.process_iter(["name", "exe"]):
                    try:
                        pname = (p.info["name"] or "").lower()
                        pexe = (p.info["exe"] or "").lower()
                        if "opencode-cli" in pname and BRAND not in pexe:
                            p.kill()
                            stale.append(p)
                    except Exception:
                        pass
                if stale:
                    psutil.wait_procs(stale, timeout=2)
                time.sleep(0.3)
        except Exception:
            pass

        # 5. Restart the background service so it picks up the new env
        if oc:
            try:
                run_hidden([oc, "service", "restart"], timeout=6.0)
            except Exception:
                pass

        return {
            "ok": True,
            "message": (
                f"OpenCode Desktop service wired to {proxy_url}."
                if enable
                else "OpenCode Desktop service restored to direct egress."
            ),
        }

    def toggle_autostart(self, enable: bool) -> dict:
        if not enable:
            for tn in (TASK_KEEPER, TASK_GUARD):
                run_hidden(["schtasks", "/Delete", "/TN", tn, "/F"], timeout=8.0)
            return {"ok": True, "message": "Removed logon Scheduled Tasks."}

        _deploy_scripts_and_shims()
        pyw = _find_pythonw()
        for tn, script_name, flag in (
            (TASK_KEEPER, "warp_keeper.py", "keeper"),
            (TASK_GUARD, "zen_guard.py", "guard"),
        ):
            if pyw and (SCRIPTS_DIR / script_name).is_file():
                exe, ps_arg = pyw, f"'\"{SCRIPTS_DIR / script_name}\"'"
            else:
                exe, ps_arg = sys.executable, f"'--worker {flag}'"
            ps = (
                f"$a=New-ScheduledTaskAction -Execute '{exe}' -Argument {ps_arg};"
                f"$t=New-ScheduledTaskTrigger -AtLogOn -User \"$env:USERDOMAIN\\$env:USERNAME\";"
                f"$s=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
                f"-StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -RestartCount 3 "
                f"-RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew;"
                f"Unregister-ScheduledTask -TaskName '{tn}' -Confirm:$false -ErrorAction SilentlyContinue;"
                f"Register-ScheduledTask -TaskName '{tn}' -Action $a -Trigger $t -Settings $s | Out-Null"
            )
            res = run_hidden(["powershell.exe", "-NoProfile", "-Command", ps], timeout=12.0)
            if res.returncode != 0:
                return {"ok": False, "message": f"Task registration failed: {res.stderr.strip()}"}
        return {"ok": True, "message": "Registered logon auto-start tasks for Keeper & Guard."}

    def toggle_firewall(self, enable: bool) -> dict:
        action = "install" if enable else "remove"
        if is_admin():
            ok, msg = install_killswitch() if enable else remove_killswitch()
            return {"ok": ok, "message": msg}

        py = shutil.which("python.exe")
        if not getattr(sys, "frozen", False) and py and "WindowsApps" not in py and (SCRIPTS_DIR / "ouc_firewall.py").is_file():
            exe, params = py, f'"{SCRIPTS_DIR / "ouc_firewall.py"}" {action}'
        else:
            exe, params = sys.executable, f"--firewall {action}"

        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 0)
        if rc <= 32:
            return {"ok": False, "message": "UAC prompt was declined or failed."}
        for _ in range(12):
            time.sleep(0.35)
            if is_killswitch_installed() == enable:
                break
        state_ok = is_killswitch_installed() == enable
        return {
            "ok": state_ok,
            "message": (
                "Firewall kill-switch rule OUC_LEAKGUARD_CLI installed."
                if enable and state_ok
                else "Firewall kill-switch rule removed."
                if not enable and state_ok
                else "Firewall update sent; refresh status in a moment."
            ),
        }

    def _is_auto_resume_active(self) -> bool:
        try:
            from auto_resume import is_auto_resume_enabled
            return is_auto_resume_enabled()
        except Exception:
            return True

    def toggle_auto_resume(self, enable: bool) -> dict:
        try:
            from auto_resume import set_auto_resume
            set_auto_resume(enable)
            return {
                "ok": True,
                "message": (
                    "Auto-resume enabled — OpenCode Unlimited will automatically send 'continue' when limits are bypassed."
                    if enable
                    else "Auto-resume disabled."
                ),
            }
        except Exception as exc:
            return {"ok": False, "message": f"Failed setting auto-resume: {exc}"}

    def toggle_strict_mode(self, enable: bool) -> dict:
        ensure_dirs()
        flag = LANE_DIR / "strict_proxy.flag"
        emode = "warp"
        try:
            from proxy_chain import get_egress_config
            emode = str(get_egress_config().get("mode", "warp") or "warp").strip().lower()
        except Exception:
            pass
        lane = "Tor circuit" if emode == "tor" else ("custom proxy node" if emode == "custom" else "active WARP tunnel")
        fallback = "WARP fallback" if emode in ("tor", "custom") else "automatic fallback"
        if enable:
            flag.write_text("1\n", encoding="utf-8")
            return {
                "ok": True,
                "message": f"Strict fail-closed mode enabled (every request requires the {lane}; no cross-egress fallback).",
            }
        flag.unlink(missing_ok=True)
        return {
            "ok": True,
            "message": f"Resilient fallback mode enabled ({fallback} prevents 503 errors if the {lane} drops).",
        }

    def auto_heal_endpoint(self) -> dict:
        try:
            from clean_endpoint import auto_heal_warp_endpoint
            ok, msg = auto_heal_warp_endpoint()
            return {"ok": ok, "message": msg}
        except Exception as exc:
            return {"ok": False, "message": f"Auto-heal failed: {exc}"}

    def repair_warp_connection(self) -> dict:
        """Purges stale cryptographic keys, resets endpoint overrides, and auto-repairs MITM errors."""
        wb, detail = _ensure_warp_client_available(force=True)
        if not wb:
            if _warp_install_busy(detail):
                return {"ok": True, "message": _warp_install_busy_message()}
            return {"ok": False, "message": f"Cloudflare WARP could not be installed automatically: {detail}"}
        if not self._action_lock.acquire(blocking=False):
            return {"ok": False, "message": "Another rotation or setup action is already running."}
        try:
            scope = "isolated"
            try:
                from proxy_chain import get_egress_config
                scope = get_egress_config().get("warp_scope", "isolated")
            except Exception:
                pass
            label = "App-Only proxy" if scope == "isolated" else "TUN"

            with keeper_pause_ctx("avatar-ui-repair", seconds=240):
                with named_mutex_lock("OpencodeUnlimitedWarpOp", timeout=35.0) as acquired:
                    if not acquired:
                        return {"ok": False, "message": "WARP repair is already in progress in another worker."}

                    # Phase 1: key rotation & endpoint reset (preserves active registration)
                    try:
                        run_warp(["disconnect"], warp_bin=wb, timeout=10.0)
                    except Exception:
                        pass
                    run_warp(["tunnel", "endpoint", "reset"], warp_bin=wb)
                    run_warp(["tunnel", "rotate-keys"], warp_bin=wb)
                    warp_apply_scope(wb, scope, force_mode=True, set_protocol=True)
                    run_warp(["connect"], warp_bin=wb)

                    for _ in range(6):
                        time.sleep(1.0)
                        if warp_scope_ready(wb, scope, check_socks=True):
                            self._refresh_egress_async(force=True)
                            return {"ok": True, "message": f"WARP encryption keys rotated successfully. Connected ({label})!"}

                    # Phase 2: fresh-only re-registration (never accept a used /64 prefix)
                    ok_reg, reg_msg, fresh_v6 = reregister_fresh_locked(
                        wb, max_reg_tries=3, max_attempts=5, wait_ready=8.0
                    )
                    if ok_reg:
                        self._refresh_egress_async(force=True)
                        return {
                            "ok": True,
                            "message": (
                                "WARP keys & endpoints reset successfully with a fresh /64. "
                                f"Connected ({label})!"
                            ),
                        }

                    self._refresh_egress_async(force=True)
                    return {
                        "ok": False,
                        "message": (
                            "WARP reset executed but no fresh /64 tunnel was obtained "
                            f"({reg_msg}); keeper will keep retrying automatically."
                        ),
                    }
        except Exception as exc:
            return {"ok": False, "message": f"Repair failed: {exc}"}
        finally:
            self._action_lock.release()

    def reroll_edge(self) -> dict:
        ensure_dirs()
        (LANE_DIR / "edge_override.txt").write_text("auto\n", encoding="utf-8")
        (LANE_DIR / "edge_reroll").write_text(str(time.time()), encoding="utf-8")
        time.sleep(1.7)
        edge = ""
        if (LANE_DIR / "last_edge.txt").is_file():
            edge = (LANE_DIR / "last_edge.txt").read_text(encoding="utf-8").strip()
        return {"ok": True, "message": f"Re-rolled Cloudflare edge: {edge or 'pending next request'}"}

    def set_edge_override(self, edge: str) -> dict:
        ensure_dirs()
        clean = edge.strip() or "auto"
        (LANE_DIR / "edge_override.txt").write_text(clean + "\n", encoding="utf-8")
        time.sleep(1.6)
        return {"ok": True, "message": f"Edge pinning set to: {clean}"}

    def refresh_edge_pool(self) -> dict:
        pool = fetch_opencode_aaaa_pool()
        self._edge_pool = pool
        return {"ok": True, "pool": pool, "message": f"Found {len(pool)} live opencode.ai IPv6 edges."}

    def deep_reset_identity(self) -> dict:
        """Clear transient local caches, reset guard state, and rotate the network route.

        Chats and OpenCode session/project identifiers are intentionally preserved.
        """
        cleared = clear_transient_opencode_caches()
        try:
            from opencode_db import strip_free_limit_errors
            errs = strip_free_limit_errors()
            if int(errs.get("cleared", 0) or 0) + int(errs.get("deleted", 0) or 0):
                cleared.append("stored free-limit errors")
        except Exception:
            pass

        # Preserve the anti-reuse /64 blacklist; reset edge override only.
        self.set_edge_override("auto")
        if GUARD_STATE_FILE.is_file():
            try:
                with state_file_lock():
                    try:
                        st = json.loads(GUARD_STATE_FILE.read_text(encoding="utf-8"))
                        if not isinstance(st, dict):
                            st = {}
                    except Exception:
                        st = {}
                    st["hops_since_deep_reset"] = 0
                    write_json_atomic(GUARD_STATE_FILE, st)
            except Exception:
                pass

        mode = "warp"
        try:
            from proxy_chain import get_egress_config
            mode = str(get_egress_config().get("mode", "warp") or "warp").strip().lower()
        except Exception:
            pass

        rot_msg = ""
        if mode in ("warp", "clean"):
            self.repair_warp_connection()
            try:
                from ouc_common import find_warp_cli
                wbin = find_warp_cli()
                if wbin:
                    new_ip = hop_fresh_once(wbin, max_reg_tries=5)
                    rot_msg = (
                        f"Rotated WARP IP: {new_ip}"
                        if new_ip
                        else "WARP reconnected (no fresh /64 available; used prefixes are never reused)"
                    )
            except Exception as exc:
                rot_msg = f"Rotation note: {exc}"
        elif mode == "tor":
            try:
                self._clear_tor_exit_cache()
                from tor_manager import rotate_tor_circuit
                _, rot_msg = rotate_tor_circuit()
            except Exception as exc:
                rot_msg = f"Tor rotation note: {exc}"
        elif mode == "custom":
            try:
                from proxy_chain import rotate_custom_proxy
                _, rot_msg = rotate_custom_proxy()
            except Exception as exc:
                rot_msg = f"Custom proxy rotation note: {exc}"

        _clear_probe_cache()
        self._last_tor_target = ""
        self._clear_tor_exit_cache()
        self._refresh_egress_async(force=True)

        return {
            "ok": True,
            "message": (
                f"Deep reset complete. Cleared local caches: {', '.join(cleared) or 'clean'}; "
                f"reset edge pin (used /64 blacklist preserved). Chats preserved. {rot_msg} "
                "(OpenCode session/project headers are unchanged.)"
            ),
        }

    def clear_blacklist(self) -> dict:
        """Disabled: the used /64 history is permanent so rate-limited blocks are never reused."""
        return {
            "ok": True,
            "message": "Used /64 blacklist is preserved permanently to prevent reusing rate-limited prefixes.",
        }

    def launch_desktop(self) -> dict:
        desktop = find_opencode_desktop()
        if not desktop:
            return {"ok": False, "message": "OpenCode Desktop app not found."}

        # Clean up any orphaned/zombie opencode-cli.exe sidecar daemons that hold
        # stale ports, but never kill a live Desktop's sidecar or the npm CLI.
        try:
            import psutil
            if not _opencode_desktop_running():
                stale = []
                for p in psutil.process_iter(["name", "exe"]):
                    try:
                        pname = (p.name() or "").lower()
                        pexe = (p.exe() or "").lower()
                        if "opencode-cli" in pname and BRAND not in pexe and p.pid != os.getpid():
                            p.terminate()
                            stale.append(p)
                    except Exception:
                        pass
                if stale:
                    _, alive = psutil.wait_procs(stale, timeout=2)
                    for p in alive:
                        try:
                            p.kill()
                        except Exception:
                            pass
        except Exception:
            pass

        if not self._ensure_service_proxy():
            return {
                "ok": False,
                "message": f"Service proxy failed to start on 127.0.0.1:{SERVICE_PROXY_PORT}. Close and reopen Opencode Unlimited.",
            }

        svc_cfg = find_opencode_service_file() or opencode_service_file_candidates()[0]
        already_wired = False
        if svc_cfg.is_file():
            try:
                cfg = json.loads(svc_cfg.read_text(encoding="utf-8"))
                env_map = cfg.get("env", {}) if isinstance(cfg.get("env"), dict) else {}
                proxy_url = f"http://127.0.0.1:{SERVICE_PROXY_PORT}"
                already_wired = all(
                    proxy_url in str(env_map.get(k, ""))
                    for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy")
                )
            except Exception:
                pass
        if not already_wired:
            wired = self.toggle_desktop_service_proxy(True)
            if not wired.get("ok"):
                # Desktop UI itself will still be launched with proxy switches,
                # but report the service wiring failure in logs.
                pass
        env = os.environ.copy()
        proxy_url = f"http://127.0.0.1:{SERVICE_PROXY_PORT}"
        for key in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
            env[key] = proxy_url
        for key in ("NO_PROXY", "no_proxy"):
            env[key] = "127.0.0.1,localhost,::1"
        for key in ("ALL_PROXY", "all_proxy"):
            env.pop(key, None)
        subprocess.Popen(
            [
                desktop,
                f"--proxy-server={proxy_url}",
                "--proxy-bypass-list=127.0.0.1;localhost;[::1];*.local",
            ],
            env=env,
            close_fds=True,
        )
        emode = "warp"
        try:
            from proxy_chain import get_egress_config
            emode = str(get_egress_config().get("mode", "warp") or "warp").strip().lower()
        except Exception:
            pass
        lane = "Tor lane" if emode == "tor" else ("custom proxy lane" if emode == "custom" else "WARP lane")
        return {"ok": True, "message": f"Launched OpenCode Desktop through the {lane}."}

    def fix_opencode_service(self) -> dict:
        """Terminate stuck opencode-cli sidecar daemons and restart the service cleanly."""
        killed = 0
        stopped: list = []
        try:
            import psutil
            for p in psutil.process_iter(["name", "exe"]):
                try:
                    name = (p.name() or "").lower()
                    exe = (p.exe() or "").lower()
                    # Only the Desktop/CLI sidecar (opencode-cli.exe), never the
                    # user's npm `opencode.exe` CLI sessions.
                    if "opencode-cli" in name and BRAND not in exe:
                        p.kill()
                        stopped.append(p)
                        killed += 1
                except Exception:
                    pass
            if stopped:
                psutil.wait_procs(stopped, timeout=2)
        except Exception:
            pass

        # Stop service via CLI if installed
        cli = find_opencode_cli()
        if cli:
            try:
                subprocess.run(
                    [cli, "service", "stop"],
                    capture_output=True,
                    timeout=5.0,
                    creationflags=CREATE_NO_WINDOW,
                )
            except Exception:
                pass

        # Re-wire proxy env cleanly and restart the service.
        res = self.toggle_desktop_service_proxy(True)
        if not res.get("ok"):
            return {
                "ok": False,
                "message": f"Service ports cleared (terminated {killed} stale processes), but service restart failed: {res.get('message')}",
            }
        return {"ok": True, "message": f"Service ports unblocked (terminated {killed} stale processes). Ready to launch!"}

    def launch_cli(self) -> dict:
        _deploy_scripts_and_shims()
        shim = BIN_DIR / "opencode.cmd"
        if not shim.is_file():
            return {"ok": False, "message": "opencode CLI shim not ready; run Install / Repair first."}
        wt = shutil.which("wt.exe")
        if wt:
            subprocess.Popen([wt, "cmd.exe", "/k", str(shim)], close_fds=True)
        else:
            subprocess.Popen(
                ["cmd.exe", "/c", "start", "OpenCode Unlimited CLI", "cmd.exe", "/k", str(shim)],
                shell=False,
                close_fds=True,
            )
        return {"ok": True, "message": "Opened OpenCode CLI terminal via Zen Lane."}

    def install_or_repair(self) -> dict:
        if not self._action_lock.acquire(blocking=False):
            return {"ok": False, "message": "Another setup action is in progress."}
        try:
            emode = "warp"
            try:
                from proxy_chain import get_egress_config
                emode = str(get_egress_config().get("mode", "warp") or "warp").strip().lower()
            except Exception:
                pass
            deploy = _deploy_scripts_and_shims()
            _update_user_path(True)
            if not deploy.get("plugin_config_ok"):
                return {
                    "ok": False,
                    "message": (
                        "Plugin setup failed: "
                        f"{deploy.get('plugin_config_message', 'unknown error')}. "
                        "Fix OpenCode configuration and click Install / Repair again."
                    ),
                }
            if not find_opencode_cli():
                return {"ok": False, "message": "OpenCode CLI not found. Install OpenCode from https://opencode.ai or run the installer. Shims and plugin were deployed to the standard locations."}
            if emode in ("warp", "clean"):
                warp_bin, install_detail = _ensure_warp_client_available(force=True)
                if not warp_bin and not _warp_install_busy(install_detail):
                    return {
                        "ok": False,
                        "message": (
                            "Cloudflare WARP could not be installed automatically: "
                            f"{install_detail}. Approve the Windows UAC prompt and click Install / Repair again."
                        ),
                    }
            self.toggle_autostart(True)
            self.toggle_worker("keeper", True)
            self.toggle_worker("guard", True)
            if emode in ("warp", "clean"):
                self.warp_connect()
            elif emode == "tor":
                def _ensure_tor_install() -> None:
                    try:
                        from tor_manager import ensure_portable_tor_healthy
                        ensure_portable_tor_healthy()
                    except Exception:
                        pass
                    _clear_probe_cache()
                    if self._background:
                        self._refresh_egress_async(force=True)
                if self._background:
                    threading.Thread(target=_ensure_tor_install, daemon=True).start()
                else:
                    # CLI install must finish Tor setup before the process exits.
                    _ensure_tor_install()
            self.toggle_desktop_service_proxy(True)
            _clear_probe_cache()
            self._refresh_egress_async(force=True)
            lane = "Tor lane" if emode == "tor" else ("custom proxy lane" if emode == "custom" else "WARP lane")
            return {"ok": True, "message": f"Installed/repaired shims, PATH, tasks, {lane}, and Desktop service."}
        finally:
            self._action_lock.release()

    def uninstall_all(self) -> dict:
        if not self._action_lock.acquire(blocking=False):
            return {"ok": False, "message": "Another setup action is in progress."}
        try:
            self.toggle_autostart(False)
            self.toggle_worker("guard", False)
            self.toggle_worker("keeper", False)
            self.toggle_desktop_service_proxy(False)
            if is_killswitch_installed():
                self.toggle_firewall(False)
            _update_user_path(False)
            warp = find_warp_cli()
            if warp:
                run_warp(["disconnect"], warp_bin=warp)
            try:
                remove_opencode_plugin(Path(DEST_DIR) / "plugin")
            except Exception:
                pass
            if DEST_DIR.is_dir():
                shutil.rmtree(DEST_DIR, ignore_errors=True)
            with self._egress_lock:
                self._egress_v6 = ""
            return {"ok": True, "message": "Uninstalled background tasks, shims, proxy overrides, and state."}
        finally:
            self._action_lock.release()

    def open_logs_folder(self) -> dict:
        ensure_dirs()
        os.startfile(str(DEST_DIR))  # type: ignore[attr-defined]
        return {"ok": True, "message": f"Opened {DEST_DIR}"}

    def copy_text(self, text: str) -> dict:
        try:
            subprocess.run(["clip.exe"], input=text, text=True, creationflags=CREATE_NO_WINDOW, timeout=3.0)
            return {"ok": True, "message": f"Copied: {text}"}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def open_external_url(self, url: str) -> dict:
        try:
            webbrowser.open(url)
            return {"ok": True, "url": url}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}


def _attach_parent_console() -> None:
    try:
        if ctypes.windll.kernel32.AttachConsole(-1):
            sys.stdin = open("CONIN$", "r", encoding="utf-8", errors="replace")
            sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace")
            sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace")
    except Exception:
        pass


def _cli_emit(msg: str, write_log: bool = True) -> None:
    """Print a CLI-mode status line and optionally append it to the install log."""
    try:
        if sys.stdout is not None:
            print(msg, flush=True)
        else:
            print(msg)
    except Exception:
        pass
    if not write_log:
        return
    try:
        log_path = DEST_DIR / "logs" / "install.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def _run_cli_mode(argv: list[str]) -> int | None:
    if argv and argv[0] in ("--install", "--repair", "--uninstall"):
        _attach_parent_console()
        mode = argv[0]
        write_log = mode != "--uninstall"
        try:
            api = AvatarControlApi(background=False)
            result = api.uninstall_all() if mode == "--uninstall" else api.install_or_repair()
        except Exception as exc:
            result = {"ok": False, "message": str(exc)}
        ok = bool(result.get("ok"))
        tag = "OK" if ok else "ERROR"
        _cli_emit(f"[{tag}] {result.get('message', '')}".strip(), write_log=write_log)
        return 0 if ok else 1
    if len(argv) >= 2 and argv[0] == "--worker":
        role = argv[1].lower()
        if role == "keeper":
            import warp_keeper
            return warp_keeper.main()
        if role == "guard":
            import zen_guard
            return zen_guard.main()
    if len(argv) >= 2 and argv[0] == "--firewall":
        ok, msg = install_killswitch() if argv[1] == "install" else remove_killswitch()
        print(msg)
        return 0 if ok else 1
    if argv and argv[0] == "--lane":
        _attach_parent_console()
        import zen_lane
        sys.argv = ["zen_lane.py", *argv[1:]]
        return zen_lane.main()
    if argv and argv[0] == "--clear":
        _attach_parent_console()
        import opencode_db
        return opencode_db.main(argv[1:])
    if argv and argv[0] == "--hop":
        _attach_parent_console()
        import zen_hop
        return zen_hop.main()
    if argv and argv[0] == "--doctor":
        _attach_parent_console()
        import doctor
        return doctor.main()
    return None


def _is_webview2_available() -> bool:
    """Check registry for installed Microsoft Edge WebView2 Runtime or Edge Canary/Beta/Dev."""
    try:
        import winreg
        keys = (
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{56EB18F8-B008-4CBD-B6D2-8C97FE7E9062}"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{56EB18F8-B008-4CBD-B6D2-8C97FE7E9062}"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{56EB18F8-B008-4CBD-B6D2-8C97FE7E9062}"),
        )
        for hive, subkey in keys:
            try:
                with winreg.OpenKey(hive, subkey) as k:
                    val, _ = winreg.QueryValueEx(k, "pv")
                    if val and str(val).strip() not in ("0.0.0.0", "0"):
                        return True
            except Exception:
                continue
    except Exception:
        pass
    return False


def _prompt_webview2_install() -> None:
    """Prompt user to download official Microsoft Edge WebView2 runtime if missing."""
    import webbrowser
    MB_YESNO = 0x00000004
    MB_ICONEXCLAMATION = 0x00000030
    IDYES = 6
    msg = (
        "Microsoft Edge WebView2 Runtime is required to run the Opencode Unlimited UI.\n\n"
        "It was not detected on this Windows installation (this commonly occurs on "
        "older Windows 10 versions or stripped/lite/gaming Windows editions).\n\n"
        "Would you like to open the official Microsoft WebView2 installer download page now?"
    )
    ans = ctypes.windll.user32.MessageBoxW(
        None,
        msg,
        "Opencode Unlimited — WebView2 Required",
        MB_YESNO | MB_ICONEXCLAMATION,
    )
    if ans == IDYES:
        webbrowser.open("https://go.microsoft.com/fwlink/p/?LinkId=2124703")


def _load_ui_html() -> str:
    """Load index.html from bundle or adjacent filesystem paths."""
    candidates = (
        _BUNDLE / "src" / "ui" / "index.html",
        _BUNDLE / "windows" / "ui" / "index.html",
        _BUNDLE / "ui" / "index.html",
        Path(__file__).resolve().parent / "ui" / "index.html",
        Path(__file__).resolve().parent / "src" / "ui" / "index.html",
        Path(__file__).resolve().parent / "windows" / "ui" / "index.html",
        DEST_DIR / "ui" / "index.html",
    )
    for p in candidates:
        if p.is_file():
            try:
                txt = p.read_text(encoding="utf-8")
                if txt.strip():
                    return txt
            except Exception:
                pass
    raise FileNotFoundError("Could not find index.html in application bundle or local folders.")


def _log_startup_error(exc: Exception) -> None:
    """Log startup exceptions to disk and present an informative dialog."""
    import traceback
    err_text = traceback.format_exc()
    try:
        log_dir = DEST_DIR / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "avatar_ui_error.log").write_text(err_text, encoding="utf-8")
    except Exception:
        pass
    MB_OK = 0x00000000
    MB_ICONERROR = 0x00000010
    ctypes.windll.user32.MessageBoxW(
        None,
        f"Failed to initialize Opencode Unlimited UI:\n\n{exc}\n\n"
        f"Details have been written to:\n{DEST_DIR}\\logs\\avatar_ui_error.log",
        "Opencode Unlimited — Startup Error",
        MB_OK | MB_ICONERROR,
    )


def _kill_previous_instances() -> int:
    """Terminate lingering previous GUI instances (never live background workers)."""
    current_pid = os.getpid()
    parent_pid = os.getppid()
    count = 0
    cli_flags = ("--worker", "--lane", "--hop", "--clear", "--doctor", "--firewall")
    try:
        import psutil
        for p in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                pid = p.info["pid"]
                if pid in (current_pid, parent_pid):
                    continue
                name = (p.info["name"] or "").lower()
                cmd = " ".join(p.info.get("cmdline") or []).lower()
                if any(flag in cmd for flag in cli_flags):
                    continue
                # Terminate duplicate/old OpencodeUnlimited GUI executables
                if "opencodeunlimited" in name:
                    p.kill()
                    count += 1
                # Terminate orphaned python GUI processes (avatar_ui.py only)
                elif "python" in name and "avatar_ui.py" in cmd:
                    p.kill()
                    count += 1
            except Exception:
                pass
        if count > 0:
            time.sleep(0.4)
    except Exception:
        pass
    return count


def main() -> int:
    cli_rc = _run_cli_mode(sys.argv[1:])
    if cli_rc is not None:
        return cli_rc

    existing = _find_existing_window()
    if existing:
        _focus_existing_window(existing)
        return 0

    # Clean up any lingering duplicate GUI instance before starting a new one.
    _kill_previous_instances()

    if not _is_webview2_available():
        _prompt_webview2_install()
        return 1

    try:
        html_content = _load_ui_html()
    except Exception as exc:
        _log_startup_error(exc)
        return 1

    ico_path = Path()
    for candidate_ico in (
        _BUNDLE / "src" / "assets" / "avatar.ico",
        _BUNDLE / "windows" / "assets" / "avatar.ico",
        _BUNDLE / "assets" / "avatar.ico",
        Path(__file__).resolve().parent / "assets" / "avatar.ico",
    ):
        if candidate_ico.is_file():
            ico_path = candidate_ico
            break

    cache_dir = DEST_DIR / "webview_cache"
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass

    api = AvatarControlApi()
    window = webview.create_window(
        WINDOW_TITLE,
        html=html_content,
        js_api=api,
        width=1180,
        height=790,
        min_size=(980, 680),
        background_color="#070b14",
        text_select=True,
    )
    window.events.shown += _enable_dark_titlebar
    start_kwargs: dict = {
        "gui": "edgechromium",
        "debug": False,
        "storage_path": str(cache_dir),
        "private_mode": False,
    }
    if ico_path.is_file():
        start_kwargs["icon"] = str(ico_path)

    try:
        webview.start(**start_kwargs)
    except Exception as exc:
        _log_startup_error(exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
