#!/usr/bin/env bash
# Clean removal of Opencode Unlimited on Linux.
# Removes services, shim, sudoers entry, and state. OpenCode itself and its
# sessions/auth are untouched.
set -u

BRAND="opencode-unlimited"
DEST="$HOME/.local/share/$BRAND"
UNIT_DIR="$HOME/.config/systemd/user"
SHIM="$HOME/.local/bin/opencode"
SUDOERS_FILE="/etc/sudoers.d/$BRAND"

ok(){ echo -e "  \e[32m✓\e[0m $*"; }
warn(){ echo -e "  \e[33m!\e[0m $*"; }

echo ""
echo "  removing Opencode Unlimited…"
echo ""

systemctl --user disable --now "${BRAND}-keeper.service" "${BRAND}-guard.service" >/dev/null 2>&1 && ok "user services stopped"
rm -f "$UNIT_DIR/${BRAND}-keeper.service" "$UNIT_DIR/${BRAND}-guard.service"
systemctl --user daemon-reload >/dev/null 2>&1

# legacy root keeper (if present from an older install)
if [ -f "/etc/systemd/system/${BRAND}-keeper.service" ]; then
  sudo systemctl disable --now "${BRAND}-keeper.service" >/dev/null 2>&1 || true
  sudo rm -f "/etc/systemd/system/${BRAND}-keeper.service" "/usr/local/bin/${BRAND}-keeper"
  sudo systemctl daemon-reload >/dev/null 2>&1 || true
  ok "legacy root keeper removed"
fi

# lane shim — restore direct access to the real opencode binary
REAL="${OUC_REAL_BIN:-}"
if [ -z "$REAL" ] && [ -x /usr/bin/opencode ]; then REAL=/usr/bin/opencode; fi
if [ -z "$REAL" ] && [ -x "$HOME/.opencode/bin/opencode" ]; then REAL="$HOME/.opencode/bin/opencode"; fi
if [ -n "$REAL" ] && [ -x "$REAL" ]; then
  printf '#!/usr/bin/env bash\nexec "%s" "$@"\n' "$REAL" > "$SHIM"
  chmod +x "$SHIM"
  ok "opencode entry → stock binary ($REAL)"
else
  rm -f "$SHIM"
  warn "removed opencode shim (no stock binary found to restore)"
fi

rm -f "$HOME/.local/bin/${BRAND}-hop" "$HOME/.local/bin/${BRAND}-doctor" \
      "$HOME/.local/bin/opencode-ultimate-one" "$HOME/.local/bin/opencode-ultimate-two"
rm -rf "$DEST" && ok "state + scripts removed"

if [ -f "$SUDOERS_FILE" ]; then
  sudo rm -f "$SUDOERS_FILE" && ok "sudoers entry removed"
fi

WARP="$(command -v warp-cli 2>/dev/null || true)"
if [ -n "$WARP" ]; then
  sudo "$WARP" --accept-tos disconnect >/dev/null 2>&1 || sudo "$WARP" disconnect >/dev/null 2>&1
  ok "warp tunnel disconnected (package left installed)"
fi

echo ""
ok "gone. opencode itself + your sessions are untouched."
echo ""
