"""Linux lane launcher: runs opencode through the local WARP egress proxy.

The keeper user service owns a persistent HTTP/CONNECT proxy on
127.0.0.1:41987. It routes traffic through Cloudflare WARP's isolated SOCKS5
proxy (127.0.0.1:40000) and pins opencode.ai to a rotating Cloudflare edge.
This launcher only needs to make sure that proxy is alive, point opencode at
it, and give each launch a fresh machine-id inside a private mount namespace.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from ouc_common import (
    BRAND,
    LANE_DIR,
    SERVICE_PROXY_PORT,
    find_opencode_cli,
)

_INFO_FLAGS = {"--help", "-h", "--version", "-v", "--completions"}
_BYPASS_CMDS = {"service", "upgrade", "uninstall", "debug", "completion"}
_KEEPER_UNIT = f"{BRAND}-keeper"


def _port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _ultimate_mode_path() -> Path:
    return Path(LANE_DIR) / "ultimate_mode.txt"


def _ultimate_mode() -> str:
    """Which project owns `opencode`: "one" (this lane) or "two" (gateway)."""
    if os.environ.get("OUC_OFF") == "1":
        return "two"
    try:
        value = _ultimate_mode_path().read_text(encoding="utf-8").strip().lower()
    except OSError:
        return "one"
    return value if value in ("one", "two") else "one"


def _bypass_proxy(args: list[str]) -> bool:
    # In ultimate-two mode the keeper is stopped on purpose; never let the
    # shim resurrect it. Plain `opencode` must exec the real binary bare.
    if _ultimate_mode() == "two":
        return True
    if any(a in _INFO_FLAGS or a.startswith("--completions=") for a in args):
        return True
    for arg in args:
        if arg.startswith("-"):
            continue
        return arg in _BYPASS_CMDS
    return False


def _ensure_proxy() -> bool:
    if _port_open(SERVICE_PROXY_PORT):
        return True
    systemctl = shutil.which("systemctl")
    if systemctl:
        try:
            subprocess.run(
                [systemctl, "--user", "start", _KEEPER_UNIT],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=8.0,
            )
        except Exception:
            pass
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        if _port_open(SERVICE_PROXY_PORT):
            return True
        time.sleep(0.3)
    return False


def _proxy_env(base: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(base or os.environ)
    proxy_url = f"http://127.0.0.1:{SERVICE_PROXY_PORT}"
    for key in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
        env[key] = proxy_url
    for key in ("NO_PROXY", "no_proxy"):
        env[key] = "127.0.0.1,localhost,::1"
    for key in ("ALL_PROXY", "all_proxy"):
        env.pop(key, None)
    return env


_SESSION_ID_RE = re.compile(r"ses_[A-Za-z0-9]+")


def _restart_marker_path() -> Path:
    data_home = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    return data_home / BRAND / "lane" / "restart_request.json"


def _consume_restart_marker(
    path: Path | None = None,
    now_ms: int | None = None,
    max_age_ms: int = 30_000,
    own_pid: int | None = None,
) -> str | None:
    """Consume the one-shot Ctrl+E restart marker written by the plugin.

    Returns a session id (relaunch into it), "" (relaunch with --continue),
    or None (no usable marker). The marker file is deleted when read, EXCEPT
    when own_pid is given and the marker was pressed from a different shim
    (close-all: only the pressing window's supervisor relaunches; other
    supervisors leave the marker untouched and simply exit).
    """
    marker = Path(path) if path else _restart_marker_path()
    try:
        text = marker.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError:
        return None
    def _delete() -> None:
        try:
            marker.unlink(missing_ok=True)
        except OSError:
            pass

    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        _delete()
        return None
    if not isinstance(payload, dict):
        _delete()
        return None
    presser = payload.get("presserPid")
    if (
        own_pid is not None
        and isinstance(presser, (int, float))
        and int(presser) != own_pid
    ):
        return None
    _delete()
    ts = payload.get("ts")
    if not isinstance(ts, (int, float)):
        return None
    now = int(time.time() * 1000) if now_ms is None else now_ms
    age = now - ts
    if age < -5000 or age > max_age_ms:
        return None
    sid = payload.get("sessionID")
    if isinstance(sid, str) and _SESSION_ID_RE.fullmatch(sid):
        return sid
    return ""


def _apply_session(args: list[str], session_id: str) -> list[str]:
    """Strip existing --session/--continue flags, then append the new one."""
    out: list[str] = []
    skip_next = False
    for arg in args:
        if skip_next:
            skip_next = False
            continue
        if arg in ("--session", "-s"):
            skip_next = True
            continue
        if arg.startswith("--session=") or arg in ("--continue", "-c"):
            continue
        out.append(arg)
    if session_id:
        out.extend(["--session", session_id])
    else:
        out.append("--continue")
    return out


def _egress_ready() -> bool:
    """True when the lane proxy can reach the internet (WARP connected)."""
    try:
        proxy = f"http://127.0.0.1:{SERVICE_PROXY_PORT}"
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
        req = urllib.request.Request("https://api6.ipify.org")
        with opener.open(req, timeout=5) as resp:
            return resp.status == 200
    except Exception:
        return False


def _wait_for_fresh_egress(check=None, timeout_s: float = 60.0, interval_s: float = 1.0) -> bool:
    """Poll until the lane egress answers (post-hop WARP reconnect), or time out.

    On a Ctrl+E restart the plugin spawns a WARP hop in the background; the
    relaunch must not open OpenCode until the fresh egress is connected, or
    the first requests hit the fail-closed proxy. Times out by opening anyway
    (the keeper keeps repairing WARP in the background).
    """
    ready = check or _egress_ready
    print(
        "[opencode] restart requested — waiting for fresh WARP egress…",
        file=sys.stderr,
        flush=True,
    )
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            if ready():
                return True
        except Exception:
            pass
        if time.monotonic() >= deadline:
            print(
                "[opencode] egress wait timed out — opening anyway "
                "(keeper will keep repairing WARP)",
                file=sys.stderr,
                flush=True,
            )
            return False
        time.sleep(interval_s)


def _supervise(args: list[str], run_once, wait_fn=None) -> int:
    """Run opencode via run_once until it exits without a fresh restart marker."""
    wait = wait_fn or _wait_for_fresh_egress
    current = list(args)
    while True:
        rc = run_once(current)
        marker = _consume_restart_marker(own_pid=os.getpid())
        if marker is None:
            return rc
        current = _apply_session(current, marker)
        wait()


def _find_real_opencode() -> str | None:
    real = find_opencode_cli()
    if real and Path(real).resolve() != Path(__file__).resolve():
        return real
    return None


def main() -> int:
    args = sys.argv[1:]
    real = _find_real_opencode()
    if not real:
        print(
            "[opencode] real opencode binary not found — set OUC_REAL_BIN or reinstall OpenCode.",
            file=sys.stderr,
        )
        return 1

    if _bypass_proxy(args):
        # Scrub any inherited lane-proxy env so a bypassed launch (e.g. in
        # ultimate-two mode, while the keeper is stopped) cannot inherit a
        # dead proxy and fail every request.
        for key in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy", "ALL_PROXY", "all_proxy"):
            if f"127.0.0.1:{SERVICE_PROXY_PORT}" in os.environ.get(key, ""):
                os.environ.pop(key, None)
        os.execv(real, [real, *args])

    # A Ctrl+E restart requested just before exit may land here on the
    # no-userns (exec) path: apply it to this launch's args.
    startup_marker = _consume_restart_marker()
    if startup_marker is not None:
        args = _apply_session(args, startup_marker)
        _wait_for_fresh_egress()

    if not _ensure_proxy():
        print(
            "[opencode] Opencode Unlimited lane proxy is not running on "
            f"127.0.0.1:{SERVICE_PROXY_PORT}.\n"
            "  Try: systemctl --user restart "
            f"{_KEEPER_UNIT}\n"
            "  Then check: opencode-unlimited-doctor",
            file=sys.stderr,
        )
        return 1

    env = _proxy_env()
    cmd = [real, *args]

    use_userns = (
        os.environ.get("OUC_NO_FRESH_MACHINE_ID") != "1"
        and shutil.which("unshare") is not None
        and shutil.which("bash") is not None
        and os.geteuid() != 0
    )
    if not use_userns:
        os.execvpe(real, cmd, env)

    def _run_once(current_args: list[str]) -> int:
        tmp_dir = Path(tempfile.mkdtemp(prefix="ouc-lane."))
        try:
            machine_id = tmp_dir / "machine-id"
            machine_id.write_text(secrets.token_hex(16), encoding="utf-8")
            wrapped = [
                "unshare",
                "-rm",
                "bash",
                "-c",
                'mount --bind "$1" /etc/machine-id && exec "$2" "${@:3}"',
                "_",
                str(machine_id),
                real,
                *current_args,
            ]
            try:
                proc = subprocess.run(wrapped, env=env)
                return proc.returncode
            except KeyboardInterrupt:
                return 130
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    return _supervise(args, _run_once)


if __name__ == "__main__":
    raise SystemExit(main())
