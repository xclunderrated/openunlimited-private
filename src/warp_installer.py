"""Automatic Cloudflare WARP client installation for Windows.

The Control Center and keeper call this module whenever WARP is the active
egress lane and warp-cli.exe is missing. It downloads the official Cloudflare
WARP MSI, installs it silently (one Windows UAC prompt), and waits for
warp-cli.exe to become available.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from ouc_common import (
    CREATE_NO_WINDOW,
    DEST_DIR,
    append_log,
    find_warp_cli,
    is_admin,
    named_mutex_lock,
    run_hidden,
    write_json_atomic,
)

WARP_DOWNLOAD_URL = "https://downloads.cloudflareclient.com/v1/download/windows/ga"
WARP_INSTALL_LOG_FILE = DEST_DIR / "logs" / "warp-install.log"
WARP_INSTALL_STATE_FILE = DEST_DIR / "warp_install_state.json"

WARP_MSI_MIN_BYTES = 20 * 1024 * 1024
WARP_DOWNLOAD_MAX_BYTES = 256 * 1024 * 1024
INSTALL_COOLDOWN_BASE_SECONDS = 15 * 60
INSTALL_COOLDOWN_MAX_SECONDS = 6 * 60 * 60
_MSI_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

SUCCESS_EXIT_CODES = (0, 3010, 1641)
UAC_CANCELLED_EXIT_CODE = 1223


def _log(message: str) -> None:
    try:
        append_log(WARP_INSTALL_LOG_FILE, message)
    except Exception:
        pass


def _load_state() -> dict:
    try:
        if WARP_INSTALL_STATE_FILE.is_file():
            data = json.loads(WARP_INSTALL_STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _save_state(state: dict) -> None:
    try:
        WARP_INSTALL_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(WARP_INSTALL_STATE_FILE, state)
    except Exception:
        pass


def _cooldown_remaining() -> tuple[float, str]:
    state = _load_state()
    try:
        remaining = float(state.get("next_attempt_ts", 0) or 0) - time.time()
    except Exception:
        remaining = 0.0
    if remaining > 0:
        return remaining, str(state.get("last_error", "") or "")
    return 0.0, ""


def _record_success(warp_bin: str) -> None:
    _save_state(
        {
            "in_progress": False,
            "attempts": 0,
            "next_attempt_ts": 0,
            "last_error": "",
            "installed_path": warp_bin,
            "last_success_ts": time.time(),
        }
    )


def _mark_in_progress() -> None:
    state = _load_state()
    _save_state(
        {
            "in_progress": True,
            "started_ts": time.time(),
            "attempts": int(state.get("attempts", 0) or 0),
            "next_attempt_ts": 0,
            "last_error": "",
        }
    )


def get_warp_install_status() -> dict:
    """Return a UI-friendly snapshot of automatic WARP installation state."""
    state = _load_state()
    now = time.time()
    in_progress = bool(state.get("in_progress"))
    try:
        started = float(state.get("started_ts", 0) or 0)
    except Exception:
        started = 0.0
    # A leftover in_progress flag from a killed process should not spin forever.
    if in_progress and (started <= 0 or (now - started) > 1800.0):
        in_progress = False
    try:
        next_attempt_ts = float(state.get("next_attempt_ts", 0) or 0)
    except Exception:
        next_attempt_ts = 0.0
    return {
        "in_progress": in_progress,
        "last_error": str(state.get("last_error", "") or ""),
        "attempts": int(state.get("attempts", 0) or 0),
        "next_attempt_ts": next_attempt_ts,
        "cooldown_remaining": max(0.0, next_attempt_ts - now),
    }


def _record_failure(message: str) -> None:
    state = _load_state()
    attempts = int(state.get("attempts", 0) or 0) + 1
    delay = min(
        INSTALL_COOLDOWN_BASE_SECONDS * (2 ** max(0, attempts - 1)),
        INSTALL_COOLDOWN_MAX_SECONDS,
    )
    _save_state(
        {
            "in_progress": False,
            "attempts": attempts,
            "next_attempt_ts": time.time() + delay,
            "last_error": message[:400],
            "last_failure_ts": time.time(),
        }
    )


def _validate_msi(path: Path) -> None:
    if not path.is_file():
        raise RuntimeError("downloaded WARP installer is missing")
    size = path.stat().st_size
    if size < WARP_MSI_MIN_BYTES:
        raise RuntimeError(f"downloaded WARP installer is too small ({size} bytes)")
    if size > WARP_DOWNLOAD_MAX_BYTES:
        raise RuntimeError(f"downloaded WARP installer is unexpectedly large ({size} bytes)")
    with path.open("rb") as fh:
        magic = fh.read(len(_MSI_MAGIC))
    if magic != _MSI_MAGIC:
        raise RuntimeError("downloaded file is not a valid Windows Installer (MSI) package")


def _download_with_curl(dest: Path) -> tuple[bool, str]:
    curl = shutil.which("curl.exe") or shutil.which("curl")
    if not curl:
        return False, "curl.exe not available"
    try:
        res = run_hidden(
            [
                curl,
                "--fail",
                "--location",
                "--silent",
                "--show-error",
                "--noproxy",
                "*",
                "--connect-timeout",
                "20",
                "--max-time",
                "1200",
                "--retry",
                "2",
                "--retry-delay",
                "2",
                "--output",
                str(dest),
                WARP_DOWNLOAD_URL,
            ],
            timeout=1230.0,
        )
    except Exception as exc:
        return False, str(exc)
    if res.returncode == 0 and dest.is_file():
        return True, ""
    detail = (res.stderr or res.stdout or "").strip()
    return False, detail or f"curl exited with code {res.returncode}"


def _download_with_urllib(dest: Path) -> tuple[bool, str]:
    try:
        req = urllib.request.Request(
            WARP_DOWNLOAD_URL,
            headers={"User-Agent": "OpencodeUnlimited/2.5.0 (WARP auto-install)"},
        )
        # Download the official installer directly; never route it through the
        # local Zen proxy that may itself be waiting for WARP.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=45.0) as resp, dest.open("wb") as fh:
            declared = resp.headers.get("Content-Length")
            if declared and declared.isdigit() and int(declared) > WARP_DOWNLOAD_MAX_BYTES:
                return False, f"installer is too large ({declared} bytes)"
            total = 0
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > WARP_DOWNLOAD_MAX_BYTES:
                    return False, "installer download exceeded the size limit"
                fh.write(chunk)
        return True, ""
    except Exception as exc:
        return False, str(exc)


def _download_warp_msi() -> Path:
    work_dir = Path(tempfile.gettempdir()) / "opencode-unlimited-warp"
    work_dir.mkdir(parents=True, exist_ok=True)
    dest = work_dir / f"Cloudflare_WARP_{os.getpid()}_{time.time_ns()}.msi"
    errors: list[str] = []

    ok, err = _download_with_curl(dest)
    if not ok:
        errors.append(f"curl: {err}")
        try:
            dest.unlink(missing_ok=True)
        except Exception:
            pass
        ok, err = _download_with_urllib(dest)
    if not ok:
        errors.append(f"python: {err}")
        try:
            dest.unlink(missing_ok=True)
        except Exception:
            pass
        raise RuntimeError("download failed (" + "; ".join(errors) + ")")

    try:
        _validate_msi(dest)
    except Exception:
        try:
            dest.unlink(missing_ok=True)
        except Exception:
            pass
        raise
    return dest


def _powershell_quote(value: str) -> str:
    return value.replace("'", "''")


def _run_msi_install(msi_path: Path) -> tuple[int, str]:
    if is_admin():
        try:
            res = run_hidden(
                ["msiexec.exe", "/i", str(msi_path), "/qn", "/norestart"],
                timeout=600.0,
            )
        except Exception as exc:
            return 1, str(exc)
        out = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
        return res.returncode, out

    # Start-Process joins -ArgumentList with spaces without adding quotes, so
    # build one pre-quoted argument line (handles temp paths with spaces).
    arg_line = _powershell_quote(f'/i "{msi_path}" /qn /norestart')
    script = (
        "$ErrorActionPreference='Stop';"
        "try {"
        "$p = Start-Process -FilePath 'msiexec.exe' "
        f"-ArgumentList '{arg_line}' "
        "-Verb RunAs -Wait -PassThru -WindowStyle Hidden; "
        "exit $p.ExitCode"
        "} catch { "
        "Write-Output $_.Exception.Message; "
        f"exit {UAC_CANCELLED_EXIT_CODE}"
        "}"
    )
    try:
        res = run_hidden(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-WindowStyle",
                "Hidden",
                "-Command",
                script,
            ],
            timeout=600.0,
        )
    except subprocess.TimeoutExpired:
        return 1, "WARP installer timed out"
    except Exception as exc:
        return 1, str(exc)
    out = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
    return res.returncode, out


def _find_warp_after_install(timeout: float = 35.0) -> str | None:
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        warp_bin = find_warp_cli()
        if warp_bin:
            return warp_bin
        if time.monotonic() >= deadline:
            return None
        time.sleep(1.0)


def _ensure_warp_service_running() -> None:
    """Best-effort start of the WARP service after a fresh install."""
    try:
        run_hidden(["sc.exe", "start", "CloudflareWARP"], timeout=15.0)
    except Exception:
        pass


def ensure_warp_client(force: bool = False) -> tuple[bool, str]:
    """Ensure Cloudflare WARP is installed, downloading it automatically if needed.

    Returns ``(installed, detail)``. ``force=True`` bypasses the retry cooldown
    (used by explicit Connect and Install / Repair actions). A failed or
    cancelled install is retried automatically after a growing cooldown so the
    app never traps the user in repeated UAC prompts.
    """
    existing = find_warp_cli()
    if existing:
        # Clear any stale failure/in-progress state if WARP was installed
        # manually or by another process after a previous failed attempt.
        _record_success(existing)
        return True, existing

    if not force:
        remaining, last_error = _cooldown_remaining()
        if remaining > 0:
            minutes = max(1, int((remaining + 59) // 60))
            detail = f"automatic WARP install paused for ~{minutes} min after a previous failure"
            if last_error:
                detail += f": {last_error}"
            return False, detail

    # Serialize downloads/installers across the GUI, keeper, and CLI processes.
    # If another process is already installing, return promptly instead of
    # blocking a UI action for the whole download; the keeper connects later.
    lock_timeout = 5.0
    with named_mutex_lock("OpencodeUnlimitedWarpInstall", timeout=lock_timeout) as acquired:
        if not acquired:
            existing = find_warp_cli()
            if existing:
                return True, existing
            return False, "Cloudflare WARP automatic installation is already in progress"

        # Another process may have finished while we waited for the mutex.
        existing = find_warp_cli()
        if existing:
            _record_success(existing)
            return True, existing

        if not force:
            remaining, last_error = _cooldown_remaining()
            if remaining > 0:
                minutes = max(1, int((remaining + 59) // 60))
                detail = f"automatic WARP install paused for ~{minutes} min after a previous failure"
                if last_error:
                    detail += f": {last_error}"
                return False, detail

        msi_path: Path | None = None
        _mark_in_progress()
        _log("Cloudflare WARP client missing - starting automatic official MSI install")
        try:
            _log(f"Downloading official Cloudflare WARP installer from {WARP_DOWNLOAD_URL}")
            msi_path = _download_warp_msi()
            _log(f"Downloaded official installer ({msi_path.stat().st_size} bytes); installing silently")
            rc, out = _run_msi_install(msi_path)
            if out:
                _log(f"msiexec output: {out[:500]}")
            if rc == UAC_CANCELLED_EXIT_CODE:
                raise RuntimeError(
                    "administrator approval was declined; approve the UAC prompt to install WARP"
                )
            if rc not in SUCCESS_EXIT_CODES:
                detail = f"msiexec exited with code {rc}"
                if out:
                    detail += f": {out[:240]}"
                raise RuntimeError(detail)

            _ensure_warp_service_running()
            warp_bin = _find_warp_after_install()
            if not warp_bin:
                raise RuntimeError("MSI finished but warp-cli.exe was not found")
            _record_success(warp_bin)
            _log(f"Cloudflare WARP installed automatically: {warp_bin}")
            return True, warp_bin
        except Exception as exc:
            message = str(exc) or exc.__class__.__name__
            _record_failure(message)
            _log(f"Automatic WARP install failed: {message}")
            return False, message
        finally:
            if msi_path is not None:
                try:
                    msi_path.unlink(missing_ok=True)
                except Exception:
                    pass
