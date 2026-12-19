"""Multi-egress proxy router: supports Cloudflare WARP, Tor Network, and Custom SOCKS5/HTTP."""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from typing import Literal

from ouc_common import LANE_DIR, ensure_dirs, write_json_atomic
from tor_manager import (
    ensure_portable_tor_healthy,
    get_active_tor_target,
    open_socks5_tunnel,
)

EgressType = Literal["warp", "tor", "custom", "clean"]
EGRESS_CONFIG_FILE = LANE_DIR / "egress_mode.json"


_DEFAULT_EGRESS = {
    "mode": "warp",
    "warp_scope": "isolated",
    "custom_proxy": "127.0.0.1:10808",
    "custom_type": "socks5",
}


def get_egress_config() -> dict:
    """Read the active egress routing configuration."""
    if EGRESS_CONFIG_FILE.is_file():
        try:
            cfg = json.loads(EGRESS_CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(cfg, dict):
                return {**_DEFAULT_EGRESS, **cfg}
        except Exception:
            pass
    return dict(_DEFAULT_EGRESS)


def set_egress_config(
    mode: EgressType,
    custom_proxy: str | None = None,
    custom_type: str | None = None,
    warp_scope: str | None = None,
) -> dict:
    """Save the active egress configuration.

    Preserves the existing warp_scope / custom proxy settings when not
    supplied, and keeps the custom proxy pool index unless the custom proxy
    pool changed.
    """
    ensure_dirs()
    prev = get_egress_config()
    if custom_proxy is None:
        custom_proxy = str(prev.get("custom_proxy") or "127.0.0.1:10808")
    if custom_type is None:
        custom_type = str(prev.get("custom_type") or "socks5")
    clean_mode = (mode.strip().lower() if isinstance(mode, str) else "warp") or "warp"
    if clean_mode not in ("warp", "tor", "custom", "clean"):
        clean_mode = "warp"
    if warp_scope is None:
        clean_scope = "tun" if str(prev.get("warp_scope", "isolated")).lower().strip() == "tun" else "isolated"
    else:
        clean_scope = "tun" if str(warp_scope).lower().strip() == "tun" else "isolated"
    cfg = {
        "mode": clean_mode,
        "warp_scope": clean_scope,
        "custom_proxy": str(custom_proxy).strip(),
        "custom_type": "http" if str(custom_type).lower().strip() == "http" else "socks5",
    }
    write_json_atomic(EGRESS_CONFIG_FILE, cfg)
    # Only reset the pool position when the pool itself changed; changing
    # warp_scope or re-selecting the same pool must not jump to node #1.
    prev_pool = parse_proxy_list(str(prev.get("custom_proxy", "") or ""))
    new_pool = parse_proxy_list(cfg["custom_proxy"])
    if prev_pool != new_pool:
        try:
            PROXY_INDEX_FILE.write_text("0", encoding="utf-8")
        except Exception:
            pass
    return cfg


PROXY_INDEX_FILE = LANE_DIR / "custom_proxy_index.txt"


def parse_proxy_list(raw: str) -> list[tuple[str, int]]:
    """Parse comma, semicolon, space, or newline delimited proxies."""
    import re
    items = re.split(r"[,;\s\n\r]+", raw.strip())
    results = []
    for item in items:
        clean = item.strip()
        if not clean:
            continue
        for prefix in ("socks5://", "socks5h://", "http://", "https://"):
            if clean.lower().startswith(prefix):
                clean = clean[len(prefix):]
        clean = clean.strip("/ ")
        phost, sep, pport_s = clean.rpartition(":")
        if sep and pport_s.isdigit() and 0 < int(pport_s) < 65536:
            results.append((phost.strip("[] ") or "127.0.0.1", int(pport_s)))
        elif clean.isdigit() and 0 < int(clean) < 65536:
            results.append(("127.0.0.1", int(clean)))
    return results or [("127.0.0.1", 10808)]


def get_current_custom_proxy() -> tuple[str, int, int, int]:
    """Return (host, port, current_index, total_count)."""
    cfg = get_egress_config()
    raw = cfg.get("custom_proxy", "127.0.0.1:10808").strip()
    proxies = parse_proxy_list(raw)
    idx = 0
    if PROXY_INDEX_FILE.is_file():
        try:
            idx = int(PROXY_INDEX_FILE.read_text(encoding="utf-8").strip())
        except Exception:
            idx = 0
    idx = idx % len(proxies)
    host, port = proxies[idx]
    return host, port, idx, len(proxies)


def rotate_custom_proxy() -> tuple[bool, str]:
    """Rotate to the next proxy node in the custom proxy pool."""
    ensure_dirs()
    cfg = get_egress_config()
    raw = cfg.get("custom_proxy", "127.0.0.1:10808").strip()
    proxies = parse_proxy_list(raw)
    if len(proxies) <= 1:
        return True, f"Single proxy active ({proxies[0][0]}:{proxies[0][1]}). Add more proxies (comma-separated) to enable auto-cycling."
    idx = 0
    if PROXY_INDEX_FILE.is_file():
        try:
            idx = int(PROXY_INDEX_FILE.read_text(encoding="utf-8").strip())
        except Exception:
            idx = 0
    new_idx = (idx + 1) % len(proxies)
    PROXY_INDEX_FILE.write_text(str(new_idx), encoding="utf-8")
    host, port = proxies[new_idx]
    return True, f"Switched to proxy #{new_idx + 1}/{len(proxies)}: {host}:{port}"


def open_http_proxy_tunnel(dest_host: str, dest_port: int, proxy_host: str, proxy_port: int, timeout: float = 12.0) -> socket.socket:
    """Connect to an upstream HTTP proxy and negotiate CONNECT tunnel."""
    host = dest_host.strip("[]")
    if not 0 < dest_port < 65536:
        raise ValueError(f"Invalid destination port: {dest_port}")
    # IPv6 literals must be bracketed in the CONNECT authority-form target.
    authority_host = f"[{host}]" if ":" in host else host
    try:
        authority_host.encode("ascii")
    except UnicodeEncodeError:
        authority_host = authority_host.encode("idna").decode("ascii")
    req = (
        f"CONNECT {authority_host}:{dest_port} HTTP/1.1\r\n"
        f"Host: {authority_host}:{dest_port}\r\n"
        f"Proxy-Connection: Keep-Alive\r\n\r\n"
    ).encode("ascii")

    s = socket.create_connection((proxy_host, proxy_port), timeout=timeout)
    try:
        s.sendall(req)
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = s.recv(4096)
            if not chunk:
                raise ConnectionError("Upstream HTTP proxy closed connection.")
            resp += chunk
            if len(resp) > 65536:
                raise ConnectionError("Upstream HTTP proxy response headers too large.")
        status_line = resp.split(b"\r\n", 1)[0].decode("latin-1")
        parts = status_line.split()
        if len(parts) < 2 or parts[1] != "200":
            raise ConnectionError(f"Upstream HTTP proxy rejected CONNECT: {status_line}")
        s.settimeout(None)
        return s
    except Exception:
        s.close()
        raise


def open_multi_egress_upstream(host: str, port: int, warp_fallback_fn) -> socket.socket:
    """Route an outbound connection according to the active egress mode with auto-healing and failover."""
    cfg = get_egress_config()
    mode = cfg.get("mode", "warp")

    if mode == "tor":
        target = get_active_tor_target()
        if not target:
            ok, msg = ensure_portable_tor_healthy()
            target = get_active_tor_target() if ok else None
            if not target:
                if warp_fallback_fn and not (os.environ.get("OUC_STRICT_PROXY") == "1" or (LANE_DIR / "strict_proxy.flag").is_file()):
                    return warp_fallback_fn(host, port)
                raise ConnectionError(f"Could not connect via Tor: {msg}")
        try:
            return open_socks5_tunnel(host, port, socks_host=target[0], socks_port=target[1], timeout=10.0)
        except Exception:
            if warp_fallback_fn and not (os.environ.get("OUC_STRICT_PROXY") == "1" or (LANE_DIR / "strict_proxy.flag").is_file()):
                return warp_fallback_fn(host, port)
            raise

    if mode == "custom":
        ptype = cfg.get("custom_type", "socks5").lower()
        # The pool is stored as a delimited string in "custom_proxy".
        pool = parse_proxy_list(cfg.get("custom_proxy", "127.0.0.1:10808"))
        tries = max(1, len(pool))
        last_err: Exception | None = None

        for _ in range(tries):
            phost, pport, idx, tot = get_current_custom_proxy()
            if ptype == "http":
                try:
                    return open_http_proxy_tunnel(host, port, phost, pport, timeout=8.0)
                except Exception as e:
                    last_err = e
            else:
                try:
                    return open_socks5_tunnel(host, port, socks_host=phost, socks_port=pport, timeout=4.0)
                except Exception as e:
                    last_err = e
                    # Seamlessly fallback to HTTP CONNECT if SOCKS5 fails or was misconfigured
                    try:
                        return open_http_proxy_tunnel(host, port, phost, pport, timeout=5.0)
                    except Exception as http_err:
                        last_err = http_err
            # If current node failed and we have more nodes, advance pool to next node
            if tot > 1:
                rotate_custom_proxy()

        strict = os.environ.get("OUC_STRICT_PROXY") == "1" or (LANE_DIR / "strict_proxy.flag").is_file()
        if warp_fallback_fn and not strict:
            try:
                return warp_fallback_fn(host, port)
            except Exception:
                pass
        raise ConnectionError(f"All proxies in pool failed (last error: {last_err})")

    # Default: Cloudflare WARP IPv6 socket binding
    return warp_fallback_fn(host, port)
