"""Zen Hop for Windows: manual WARP /64 identity rotation."""

from __future__ import annotations

import json
import sys

from ouc_common import (
    GUARD_STATE_FILE,
    find_warp_cli,
    get_egress_v6,
    get_warp_local_v6,
    hop_once,
    keeper_pause_ctx,
    normalize_v6_64,
    state_file_lock,
    write_json_atomic,
)

BLACKLIST_MAX = 200


def _remember_prefixes(*addrs: str) -> None:
    """Record manual-hop /64s in the guard blacklist so guard never reuses them."""
    prefixes = [p for p in (normalize_v6_64(a) for a in addrs) if p]
    if not prefixes:
        return
    try:
        with state_file_lock():
            try:
                state = json.loads(GUARD_STATE_FILE.read_text(encoding="utf-8"))
                if not isinstance(state, dict):
                    state = {}
            except Exception:
                state = {}
            blacklist = state.get("blacklist")
            if not isinstance(blacklist, list):
                blacklist = []
            normalized = [normalize_v6_64(str(x)) for x in blacklist if x]
            normalized = [x for x in normalized if x]
            for prefix in prefixes:
                normalized = [x for x in normalized if x != prefix]
                normalized.append(prefix)
            state["blacklist"] = normalized[-BLACKLIST_MAX:]
            write_json_atomic(GUARD_STATE_FILE, state)
    except Exception:
        pass


def main() -> int:
    warp_bin = find_warp_cli()
    if not warp_bin:
        print("warp-cli.exe not found", file=sys.stderr)
        return 1

    old_v6 = get_egress_v6(timeout=8.0) or (get_warp_local_v6() or "")
    print(f"old /64: {old_v6 or '?'}")
    print("-- rotating (keeper paused) --")

    with keeper_pause_ctx("zen-hop", seconds=180):
        new_v6 = hop_once(warp_bin, max_reg_tries=5)

    if not new_v6:
        print("-- registration/tunnel failed — keeper will keep retrying --")
        return 1

    print(f"new /64: {new_v6}")
    _remember_prefixes(old_v6, new_v6)
    cleared_msg = ""
    try:
        from opencode_db import strip_free_limit_errors
        res = strip_free_limit_errors()
        n = int(res.get("cleared", 0) or 0) + int(res.get("deleted", 0) or 0)
        if n:
            cleared_msg = f" (cleared {n} stored free-limit error record(s))"
        elif res.get("error"):
            cleared_msg = f" (stored error cleanup note: {res['error']})"
    except Exception as exc:
        cleared_msg = f" (stored error cleanup note: {exc})"
    if cleared_msg:
        print(cleared_msg.strip())

    old_prefix = normalize_v6_64(old_v6)
    new_prefix = normalize_v6_64(new_v6)
    if new_prefix and new_prefix != old_prefix:
        print("== FRESH /64 ✓ — re-send your message ==")
        return 0
    if new_v6 != old_v6:
        print("== FRESH IPv6 address ✓ (same /64) — retry your message; if still limited run me again ==")
        return 0

    print("== cloudflare handed back the same block — run me again ==")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
