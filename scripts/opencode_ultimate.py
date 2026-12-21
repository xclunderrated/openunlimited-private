#!/usr/bin/env python3
"""Seamless switcher between this project's lane ("one") and the
opencode-unlimited-proxy gateway ("two", ebouther/opencode2api).

one: stop the gateway container, restore the OpenCode provider config,
     write lane/ultimate_mode.txt=one, start keeper+guard, verify the lane.
two: write ultimate_mode.txt=two (the shim then bypasses the lane instead
     of resurrecting it), bring the gateway up, wait for /healthz, point
     OpenCode's provider at it, then stop keeper+guard. On any failure the
     previous config is restored and mode one is brought back.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BRAND = "opencode-unlimited"
KEEPER_UNIT = f"{BRAND}-keeper"
GUARD_UNIT = f"{BRAND}-guard"

DATA_HOME = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
DEST_DIR = DATA_HOME / BRAND
LANE_DIR = DEST_DIR / "lane"
MODE_FILE = LANE_DIR / "ultimate_mode.txt"
STATE_DIR = DEST_DIR / "ultimate"
STATE_FILE = STATE_DIR / "state.json"
TWO_DIR = DATA_HOME / "opencode-unlimited-two"
STACK_DIR = TWO_DIR / "stack"
CONFIG_HOME = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
OPENCODE_CONFIG = CONFIG_HOME / "opencode" / "opencode.jsonc"
PROVIDER_ID = "opencode-unlimited-proxy"
GATEWAY_BASE = "http://127.0.0.1:8080/v1"
HEALTHZ_URL = "http://127.0.0.1:8080/healthz"
MODELS_URL = "http://127.0.0.1:8080/v1/models"
LANE_PROXY = "http://127.0.0.1:41987"

def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    for key in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy", "ALL_PROXY", "all_proxy"):
        if "127.0.0.1:41987" in env.get(key, ""):
            env.pop(key, None)
    return env


def _run(cmd, *, cwd=None, check=False, capture=False, timeout=None):
    print(f"+ {' '.join(str(c) for c in cmd)}", flush=True)
    return subprocess.run(
        [str(c) for c in cmd],
        cwd=str(cwd) if cwd else None,
        env=_clean_env(),
        check=check,
        capture_output=capture,
        text=True,
        timeout=timeout,
    )


def _http_get(url: str, *, api_key: str = "", timeout: float = 5.0):
    req = urllib.request.Request(url)
    if api_key:
        req.add_header("Authorization", f"Bearer {api_key}")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as resp:
        return resp.status, resp.read().decode("utf-8", "replace")


def _wait_http(url: str, *, api_key: str = "", timeout_s: float = 180.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            status, _ = _http_get(url, api_key=api_key, timeout=5.0)
            if status == 200:
                return True
        except Exception:
            pass
        time.sleep(3.0)
    return False


def _set_mode(mode: str) -> None:
    MODE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = MODE_FILE.with_suffix(".tmp")
    tmp.write_text(mode + "\n", encoding="utf-8")
    os.replace(tmp, MODE_FILE)


def _current_mode() -> str:
    try:
        value = MODE_FILE.read_text(encoding="utf-8").strip().lower()
    except OSError:
        return "one"
    return value if value in ("one", "two") else "one"


def _read_api_key() -> str:
    env_file = STACK_DIR / ".env"
    try:
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("OPENCODE2API_SERVER_KEYS="):
                value = line.split("=", 1)[1].strip().strip('"').strip("'")
                if value:
                    return value
    except OSError:
        pass
    return "local-test-key"


def _docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(
            ["docker", "compose", "version"],
            capture_output=True, timeout=15, env=_clean_env(),
        ).returncode == 0
    except Exception:
        return False


def _gateway_healthy(timeout_s: float = 10.0) -> bool:
    """True when /healthz answers 200 and does not report ready=false."""
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            status, body = _http_get(HEALTHZ_URL, timeout=5.0)
            if status == 200:
                try:
                    payload = json.loads(body)
                except ValueError:
                    payload = None
                if not isinstance(payload, dict) or payload.get("ready") is not False:
                    return True
        except Exception:
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(3.0)


def _compose(args: list[str], *, timeout: float = 900) -> bool:
    """Run docker compose in the stack dir; fall back to passwordless sudo.

    The compose CLI works without daemon access, so `docker compose version`
    passing does not mean `up`/`down` will — the socket may be denied for
    this shell (e.g. docker group not yet effective). Try plain docker once,
    then `sudo -n docker` (non-interactive: fails fast when credentials are
    not cached instead of hanging on a password prompt).
    """
    attempts = [["docker", "compose", *args]]
    if shutil.which("sudo"):
        attempts.append(["sudo", "-n", "docker", "compose", *args])
    for cmd in attempts:
        try:
            proc = subprocess.run(
                cmd, cwd=str(STACK_DIR), capture_output=True, text=True,
                timeout=timeout, env=_clean_env(),
            )
        except Exception as exc:
            print(f"{' '.join(cmd)} failed: {exc}", file=sys.stderr)
            continue
        if proc.returncode == 0:
            if proc.stdout.strip():
                print(proc.stdout.strip())
            return True
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
        print(
            f"{' '.join(cmd)} failed (exit {proc.returncode}): "
            + " | ".join(tail),
            file=sys.stderr,
        )
    return False


def _strip_jsonc(text: str) -> str:
    """Remove // and /* */ comments and trailing commas outside strings."""
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    stripped = "".join(out)
    # Trailing commas: drop a comma outside strings whose next non-ws char
    # is } or ].
    out2: list[str] = []
    in_str = False
    i, n = 0, len(stripped)
    while i < n:
        ch = stripped[i]
        if in_str:
            out2.append(ch)
            if ch == "\\" and i + 1 < n:
                out2.append(stripped[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out2.append(ch)
            i += 1
            continue
        if ch == ",":
            j = i + 1
            while j < n and stripped[j] in " \t\r\n":
                j += 1
            if j < n and stripped[j] in "}]":
                i += 1
                continue
        out2.append(ch)
        i += 1
    return "".join(out2)


def _load_config() -> dict:
    if not OPENCODE_CONFIG.exists():
        return {}
    data = json.loads(_strip_jsonc(OPENCODE_CONFIG.read_text(encoding="utf-8")))
    if not isinstance(data, dict):
        raise ValueError(f"{OPENCODE_CONFIG} does not contain a JSON object")
    return data


def _save_config(cfg: dict) -> None:
    OPENCODE_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = OPENCODE_CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, OPENCODE_CONFIG)


def _load_state() -> dict:
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, STATE_FILE)


def _backup_config() -> Path | None:
    if not OPENCODE_CONFIG.exists():
        return None
    backup_dir = STATE_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    # Microseconds keep repeated switches in the same second from
    # overwriting each other's backup.
    stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 1_000_000:06d}"
    dest = backup_dir / f"opencode.jsonc.{stamp}.bak"
    shutil.copy2(OPENCODE_CONFIG, dest)
    # Backups can contain the gateway API key written by switch_two.
    try:
        dest.chmod(0o600)
    except OSError:
        pass
    return dest


def _restore_config_from(path: Path) -> None:
    shutil.copy2(path, OPENCODE_CONFIG)


def _start_ours() -> None:
    _run(["systemctl", "--user", "start", KEEPER_UNIT, GUARD_UNIT])


def _service_active(unit: str) -> bool:
    try:
        proc = subprocess.run(
            ["systemctl", "--user", "is-active", unit],
            capture_output=True, text=True, timeout=10, env=_clean_env(),
        )
    except Exception:
        return False
    return proc.stdout.strip() == "active"


def _stop_ours() -> bool:
    _run(["systemctl", "--user", "stop", KEEPER_UNIT, GUARD_UNIT])
    still_active = [u for u in (KEEPER_UNIT, GUARD_UNIT) if _service_active(u)]
    if still_active:
        # Not fatal: mode two makes the shim bypass the lane regardless.
        print(
            f"Warning: {', '.join(still_active)} did not stop; the lane may "
            "keep running. Mode two still bypasses it.",
            file=sys.stderr,
        )
        return False
    return True


def _gateway_models(api_key: str) -> list[str]:
    try:
        status, body = _http_get(MODELS_URL, api_key=api_key, timeout=10.0)
        if status != 200:
            return []
        data = json.loads(body)
        ids = [str(m.get("id")) for m in data.get("data", []) if isinstance(m, dict) and m.get("id")]
        return ids
    except Exception:
        return []


def _scrub_gateway_config(cfg: dict, state: dict) -> dict:
    """Remove our provider and any gateway model, restoring prev_model.

    Used by switch_one and by the switch_two rollback, so a rollback can
    never re-introduce the dangling `model` that broke OpenCode before.
    """
    provider = cfg.get("provider")
    if isinstance(provider, dict) and PROVIDER_ID in provider:
        del provider[PROVIDER_ID]
        if provider:
            cfg["provider"] = provider
        else:
            cfg.pop("provider", None)
    model = cfg.get("model")
    if isinstance(model, str) and model.startswith(f"{PROVIDER_ID}/"):
        prev_model = state.get("prev_model")
        if isinstance(prev_model, str) and prev_model.startswith(f"{PROVIDER_ID}/"):
            # Dangling gateway model saved by an older switch: restoring
            # it would leave "model" pointing at a deleted provider.
            prev_model = None
        if isinstance(prev_model, str) and prev_model:
            cfg["model"] = prev_model
        else:
            cfg.pop("model", None)
    return cfg


def switch_two() -> int:
    # Gateway already running (typical: restart=unless-stopped)? Then no
    # docker access is needed at all — probing /healthz is enough. Only
    # require docker when the gateway actually has to be started. The old
    # unconditional `docker compose up` rolled back whenever this shell
    # lacked socket permission, even with a healthy gateway listening.
    healthy = _gateway_healthy()
    if not healthy:
        if not _docker_available():
            print(
                "Docker is not installed and the gateway is not running; "
                "ultimate-two cannot start it.\n"
                "Install it once (Arch):\n"
                "  sudo pacman -S docker docker-compose\n"
                "  sudo systemctl enable --now docker\n"
                "  sudo usermod -aG docker $USER   # then re-login\n"
                "Nothing was changed; mode one is still active.",
                file=sys.stderr,
            )
            return 1
        if not (STACK_DIR / "docker-compose.yml").exists():
            print(f"Gateway stack not found at {STACK_DIR}; nothing changed.", file=sys.stderr)
            return 1

    api_key = _read_api_key()
    backup = _backup_config()
    _set_mode("two")
    try:
        if not healthy:
            if not _compose(["up", "-d"]):
                raise RuntimeError(
                    "could not start the gateway via docker (socket permission "
                    "in this shell?) and it was not already running. Run this "
                    "from a shell with docker access (`newgrp docker` first), "
                    "or start it once with: "
                    f"sudo docker compose -f {STACK_DIR / 'docker-compose.yml'} up -d"
                )
            if not _wait_http(HEALTHZ_URL, timeout_s=180):
                raise RuntimeError(f"gateway did not become healthy at {HEALTHZ_URL}")
        models = _gateway_models(api_key)
        if not models:
            # The gateway answered healthz but not /v1/models: almost always
            # a wrong API key. Writing a guessed model list here would make
            # OpenCode fail with an auth/model error on the first request.
            raise RuntimeError(
                f"gateway did not return a model list from {MODELS_URL} — "
                f"check OPENCODE2API_SERVER_KEYS in {STACK_DIR / '.env'}"
            )
        # Prefer a model verified against the live gateway; big-pickle
        # (often models[0]) is a reasoning model that can return an error
        # or empty completion through the gateway, which looks like a hang.
        default_model = next(
            (m for m in ("deepseek-v4.1-flash-free", "beam-free") if m in models),
            models[0],
        )

        cfg = _load_config()
        prev_model = cfg.get("model")
        if isinstance(prev_model, str) and prev_model.startswith(f"{PROVIDER_ID}/"):
            # Already pointed at the gateway (mixed state from a prior
            # switch): never save that as the "previous" model to restore.
            prev_model = None
        _save_state({
            "prev_model": prev_model,
            "prev_had_provider": isinstance(cfg.get("provider"), dict)
            and PROVIDER_ID in cfg.get("provider", {}),
        })
        provider = cfg.get("provider") if isinstance(cfg.get("provider"), dict) else {}
        provider[PROVIDER_ID] = {
            "npm": "@ai-sdk/openai-compatible",
            "name": PROVIDER_ID,
            "options": {"baseURL": GATEWAY_BASE, "apiKey": api_key},
            "models": {mid: {} for mid in models},
        }
        cfg["provider"] = provider
        cfg["model"] = f"{PROVIDER_ID}/{default_model}"
        _save_config(cfg)
    except BaseException as exc:
        # BaseException so Ctrl+C during the healthz wait also rolls back
        # instead of leaving mode two half-applied.
        if isinstance(exc, KeyboardInterrupt):
            print("\nultimate-two interrupted; rolling back to mode one...", file=sys.stderr)
        else:
            print(f"ultimate-two failed: {exc}\nRolling back to mode one...", file=sys.stderr)
        if backup is not None:
            _restore_config_from(backup)
        try:
            # The backup itself may predate this fix and still carry a
            # dangling gateway model; scrub it on the way out.
            _save_config(_scrub_gateway_config(_load_config(), {}))
        except Exception:
            pass
        _set_mode("one")
        _start_ours()
        return 1

    _stop_ours()
    print(
        "Ultimate TWO active: gateway enabled, lane (keeper+guard) disabled.\n"
        "Start a NEW opencode terminal to use it (running sessions keep the old config).\n"
        f"Dashboard: http://127.0.0.1:8081  API: {GATEWAY_BASE}\n"
        "Switch back anytime with: opencode-ultimate-one"
    )
    return 0


def _verify_lane() -> bool:
    curl = shutil.which("curl")
    if not curl:
        return False
    deadline = time.monotonic() + 60.0
    while time.monotonic() < deadline:
        try:
            proc = subprocess.run(
                [curl, "-s", "-m", "20", "-x", LANE_PROXY, "https://api.ipify.org"],
                capture_output=True, text=True, timeout=30, env=_clean_env(),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return True
        except Exception:
            pass
        time.sleep(3.0)
    return False


def switch_one() -> int:
    if _gateway_healthy(5):
        if (STACK_DIR / "docker-compose.yml").exists():
            stopped = _compose(["down"], timeout=300)
            if stopped and _gateway_healthy(10):
                stopped = False
            if not stopped:
                print(
                    "Warning: gateway container is still running (this shell may "
                    "lack docker permission). Stop it with:\n"
                    f"  sudo docker compose -f {STACK_DIR / 'docker-compose.yml'} down\n"
                    "Continuing anyway: config restore + lane start do not depend on it.",
                    file=sys.stderr,
                )
        else:
            print(
                "Warning: gateway is running but its compose stack was not "
                f"found at {STACK_DIR}; stop it manually if you want it off.",
                file=sys.stderr,
            )
    else:
        print("Gateway not running; nothing to stop.")

    # Surgical config restore: drop only our provider + model override.
    try:
        _backup_config()
        cfg = _scrub_gateway_config(_load_config(), _load_state())
        _save_config(cfg)
    except Exception as exc:
        print(f"Warning: could not restore OpenCode config surgically ({exc}); "
              f"backups are in {STATE_DIR / 'backups'}", file=sys.stderr)

    _set_mode("one")
    _start_ours()
    if _verify_lane():
        print(
            "Ultimate ONE active: gateway disabled, lane (keeper+guard) enabled and verified.\n"
            "Start a NEW opencode terminal to use it.\n"
            "Switch to the gateway anytime with: opencode-ultimate-two"
        )
        return 0
    print(
        "Ultimate ONE: services started but lane verification failed. "
        "Run: opencode-unlimited-doctor",
        file=sys.stderr,
    )
    return 1


def status() -> int:
    print(f"ultimate mode: {_current_mode()} ({MODE_FILE})")
    for unit in (KEEPER_UNIT, GUARD_UNIT):
        try:
            proc = subprocess.run(
                ["systemctl", "--user", "is-active", unit],
                capture_output=True, text=True, timeout=10, env=_clean_env(),
            )
            print(f"{unit}: {proc.stdout.strip() or proc.returncode}")
        except Exception as exc:
            print(f"{unit}: unknown ({exc})")
    try:
        cfg = _load_config()
        has_provider = isinstance(cfg.get("provider"), dict) and PROVIDER_ID in cfg["provider"]
        print(f"opencode.jsonc gateway provider: {'present' if has_provider else 'absent'}; model={cfg.get('model')!r}")
    except Exception as exc:
        print(f"opencode.jsonc: unreadable ({exc})")
    print(f"docker: {'available' if _docker_available() else 'not available'}")
    try:
        status_code, _ = _http_get(HEALTHZ_URL, timeout=3.0)
        print(f"gateway healthz: HTTP {status_code}")
    except Exception:
        print("gateway healthz: no response (gateway stopped)")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    command = args[0] if args else "status"
    if command == "one":
        return switch_one()
    if command == "two":
        return switch_two()
    if command == "status":
        return status()
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
