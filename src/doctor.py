"""Doctor: health check for WARP / Tor / Custom egress lanes, background tasks, and lane shim."""

from __future__ import annotations

import ctypes
import json
import shutil
import socket
import sys
from pathlib import Path

from ouc_common import (
    BIN_DIR,
    GUARD_STATE_FILE,
    SERVICE_PROXY_PORT,
    TASK_GUARD,
    TASK_KEEPER,
    find_opencode_cli,
    find_warp_cli,
    get_egress_v6,
    get_warp_local_v6,
    is_cloudflare_v6,
    normalize_v6_64,
    run_hidden,
    warp_status,
)
from ouc_firewall import is_killswitch_installed


def _ok(msg: str) -> None:
    print(f"  [OK] {msg}")


def _warn(msg: str) -> None:
    print(f"  [!]  {msg}")


_PROBLEMS = 0


def _bad(msg: str) -> None:
    global _PROBLEMS
    _PROBLEMS += 1
    print(f"  [X]  {msg}")


def _is_mutex_held(name: str) -> bool:
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenMutexW.restype = ctypes.c_void_p
    SYNCHRONIZE = 0x00100000
    handle = kernel32.OpenMutexW(SYNCHRONIZE, False, f"Local\\{name}")
    if handle:
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        return True
    return False


def _task_exists(task_name: str) -> bool:
    try:
        res = run_hidden(["schtasks", "/Query", "/TN", task_name], timeout=6.0)
        return res.returncode == 0
    except Exception:
        return False


def _tcp_reachable(host: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def main() -> int:
    # Force UTF-8 output safely on Windows consoles
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    print("")
    print("  =============================")
    print("  Opencode Unlimited — doctor")
    print("  =============================")
    print("")

    # 1. Keeper status
    if _is_mutex_held("OpencodeUnlimitedKeeper"):
        _ok("keeper process: running")
    elif _task_exists(TASK_KEEPER):
        _bad(f"keeper down (task installed) — run: schtasks /Run /TN {TASK_KEEPER}")
    else:
        _bad("keeper not running & scheduled task missing — open the app and click Install / Repair System")

    # 2. Egress Mode Check (WARP, Tor, or Custom Proxy)
    mode = "warp"
    warp_scope = "isolated"
    try:
        from proxy_chain import get_egress_config
        cfg = get_egress_config()
        raw_mode = str(cfg.get("mode", "warp") or "warp").strip().lower()
        mode = raw_mode if raw_mode in ("warp", "clean", "tor", "custom") else "warp"
        raw_scope = str(cfg.get("warp_scope", "isolated") or "isolated").strip().lower()
        warp_scope = "tun" if raw_scope == "tun" else "isolated"
    except Exception:
        pass

    mode_label = {
        "warp": "WARP",
        "clean": "WARP CLEAN",
        "tor": "TOR",
        "custom": "CUSTOM PROXY",
    }.get(mode, mode.upper())
    scope_note = f" (WARP scope: {warp_scope})" if mode in ("warp", "clean") else ""
    print(f"  [i]  active egress mode: {mode_label}{scope_note}")

    tor_exit_verified = False
    if mode == "tor":
        try:
            from tor_manager import (
                get_active_tor_target,
                get_tor_exit_info,
                is_portable_tor_running,
                test_socks5_alive,
            )
            tor_target = get_active_tor_target()
            managed = is_portable_tor_running()
            if tor_target:
                alive = test_socks5_alive(tor_target[1], host=tor_target[0])
                kind = "managed portable Tor" if managed else "external Tor"
                if alive:
                    _ok(f"Tor SOCKS5 listening on {tor_target[0]}:{tor_target[1]} ({kind})")
                else:
                    _warn(f"Tor detected on {tor_target[0]}:{tor_target[1]}, but SOCKS5 handshake failed")
                info = get_tor_exit_info(tor_target, timeout=8.0)
                if info.get("ip"):
                    fam = info.get("family") or "ip"
                    _ok(f"Tor exit IP verified via SOCKS5 ({fam}): {info['ip']}")
                    tor_exit_verified = True
                else:
                    _warn(
                        "Tor exit probe via SOCKS5 failed: "
                        f"{info.get('error') or 'no response'} (no direct fallback used)"
                    )
            elif managed:
                _warn("Tor process is running but still bootstrapping a circuit — start/restart in app")
            else:
                _bad("Tor daemon not running — start Portable Tor in the app or switch egress mode")
        except Exception as exc:
            _bad(f"Tor check error: {exc}")

    elif mode == "custom":
        try:
            from proxy_chain import get_current_custom_proxy, get_egress_config, parse_proxy_list
            cfg = get_egress_config()
            phost, pport, idx, total = get_current_custom_proxy()
            entries = parse_proxy_list(str(cfg.get("custom_proxy", "127.0.0.1:10808")))
            reachable = [(h, p) for h, p in entries if _tcp_reachable(h, p)]
            if reachable:
                cur_ok = (phost, pport) in reachable
                _ok(
                    f"custom proxy pool: node #{idx + 1}/{total} active ({phost}:{pport}) — "
                    f"{len(reachable)}/{len(entries)} node(s) reachable"
                )
                if not cur_ok:
                    _warn(
                        f"current node {phost}:{pport} is unreachable — the lane will fail over to "
                        f"{reachable[0][0]}:{reachable[0][1]}"
                    )
            else:
                _bad(
                    f"no custom proxy node is reachable ({total} configured, current {phost}:{pport}) — "
                    "check the proxy settings in the app"
                )
        except Exception as exc:
            _bad(f"custom proxy configuration error: {exc}")

    else:
        # WARP / Clean mode checks only (never touched in Tor / Custom modes)
        warp_bin = find_warp_cli()
        if not warp_bin:
            _warn(
                "warp-cli.exe not found - the app downloads and installs Cloudflare WARP automatically "
                "on launch / Install & Repair (run the Control Center and approve UAC), or switch to Tor / Custom Proxy mode"
            )
        else:
            connected, warp_m, raw = warp_status(warp_bin)
            if connected:
                mode_tag = f" (mode: {warp_m})" if warp_m else ""
                _ok(f"warp tunnel: connected{mode_tag}")
            else:
                _bad(
                    f"warp not connected ({raw or 'unknown'}) — keeper repairs automatically without "
                    "opening the WARP GUI; run: opencode-unlimited-hop"
                )

        if warp_scope == "isolated":
            if _tcp_reachable("127.0.0.1", 40000, timeout=1.2):
                _ok("WARP isolated SOCKS5 proxy: active on 127.0.0.1:40000 (app-only mode)")
            else:
                _warn("WARP isolated proxy port 40000 not responding — keeper will auto-heal on next tick")
        else:
            local_v6 = get_warp_local_v6()
            if local_v6:
                _ok(f"WARP adapter IPv6: {local_v6}")
            else:
                _warn(
                    "CloudflareWARP adapter IPv6 missing — switch to App-Only (Isolated) mode "
                    "or check WARP TUN adapter"
                )

    # 4. Egress verification (mode-aware; never direct-probes in Tor / Custom modes)
    if mode in ("warp", "clean"):
        egress = get_egress_v6(timeout=8.0)
        if egress:
            prefix = normalize_v6_64(egress)
            if is_cloudflare_v6(egress):
                _ok(f"egress is cloudflare (warp): {prefix}/64")
            else:
                _ok(f"egress IP verified: {egress}")
        else:
            _warn("no external egress check response (offline, tunnel still connecting, or IPv4 only)")
    elif mode == "tor":
        if not tor_exit_verified:
            _warn("Tor egress not verified through Tor SOCKS5 — direct probes skipped by design (no leak fallback).")
        else:
            _ok("egress path: Tor SOCKS5 only (no direct/WARP probe fallback)")
    else:
        _ok("egress path: custom proxy pool (direct/WARP probes skipped by design)")

    # 5. Guard status
    if _is_mutex_held("OpencodeUnlimitedGuard"):
        _ok("zen-guard process: running")
    elif _task_exists(TASK_GUARD):
        _bad(f"zen-guard down (task installed) — run: schtasks /Run /TN {TASK_GUARD}")
    else:
        _bad("zen-guard not running & scheduled task missing — open the app and click Install / Repair System")

    if GUARD_STATE_FILE.is_file():
        try:
            data = json.loads(GUARD_STATE_FILE.read_text(encoding="utf-8"))
            hops = data.get("hops", 0)
            bl_count = len([x for x in data.get("blacklist", []) if x])
            print(f"       rotations so far: {hops} · blacklisted /64s: {bl_count}")
        except Exception as exc:
            print(f"       guard state unreadable: {exc}")

    # 6. Firewall kill-switch (optional admin rule)
    if is_killswitch_installed():
        _ok("firewall kill-switch (OUC_LEAKGUARD_CLI): installed")
    else:
        if mode in ("warp", "clean"):
            _warn(
                "firewall kill-switch not installed (proxy fails closed via WARP IPv6/isolated bind; "
                "run OpencodeUnlimited-Multi.exe --install from an elevated terminal to add the firewall rule)"
            )
        elif mode == "tor":
            _warn(
                "firewall kill-switch not installed (Tor lane uses SOCKS5 only and fails closed in strict mode; "
                "run OpencodeUnlimited-Multi.exe --install from an elevated terminal to add the firewall rule)"
            )
        else:
            _warn(
                "firewall kill-switch not installed (custom proxy lane fails over within the pool and "
                "fails closed in strict mode; run OpencodeUnlimited-Multi.exe --install from an elevated terminal to add the firewall rule)"
            )

    # 7. Real opencode binary + PATH shim check
    real_oc = find_opencode_cli()
    if real_oc:
        _ok(f"real opencode CLI: {real_oc}")
    else:
        _bad("real opencode CLI not found")

    # 8. OpenCode Desktop / background service proxy integration
    proxy_up = _tcp_reachable("127.0.0.1", SERVICE_PROXY_PORT, timeout=1.5)
    svc_cfg = Path.home() / ".config" / "opencode" / "service.json"
    svc_proxied = False
    if svc_cfg.is_file():
        try:
            cfg = json.loads(svc_cfg.read_text(encoding="utf-8"))
            env_map = cfg.get("env", {}) if isinstance(cfg.get("env"), dict) else {}
            svc_proxied = f"127.0.0.1:{SERVICE_PROXY_PORT}" in str(env_map.get("HTTPS_PROXY", ""))
        except Exception:
            pass
    lane_label = {"tor": "Tor", "custom": "Custom Proxy", "clean": "WARP Clean"}.get(mode, "WARP")
    if proxy_up and svc_proxied:
        _ok(f"OpenCode Desktop & background service -> {lane_label} lane (127.0.0.1:{SERVICE_PROXY_PORT})")
    elif proxy_up:
        _warn(
            f"service proxy listening on 127.0.0.1:{SERVICE_PROXY_PORT}, but service.json not wired — "
            "use Install / Repair System in the app"
        )
    else:
        _warn(
            f"Desktop/service proxy not listening on 127.0.0.1:{SERVICE_PROXY_PORT} — "
            "restart OpencodeUnlimited-Keeper"
        )

    which_oc = shutil.which("opencode")
    expected_shim = str(BIN_DIR / "opencode.cmd").lower()
    if which_oc and which_oc.lower() == expected_shim:
        _ok(f"opencode on PATH -> {lane_label} lane ({which_oc})")
    elif which_oc:
        _warn(
            f"opencode on PATH resolves to {which_oc} instead of {BIN_DIR / 'opencode.cmd'} — "
            f"open a new terminal or move {BIN_DIR} earlier in PATH"
        )
    else:
        _warn(f"opencode not on PATH — add {BIN_DIR} to User PATH")

    print("")
    if _PROBLEMS:
        print(f"  {_PROBLEMS} problem(s) found — see [X] items above.")
    else:
        print("  all [OK] = ready. run `opencode` from a fresh terminal.")
    print("")
    return 1 if _PROBLEMS else 0


if __name__ == "__main__":
    raise SystemExit(main())
