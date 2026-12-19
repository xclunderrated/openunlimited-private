"""Tor portable manager and SOCKS5 client for OpenCode Unlimited."""

from __future__ import annotations

import ipaddress
import json
import os
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
from pathlib import Path

from ouc_common import (
    CREATE_NO_WINDOW,
    DEST_DIR,
    append_log,
    ensure_dirs,
    named_mutex_lock,
    run_hidden,
    state_file_lock,
    write_json_atomic,
)

TOR_DIR = DEST_DIR / "tor"
TOR_DATA_DIR = TOR_DIR / "data"
TOR_PID_FILE = TOR_DIR / "tor.pid"
TOR_RUN_META_FILE = TOR_DIR / "run_meta.json"
TOR_REPAIR_STATE_FILE = TOR_DIR / "repair_state.json"
TOR_MANAGER_LOG_FILE = DEST_DIR / "logs" / "tor-manager.log"
TOR_LOG_FILE = DEST_DIR / "logs" / "tor.log"
TOR_DEFAULT_SOCKS_PORT = 9050
TOR_BROWSER_SOCKS_PORT = 9150
TOR_DEFAULT_CONTROL_PORT = 9051
TOR_BROWSER_CONTROL_PORT = 9151
TOR_BOOTSTRAP_TIMEOUT = 75.0
TOR_CIRCUIT_FAILURE_THRESHOLD = 8
TOR_STUCK_BOOTSTRAP_SECONDS = 90.0

DETACHED_PROCESS = 0x00000008
_TOR_LOCK = threading.Lock()


def is_port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.8) -> bool:
    """Check whether a local TCP port is answering."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (OSError, socket.error):
        return False


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    """Read exactly size bytes from a socket, raising on premature EOF."""
    buf = bytearray()
    while len(buf) < size:
        chunk = sock.recv(size - len(buf))
        if not chunk:
            raise ConnectionError("SOCKS5 proxy closed the connection unexpectedly")
        buf.extend(chunk)
    return bytes(buf)


def test_socks5_alive(port: int, host: str = "127.0.0.1", timeout: float = 1.2) -> bool:
    """Verify that a given port responds to a standard SOCKS5 handshake."""
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.sendall(b"\x05\x01\x00")
            resp = _recv_exact(s, 2)
            return resp[0] == 5 and resp[1] == 0
    except Exception:
        return False


def find_tor_exe() -> Path | None:
    """Locate portable or installed tor.exe across system and portable paths."""
    candidates = [
        TOR_DIR / "tor" / "tor.exe",
        TOR_DIR / "Tor" / "tor.exe",
        TOR_DIR / "tor.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tor Browser" / "Browser" / "TorBrowser" / "Tor" / "tor.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Tor Browser" / "Browser" / "TorBrowser" / "Tor" / "tor.exe",
        Path.home() / "Desktop" / "Tor Browser" / "Browser" / "TorBrowser" / "Tor" / "tor.exe",
        Path.home() / "OneDrive" / "Desktop" / "Tor Browser" / "Browser" / "TorBrowser" / "Tor" / "tor.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Tor Browser" / "Browser" / "TorBrowser" / "Tor" / "tor.exe",
    ]
    for c in candidates:
        if c.is_file():
            return c

    # System PATH lookup
    system_tor = shutil.which("tor.exe") or shutil.which("tor")
    if system_tor and os.path.isfile(system_tor):
        return Path(system_tor)

    # Recursive search if unzipped in custom subfolder
    if TOR_DIR.is_dir():
        for p in TOR_DIR.rglob("tor.exe"):
            if p.is_file():
                return p
    return None


def get_active_tor_target() -> tuple[str, int] | None:
    """Return (host, port) of the first live Tor SOCKS service.

    Managed portable Tor / system Tor listens on 9050; Tor Browser listens on
    9150. Prefer 9050 so our managed daemon wins when both are present.
    """
    for p in (TOR_DEFAULT_SOCKS_PORT, TOR_BROWSER_SOCKS_PORT):
        if test_socks5_alive(p):
            return ("127.0.0.1", p)
    return None


def _extract_ip_candidate(text: str) -> tuple[str, str]:
    """Parse the first line of an IP echo response into (ip, family)."""
    if not text:
        return "", ""
    cand = text.strip().splitlines()[0].strip()
    try:
        ip = ipaddress.ip_address(cand)
    except ValueError:
        return "", ""
    return str(ip), ("ipv6" if ip.version == 6 else "ipv4")


def _http_get_via_socks5(
    dest_host: str,
    dest_port: int,
    path: str,
    socks_host: str,
    socks_port: int,
    timeout: float = 6.0,
) -> str:
    """Minimal HTTPS GET through a SOCKS5 proxy (fallback when curl is absent)."""
    import ssl

    sock = open_socks5_tunnel(
        dest_host,
        dest_port,
        socks_host=socks_host,
        socks_port=socks_port,
        timeout=timeout,
    )
    tls = None
    try:
        ctx = ssl.create_default_context()
        tls = ctx.wrap_socket(sock, server_hostname=dest_host)
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {dest_host}\r\n"
            "User-Agent: curl/8.0\r\n"
            "Accept: */*\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        tls.sendall(req)
        buf = bytearray()
        while len(buf) < 65536:
            chunk = tls.recv(4096)
            if not chunk:
                break
            buf.extend(chunk)
    finally:
        if tls is not None:
            try:
                tls.close()
            except Exception:
                pass
        try:
            sock.close()
        except Exception:
            pass

    raw = bytes(buf)
    head, sep, body = raw.partition(b"\r\n\r\n")
    if not sep:
        return ""
    head_low = head.decode("latin-1", errors="replace").lower()
    if "transfer-encoding: chunked" in head_low:
        out = bytearray()
        pos = 0
        while pos < len(body):
            line_end = body.find(b"\r\n", pos)
            if line_end < 0:
                break
            try:
                size = int(body[pos:line_end].split(b";", 1)[0].strip(), 16)
            except ValueError:
                break
            pos = line_end + 2
            if size <= 0:
                break
            out.extend(body[pos:pos + size])
            pos += size + 2
        return out.decode("utf-8", errors="replace").strip()
    return body.decode("utf-8", errors="replace").strip()


def get_tor_exit_info(
    target: tuple[str, int] | None = None,
    timeout: float = 8.0,
) -> dict[str, str]:
    """Query the real public Tor exit IP strictly through Tor's SOCKS5 proxy.

    Never falls back to a direct connection: if Tor is down or the probe fails,
    returns an empty ``ip`` with an ``error`` message.
    """
    if target is None:
        target = get_active_tor_target()
    if not target:
        return {"ip": "", "family": "", "target": "", "error": "Tor is not running"}
    socks_host, socks_port = target
    target_label = f"{socks_host}:{socks_port}"
    endpoints = (("api.ipify.org", "/"), ("api6.ipify.org", "/"))
    errors: list[str] = []

    curl = shutil.which("curl.exe") or shutil.which("curl")
    if curl:
        for host, path in endpoints:
            try:
                res = run_hidden(
                    [
                        curl,
                        "--noproxy",
                        "",
                        "-x",
                        f"socks5h://{socks_host}:{socks_port}",
                        "-sS",
                        "-m",
                        str(max(1, int(timeout))),
                        f"https://{host}{path}",
                    ],
                    timeout=timeout + 1.5,
                )
                ip, family = _extract_ip_candidate(res.stdout or "")
                if ip:
                    return {"ip": ip, "family": family, "target": target_label, "error": ""}
                err = (res.stderr or "").strip() or f"probe failed (rc={res.returncode})"
                errors.append(err[:160])
            except Exception as exc:
                errors.append(str(exc)[:160])
        return {
            "ip": "",
            "family": "",
            "target": target_label,
            "error": "; ".join(errors[:2]) or "Tor exit probe failed",
        }

    # No curl available: use the built-in TLS-over-SOCKS5 fallback.
    for host, path in endpoints:
        try:
            body = _http_get_via_socks5(host, 443, path, socks_host, socks_port, timeout=timeout)
            ip, family = _extract_ip_candidate(body)
            if ip:
                return {"ip": ip, "family": family, "target": target_label, "error": ""}
            errors.append(f"{host}: empty response")
        except Exception as exc:
            errors.append(str(exc)[:160])
    return {
        "ip": "",
        "family": "",
        "target": target_label,
        "error": "; ".join(errors[:2]) or "Tor exit probe failed",
    }


def fetch_tor_bundle_url() -> list[str]:
    """Get list of valid mirror download URLs for the Tor Expert Bundle."""
    urls: list[str] = []

    def _add_version(ver: str) -> None:
        ver = str(ver or "").strip()
        if not ver:
            return
        for url in (
            f"https://dist.torproject.org/torbrowser/{ver}/tor-expert-bundle-windows-x86_64-{ver}.tar.gz",
            f"https://archive.org/download/tor-expert-bundle-{ver}/tor-expert-bundle-windows-x86_64-{ver}.tar.gz",
        ):
            if url not in urls:
                urls.append(url)

    api_url = "https://aus1.torproject.org/torbrowser/update_3/release/downloads.json"
    req = urllib.request.Request(api_url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            version = data.get("version")
            if version:
                _add_version(version)
    except Exception:
        pass

    # Known-good fallbacks (keep in sync with the current Tor Expert Bundle).
    for fallback in ("16.0.4",):
        _add_version(fallback)
    return urls


def download_and_extract_tor() -> tuple[bool, str]:
    """Download portable Tor Expert Bundle with multi-mirror support and extract."""
    ensure_dirs()
    TOR_DIR.mkdir(parents=True, exist_ok=True)
    TOR_DATA_DIR.mkdir(parents=True, exist_ok=True)

    existing_exe = find_tor_exe()
    if existing_exe:
        return True, f"Tor already installed at {existing_exe}"

    bundle_urls = fetch_tor_bundle_url()
    tar_path = TOR_DIR / "tor-expert-bundle.tar.gz"

    downloaded = False
    last_err = ""
    for url in bundle_urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60) as src, open(tar_path, "wb") as dst:
                shutil.copyfileobj(src, dst)
            if tar_path.is_file() and tar_path.stat().st_size > 1024 * 1024:
                downloaded = True
                break
        except Exception as exc:
            last_err = str(exc)
            continue

    if not downloaded:
        return False, f"Tor download failed across all mirrors: {last_err or 'Network timeout'}"

    # Extract using system tar.exe or python tarfile fallback
    extracted = False
    tar_exe = shutil.which("tar.exe") or shutil.which("tar")
    if tar_exe:
        res = run_hidden([tar_exe, "-xf", str(tar_path), "-C", str(TOR_DIR)], timeout=30.0)
        if res.returncode == 0:
            extracted = True

    if not extracted:
        try:
            with tarfile.open(tar_path, "r:gz") as t:
                try:
                    t.extractall(TOR_DIR, filter="data")
                except TypeError:
                    t.extractall(TOR_DIR)
            extracted = True
        except Exception as exc:
            return False, f"Failed to extract Tor archive: {exc}"

    try:
        tar_path.unlink(missing_ok=True)
    except Exception:
        pass

    exe = find_tor_exe()
    if exe and exe.is_file():
        return True, f"Tor portable installed successfully at {exe}"
    return False, "Tor archive extracted but tor.exe was not found."


def is_portable_tor_running() -> bool:
    """Check if our managed portable tor.exe process is alive."""
    pid = None
    if TOR_PID_FILE.is_file():
        try:
            pid = int(TOR_PID_FILE.read_text(encoding="utf-8").strip())
        except Exception:
            pid = None
    if pid:
        try:
            import psutil
            proc = psutil.Process(pid)
            if proc.is_running() and "tor" in proc.name().lower():
                return True
        except Exception:
            pass
        # PID is stale/reused; remove it so it cannot kill an unrelated process later.
        try:
            TOR_PID_FILE.unlink(missing_ok=True)
        except Exception:
            pass
    found = _find_managed_tor_pid()
    if found:
        try:
            TOR_PID_FILE.parent.mkdir(parents=True, exist_ok=True)
            TOR_PID_FILE.write_text(str(found), encoding="utf-8")
        except Exception:
            pass
        return True
    return False


def _pid_file_pid() -> int | None:
    if not TOR_PID_FILE.is_file():
        return None
    try:
        return int(TOR_PID_FILE.read_text(encoding="utf-8").strip())
    except Exception:
        return None


def _normalized_datadir() -> str:
    return str(TOR_DATA_DIR).replace("/", "\\").lower().rstrip("\\")


def _proc_uses_our_datadir(cmdline: list[str] | tuple[str, ...]) -> bool:
    joined = " ".join(str(x) for x in cmdline).replace("/", "\\").lower()
    return str(TOR_DATA_DIR).replace("/", "\\").lower() in joined and "--datadirectory" in joined


def _find_managed_tor_pid() -> int | None:
    """Locate an orphaned tor.exe launched with our private --DataDirectory."""
    try:
        import psutil
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                name = (proc.info.get("name") or "").lower()
                if "tor" not in name:
                    continue
                if _proc_uses_our_datadir(proc.info.get("cmdline") or []):
                    return int(proc.info["pid"])
            except Exception:
                continue
    except Exception:
        pass
    return None


def _file_tail(path: Path, max_bytes: int = 8192) -> str:
    try:
        if not path.is_file():
            return ""
        size = path.stat().st_size
        start = max(0, size - max_bytes)
        with path.open("rb") as fh:
            fh.seek(start)
            return fh.read(size - start).decode("utf-8", errors="replace")
    except Exception:
        return ""


def _load_tor_meta() -> dict:
    try:
        if TOR_RUN_META_FILE.is_file():
            data = json.loads(TOR_RUN_META_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _tor_run_log_text() -> str:
    """Return Tor log content produced by the current managed run only."""
    meta = _load_tor_meta()
    try:
        offset = int(meta.get("log_offset", 0) or 0)
    except Exception:
        offset = 0
    try:
        if not TOR_LOG_FILE.is_file():
            return ""
        size = TOR_LOG_FILE.stat().st_size
        if size < offset:
            offset = 0  # log was truncated/rotated on startup
        available = size - offset
        with TOR_LOG_FILE.open("rb") as fh:
            if available <= 512_000:
                fh.seek(offset)
                raw = fh.read(available)
            else:
                # Keep head (bootstrap lines) and recent tail (circuit errors).
                fh.seek(offset)
                head = fh.read(65_536)
                fh.seek(size - 440_000)
                tail = fh.read(440_000)
                raw = head + b"\n" + tail
        return raw.decode("utf-8", errors="replace")
    except Exception:
        return ""


def _tor_run_bootstrapped() -> bool:
    return "Bootstrapped 100%" in _tor_run_log_text()


def _tor_circuit_failure_count() -> int:
    return _tor_run_log_text().count("Failed to find node for hop #1 of our path")


def _managed_tor_needs_recovery() -> bool:
    """True when the managed Tor daemon is not bootstrapped or is failing circuits."""
    if not is_portable_tor_running():
        return False
    if _tor_circuit_failure_count() >= TOR_CIRCUIT_FAILURE_THRESHOLD:
        return True
    if _tor_run_bootstrapped():
        return False
    meta = _load_tor_meta()
    try:
        started = float(meta.get("started", 0) or 0)
    except Exception:
        started = 0.0
    return bool(started and time.time() - started > TOR_STUCK_BOOTSTRAP_SECONDS)


def _load_tor_repair_state() -> dict:
    try:
        if TOR_REPAIR_STATE_FILE.is_file():
            data = json.loads(TOR_REPAIR_STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _tor_backoff_remaining() -> float:
    st = _load_tor_repair_state()
    try:
        return max(0.0, float(st.get("next_attempt_ts", 0) or 0) - time.time())
    except Exception:
        return 0.0


def _tor_record_success() -> None:
    st = _load_tor_repair_state()
    if (
        int(st.get("failures", 0) or 0) == 0
        and float(st.get("next_attempt_ts", 0) or 0) == 0.0
    ):
        return
    try:
        with state_file_lock():
            write_json_atomic(
                TOR_REPAIR_STATE_FILE,
                {"failures": 0, "next_attempt_ts": 0, "last_success": time.time()},
            )
    except Exception:
        pass


def _tor_record_failure(message: str) -> None:
    st = _load_tor_repair_state()
    failures = int(st.get("failures", 0) or 0) + 1
    delay = min(60 * (2 ** max(0, failures - 1)), 600)
    try:
        with state_file_lock():
            write_json_atomic(
                TOR_REPAIR_STATE_FILE,
                {
                    "failures": failures,
                    "next_attempt_ts": time.time() + delay,
                    "last_failure": time.time(),
                    "last_error": message[:300],
                },
            )
    except Exception:
        pass
    append_log(
        TOR_MANAGER_LOG_FILE,
        f"Tor repair failed ({failures}x) — backing off {delay}s: {message[:180]}",
    )


def _tor_geoip_args(exe: Path) -> list[str]:
    """Locate GeoIP databases for the chosen tor.exe to avoid <default> warnings."""
    candidates: list[Path] = [exe.parent, exe.parent / "Tor"]
    try:
        candidates.extend(p.parent for p in TOR_DIR.rglob("geoip") if p.is_file())
    except Exception:
        pass
    seen: set[str] = set()
    for directory in candidates:
        key = str(directory).lower()
        if key in seen:
            continue
        seen.add(key)
        g4 = directory / "geoip"
        g6 = directory / "geoip6"
        if g4.is_file() and g6.is_file():
            return ["--GeoIPFile", str(g4), "--GeoIPv6File", str(g6)]
    return []


def _wait_for_tor_bootstrap(proc: subprocess.Popen, timeout: float = TOR_BOOTSTRAP_TIMEOUT) -> tuple[bool, str]:
    deadline = time.monotonic() + max(1.0, timeout)
    wait_started = time.monotonic()
    while True:
        rc = proc.poll()
        if rc is not None:
            tail = _file_tail(TOR_LOG_FILE, 2000).strip().splitlines()
            reason = tail[-1] if tail else "no tor.log output"
            return False, f"tor.exe exited with code {rc}: {reason}"
        if test_socks5_alive(TOR_DEFAULT_SOCKS_PORT) and _tor_run_bootstrapped():
            return True, f"Portable Tor started on 127.0.0.1:{TOR_DEFAULT_SOCKS_PORT}"
        # Detect a clearly stuck/censored bootstrap early instead of waiting
        # the full timeout: repeated hop #1 failures indicate unusable guards.
        if (
            time.monotonic() - wait_started >= 12.0
            and _tor_circuit_failure_count() >= TOR_CIRCUIT_FAILURE_THRESHOLD
        ):
            tail = _file_tail(TOR_LOG_FILE, 2000).strip().splitlines()
            reason = tail[-1] if tail else "circuit failures"
            return False, f"Tor bootstrap stalled with repeated circuit failures: {reason}"
        if time.monotonic() >= deadline:
            tail = _file_tail(TOR_LOG_FILE, 2000).strip().splitlines()
            reason = tail[-1] if tail else "no tor.log output"
            return False, f"Tor PID {proc.pid} did not finish bootstrapping in {int(timeout)}s ({reason})"
        time.sleep(0.8)


def start_portable_tor() -> tuple[bool, str]:
    """Start the portable Tor process in the background (cross-process serialized)."""
    with _TOR_LOCK:
        with named_mutex_lock("OpencodeUnlimitedTorOp", timeout=90.0) as acquired:
            if not acquired:
                return False, "Another Tor start/stop/rotation operation is in progress."
            return _start_portable_tor_locked()


def _start_portable_tor_locked() -> tuple[bool, str]:
    # Do not spawn a second tor.exe while any active SOCKS listener exists.
    target = get_active_tor_target()
    if target:
        if target[1] == TOR_DEFAULT_SOCKS_PORT and is_portable_tor_running() and not _tor_run_bootstrapped():
            # Our managed Tor is still bootstrapping: wait briefly, then reset if stuck.
            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                if test_socks5_alive(TOR_DEFAULT_SOCKS_PORT) and _tor_run_bootstrapped():
                    return True, f"Portable Tor started on 127.0.0.1:{TOR_DEFAULT_SOCKS_PORT}"
                if not is_portable_tor_running():
                    break
                time.sleep(0.8)
            if test_socks5_alive(TOR_DEFAULT_SOCKS_PORT) and _tor_run_bootstrapped():
                return True, f"Portable Tor started on 127.0.0.1:{TOR_DEFAULT_SOCKS_PORT}"
            if is_portable_tor_running():
                _stop_portable_tor_locked()
        else:
            return True, f"Tor SOCKS already running on {target[0]}:{target[1]}"

    # Do not spawn a second tor.exe while a managed instance is still booting.
    if is_portable_tor_running():
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            if test_socks5_alive(TOR_DEFAULT_SOCKS_PORT) and _tor_run_bootstrapped():
                return True, f"Portable Tor started on 127.0.0.1:{TOR_DEFAULT_SOCKS_PORT}"
            if not is_portable_tor_running():
                break
            time.sleep(0.8)
        if is_portable_tor_running():
            # Managed PID exists but never became ready: clear the stale process.
            ok_stop, msg_stop = _stop_portable_tor_locked()
            if not ok_stop and is_portable_tor_running():
                return False, msg_stop

    exe = find_tor_exe()
    if not exe:
        ok, msg = download_and_extract_tor()
        if not ok:
            return False, msg
        exe = find_tor_exe()
        if not exe:
            return False, "Tor executable missing after install."

    TOR_DATA_DIR.mkdir(parents=True, exist_ok=True)
    TOR_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    # Clear stale lock/meta from a previously killed managed run. Protected by
    # OpencodeUnlimitedTorOp, so no other managed Tor is starting concurrently.
    for stale in (TOR_DATA_DIR / "lock", TOR_RUN_META_FILE):
        try:
            stale.unlink(missing_ok=True)
        except Exception:
            pass

    try:
        log_offset = TOR_LOG_FILE.stat().st_size if TOR_LOG_FILE.is_file() else 0
    except Exception:
        log_offset = 0

    args = [
        str(exe),
        "--SocksPort",
        f"127.0.0.1:{TOR_DEFAULT_SOCKS_PORT}",
        "--ControlPort",
        f"127.0.0.1:{TOR_DEFAULT_CONTROL_PORT}",
        "--CookieAuthentication",
        "1",
        "--DataDirectory",
        str(TOR_DATA_DIR),
        "--Log",
        f"notice file {TOR_LOG_FILE}",
        *_tor_geoip_args(exe),
    ]

    try:
        proc = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW | DETACHED_PROCESS,
            close_fds=True,
        )
        TOR_PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    except Exception as exc:
        return False, f"Failed to spawn tor.exe: {exc}"

    try:
        write_json_atomic(
            TOR_RUN_META_FILE,
            {
                "pid": proc.pid,
                "started": time.time(),
                "log_offset": log_offset,
                "exe": str(exe),
            },
        )
    except Exception:
        pass

    ok, detail = _wait_for_tor_bootstrap(proc, TOR_BOOTSTRAP_TIMEOUT)
    if ok:
        return True, detail
    # Clean up a half-started process so the next backoff retry starts fresh.
    _stop_portable_tor_locked()
    return False, detail


def stop_portable_tor() -> tuple[bool, str]:
    """Terminate the managed portable Tor process and wait for it to exit."""
    with _TOR_LOCK:
        with named_mutex_lock("OpencodeUnlimitedTorOp", timeout=30.0) as acquired:
            if not acquired:
                return False, "Another Tor operation is in progress."
            return _stop_portable_tor_locked()


def _stop_portable_tor_locked() -> tuple[bool, str]:
    target_datadir = _normalized_datadir()
    killed: list[int] = []
    errors: list[str] = []
    try:
        import psutil
        pids: set[int] = set()
        pid = _pid_file_pid()
        if pid:
            pids.add(pid)
        found = _find_managed_tor_pid()
        if found:
            pids.add(found)
        for candidate_pid in pids:
            try:
                proc = psutil.Process(candidate_pid)
                if not proc.is_running():
                    continue
                if "tor" not in proc.name().lower():
                    continue
                # Only kill a process proven to be our managed Tor (same private DataDirectory).
                cmd = " ".join(proc.cmdline()).replace("/", "\\").lower()
                if target_datadir not in cmd:
                    continue
                proc.kill()
                killed.append(candidate_pid)
            except psutil.NoSuchProcess:
                continue
            except Exception as exc:
                errors.append(str(exc))
        if killed:
            try:
                import psutil as _ps
                _ps.wait_procs([_ps.Process(pid_k) for pid_k in killed if _ps.pid_exists(pid_k)], timeout=5)
            except Exception:
                pass
    except Exception as exc:
        errors.append(str(exc))
    finally:
        try:
            TOR_PID_FILE.unlink(missing_ok=True)
        except Exception:
            pass
        try:
            TOR_RUN_META_FILE.unlink(missing_ok=True)
        except Exception:
            pass

    if killed and not is_portable_tor_running():
        return True, f"Stopped portable Tor (PID {', '.join(str(x) for x in killed)})."
    if killed:
        return False, f"Failed to stop portable Tor (PIDs {killed} still running)."
    if errors:
        return False, f"Failed to stop portable Tor: {'; '.join(errors[:2])}"
    return True, "Portable Tor is not running."


def _probe_tor_exit_ip(target: tuple[str, int] | None, timeout: float = 3.0) -> str:
    if not target:
        return ""
    try:
        return str(get_tor_exit_info(target, timeout=timeout).get("ip") or "")
    except Exception:
        return ""


def _wait_for_tor_identity(
    target: tuple[str, int] | None,
    old_ip: str,
    timeout: float = 10.0,
) -> tuple[str, bool]:
    """Wait for Tor traffic to use a fresh exit IP after NEWNYM.

    Returns ``(new_ip, verified_fresh)``. ``verified_fresh`` is True when a
    probe succeeds and either the old exit was unknown or a different exit
    answered.
    """
    deadline = time.monotonic() + max(1.0, timeout)
    last_ip = ""
    while True:
        remaining = max(1.0, deadline - time.monotonic())
        info = get_tor_exit_info(target, timeout=min(4.0, remaining + 0.5))
        last_ip = str(info.get("ip") or "")
        if last_ip and (not old_ip or last_ip != old_ip):
            return last_ip, True
        if time.monotonic() >= deadline:
            return last_ip, False
        time.sleep(1.0)


def ensure_portable_tor_healthy() -> tuple[bool, str]:
    """Keep Tor running/bootstrapped in Tor egress mode with persistent backoff."""
    with _TOR_LOCK:
        with named_mutex_lock("OpencodeUnlimitedTorOp", timeout=20.0) as acquired:
            if not acquired:
                return False, "Another Tor operation is in progress."
            target = get_active_tor_target()
            managed = is_portable_tor_running()
            if target and managed:
                if _managed_tor_needs_recovery():
                    if _tor_backoff_remaining() > 0:
                        return False, "Tor recovery backoff active."
                    ok, msg = _restart_managed_tor_locked()
                    if ok:
                        _tor_record_success()
                        append_log(TOR_MANAGER_LOG_FILE, f"Tor recovered: {msg}")
                    else:
                        _tor_record_failure(msg)
                    return ok, msg
                if not _tor_run_bootstrapped():
                    # Managed daemon accepted a SOCKS connection but has not
                    # finished building a usable circuit yet. Give it a short
                    # window, then restart if it is genuinely stuck.
                    deadline = time.monotonic() + 12.0
                    while time.monotonic() < deadline and not _tor_run_bootstrapped():
                        if not is_portable_tor_running():
                            break
                        time.sleep(0.8)
                    if not _tor_run_bootstrapped():
                        if _tor_backoff_remaining() > 0:
                            return False, "Tor is still bootstrapping (recovery backoff active)."
                        ok, msg = _restart_managed_tor_locked()
                        if ok:
                            _tor_record_success()
                            append_log(TOR_MANAGER_LOG_FILE, f"Tor restarted during bootstrap: {msg}")
                        else:
                            _tor_record_failure(msg)
                        return ok, msg
                _tor_record_success()
                return True, f"Portable Tor active on {target[0]}:{target[1]}"
            if target:
                # External Tor (e.g. Tor Browser on 9150) is already active.
                _tor_record_success()
                return True, f"Tor SOCKS active on {target[0]}:{target[1]}"
            if _tor_backoff_remaining() > 0:
                return False, "Tor start backoff active."
            ok, msg = _start_portable_tor_locked()
            if ok:
                _tor_record_success()
                append_log(TOR_MANAGER_LOG_FILE, f"Tor started: {msg}")
            else:
                _tor_record_failure(msg)
            return ok, msg


def _restart_managed_tor_locked() -> tuple[bool, str]:
    _stop_portable_tor_locked()
    return _start_portable_tor_locked()


def _control_read_response(sock: socket.socket) -> str:
    """Read a complete Tor control-port reply (supports multi-line replies)."""
    lines: list[str] = []
    while True:
        raw = bytearray()
        while not raw.endswith(b"\n") and len(raw) < 4096:
            ch = sock.recv(1)
            if not ch:
                break
            raw.extend(ch)
        if not raw:
            break
        line = raw.decode("latin-1", errors="replace").rstrip("\r\n")
        lines.append(line)
        # "250-..." continues a reply; "250 ..." is the final line.
        if len(line) >= 4 and line[3] == " ":
            break
    return "\n".join(lines)


def _tor_cookie_candidates(prefer: str = "managed") -> list[Path]:
    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
    pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    pf86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    bases = (
        local / "Programs" / "Tor Browser" / "Browser" / "TorBrowser",
        pf / "Tor Browser" / "Browser" / "TorBrowser",
        pf86 / "Tor Browser" / "Browser" / "TorBrowser",
        home / "Desktop" / "Tor Browser" / "Browser" / "TorBrowser",
        home / "OneDrive" / "Desktop" / "Tor Browser" / "Browser" / "TorBrowser",
    )
    managed = TOR_DATA_DIR / "control_auth_cookie"
    browser = [b / "Data" / "Tor" / "control_auth_cookie" for b in bases]
    if prefer == "browser":
        return [*browser, managed]
    return [managed, *browser]


def _tor_control_auth(sock: socket.socket, prefer: str = "managed") -> bool:
    """Authenticate one Tor control socket using cookie auth (or null auth fallback)."""
    for cookie in _tor_cookie_candidates(prefer):
        try:
            if not cookie.is_file():
                continue
            raw = cookie.read_bytes()
            if not raw:
                continue
            token = raw.hex()
            sock.sendall(f"AUTHENTICATE {token}\r\n".encode("ascii"))
            reply = _control_read_response(sock)
            if "250" in reply:
                return True
            if reply.startswith("515"):
                # Wrong cookie; socket remains open for a retry/fallback.
                continue
            return False
        except OSError:
            return False
    try:
        sock.sendall(b'AUTHENTICATE ""\r\n')
        return "250" in _control_read_response(sock)
    except OSError:
        return False


def signal_tor_newnym(control_port: int | None = None) -> bool:
    """Send SIGNAL NEWNYM to Tor control port to build a fresh circuit and exit node."""
    if control_port is None:
        control_port = TOR_DEFAULT_CONTROL_PORT
    prefer = "browser" if control_port == TOR_BROWSER_CONTROL_PORT else "managed"
    # Use a fresh connection per cookie: Tor may close the socket after a
    # rejected AUTHENTICATE, so reusing one socket can skip the right cookie.
    for cookie in _tor_cookie_candidates(prefer):
        try:
            if not cookie.is_file():
                continue
            raw = cookie.read_bytes()
            if not raw:
                continue
            with socket.create_connection(("127.0.0.1", control_port), timeout=1.2) as s:
                s.settimeout(1.5)
                s.sendall(f"AUTHENTICATE {raw.hex()}\r\n".encode("ascii"))
                if "250" not in _control_read_response(s):
                    continue
                s.sendall(b"SIGNAL NEWNYM\r\n")
                return _control_read_response(s).startswith("250")
        except OSError:
            continue
    # Fallback for external Tor daemons configured with CookieAuthentication 0.
    try:
        with socket.create_connection(("127.0.0.1", control_port), timeout=1.2) as s:
            s.settimeout(1.5)
            if not _tor_control_auth(s, prefer=prefer):
                return False
            s.sendall(b"SIGNAL NEWNYM\r\n")
            return _control_read_response(s).startswith("250")
    except Exception:
        return False


def rotate_tor_circuit() -> tuple[bool, str]:
    """Rotate Tor circuit for a fresh exit node IP and reset quota."""
    with _TOR_LOCK:
        with named_mutex_lock("OpencodeUnlimitedTorOp", timeout=35.0) as acquired:
            if not acquired:
                return False, "Another Tor operation is in progress."
            return _rotate_tor_circuit_locked()


def _rotate_tor_circuit_locked() -> tuple[bool, str]:
    active = get_active_tor_target()
    # 1. Try the control port matching the active Tor SOCKS listener first
    #    (Tor Browser SOCKS 9150 -> control 9151; System/managed 9050 -> 9051).
    if active is None:
        control_ports: tuple[int, ...] = (TOR_DEFAULT_CONTROL_PORT, TOR_BROWSER_CONTROL_PORT)
    elif active[1] == TOR_BROWSER_SOCKS_PORT:
        control_ports = (TOR_BROWSER_CONTROL_PORT,)
    else:
        control_ports = (TOR_DEFAULT_CONTROL_PORT,)

    old_ip = _probe_tor_exit_ip(active, timeout=2.5) if active else ""
    for port in control_ports:
        if not signal_tor_newnym(port):
            continue
        time.sleep(0.8)
        # Verify a Tor SOCKS endpoint is still alive after NEWNYM.
        socks_port = (
            TOR_BROWSER_SOCKS_PORT if port == TOR_BROWSER_CONTROL_PORT else TOR_DEFAULT_SOCKS_PORT
        )
        socks_ok = (
            test_socks5_alive(socks_port)
            or test_socks5_alive(TOR_DEFAULT_SOCKS_PORT)
            or test_socks5_alive(TOR_BROWSER_SOCKS_PORT)
        )
        target_after = get_active_tor_target()
        if is_portable_tor_running() and (_managed_tor_needs_recovery() or not socks_ok):
            # Stuck in repeated guard-node failures or SOCKS died: restart
            # for a clean bootstrap/circuit instead of trusting NEWNYM.
            if _tor_backoff_remaining() > 0:
                return True, (
                    f"Tor circuit rotated via control port {port} "
                    "(managed Tor recovery backoff active)."
                )
            ok, msg = _restart_managed_tor_locked()
            if ok:
                _tor_record_success()
                new_ip, _ = _wait_for_tor_identity(
                    get_active_tor_target(), old_ip, timeout=8.0
                )
                suffix = f" New exit: {new_ip}." if new_ip else ""
                return True, (
                    f"Tor circuit rotated via control port {port} & portable Tor "
                    f"restarted for a clean circuit.{suffix}"
                )
            _tor_record_failure(msg)
            return False, f"NEWNYM sent but managed Tor restart failed: {msg}"
        if not socks_ok:
            # NEWNYM accepted by an external daemon but no SOCKS listener is
            # reachable; try the next control port / daemon cycle.
            continue

        # NEWNYM is asynchronous: wait for the fresh circuit/exit IP.
        new_ip, changed = _wait_for_tor_identity(target_after, old_ip, timeout=10.0)
        if old_ip and new_ip == old_ip:
            # Retry once if Tor happened to hand back the previous exit.
            if signal_tor_newnym(port):
                new_ip, changed = _wait_for_tor_identity(target_after, old_ip, timeout=7.0)
        if old_ip and new_ip and new_ip == old_ip:
            return False, (
                f"NEWNYM was accepted on control port {port}, but Tor kept exit "
                f"{new_ip}; please rotate again."
            )
        _tor_record_success()
        if new_ip and changed:
            return True, f"Tor circuit rotated via control port {port} (new exit: {new_ip})."
        if new_ip:
            return True, f"Tor circuit rotated via control port {port} (exit: {new_ip})."
        return True, f"Tor circuit rotated via control port {port} (fresh identity assigned)."

    # 2. If control port is unavailable, cycle the managed portable Tor daemon.
    if is_portable_tor_running():
        ok, msg = _restart_managed_tor_locked()
        if ok:
            _tor_record_success()
            new_ip, _ = _wait_for_tor_identity(get_active_tor_target(), old_ip, timeout=8.0)
            suffix = f" New exit: {new_ip}." if new_ip else ""
            return True, f"Restarted portable Tor for a fresh circuit ({msg}).{suffix}"
        _tor_record_failure(msg)
        return False, msg

    if active:
        return False, (
            f"Tor is active on {active[0]}:{active[1]}, but its control port rejected NEWNYM. "
            "Enable control access (or use the managed portable Tor) to rotate circuits."
        )
    return False, "Tor is not running."


def open_socks5_tunnel(
    dest_host: str,
    dest_port: int,
    socks_host: str = "127.0.0.1",
    socks_port: int = 9050,
    timeout: float = 12.0,
) -> socket.socket:
    """Establish an upstream TCP tunnel through a SOCKS5 proxy server."""
    host = dest_host.strip("[]")
    if not 0 < dest_port < 65536:
        raise ValueError(f"Invalid destination port: {dest_port}")

    # Build the CONNECT request before opening the socket so invalid hosts
    # cannot leak a connected socket.
    port_bytes = dest_port.to_bytes(2, "big")
    try:
        req = b"\x05\x01\x00\x01" + socket.inet_aton(host) + port_bytes
    except OSError:
        try:
            req = b"\x05\x01\x00\x04" + socket.inet_pton(socket.AF_INET6, host) + port_bytes
        except (OSError, AttributeError):
            try:
                host_bytes = host.encode("idna")
            except UnicodeError as exc:
                raise ValueError(f"Invalid destination hostname: {host!r}") from exc
            if not 0 < len(host_bytes) < 256:
                raise ValueError(f"Destination hostname too long for SOCKS5: {host!r}")
            req = b"\x05\x01\x00\x03" + bytes([len(host_bytes)]) + host_bytes + port_bytes

    sock = socket.create_connection((socks_host, socks_port), timeout=timeout)
    try:
        # SOCKS5 greeting: no-auth only
        sock.sendall(b"\x05\x01\x00")
        greeting = _recv_exact(sock, 2)
        if greeting[0] != 5 or greeting[1] != 0:
            raise ConnectionError("SOCKS5 proxy authentication failed or invalid protocol")

        sock.sendall(req)
        head = _recv_exact(sock, 4)
        if head[0] != 5:
            raise ConnectionError("SOCKS5 proxy returned an invalid protocol version")
        if head[1] != 0:
            raise ConnectionError(f"SOCKS5 proxy connection failed (error code {head[1]})")

        atyp = head[3]
        if atyp == 1:
            _recv_exact(sock, 4 + 2)
        elif atyp == 3:
            dlen = _recv_exact(sock, 1)[0]
            _recv_exact(sock, dlen + 2)
        elif atyp == 4:
            _recv_exact(sock, 16 + 2)
        else:
            raise ConnectionError(f"SOCKS5 proxy returned unknown address type {atyp}")

        sock.settimeout(None)
        return sock
    except Exception:
        sock.close()
        raise
