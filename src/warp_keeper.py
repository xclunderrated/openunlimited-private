"""Windows WARP keeper: enforces the configured WARP scope and auto-repairs connections."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import threading
import time

from ouc_common import (
    IS_WINDOWS,
    KEEPER_DIR,
    KEEPER_LOG_FILE,
    SERVICE_PROXY_PORT,
    acquire_mutex,
    append_log,
    ensure_dirs,
    find_warp_cli,
    get_warp_local_v6,
    is_admin,
    is_keeper_paused,
    named_mutex_lock,
    run_hidden,
    run_warp,
    state_file_lock,
    warp_apply_scope,
    warp_reregister,
    warp_scope_ready,
    warp_status,
    write_json_atomic,
)
from ouc_firewall import install_killswitch, is_killswitch_installed
from warp_installer import ensure_warp_client
from zen_proxy import start_proxy_server

TICK_SECONDS = 45
REPAIR_STATE_FILE = KEEPER_DIR / "repair_state.json"
BACKOFF_BASE_SECONDS = 60
BACKOFF_MAX_SECONDS = 600
WARP_SERVICE_NAME = "CloudflareWARP"


def _scope() -> str:
    try:
        from proxy_chain import get_egress_config
        scope = str(get_egress_config().get("warp_scope", "isolated") or "isolated").strip().lower()
        return "tun" if scope == "tun" else "isolated"
    except Exception:
        return "isolated"


def _egress_mode() -> str:
    try:
        from proxy_chain import get_egress_config
        mode = str(get_egress_config().get("mode", "warp") or "warp").strip().lower()
        return mode if mode in ("warp", "clean", "tor", "custom") else "warp"
    except Exception:
        return "warp"


def _ready(warp_bin: str, scope: str) -> bool:
    """True only when WARP is connected AND usable in the requested scope."""
    try:
        return bool(warp_scope_ready(warp_bin, scope, check_socks=True))
    except Exception:
        return False


def _wait_ready(warp_bin: str, scope: str, seconds: float) -> bool:
    deadline = time.monotonic() + max(0.0, seconds)
    while True:
        if _ready(warp_bin, scope):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.8)


_LAST_SERVICE_START_ATTEMPT = 0.0


def _linux_daemon_unreachable(out: str, rc: int) -> bool:
    """True when warp-cli failed because warp-svc is not running/reachable."""
    low = (out or "").lower()
    if "unable to connect to the cloudflarewarp daemon" in low:
        return True
    if "daemon is not running" in low or "connection refused" in low:
        return True
    if "status update:" in low or "network:" in low:
        return False
    return rc != 0


def _linux_start_warp_service() -> bool:
    """Ask systemd (through the sudoers NOPASSWD rule) to start warp-svc."""
    global _LAST_SERVICE_START_ATTEMPT
    now = time.time()
    if now - _LAST_SERVICE_START_ATTEMPT < 12.0:
        return False
    _LAST_SERVICE_START_ATTEMPT = now

    systemctl = "/usr/bin/systemctl" if os.path.exists("/usr/bin/systemctl") else shutil.which("systemctl")
    if not systemctl:
        return False
    if os.geteuid() == 0:
        cmd = [systemctl, "start", "warp-svc.service"]
    else:
        sudo = shutil.which("sudo")
        if not sudo:
            return False
        cmd = [sudo, "-n", systemctl, "start", "warp-svc.service"]
    try:
        res = run_hidden(cmd, timeout=20.0)
        out = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
        if res.returncode == 0:
            append_log(KEEPER_LOG_FILE, "warp-svc.service started automatically")
            return True
        append_log(
            KEEPER_LOG_FILE,
            f"warp-svc.service auto-start failed: {out[:180]}",
        )
    except Exception as exc:
        append_log(KEEPER_LOG_FILE, f"warp-svc.service auto-start error: {exc}")
    return False


def _ensure_warp_service() -> bool:
    """Make sure the WARP daemon is running when possible.

    Returns True only on Linux when this call actually brought warp-svc back
    (so the caller can clear any repair backoff and repair immediately).
    """
    if not IS_WINDOWS:
        exe = find_warp_cli()
        if not exe:
            return False
        try:
            rc, out = run_warp(["status"], warp_bin=exe, timeout=5.0)
        except Exception:
            rc, out = 1, ""
        if not _linux_daemon_unreachable(out, rc):
            return False
        if not _linux_start_warp_service():
            return False
        # Wait for the daemon socket to accept commands again.
        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline:
            try:
                rc2, out2 = run_warp(["status"], warp_bin=exe, timeout=5.0)
            except Exception:
                rc2, out2 = 1, ""
            if not _linux_daemon_unreachable(out2, rc2):
                return True
            time.sleep(0.8)
        return False
    try:
        res = run_hidden(["sc.exe", "query", WARP_SERVICE_NAME], timeout=5.0)
        out = (res.stdout or "") + ("\n" + res.stderr if res.stderr else "")
        # Service state code 4 = RUNNING (language independent).
        if res.returncode == 0 and re.search(r"STATE\s*:\s*4\b", out, re.IGNORECASE):
            return False
        if res.returncode == 0 or "STOPPED" in out.upper():
            run_hidden(["sc.exe", "start", WARP_SERVICE_NAME], timeout=10.0)
            time.sleep(1.0)
    except Exception:
        pass
    return False


def _load_repair_state() -> dict:
    try:
        if REPAIR_STATE_FILE.is_file():
            data = json.loads(REPAIR_STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _save_repair_state(state: dict) -> None:
    try:
        with state_file_lock():
            write_json_atomic(REPAIR_STATE_FILE, state)
    except Exception:
        pass


def _clear_repair_backoff(scope: str) -> None:
    """Reset failure backoff after the WARP daemon/service was brought back."""
    st = _load_repair_state()
    if str(st.get("scope", "")) != scope:
        return
    try:
        if int(st.get("failures", 0) or 0) == 0 and float(st.get("next_attempt_ts", 0) or 0) == 0.0:
            return
    except Exception:
        pass
    _save_repair_state(
        {
            "scope": scope,
            "failures": 0,
            "next_attempt_ts": 0,
            "last_success": time.time(),
        }
    )


def _backoff_remaining(scope: str) -> float:
    st = _load_repair_state()
    if str(st.get("scope", "")) != scope:
        return 0.0
    try:
        next_ts = float(st.get("next_attempt_ts", 0) or 0)
    except Exception:
        next_ts = 0.0
    return max(0.0, next_ts - time.time())


def _record_success(scope: str) -> None:
    st = _load_repair_state()
    if (
        st.get("scope") == scope
        and int(st.get("failures", 0) or 0) == 0
        and float(st.get("next_attempt_ts", 0) or 0) == 0.0
    ):
        return
    _save_repair_state(
        {
            "scope": scope,
            "failures": 0,
            "next_attempt_ts": 0,
            "last_success": time.time(),
        }
    )


def _record_failure(scope: str, message: str) -> None:
    st = _load_repair_state()
    prev = int(st.get("failures", 0) or 0) if str(st.get("scope", "")) == scope else 0
    failures = prev + 1
    delay = min(BACKOFF_BASE_SECONDS * (2 ** max(0, failures - 1)), BACKOFF_MAX_SECONDS)
    _save_repair_state(
        {
            "scope": scope,
            "failures": failures,
            "next_attempt_ts": time.time() + delay,
            "last_failure": time.time(),
            "last_error": message[:300],
        }
    )
    append_log(
        KEEPER_LOG_FILE,
        f"WARP repair failed ({scope}, {failures}x) — backing off {int(delay)}s: {message[:160]}",
    )


def _repair_scope(warp_bin: str, scope: str) -> bool:
    """Repair WARP in the given scope using progressively stronger steps.

    Always starts with the cheapest non-destructive steps and only rotates
    credentials/re-registers when lighter repairs fail. Caller holds the
    OpencodeUnlimitedWarpOp mutex.
    """
    if _ready(warp_bin, scope):
        return True

    append_log(KEEPER_LOG_FILE, f"WARP ({scope}) not ready — applying scope / reconnect")
    # 1. Make sure mode/port/protocol matches the configured scope, then connect.
    warp_apply_scope(warp_bin, scope, set_protocol=False)
    if _wait_ready(warp_bin, scope, 3.0):
        append_log(KEEPER_LOG_FILE, f"WARP ({scope}) repaired by scope/connect ✓")
        return True
    run_warp(["connect"], warp_bin=warp_bin, timeout=12.0)
    if _wait_ready(warp_bin, scope, 8.0):
        append_log(KEEPER_LOG_FILE, f"WARP ({scope}) repaired by reconnect ✓")
        return True

    # 2. Reset endpoint, rotate keys, enforce the scope's protocol/mode; no registration churn yet.
    append_log(KEEPER_LOG_FILE, f"WARP ({scope}) still down — resetting endpoint & rotating keys")
    run_warp(["disconnect"], warp_bin=warp_bin, timeout=10.0)
    run_warp(["tunnel", "endpoint", "reset"], warp_bin=warp_bin, timeout=10.0)
    run_warp(["tunnel", "rotate-keys"], warp_bin=warp_bin, timeout=12.0)
    warp_apply_scope(warp_bin, scope, force_mode=True, set_protocol=True)
    run_warp(["connect"], warp_bin=warp_bin, timeout=12.0)
    if _wait_ready(warp_bin, scope, 9.0):
        append_log(KEEPER_LOG_FILE, f"WARP ({scope}) repaired by key rotation ✓")
        return True

    # 3. Fresh registration (handles "Old registration is still around" and
    #    transient WARP API errors). Re-assert the scope afterwards.
    append_log(KEEPER_LOG_FILE, f"WARP ({scope}) still down — re-registering")
    ok, msg = warp_reregister(warp_bin, max_attempts=2)
    if ok:
        warp_apply_scope(warp_bin, scope, force_mode=True, set_protocol=True)
        run_warp(["connect"], warp_bin=warp_bin, timeout=12.0)
        if _wait_ready(warp_bin, scope, 10.0):
            append_log(KEEPER_LOG_FILE, f"WARP ({scope}) repaired by re-registration ✓")
            return True
        last_err = "scope still not ready after re-registration"
    else:
        last_err = f"registration failed: {msg}"
        # Best-effort: auto-heal endpoint once, then reconcile registration.
        try:
            from clean_endpoint import auto_heal_warp_endpoint
            heal_ok, heal_msg = auto_heal_warp_endpoint(timeout=1.0)
            append_log(KEEPER_LOG_FILE, f"WARP endpoint auto-heal: {heal_msg}")
            if heal_ok:
                warp_apply_scope(warp_bin, scope, force_mode=True, set_protocol=True)
                run_warp(["connect"], warp_bin=warp_bin, timeout=12.0)
                if _wait_ready(warp_bin, scope, 6.0):
                    append_log(KEEPER_LOG_FILE, f"WARP ({scope}) repaired by endpoint heal ✓")
                    return True
        except Exception as exc:
            last_err = f"{last_err}; heal error: {exc}"
        # Never leave WARP disconnected if any old registration is still usable.
        try:
            run_warp(["connect"], warp_bin=warp_bin, timeout=12.0)
        except Exception:
            pass

    append_log(KEEPER_LOG_FILE, f"WARP ({scope}) repair incomplete: {last_err}")
    return False


def ensure_connected(warp_bin: str | None = None, force: bool = False) -> bool:
    """Verify/repair WARP in the configured scope (isolated proxy or full TUN).

    Uses a cross-process mutex and persistent exponential backoff so repeated
    failure ticks (or proxy auto-heal on every request) cannot cause WARP
    disconnect/re-registration storms. Pass force=True for explicit user actions.
    """
    if not warp_bin:
        warp_bin = find_warp_cli()
    if not warp_bin:
        return False
    scope = _scope()
    if _ready(warp_bin, scope):
        _record_success(scope)
        return True

    # Check/restart the WARP daemon BEFORE honoring backoff: if warp-svc was
    # stopped or the package was reinstalled, a stale backoff must not keep
    # the lane fail-closed for minutes after the daemon is available again.
    service_started = False
    try:
        service_started = bool(_ensure_warp_service())
    except Exception:
        service_started = False
    if service_started:
        _clear_repair_backoff(scope)
        if _ready(warp_bin, scope):
            _record_success(scope)
            return True

    if not force and _backoff_remaining(scope) > 0:
        return False

    with named_mutex_lock("OpencodeUnlimitedWarpOp", timeout=35.0) as acquired:
        if not acquired:
            # Another process/thread is already repairing WARP.
            return _ready(warp_bin, scope)
        if _ready(warp_bin, scope):
            _record_success(scope)
            return True
        if not force and _backoff_remaining(scope) > 0:
            return False
        if not service_started:
            try:
                if _ensure_warp_service():
                    _clear_repair_backoff(scope)
            except Exception:
                pass
        ok = _repair_scope(warp_bin, scope)
        if ok:
            _record_success(scope)
            return True
        # Capture a compact diagnostic for the persistent backoff state.
        try:
            _, _, detail = warp_status(warp_bin)
        except Exception:
            detail = "unknown"
        _record_failure(scope, detail or "WARP not ready")
        return False


def _ensure_tor_mode() -> None:
    """Keep managed portable Tor healthy when Tor egress mode is active."""
    try:
        from tor_manager import ensure_portable_tor_healthy
        ensure_portable_tor_healthy()
    except Exception as exc:
        append_log(KEEPER_LOG_FILE, f"tor keeper check error: {exc}")


def main() -> int:
    ensure_dirs()
    mutex = acquire_mutex("OpencodeUnlimitedKeeper")
    if mutex is None:
        return 0

    warp_bin = find_warp_cli()
    append_log(
        KEEPER_LOG_FILE,
        f"keeper up (tick={TICK_SECONDS}s, scope={_scope()}, warp={'found' if warp_bin else 'none'})",
    )

    # 1. ALWAYS start the desktop/service proxy on port 41987 first so OpenCode can route in all modes
    proxy_srv = None
    try:
        proxy_srv, bound_port, edge = start_proxy_server(SERVICE_PROXY_PORT)
        append_log(
            KEEPER_LOG_FILE,
            f"desktop/service proxy listening on 127.0.0.1:{bound_port} (edge={edge})",
        )
    except Exception as exc:
        append_log(KEEPER_LOG_FILE, f"service proxy bind failed on port {SERVICE_PROXY_PORT}: {exc}")

    # On startup, allow network interface / WARP service initialization only
    # when WARP/Clean is the active egress mode (never touch WARP in Tor/Custom).
    startup_mode = "warp"
    try:
        from proxy_chain import get_egress_config
        startup_mode = str(get_egress_config().get("mode", "warp") or "warp").strip().lower()
    except Exception:
        pass
    if (
        startup_mode in ("warp", "clean")
        and IS_WINDOWS
        and not warp_bin
        and not is_keeper_paused()
    ):
        ok, detail = ensure_warp_client(force=False)
        warp_bin = find_warp_cli()
        append_log(
            KEEPER_LOG_FILE,
            f"WARP auto-install on keeper startup: {'installed: ' + str(warp_bin) if ok else detail}",
        )
    if warp_bin and startup_mode in ("warp", "clean"):
        _ensure_warp_service()
        for _ in range(4):
            rc, _ = run_warp(["status"], warp_bin=warp_bin, timeout=8.0)
            if rc == 0:
                break
            time.sleep(4)

    # Bring WARP up immediately on the first loop iteration (no initial delay).
    first_tick = True
    last_auto_install_check = time.time()
    while True:
        try:
            mode = "warp"
            try:
                from proxy_chain import get_egress_config
                mode = str(get_egress_config().get("mode", "warp") or "warp").lower()
            except Exception:
                pass

            if mode in ("warp", "clean"):
                # Re-detect if WARP was removed/installed after startup.
                if not warp_bin or not os.path.isfile(warp_bin):
                    warp_bin = find_warp_cli()
                if (
                    IS_WINDOWS
                    and not warp_bin
                    and not is_keeper_paused()
                    and (time.time() - last_auto_install_check) >= 300.0
                ):
                    # Covers a WARP client installed/uninstalled after startup;
                    # ensure_warp_client applies its own failure cooldown.
                    last_auto_install_check = time.time()
                    ok, detail = ensure_warp_client(force=False)
                    if ok:
                        warp_bin = find_warp_cli()
                        append_log(KEEPER_LOG_FILE, f"WARP auto-installed: {warp_bin}")
                    elif "cooldown" not in detail and "paused for" not in detail:
                        append_log(KEEPER_LOG_FILE, f"WARP auto-install: {detail}")
                if warp_bin and not is_keeper_paused():
                    ensure_connected(warp_bin, force=first_tick)
                    if IS_WINDOWS and is_admin() and (
                        os.environ.get("OUC_FIREWALL_KILLSWITCH") == "1"
                        or is_killswitch_installed()
                    ):
                        if not is_killswitch_installed():
                            install_killswitch()
            elif mode == "tor":
                if not is_keeper_paused():
                    _ensure_tor_mode()
        except Exception as exc:
            append_log(KEEPER_LOG_FILE, f"keeper error: {exc}")
        first_tick = False
        time.sleep(TICK_SECONDS)


if __name__ == "__main__":
    raise SystemExit(main())
