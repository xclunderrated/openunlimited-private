"""Zen Lane for Windows: launches opencode through an ephemeral mode-aware egress proxy."""

from __future__ import annotations

import os
import subprocess
import sys
import time

from ouc_common import (
    find_opencode_cli,
    find_opencode_desktop,
    find_warp_cli,
)
from zen_proxy import start_proxy_server

_NO_STANDALONE_CMDS = {
    "service",
    "upgrade",
    "update",
    "uninstall",
    "debug",
}
_INFO_FLAGS = {"--help", "-h", "--version", "-v", "--completions"}


def _needs_tunnel(args: list[str]) -> bool:
    if any(a in _INFO_FLAGS or a.startswith("--completions=") for a in args):
        return False
    for a in args:
        if not a.startswith("-"):
            return a not in _NO_STANDALONE_CMDS
    return True


def _should_add_standalone(args: list[str]) -> bool:
    if any(
        a in ("--standalone", "--server") or a.startswith("--server=")
        for a in args
    ):
        return False
    return _needs_tunnel(args)


def _current_mode() -> str:
    mode = "warp"
    try:
        from proxy_chain import get_egress_config
        mode = str(get_egress_config().get("mode", "warp") or "warp").strip().lower()
    except Exception:
        pass
    return mode if mode in ("warp", "tor", "custom", "clean") else "warp"


def _ensure_warp_up() -> tuple[bool, str]:
    """Bring WARP up in the configured scope (isolated SOCKS5:40000 or full TUN)."""
    warp = find_warp_cli()
    if not warp:
        return False, "Cloudflare WARP (warp-cli.exe) not found — install WARP or switch to Tor / Custom Proxy mode."
    try:
        from warp_keeper import ensure_connected
        ok = bool(ensure_connected(warp, force=True))
    except Exception as exc:
        return False, f"WARP ensure failed: {exc}"
    if ok:
        return True, "WARP tunnel ready"
    return False, "Cloudflare WARP tunnel is not up (fail-closed: blocking direct egress)."


def _ensure_tor_up() -> tuple[bool, str]:
    """Make sure a usable Tor SOCKS5 endpoint is live before launching."""
    try:
        from tor_manager import ensure_portable_tor_healthy, get_active_tor_target
    except Exception as exc:
        return False, f"Tor manager unavailable: {exc}"
    target = None
    try:
        target = get_active_tor_target()
    except Exception:
        target = None
    if not target:
        try:
            ok, msg = ensure_portable_tor_healthy()
        except Exception as exc:
            ok, msg = False, str(exc)
        target = get_active_tor_target()
        if not target:
            return False, f"Tor SOCKS5 proxy is not reachable ({msg or 'start failed'})."
    return True, f"Tor SOCKS5 active on {target[0]}:{target[1]}"


def _ensure_custom_up() -> tuple[bool, str]:
    """Verify at least one configured custom proxy node accepts TCP connections."""
    import socket

    try:
        from proxy_chain import get_current_custom_proxy, get_egress_config, parse_proxy_list
        cfg = get_egress_config()
        cur_host, cur_port, _idx, _total = get_current_custom_proxy()
        pool = parse_proxy_list(str(cfg.get("custom_proxy", "127.0.0.1:10808")))
        ordered: list[tuple[str, int]] = [(cur_host, cur_port)]
        for item in pool:
            if item not in ordered:
                ordered.append(item)
        last_err = ""
        for host, port in ordered:
            try:
                with socket.create_connection((host, port), timeout=1.5):
                    return True, f"Custom proxy reachable at {host}:{port}"
            except OSError as exc:
                last_err = str(exc)
        return False, f"No custom proxy node is reachable ({last_err or 'connection failed'})."
    except Exception as exc:
        return False, f"Custom proxy check failed: {exc}"


def _ensure_lane_up() -> tuple[bool, str]:
    """Check/start readiness for the currently configured egress mode."""
    mode = _current_mode()
    if mode == "tor":
        return _ensure_tor_up()
    if mode == "custom":
        return _ensure_custom_up()
    if mode in ("warp", "clean"):
        return _ensure_warp_up()
    return False, f"Unknown egress mode: {mode}"


def main() -> int:
    args = sys.argv[1:]

    desktop_mode = False
    if args and args[0] == "--ouc-desktop":
        desktop_mode = True
        args = args[1:]

    if desktop_mode:
        target = find_opencode_desktop()
        if not target:
            print("OpenCode.exe desktop app not found.", file=sys.stderr)
            return 1
    else:
        target = find_opencode_cli()
        if not target:
            print(
                "opencode CLI binary not found — set OUC_REAL_BIN or reinstall OpenCode.",
                file=sys.stderr,
            )
            return 1

    if not _needs_tunnel(args) and not desktop_mode:
        cmd = [target, *args]
        if target.lower().endswith((".cmd", ".bat")):
            cmd = [os.environ.get("COMSPEC", "cmd.exe"), "/c", *cmd]
        return subprocess.run(cmd).returncode

    mode = _current_mode()
    ok_ready, ready_msg = _ensure_lane_up()
    if not ok_ready:
        label = {
            "warp": "Cloudflare WARP",
            "clean": "Cloudflare WARP (clean endpoint)",
            "tor": "Tor Network",
            "custom": "Custom Proxy",
        }.get(mode, mode.upper())
        hint = {
            "tor": "Start Portable Tor in the app or run: opencode-unlimited-doctor",
            "custom": "Check the custom proxy address in the app or run: opencode-unlimited-doctor",
        }.get(mode, "Run: opencode-unlimited-doctor  or  opencode-unlimited-hop")
        print(
            f"[zen-lane] {label} lane is not ready — {ready_msg}\n{hint}",
            file=sys.stderr,
        )
        return 1

    srv, port, _edge = start_proxy_server(0)
    proxy_url = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["HTTPS_PROXY"] = proxy_url
    env["HTTP_PROXY"] = proxy_url
    env["https_proxy"] = proxy_url
    env["http_proxy"] = proxy_url
    env["NO_PROXY"] = "127.0.0.1,localhost,::1"
    env["no_proxy"] = "127.0.0.1,localhost,::1"
    env.pop("ALL_PROXY", None)
    env.pop("all_proxy", None)

    launch_args = list(args)
    if desktop_mode:
        launch_args = [f"--proxy-server={proxy_url}", *launch_args]
    elif _should_add_standalone(launch_args):
        launch_args = ["--standalone", *launch_args]

    cmd = [target, *launch_args]
    if target.lower().endswith((".cmd", ".bat")):
        cmd = [os.environ.get("COMSPEC", "cmd.exe"), "/c", *cmd]

    try:
        proc = subprocess.run(cmd, env=env)
        return proc.returncode
    except KeyboardInterrupt:
        return 130
    finally:
        srv.shutdown()
        srv.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
