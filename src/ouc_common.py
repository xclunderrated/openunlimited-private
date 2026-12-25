"""Shared paths, process helpers, WARP controls, and IPv6 utilities."""

from __future__ import annotations

import contextlib
import ctypes
import ipaddress
import json
import os
import re
import shlex
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Iterator

BRAND = "opencode-unlimited"
CREATE_NO_WINDOW = 0x08000000
IS_WINDOWS = os.name == "nt"

if IS_WINDOWS:
    LOCAL_APPDATA = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    DEST_DIR = LOCAL_APPDATA / BRAND
else:
    LOCAL_APPDATA = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    DEST_DIR = LOCAL_APPDATA / BRAND
SCRIPTS_DIR = DEST_DIR / "scripts"
BIN_DIR = DEST_DIR / "bin"
GUARD_DIR = DEST_DIR / "guard"
KEEPER_DIR = DEST_DIR / "keeper"
LANE_DIR = DEST_DIR / "lane"

PAUSE_FILE = DEST_DIR / "keeper.pause"
GUARD_STATE_FILE = GUARD_DIR / "state.json"
GUARD_LOG_FILE = GUARD_DIR / "guard.log"
KEEPER_LOG_FILE = KEEPER_DIR / "keeper.log"


def _dedup_paths(paths: list[Path]) -> list[Path]:
    seen: set[str] = set()
    out: list[Path] = []
    for path in paths:
        key = str(path).lower() if IS_WINDOWS else str(path)
        if key not in seen:
            seen.add(key)
            out.append(path)
    return out


def opencode_data_dirs() -> list[Path]:
    """OpenCode data directories in probe order (Linux behavior unchanged)."""
    home = Path.home()
    if IS_WINDOWS:
        local = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        roaming = Path(os.environ.get("APPDATA") or (home / "AppData" / "Roaming"))
        dirs = [
            local / "opencode",
            home / ".local" / "share" / "opencode",
            roaming / "opencode",
        ]
    else:
        data_home = Path(os.environ.get("XDG_DATA_HOME") or (home / ".local" / "share"))
        dirs = [data_home / "opencode"]
    return _dedup_paths(dirs)


def opencode_db_candidates() -> list[Path]:
    return [d / "opencode.db" for d in opencode_data_dirs()]


def opencode_db_path() -> Path:
    override = os.environ.get("OPENCODE_DB", "").strip()
    if override:
        return Path(override)
    candidates = opencode_db_candidates()
    for path in candidates:
        if path.is_file():
            return path
    return candidates[0]


def opencode_log_candidates() -> list[Path]:
    return [d / "log" / "opencode.log" for d in opencode_data_dirs()]


def opencode_log_file() -> Path:
    candidates = opencode_log_candidates()
    for path in candidates:
        if path.is_file():
            return path
    return candidates[0]


def opencode_service_file_candidates() -> list[Path]:
    """Candidate OpenCode service registration files, newest format first."""
    home = Path.home()
    files: list[Path] = []
    env_file = os.environ.get("OPENCODE_SERVICE_FILE", "").strip()
    if env_file:
        files.append(Path(env_file))
    state_home = Path(os.environ.get("XDG_STATE_HOME") or (home / ".local" / "state"))
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
    if IS_WINDOWS:
        local = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        roaming = Path(os.environ.get("APPDATA") or (home / "AppData" / "Roaming"))
        files.extend([
            local / "opencode" / "service.json",
            roaming / "opencode" / "service.json",
        ])
        files.append(state_home / "opencode" / "service.json")
        files.extend(d / "service.json" for d in opencode_data_dirs())
        files.append(config_home / "opencode" / "service.json")
    else:
        files.extend([
            state_home / "opencode" / "service.json",
            *(d / "service.json" for d in opencode_data_dirs()),
            config_home / "opencode" / "service.json",
        ])
    return _dedup_paths(files)


def find_opencode_service_file() -> Path | None:
    for path in opencode_service_file_candidates():
        if path.is_file():
            return path
    return None


def opencode_config_candidates() -> list[Path]:
    home = Path.home()
    files: list[Path] = []
    env_config = os.environ.get("OPENCODE_CONFIG", "").strip()
    if env_config:
        files.append(Path(env_config))
    if IS_WINDOWS:
        appdata = Path(os.environ.get("APPDATA") or (home / "AppData" / "Roaming"))
        config_dirs = [appdata / "opencode", home / ".config" / "opencode"]
    else:
        config_home = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
        config_dirs = [config_home / "opencode"]
    for d in config_dirs:
        files.extend([d / "opencode.jsonc", d / "opencode.json"])
    return _dedup_paths(files)


OPENCODE_LOG_FILE = opencode_log_file()

TASK_KEEPER = "OpencodeUnlimited-Keeper"
TASK_GUARD = "OpencodeUnlimited-Guard"
FW_RULE_PREFIX = "OUC_LEAKGUARD_"
SERVICE_PROXY_PORT = int(os.environ.get("OUC_SERVICE_PROXY_PORT", "41987"))
WARP_PROXY_PORT = 40000

_WARP_CANDIDATES = (
    Path(r"C:\Program Files\Cloudflare\Cloudflare WARP\warp-cli.exe"),
    Path(r"C:\Program Files (x86)\Cloudflare\Cloudflare WARP\warp-cli.exe"),
    LOCAL_APPDATA / "Cloudflare" / "Cloudflare WARP" / "warp-cli.exe",
    Path("/usr/bin/warp-cli"),
    Path("/usr/local/bin/warp-cli"),
    Path("/bin/warp-cli"),
)

_OPENCODE_CANDIDATES = (
    LOCAL_APPDATA / "Programs" / "ai.opencode.desktop" / "opencode-cli.exe",
    LOCAL_APPDATA / "Programs" / "ai.opencode.desktop" / "resources" / "opencode-cli.exe",
    LOCAL_APPDATA / "Programs" / "OpencodeUnlimited" / "opencode.exe",
    Path.home() / ".opencode" / "bin" / "opencode.exe",
    LOCAL_APPDATA / "opencode" / "opencode.exe",
    Path.home() / ".bun" / "bin" / "opencode.exe",
    Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "npm" / "opencode.cmd",
    Path("/usr/bin/opencode"),
    Path("/usr/local/bin/opencode"),
    Path("/bin/opencode"),
    Path.home() / ".opencode" / "bin" / "opencode",
    Path.home() / ".bun" / "bin" / "opencode",
    Path.home() / ".local" / "bin" / "opencode",
)

_LINUX_LOCK_DIR = DEST_DIR / ".locks"
_HELD_LOCKS: set[int] = set()

_FALLBACK_OPENCODE_AAAA = (
    "2606:4700::6810:7f60",
    "2606:4700::6810:8060",
    "2606:4700::6810:84e5",
    "2606:4700::6810:85e5",
    "2606:4700::6811:d209",
    "2606:4700::6812:a42",
    "2606:4700::6812:b42",
    "2606:4700:10::6814:2011",
    "2606:4700:10::6814:2111",
    "2606:4700:10::6814:2211",
    "2606:4700:10::6814:2311",
    "2606:4700:10::ac42:ad95",
    "2606:4700:10::ac42:ad96",
    "2606:4700:10::ac42:ad97",
    "2606:4700:10::ac42:ad98",
    "2606:4700:20::681a:641",
    "2606:4700:20::681a:741",
    "2606:4700:20::681a:841",
    "2606:4700:20::681a:941",
    "2606:4700:30::6818:101",
    "2606:4700:30::6818:201",
    "2606:4700:30::6818:301",
    "2606:4700:30::6818:401",
    "2606:4700:30::ac43:8001",
    "2606:4700:30::ac43:8002",
    "2606:4700:30::ac43:9001",
    "2606:4700:30::ac43:9002",
    "2606:4700:30::ac43:a001",
    "2606:4700:30::ac43:a002",
    "2606:4700:31::a29f:8001",
    "2606:4700:31::a29f:8002",
    "2606:4700:31::a29f:9001",
    "2606:4700:31::a29f:9002",
)

_IPV6_RE = re.compile(r"\b([0-9a-fA-F:]+:[0-9a-fA-F:]+)\b")
_WARP_ERROR_RE = re.compile(
    r"(?im)(^\s*(?:error|err)\s*:"
    r"|\bold registration is still around\b"
    r"|\bfailed to communicate with the warp api\b"
    r"|\bregistration (?:is )?missing\b"
    r"|\bnot registered\b)"
)


def warp_output_is_error(output: str | None) -> bool:
    """Return True when warp-cli reported an error even if it exited 0."""
    return bool(_WARP_ERROR_RE.search(output or ""))


def ensure_dirs() -> None:
    """Create state and log directories if missing."""
    for d in (DEST_DIR, SCRIPTS_DIR, BIN_DIR, GUARD_DIR, KEEPER_DIR, LANE_DIR):
        d.mkdir(parents=True, exist_ok=True)


def run_hidden(
    args: list[str],
    timeout: float = 15.0,
) -> subprocess.CompletedProcess[str]:
    """Run a subprocess without spawning a visible console window on Windows."""
    kwargs: dict = {
        "capture_output": True,
        "text": True,
        "timeout": timeout,
    }
    if IS_WINDOWS:
        kwargs["creationflags"] = CREATE_NO_WINDOW
    return subprocess.run(args, **kwargs)


def find_warp_cli() -> str | None:
    """Locate the Cloudflare warp-cli binary."""
    env_bin = os.environ.get("OUC_WARP_BIN", "").strip()
    if env_bin and Path(env_bin).is_file():
        return env_bin
    on_path = shutil.which("warp-cli")
    if on_path:
        return on_path
    for candidate in _WARP_CANDIDATES:
        if candidate.is_file():
            return str(candidate)
    return None


def _is_wrapper_script(path: Path) -> bool:
    """Return True when path is a shell/python lane shim for opencode."""
    try:
        if not path.is_file():
            return False
        with path.open("rb") as fh:
            head = fh.read(4096)
        if not head.startswith(b"#!"):
            return False
        text = head.decode("utf-8", errors="ignore")
        markers = ("zen-lane", "linux_lane", "OUC_REAL_BIN", BRAND)
        return any(marker in text for marker in markers)
    except Exception:
        return False


def find_opencode_cli() -> str | None:
    """Locate the real opencode CLI binary, skipping wrapper shims."""
    env_bin = os.environ.get("OUC_REAL_BIN", "").strip()
    if env_bin and Path(env_bin).is_file():
        return env_bin

    # 1. Check running processes first
    try:
        import psutil
        for p in psutil.process_iter(["name", "exe"]):
            try:
                name = (p.info["name"] or "").lower()
                exe = p.info["exe"] or ""
                if (
                    ("opencode-cli" in name or name in ("opencode.exe", "opencode"))
                    and BRAND not in exe.lower()
                    and not _is_wrapper_script(Path(exe))
                ):
                    if Path(exe).is_file():
                        return str(exe)
            except Exception:
                pass
    except Exception:
        pass

    # 2. Check standard candidate paths (skip lane wrappers anywhere).
    for candidate in _OPENCODE_CANDIDATES:
        if candidate.is_file() and not _is_wrapper_script(candidate):
            return str(candidate)

    # 3. Check AppData Roaming CLI versions
    appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    cli_dir = appdata / "ai.opencode.desktop" / "cli"
    if cli_dir.is_dir():
        for p in sorted(cli_dir.rglob("opencode-cli.exe"), reverse=True):
            if p.is_file():
                return str(p)

    # 4. PATH lookup
    for name in ("opencode.exe", "opencode"):
        found = shutil.which(name)
        if not found:
            continue
        low = found.lower()
        if BRAND in low or "opencode-infinite" in low:
            continue
        if _is_wrapper_script(Path(found)):
            continue
        return found
    return None


def find_opencode_desktop() -> str | None:
    """Locate OpenCode Desktop GUI executable if installed."""
    # 1. Check running processes first (strictly desktop processes, never the
    # npm/CLI `opencode.exe`, which shares the executable name on some installs).
    try:
        import psutil
        for p in psutil.process_iter(["name", "exe"]):
            try:
                name = (p.info["name"] or "").lower()
                exe = p.info["exe"] or ""
                if not exe or BRAND in exe.lower() or not Path(exe).is_file():
                    continue
                low = exe.lower()
                if "opencode-desktop" in name:
                    return str(exe)
                if name == "opencode.exe" and "node_modules" not in low and "\\npm\\" not in low:
                    parent = Path(exe).parent
                    if (parent / "opencode-desktop.dll").is_file() or "ai.opencode.desktop" in low:
                        return str(exe)
            except Exception:
                pass
    except Exception:
        pass

    candidates = (
        LOCAL_APPDATA / "Programs" / "ai.opencode.desktop" / "opencode-desktop.exe",
        LOCAL_APPDATA / "Programs" / "ai.opencode.desktop" / "OpenCode.exe",
        LOCAL_APPDATA / "Programs" / "ai.opencode.desktop" / "opencode.exe",
        LOCAL_APPDATA / "Programs" / "OpenCode" / "opencode-desktop.exe",
        LOCAL_APPDATA / "Programs" / "OpenCode" / "OpenCode.exe",
        LOCAL_APPDATA / "OpenCode" / "OpenCode.exe",
        Path(r"C:\Program Files\OpenCode\OpenCode.exe"),
        Path(r"C:\Program Files\ai.opencode.desktop\opencode-desktop.exe"),
        Path(r"C:\Program Files\OpenCode\opencode-desktop.exe"),
        Path(r"C:\Program Files (x86)\OpenCode\OpenCode.exe"),
        Path(r"C:\Program Files (x86)\ai.opencode.desktop\OpenCode.exe"),
    )
    for c in candidates:
        if c.is_file():
            return str(c)

    # 3. Check Desktop and Start Menu shortcuts (.lnk)
    try:
        import win32com.client
        shell = win32com.client.Dispatch("WScript.Shell")
        shortcut_dirs = (
            Path.home() / "Desktop",
            Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        )
        for sdir in shortcut_dirs:
            if sdir.is_dir():
                for lnk in sdir.rglob("*opencode*.lnk"):
                    if "unlimited" in lnk.name.lower() or "infinite" in lnk.name.lower():
                        continue
                    try:
                        sc = shell.CreateShortCut(str(lnk))
                        target_path = sc.Targetpath
                        if not target_path:
                            continue
                        low = target_path.lower()
                        if "node_modules" in low or "\\npm\\" in low:
                            continue
                        if (
                            Path(target_path).is_file()
                            and low.endswith(("opencode.exe", "opencode-desktop.exe"))
                        ):
                            return str(target_path)
                    except Exception:
                        pass
    except Exception:
        pass

    return None


def _warp_command_prefix(exe: str) -> list[str]:
    """Return the privilege prefix needed to invoke warp-cli on this platform."""
    if IS_WINDOWS:
        return []
    try:
        if os.geteuid() == 0 or os.environ.get("OUC_WARP_NO_SUDO") == "1":
            return []
    except Exception:
        return []
    sudo = shutil.which("sudo")
    if not sudo:
        return []
    return [sudo, "-n"]


def run_warp(
    args: list[str],
    warp_bin: str | None = None,
    timeout: float = 15.0,
) -> tuple[int, str]:
    """Invoke warp-cli, probing --accept-tos first then falling back."""
    exe = warp_bin or find_warp_cli()
    if not exe:
        return 1, "warp-cli not found"

    prefix = _warp_command_prefix(exe)
    last_out = ""
    attempts = ([*prefix, exe, "--accept-tos", *args], [*prefix, exe, *args])
    for idx, attempt in enumerate(attempts):
        try:
            res = run_hidden(attempt, timeout=timeout)
            out = (res.stdout or "") + ("\n" + res.stderr if res.stderr else "")
            out = out.strip()
            last_out = out
            rc = res.returncode
            if rc == 0 and not warp_output_is_error(out):
                return 0, out
            # Only retry without --accept-tos when the flag itself was rejected;
            # for real WARP errors retrying the same command just doubles load.
            low = out.lower()
            if idx == 0 and (
                "accept-tos" in low
                or "unexpected argument" in low
                or "unrecognized" in low
                or "unknown argument" in low
            ):
                continue
            return (rc if rc != 0 else 1), out
        except Exception as exc:
            last_out = str(exc)
            if idx == 0:
                continue
    return 1, last_out


def warp_tunnel_protocol(warp_bin: str | None = None) -> str:
    """Return the current WARP tunnel protocol ('masque' or 'wireguard'), or ''."""
    rc, out = run_warp(["-j", "settings", "list"], warp_bin=warp_bin, timeout=6.0)
    if rc == 0 and out.startswith("{"):
        try:
            data = json.loads(out)
            proto = data.get("settings", {}).get("warp_tunnel_protocol")
            if isinstance(proto, str):
                return proto.strip().lower()
        except Exception:
            pass
    return ""


def warp_mode(warp_bin: str | None = None) -> str:
    """Return current WARP operation_mode from settings JSON (e.g. 'warp')."""
    rc, out = run_warp(["-j", "settings", "list"], warp_bin=warp_bin, timeout=6.0)
    if rc == 0 and out.startswith("{"):
        try:
            data = json.loads(out)
            op = data.get("settings", {}).get("operation_mode") or data.get("operation_mode")
            if isinstance(op, str):
                return op
            if isinstance(op, dict):
                return ",".join(op.keys())
        except Exception:
            pass
    return ""


def _warp_reason_text(reason: object) -> str:
    if isinstance(reason, str):
        return reason.strip()
    if isinstance(reason, dict):
        parts: list[str] = []
        for key, value in reason.items():
            if key == "SettingsChanged":
                continue
            if isinstance(value, str):
                parts.append(f"{key}:{value}")
            elif isinstance(value, dict):
                for k2, v2 in value.items():
                    if isinstance(v2, (str, int, float)) and not isinstance(v2, bool):
                        parts.append(f"{k2}:{v2}")
        return " ".join(parts)
    return ""


def warp_status(warp_bin: str | None = None) -> tuple[bool, str, str]:
    """Return (is_connected, mode_name, detail_text) for WARP."""
    rc, out = run_warp(["-j", "status"], warp_bin=warp_bin, timeout=8.0)
    if rc == 0 and out.startswith("{"):
        try:
            data = json.loads(out)
            status = str(data.get("status", ""))
            connected = status.lower() == "connected"
            mode = ""
            reason = data.get("reason")
            if isinstance(reason, dict):
                cur = (
                    reason.get("SettingsChanged", {}).get("current", {})
                    if isinstance(reason.get("SettingsChanged"), dict)
                    else {}
                )
                op_mode = cur.get("operation_mode")
                if isinstance(op_mode, str):
                    mode = op_mode
                elif isinstance(op_mode, dict):
                    mode = ",".join(op_mode.keys())
            if not mode:
                mode = warp_mode(warp_bin=warp_bin)
            detail = status
            reason_text = _warp_reason_text(reason)
            if reason_text:
                detail = f"{status} ({reason_text})"
            return connected, mode, detail
        except Exception:
            pass

    rc2, out2 = run_warp(["status"], warp_bin=warp_bin, timeout=8.0)
    first = out2.splitlines()[0] if out2 else ""
    connected = rc2 == 0 and "Connected" in first and "Disconnected" not in first
    return connected, "", out2.strip() or first


def warp_scope_ready(warp_bin: str, scope: str, check_socks: bool = True) -> bool:
    """Return True when WARP is connected and usable in the requested scope."""
    connected, mode, _ = warp_status(warp_bin)
    if not connected:
        return False
    mode_l = (mode or "").lower()
    if scope == "isolated":
        if "proxy" not in mode_l:
            return False
        if not check_socks:
            return True
        try:
            from tor_manager import test_socks5_alive
            return bool(test_socks5_alive(40000))
        except Exception:
            return False
    if "proxy" in mode_l:
        return False
    return bool(get_warp_local_v6())


def warp_apply_scope(
    warp_bin: str,
    scope: str,
    force_mode: bool = False,
    set_protocol: bool = True,
) -> None:
    """Configure WARP protocol and operation mode for the requested scope.

    Cloudflare's proxy mode (App-Only / isolated) only supports the MASQUE
    protocol; forcing WireGuard while entering proxy mode makes WARP fail with
    "Proxy mode only supports MASQUE". Full TUN scope uses WireGuard.
    """
    desired_proto = "masque" if scope == "isolated" else "wireguard"
    need_protocol = set_protocol or warp_tunnel_protocol(warp_bin) != desired_proto
    cur_mode = "" if force_mode else warp_mode(warp_bin).lower()
    if scope == "isolated":
        need_mode = force_mode or "proxy" not in cur_mode
        want_mode = "proxy"
    else:
        need_mode = force_mode or "warp" not in cur_mode
        want_mode = "warp"

    # Cloudflare WARP only applies protocol/mode changes reliably while
    # disconnected. Temporarily disconnect an active tunnel and restore it so
    # switching scopes never leaves WARP offline or in a mismatched mode.
    was_connected = False
    if need_protocol or need_mode:
        try:
            was_connected = bool(warp_status(warp_bin)[0])
        except Exception:
            was_connected = False
        if was_connected:
            run_warp(["disconnect"], warp_bin=warp_bin, timeout=10.0)

    if need_protocol:
        proto_arg = "MASQUE" if scope == "isolated" else "WireGuard"
        run_warp(["tunnel", "protocol", "set", proto_arg], warp_bin=warp_bin)
    if scope == "isolated":
        run_warp(["proxy", "port", "40000"], warp_bin=warp_bin)
    if need_mode:
        run_warp(["mode", want_mode], warp_bin=warp_bin)
    if was_connected:
        run_warp(["connect"], warp_bin=warp_bin, timeout=12.0)


def _warp_registration_present(warp_bin: str) -> bool:
    rc, out = run_warp(["-j", "registration", "show"], warp_bin=warp_bin, timeout=8.0)
    return rc == 0 and bool(out.strip()) and not warp_output_is_error(out)


def warp_reregister(warp_bin: str, max_attempts: int = 3) -> tuple[bool, str]:
    """Delete any old WARP registration and create a fresh one, with retries.

    Handles the asynchronous "Old registration is still around" response and
    transient "Failed to communicate with the WARP API" errors without rapid
    loops. Caller should hold the OpencodeUnlimitedWarpOp mutex.
    """
    max_attempts = max(1, int(max_attempts))
    run_warp(["disconnect"], warp_bin=warp_bin, timeout=10.0)
    last_msg = "unknown registration error"
    for attempt in range(max_attempts):
        # Delete registration (tolerate "not registered" / already gone).
        rc_del, out_del = run_warp(["registration", "delete"], warp_bin=warp_bin, timeout=15.0)
        # Wait until the old registration is visibly gone before creating new.
        wait_deadline = time.monotonic() + 5.0
        while _warp_registration_present(warp_bin) and time.monotonic() < wait_deadline:
            time.sleep(0.4)
        if _warp_registration_present(warp_bin):
            # Deletion was asynchronous or rejected; give it one more explicit try.
            rc_del, out_del = run_warp(["registration", "delete"], warp_bin=warp_bin, timeout=15.0)
            time.sleep(0.8)
        # Extra settle time for WARP backend cleanup.
        time.sleep(0.4)

        rc_new, out_new = run_warp(["registration", "new"], warp_bin=warp_bin, timeout=20.0)
        if rc_new == 0 and not warp_output_is_error(out_new):
            return True, out_new or "registration created"

        last_msg = out_new or out_del or "registration new failed"
        low = last_msg.lower()
        if "old registration is still around" in low:
            # Delete left a lingering backend registration; loop, delete again.
            time.sleep(1.0)
            continue
        if "already registered" in low:
            return True, last_msg
        if (
            "communicate with the warp api" in low
            or "timeout" in low
            or "timed out" in low
            or "network" in low
        ):
            if attempt + 1 < max_attempts:
                time.sleep(min(2.0 * (attempt + 1), 5.0))
                continue
            return False, last_msg
        if attempt + 1 < max_attempts:
            time.sleep(1.0)
    return False, last_msg


def is_cloudflare_v6(addr: str) -> bool:
    """Return True if IPv6 address belongs to Cloudflare/WARP global ranges."""
    try:
        ip = ipaddress.IPv6Address(addr.split("%", 1)[0])
    except ValueError:
        return False
    if ip.is_link_local or ip.is_loopback or ip.is_multicast or ip.is_private:
        return False
    low = ip.exploded.lower()
    return low.startswith(("2606:", "2a09:"))


def get_warp_local_v6() -> str | None:
    """Return the active WARP interface global IPv6 address, or None."""
    commands: list[list[str]] = []
    if IS_WINDOWS:
        commands.append(["netsh", "interface", "ipv6", "show", "addresses", "CloudflareWARP"])
    else:
        ip_bin = shutil.which("ip")
        if ip_bin:
            commands.append([ip_bin, "-6", "addr", "show", "dev", "CloudflareWARP"])
            commands.append([ip_bin, "-6", "addr", "show", "scope", "global"])
    for cmd in commands:
        try:
            res = run_hidden(cmd, timeout=5.0)
            if res.returncode != 0:
                continue
            for line in res.stdout.splitlines():
                for match in _IPV6_RE.finditer(line):
                    cand = match.group(1).split("/", 1)[0].split("%", 1)[0]
                    try:
                        ip = ipaddress.IPv6Address(cand)
                    except ValueError:
                        continue
                    if ip.is_link_local or ip.is_loopback or ip.is_multicast:
                        continue
                    if is_cloudflare_v6(str(ip)) or ip.is_global:
                        return str(ip)
        except Exception:
            pass
    return None


def _extract_v6_candidate(text: str) -> str:
    """Extract an IPv6 address from a Cloudflare trace or plain IP echo response."""
    if not text:
        return ""
    if "ip=" in text:
        for line in text.splitlines():
            if not line.startswith("ip="):
                continue
            cand = line.split("=", 1)[1].strip()
            try:
                if isinstance(ipaddress.ip_address(cand), ipaddress.IPv6Address):
                    return cand
            except ValueError:
                pass
        return ""
    cand = text.strip().splitlines()[0].strip() if text.strip() else ""
    try:
        if isinstance(ipaddress.ip_address(cand), ipaddress.IPv6Address):
            return cand
    except ValueError:
        pass
    return ""


def get_egress_v6(timeout: float = 8.0) -> str:
    """Query the external IPv6 egress for the active WARP scope.

    Isolated (app-only) scope queries strictly through WARP's local SOCKS5
    proxy on 127.0.0.1:40000 and never falls back to the host's native
    connection. Full TUN scope queries directly over IPv6 with environment
    proxies disabled.
    """
    scope = "isolated"
    try:
        from proxy_chain import get_egress_config
        raw = str(get_egress_config().get("warp_scope", "isolated") or "isolated").strip().lower()
        scope = "tun" if raw == "tun" else "isolated"
    except Exception:
        pass

    curl = shutil.which("curl.exe") or shutil.which("curl")
    # api6.ipify.org is IPv6-only, so it reliably reports the WARP IPv6 egress
    # both through the app-only SOCKS5 proxy and via TUN.
    endpoints = (
        "https://api6.ipify.org",
        "https://api64.ipify.org",
        "https://cloudflare.com/cdn-cgi/trace",
        "https://1.1.1.1/cdn-cgi/trace",
    )

    if scope == "isolated":
        if curl:
            for ep in endpoints:
                try:
                    res = run_hidden(
                        [
                            curl,
                            "-x",
                            "socks5h://127.0.0.1:40000",
                            "--noproxy",
                            "",
                            "-s",
                            "-m",
                            str(int(timeout)),
                            ep,
                        ],
                        timeout=timeout + 1.5,
                    )
                    cand = _extract_v6_candidate(res.stdout.strip())
                    if cand:
                        return cand
                except Exception:
                    pass
        return ""

    # Full TUN scope: direct IPv6 requests, ignoring stale proxy env variables.
    if curl:
        for ep in endpoints:
            try:
                res = run_hidden(
                    [curl, "--noproxy", "*", "-6", "-s", "-m", str(int(timeout)), ep],
                    timeout=timeout + 1.5,
                )
                cand = _extract_v6_candidate(res.stdout.strip())
                if cand:
                    return cand
            except Exception:
                pass

    # Direct urllib fallback (TUN scope only), bypassing environment proxies.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for ep in endpoints:
        try:
            req = urllib.request.Request(ep, headers={"User-Agent": "curl/8.0"})
            with opener.open(req, timeout=timeout) as resp:
                text = resp.read().decode("utf-8", errors="replace").strip()
            cand = _extract_v6_candidate(text)
            if cand:
                return cand
        except Exception:
            pass
    return ""


def normalize_v6_64(addr: str) -> str:
    """Normalize an IPv6 address to its /64 network prefix string."""
    clean = addr.strip().split("%", 1)[0]
    if not clean or ":" not in clean:
        return ""
    try:
        net = ipaddress.IPv6Network(f"{clean}/64", strict=False)
        return str(net.network_address)
    except ValueError:
        return ""


def is_keeper_paused() -> bool:
    """Check if zen-guard or zen-hop currently holds a valid pause lock."""
    if not PAUSE_FILE.is_file():
        return False
    try:
        data = json.loads(PAUSE_FILE.read_text(encoding="utf-8"))
        until = float(data.get("until", 0))
        if time.time() < until:
            return True
        PAUSE_FILE.unlink(missing_ok=True)
    except Exception:
        pass
    return False


@contextlib.contextmanager
def keeper_pause_ctx(reason: str, seconds: int = 180) -> Iterator[None]:
    """Temporarily pause warp-keeper ticks while rotating WARP registration."""
    ensure_dirs()
    token = f"{os.getpid()}:{time.time_ns()}"
    payload = {"until": time.time() + seconds, "reason": reason, "pid": os.getpid(), "token": token}
    try:
        PAUSE_FILE.write_text(json.dumps(payload), encoding="utf-8")
    except Exception:
        pass
    try:
        yield
    finally:
        try:
            current = json.loads(PAUSE_FILE.read_text(encoding="utf-8"))
            # Another process may have replaced our pause with a longer one.
            if current.get("token") == token:
                PAUSE_FILE.unlink(missing_ok=True)
        except Exception:
            pass


def _posix_lock_file(name: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", name)
    _LINUX_LOCK_DIR.mkdir(parents=True, exist_ok=True)
    return _LINUX_LOCK_DIR / f"{safe}.lock"


@contextlib.contextmanager
def _posix_flock(name: str, timeout: float, nonblocking: bool = False) -> Iterator[bool]:
    import fcntl

    fd = os.open(_posix_lock_file(name), os.O_CREAT | os.O_RDWR, 0o600)
    acquired = False
    try:
        deadline = time.monotonic() + max(0.0, timeout)
        flags = fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking or timeout <= 0 else 0)
        while True:
            try:
                fcntl.flock(fd, flags)
                acquired = True
                break
            except BlockingIOError:
                if nonblocking or time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
        yield acquired
    finally:
        try:
            if acquired:
                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)


@contextlib.contextmanager
def state_file_lock(timeout: float = 5.0) -> Iterator[None]:
    """Cross-process mutex guarding shared guard state read-modify-write cycles."""
    if not IS_WINDOWS:
        with _posix_flock("OpencodeUnlimitedState", timeout) as _acquired:
            yield
        return
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.WaitForSingleObject.restype = ctypes.c_uint32
        kernel32.ReleaseMutex.argtypes = [ctypes.c_void_p]
        kernel32.ReleaseMutex.restype = ctypes.c_bool
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_bool
        handle = kernel32.CreateMutexW(None, False, "Local\\OpencodeUnlimitedState")
    except Exception:
        yield
        return
    if not handle:
        yield
        return
    acquired = False
    try:
        rc = kernel32.WaitForSingleObject(handle, int(max(0.0, timeout) * 1000))
        acquired = rc in (0x00000000, 0x00000080)  # WAIT_OBJECT_0 / WAIT_ABANDONED
        yield
    finally:
        try:
            if acquired:
                kernel32.ReleaseMutex(handle)
            kernel32.CloseHandle(handle)
        except Exception:
            pass


@contextlib.contextmanager
def named_mutex_lock(name: str, timeout: float = 30.0) -> Iterator[bool]:
    """Cross-process mutex; yields True when acquired."""
    if not IS_WINDOWS:
        with _posix_flock(name, timeout, nonblocking=timeout <= 0) as acquired:
            yield acquired
        return
    handle = None
    acquired = False
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.WaitForSingleObject.restype = ctypes.c_uint32
        kernel32.ReleaseMutex.argtypes = [ctypes.c_void_p]
        kernel32.ReleaseMutex.restype = ctypes.c_bool
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_bool
        handle = kernel32.CreateMutexW(None, False, f"Local\\{name}")
    except Exception:
        yield True
        return
    if not handle:
        yield True
        return
    try:
        rc = kernel32.WaitForSingleObject(handle, int(max(0.0, timeout) * 1000))
        acquired = rc in (0x00000000, 0x00000080)  # WAIT_OBJECT_0 / WAIT_ABANDONED
        yield acquired
    finally:
        try:
            if acquired:
                kernel32.ReleaseMutex(handle)
            kernel32.CloseHandle(handle)
        except Exception:
            pass


def write_json_atomic(path: Path, data: object) -> None:
    """Write JSON via a temp file + atomic replace to avoid torn reads."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass


def clear_transient_opencode_caches(
    home_dir: Path | None = None,
    local_appdata: Path | None = None,
) -> list[str]:
    """Remove transient OpenCode caches without touching chats, service state, or tool binaries."""
    cleared: list[str] = []
    home = home_dir or Path.home()
    appdata = local_appdata or LOCAL_APPDATA
    share_dir = home / ".local" / "share" / "opencode"
    targets = [
        share_dir / "storage",
        share_dir / "olliecode-fingerprint.json",
        appdata / "opencode" / "cache",
    ]
    for target in targets:
        try:
            if target.is_file():
                target.unlink(missing_ok=True)
                cleared.append(target.name)
            elif target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
                cleared.append(target.name)
        except Exception:
            pass

    # Keep cached tool binaries (ripgrep/opencode-pty); clear only other cache entries.
    cache_dir = home / ".cache" / "opencode"
    if cache_dir.is_dir():
        try:
            for child in list(cache_dir.iterdir()):
                if child.name.lower() == "bin":
                    continue
                try:
                    if child.is_dir():
                        shutil.rmtree(child, ignore_errors=True)
                    else:
                        child.unlink(missing_ok=True)
                    cleared.append(child.name)
                except Exception:
                    pass
        except Exception:
            pass
    return cleared


def acquire_mutex(name: str) -> int | None:
    """Acquire a process-lifetime named mutex; returns handle if newly owned, else None."""
    if not IS_WINDOWS:
        import fcntl

        fd = os.open(_posix_lock_file(name), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return None
        _HELD_LOCKS.add(fd)
        return fd
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, f"Local\\{name}")
    if not handle:
        return None
    err = kernel32.GetLastError()
    ERROR_ALREADY_EXISTS = 183
    if err == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        return None
    return int(handle)


def is_admin() -> bool:
    """Return True if the current process has Administrator/root privileges."""
    if not IS_WINDOWS:
        try:
            return os.geteuid() == 0
        except Exception:
            return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def append_log(path: Path, message: str, max_bytes: int = 1_048_576) -> None:
    """Append timestamped log line with simple single-backup rotation."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.is_file() and path.stat().st_size > max_bytes:
            bak = path.with_suffix(path.suffix + ".1")
            if bak.is_file():
                bak.unlink()
            path.rename(bak)
    except Exception:
        pass
    stamp = time.strftime("%m-%d %H:%M:%S")
    try:
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {message}\n")
    except Exception:
        pass


def fetch_opencode_aaaa_pool() -> list[str]:
    """Gather live IPv6 addresses for opencode.ai via DoH, system DNS, and fallback."""
    pool: set[str] = set()

    for doh_url in (
        "https://1.1.1.1/dns-query?name=opencode.ai&type=AAAA",
        "https://1.0.0.1/dns-query?name=opencode.ai&type=AAAA",
        "https://dns.google/resolve?name=opencode.ai&type=AAAA",
    ):
        try:
            req = urllib.request.Request(doh_url, headers={"Accept": "application/dns-json"})
            with urllib.request.urlopen(req, timeout=3.5) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            for ans in data.get("Answer", []):
                if ans.get("type") == 28:
                    ip = str(ans.get("data", "")).strip()
                    ipaddress.IPv6Address(ip)
                    pool.add(ip)
        except Exception:
            pass

    import socket

    for host in ("opencode.ai", "api.opencode.ai"):
        try:
            for info in socket.getaddrinfo(host, 443, socket.AF_INET6, socket.SOCK_STREAM):
                ip = info[4][0].split("%", 1)[0]
                ipaddress.IPv6Address(ip)
                pool.add(ip)
        except Exception:
            pass

    # Only use the static fallback list when live DNS returned no addresses;
    # mixing stale fallback edges into a live pool can pin a dead edge.
    if not pool:
        pool.update(_FALLBACK_OPENCODE_AAAA)
    return sorted(pool)


BLACKLIST_MAX = 200
_USED_ROTATE_RE = re.compile(r"rotated #\d+:\s*(\S*)\s*->\s*(\S+)")
_USED_WALL_RE = re.compile(r"wall detected — rotating WARP /64 \(was:\s*([^\s)]+)\)")


def _load_guard_state_unlocked() -> dict:
    try:
        data = json.loads(GUARD_STATE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def load_used_prefixes() -> list[str]:
    """Return normalized /64 prefixes recorded in the guard anti-reuse blacklist."""
    state = _load_guard_state_unlocked()
    blacklist = state.get("blacklist")
    if not isinstance(blacklist, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in blacklist:
        prefix = normalize_v6_64(str(item))
        if prefix and prefix not in seen:
            seen.add(prefix)
            out.append(prefix)
    return out


def is_used_prefix(addr: str) -> bool:
    prefix = normalize_v6_64(addr)
    return bool(prefix) and prefix in set(load_used_prefixes())


def remember_used_prefixes(*addrs: str) -> list[str]:
    """Record used /64 prefixes in guard state without ever clearing history."""
    prefixes = [p for p in (normalize_v6_64(a) for a in addrs) if p]
    if not prefixes:
        return load_used_prefixes()
    try:
        with state_file_lock():
            state = _load_guard_state_unlocked()
            blacklist = state.get("blacklist")
            if not isinstance(blacklist, list):
                blacklist = []
            normalized = [normalize_v6_64(str(x)) for x in blacklist if x]
            normalized = [x for x in normalized if x]
            for prefix in prefixes:
                normalized = [x for x in normalized if x != prefix]
                normalized.append(prefix)
            normalized = normalized[-BLACKLIST_MAX:]
            state["blacklist"] = normalized
            write_json_atomic(GUARD_STATE_FILE, state)
            return normalized
    except Exception:
        return load_used_prefixes()


def seed_used_prefixes_from_guard_log() -> list[str]:
    """Import every /64 observed in the guard log into the shared blacklist."""
    try:
        text = GUARD_LOG_FILE.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return []
    found: list[str] = []
    for line in text.splitlines():
        match = _USED_ROTATE_RE.search(line)
        if match:
            found.extend(match.groups())
            continue
        match = _USED_WALL_RE.search(line)
        if match:
            found.append(match.group(1))
    before = set(load_used_prefixes())
    candidates = [p for p in (normalize_v6_64(a) for a in found) if p and p not in before]
    if not candidates:
        return []
    before_list = list(before)
    added = [p for p in candidates if p not in before_list]
    remember_used_prefixes(*added)
    return sorted(set(added))


def _egress_scope() -> str:
    scope = "isolated"
    try:
        from proxy_chain import get_egress_config
        scope = str(get_egress_config().get("warp_scope", "isolated") or "isolated").strip().lower()
    except Exception:
        pass
    return scope if scope in ("isolated", "tun") else "isolated"


def _hop_once_locked(warp_bin: str, max_reg_tries: int = 3) -> str:
    """Rotate WARP once; caller must already hold OpencodeUnlimitedWarpOp."""
    scope = _egress_scope()
    ok, reg_msg = warp_reregister(warp_bin, max_attempts=max(1, int(max_reg_tries)))
    if not ok:
        # Best-effort recovery: never leave WARP disconnected after a
        # transient registration/API failure if an old registration remains.
        warp_apply_scope(warp_bin, scope, set_protocol=True)
        run_warp(["connect"], warp_bin=warp_bin, timeout=12.0)
        return ""

    # Re-assert scope/mode explicitly after a fresh registration.
    warp_apply_scope(warp_bin, scope, force_mode=True, set_protocol=False)
    time.sleep(0.6)
    run_warp(["connect"], warp_bin=warp_bin, timeout=12.0)

    for idx in range(8):
        if warp_scope_ready(warp_bin, scope, check_socks=True):
            v6 = get_egress_v6(timeout=5.0)
            if v6:
                return v6
            if scope == "tun":
                local_v6 = get_warp_local_v6()
                if local_v6 and is_cloudflare_v6(local_v6):
                    return local_v6
        time.sleep(2.0)
        connected, _, _ = warp_status(warp_bin)
        if idx in (1, 3, 5) or not connected:
            if not connected:
                run_warp(["connect"], warp_bin=warp_bin, timeout=12.0)
            else:
                warp_apply_scope(warp_bin, scope, force_mode=True, set_protocol=False)
    return ""


def hop_once(warp_bin: str, max_reg_tries: int = 3) -> str:
    """Perform one WARP registration rotation and return the new external IPv6."""
    with named_mutex_lock("OpencodeUnlimitedWarpOp", timeout=25.0) as acquired:
        if not acquired:
            return ""
        return _hop_once_locked(warp_bin, max_reg_tries=max_reg_tries)


def hop_fresh_once(
    warp_bin: str,
    max_reg_tries: int = 5,
    max_attempts: int = 8,
) -> str:
    """Rotate WARP until a previously unused /64 is obtained, else fail closed."""
    with named_mutex_lock("OpencodeUnlimitedWarpOp", timeout=25.0) as acquired:
        if not acquired:
            return ""
        attempts = max(1, int(max_attempts))
        for _ in range(attempts):
            v6 = _hop_once_locked(warp_bin, max_reg_tries=max_reg_tries)
            if not v6:
                continue
            prefix = normalize_v6_64(v6)
            if not prefix or is_used_prefix(v6):
                continue
            remember_used_prefixes(v6)
            return v6
        return ""


def _wait_scope_egress(warp_bin: str, scope: str, wait_ready: float) -> str:
    try:
        rounds = max(1, int(float(wait_ready)))
    except Exception:
        rounds = 8
    for _ in range(rounds):
        if warp_scope_ready(warp_bin, scope, check_socks=True):
            v6 = get_egress_v6(timeout=5.0)
            if v6:
                return v6
            if scope == "tun":
                local_v6 = get_warp_local_v6()
                if local_v6 and is_cloudflare_v6(local_v6):
                    return local_v6
        time.sleep(1.0)
    return ""


def reregister_fresh_locked(
    warp_bin: str,
    max_reg_tries: int = 3,
    max_attempts: int = 8,
    wait_ready: float = 8.0,
) -> tuple[bool, str, str]:
    """Re-register WARP until a fresh /64 appears.

    Caller must already hold the OpencodeUnlimitedWarpOp mutex (repair paths
    hold it for their whole sequence). Returns (ok, message, fresh_ipv6).
    """
    scope = _egress_scope()
    last_msg = "registration did not produce an unused /64 prefix"
    attempts = max(1, int(max_attempts))
    for _ in range(attempts):
        ok, reg_msg = warp_reregister(warp_bin, max_attempts=max(1, int(max_reg_tries)))
        if not ok:
            last_msg = f"registration failed: {reg_msg}"
            continue
        warp_apply_scope(warp_bin, scope, force_mode=True, set_protocol=True)
        time.sleep(0.4)
        run_warp(["connect"], warp_bin=warp_bin, timeout=12.0)
        v6 = _wait_scope_egress(warp_bin, scope, wait_ready)
        if not v6:
            last_msg = "tunnel did not report a new IPv6 address"
            continue
        prefix = normalize_v6_64(v6)
        if not prefix or is_used_prefix(v6):
            last_msg = f"provider returned used /64 {prefix or v6}; retrying"
            continue
        remember_used_prefixes(v6)
        return True, f"fresh /64 {prefix}", v6
    return False, last_msg, ""
