#!/bin/bash
# doctor — tells you what's alive and what needs attention. no fixes, just
# the truth. run it whenever something feels off.
set -u

BRAND="opencode-unlimited"
DEST="$HOME/.local/share/$BRAND"

WARP="${OUC_WARP_BIN:-}"
if [ -z "$WARP" ]; then
  if command -v warp-cli >/dev/null 2>&1; then WARP="$(command -v warp-cli)"
  elif [ -x /usr/bin/warp-cli ]; then WARP=/usr/bin/warp-cli
  elif [ -x "$HOME/.local/bin/warp-cli" ]; then WARP="$HOME/.local/bin/warp-cli"
  fi
fi
wo(){ sudo -n "$WARP" --accept-tos "$@" 2>/dev/null && return 0; sudo -n "$WARP" "$@" 2>/dev/null; }

ok(){ echo -e "  \e[32m✓\e[0m $*"; }
warn(){ echo -e "  \e[33m!\e[0m $*"; }
bad(){ echo -e "  \e[31m✗\e[0m $*"; }

echo ""
echo "  ============================="
echo "  Opencode Unlimited — doctor"
echo "  ============================="
echo ""

# ---- keeper (user service)
systemctl --user is-active --quiet ${BRAND}-keeper \
  && ok "keeper service (user)" \
  || bad "keeper down — systemctl --user restart ${BRAND}-keeper"

# ---- guard (user service)
systemctl --user is-active --quiet ${BRAND}-guard \
  && ok "zen-guard service (user)" \
  || bad "zen-guard down — systemctl --user restart ${BRAND}-guard"

# ---- keeper repair backoff
if [ -f "$DEST/keeper/repair_state.json" ]; then
  REPAIR=$(python3 - "$DEST/keeper/repair_state.json" <<'PY' 2>/dev/null
import json, sys, time
try:
    d = json.load(open(sys.argv[1]))
except Exception:
    print("unreadable")
    raise SystemExit
now = time.time()
failures = int(d.get("failures", 0) or 0)
next_ts = float(d.get("next_attempt_ts", 0) or 0)
if failures > 0 and next_ts > now:
    print(f"backoff:{failures}:{int(next_ts - now)}")
elif failures > 0:
    print(f"retrying:{failures}")
else:
    print("ok")
PY
)
  case "$REPAIR" in
    backoff:*)
      F=$(echo "$REPAIR" | cut -d: -f2)
      L=$(echo "$REPAIR" | cut -d: -f3)
      warn "WARP repair backed off after ${F} failure(s) — retry in ${L}s (keeper auto-heals; manual: ${BRAND}-hop)"
      ;;
    retrying:*)
      warn "WARP repair pending after ${REPAIR#retrying:} failure(s) — keeper retries on next tick"
      ;;
    unreadable)
      warn "could not read keeper repair state ($DEST/keeper/repair_state.json)"
      ;;
  esac
fi

# ---- warp tunnel
SOCKS_OK=0
if python3 - <<'PY' 2>/dev/null
import socket, sys
with socket.create_connection(("127.0.0.1", 40000), 1.2) as s:
    s.sendall(b"\x05\x01\x00")
    sys.exit(0 if s.recv(2) == b"\x05\x00" else 1)
PY
then SOCKS_OK=1; fi

if [ -n "$WARP" ]; then
  ST=$(wo status | head -1)
  if echo "$ST" | grep -q Connected; then
    ok "warp tunnel: connected ($ST)"
  elif [ "$SOCKS_OK" = 1 ]; then
    ok "warp tunnel: connected (isolated SOCKS5 active; status unreadable in this shell)"
  else
    bad "warp not connected — keeper repairs automatically; try: ${BRAND}-hop"
  fi
else
  bad "warp-cli not found — re-run install.sh"
fi

# ---- local lane proxy (:41987)
if python3 -c "import socket; socket.create_connection(('127.0.0.1',41987),1).close()" 2>/dev/null; then
  ok "lane proxy listening on 127.0.0.1:41987"
else
  bad "lane proxy 41987 down — systemctl --user restart ${BRAND}-keeper"
fi

# ---- warp isolated SOCKS5 (:40000)
if [ "$SOCKS_OK" = 1 ]; then
  ok "warp isolated SOCKS5 proxy: active on 127.0.0.1:40000"
else
  bad "warp SOCKS5 :40000 not responding — keeper auto-heals on next tick"
fi

# ---- egress actually through warp?
V6=$(timeout 15 curl -s -m 12 -x http://127.0.0.1:41987 https://api6.ipify.org 2>/dev/null)
if [ -n "$V6" ]; then
  FIRST=$(echo "$V6" | cut -d: -f1-4)
  case "$V6" in
    2606:*|2a09:*) ok "lane egress is cloudflare (warp): ${FIRST}::/64" ;;
    *) bad "lane egress is NOT warp ($V6) — check WARP mode/registration" ;;
  esac
else
  bad "no egress through lane proxy — restart keeper and check its log"
fi

# ---- guard state
if [ -f "$DEST/guard/state.json" ]; then
  python3 - "$DEST/guard/state.json" <<'PY'
import json,sys
try:
    d=json.load(open(sys.argv[1]))
    print(f"    rotations so far: {d.get('hops',0)} · blacklisted /64s: {len([x for x in d.get('blacklist',[]) if x])} · auto deep resets: {d.get('auto_deep_resets',0)}")
    if d.get('current'):
        print(f"    current /64: {d.get('current')}")
except Exception as e:
    print(f"    guard state unreadable: {e}")
PY
fi

# ---- queued/stuck quota wall
if [ -f "$DEST/guard/state.json" ]; then
  GUARD_FLAGS=$(python3 - "$DEST/guard/state.json" <<'PY' 2>/dev/null
import json, sys, time
try:
    d = json.load(open(sys.argv[1]))
except Exception:
    print("unreadable")
    raise SystemExit
now = time.time()
pending = bool(d.get("pending_wall"))
cooldown = float(d.get("cooldown_until", 0) or 0)
streak = int(d.get("wall_streak", 0) or 0)
last_hop = float(d.get("last_hop", 0) or 0)
if pending:
    print(f"pending:{max(0, int(cooldown - now))}:{streak}")
elif streak >= 3 and now - last_hop < 900:
    print(f"streak:{streak}")
else:
    print("ok")
PY
)
  case "$GUARD_FLAGS" in
    pending:*)
      LEFT=$(echo "$GUARD_FLAGS" | cut -d: -f2)
      STREAK=$(echo "$GUARD_FLAGS" | cut -d: -f3)
      if [ "${LEFT:-0}" -gt 0 ] 2>/dev/null; then
        warn "quota wall queued — rotation retry in ${LEFT}s (wall streak ${STREAK}) · manual hop: ${BRAND}-hop"
      else
        warn "quota wall queued — rotation due now (wall streak ${STREAK}) · if it persists: systemctl --user restart ${BRAND}-guard"
      fi
      ;;
    streak:*)
      warn "repeated quota walls (wall streak ${GUARD_FLAGS#streak:}) — check guard.log; manual hop: ${BRAND}-hop"
      ;;
    unreadable)
      warn "could not read guard state for stuck-wall check"
      ;;
    *)
      ok "guard rotation: no queued wall"
      ;;
  esac
fi

# ---- stored free-limit errors in opencode.db
if [ -f "$DEST/src/opencode_db.py" ]; then
  ERRS=$(PYTHONPATH="$DEST/src" python3 -c 'from opencode_db import strip_free_limit_errors; r=strip_free_limit_errors(dry_run=True); print(r.get("cleared",0)+r.get("deleted",0))' 2>/dev/null || echo "?")
  case "$ERRS" in
    0) ok "stored free-limit errors in opencode.db: none" ;;
    ?|"") warn "could not inspect opencode.db for stored free-limit errors" ;;
    *) warn "stored free-limit errors in opencode.db: $ERRS — run ${BRAND}-clear" ;;
  esac
fi

# ---- pinned edge
if [ -f "$DEST/lane/last_edge.txt" ]; then
  ok "pinned opencode edge: $(tr -d '[:space:]' < "$DEST/lane/last_edge.txt")"
fi

# ---- auto-resume (enabled by default)
AR="0"
if [ -f "$DEST/lane/auto_resume.flag" ]; then
  AR="$(tr -d '[:space:]' < "$DEST/lane/auto_resume.flag")"
fi
if [ "$AR" = "1" ]; then
  ok "auto-resume: enabled (sends 'continue' + resumes paused /goals after 10 seconds)"
else
  ok "auto-resume: disabled (manual resume only)"
fi

# ---- lane shim
if [ -f "$HOME/.local/bin/opencode" ] && grep -q "linux_lane" "$HOME/.local/bin/opencode" 2>/dev/null; then
  ok "opencode entry → WARP lane"
else
  warn "opencode entry doesn't point at the lane — re-run install.sh"
fi

echo ""
echo "  logs: $DEST/guard/guard.log · $DEST/keeper/keeper.log"
echo "  all good = work. something red = run the command next to it."
echo ""
