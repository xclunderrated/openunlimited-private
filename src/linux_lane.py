"""Linux lane launcher: runs opencode through the local WARP egress proxy.

The keeper user service owns a persistent HTTP/CONNECT proxy on
127.0.0.1:41987. It routes traffic through Cloudflare WARP's isolated SOCKS5
proxy (127.0.0.1:40000) and pins opencode.ai to a rotating Cloudflare edge.
This launcher only needs to make sure that proxy is alive, point opencode at
it, and give each launch a fresh machine-id inside a private mount namespace.
"""

from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from ouc_common import (
    BRAND,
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


def _bypass_proxy(args: list[str]) -> bool:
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
        os.execv(real, [real, *args])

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
            *args,
        ]
        try:
            proc = subprocess.run(wrapped, env=env)
            return proc.returncode
        except KeyboardInterrupt:
            return 130
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
