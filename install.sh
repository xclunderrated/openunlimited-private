#!/usr/bin/env bash
# Opencode Unlimited — Linux installer / repair script.
#
# Installs (or repairs) the Linux integration:
#   * Cloudflare WARP (warp-cli + warp-svc) in isolated SOCKS5 proxy mode
#   * user systemd services:
#       opencode-unlimited-keeper.service  (WARP health + egress proxy :41987)
#       opencode-unlimited-guard.service   (log watcher + auto /64 rotation + DB error cleanup)
#   * ~/.local/bin/opencode lane shim (routes opencode through the egress proxy)
#   * ~/.local/bin/opencode-unlimited-hop, -clear and -doctor helpers
#
# Run as your normal user (not root):  bash install.sh
set -u

BRAND="opencode-unlimited"
DEST="$HOME/.local/share/$BRAND"
UNIT_DIR="$HOME/.config/systemd/user"
SHIM="$HOME/.local/bin/opencode"
KEEPER_UNIT="${BRAND}-keeper.service"
GUARD_UNIT="${BRAND}-guard.service"
SUDOERS_FILE="/etc/sudoers.d/$BRAND"
REPO_URL="https://github.com/xclunderrated/openunlimited"

say(){ echo -e "  $*"; }
ok(){ echo -e "  \e[32m✓\e[0m $*"; }
warn(){ echo -e "  \e[33m!\e[0m $*"; }
bad(){ echo -e "  \e[31m✗\e[0m $*"; }
die(){ bad "$*"; exit 1; }

SRC="$(cd "$(dirname "${BASH_SOURCE[0]:-}")" 2>/dev/null && pwd || true)"
TMPFETCH=""
if [ -z "$SRC" ] || [ ! -f "$SRC/src/warp_keeper.py" ]; then
  command -v curl >/dev/null 2>&1 || die "curl is required"
  command -v tar >/dev/null 2>&1 || die "tar is required"
  TMPFETCH="$(mktemp -d)"
  trap 'rm -rf "$TMPFETCH"' EXIT
  say "fetching Opencode Unlimited from github…"
  curl -fsSL "$REPO_URL/archive/refs/heads/main.tar.gz" | tar xz -C "$TMPFETCH" \
    || die "could not download $REPO_URL"
  SRC="$(find "$TMPFETCH" -maxdepth 1 -type d -name 'openunlimited-*' | head -1)"
  [ -n "$SRC" ] && [ -f "$SRC/src/warp_keeper.py" ] || die "downloaded source is incomplete"
fi

echo ""
echo "  ==================================================="
echo "  Opencode Unlimited — Linux install / repair"
echo "  ==================================================="
echo ""

# ---------------------------------------------------------------- platform
[ "$(id -u)" = 0 ] && die "run me as your normal user, not root"
command -v systemctl >/dev/null 2>&1 || die "systemd not found — this installer targets Linux + systemd"
command -v python3 >/dev/null 2>&1 || die "python3 is required"
command -v curl >/dev/null 2>&1 || die "curl is required"
systemctl --user show-environment >/dev/null 2>&1 || die "user systemd is not available (plain container?)"

# ---------------------------------------------------------------- sudo
if ! sudo -n true 2>/dev/null; then
  if [ -n "${SUDO_ASKPASS:-}" ] && sudo -A -v 2>/dev/null; then
    ok "sudo authenticated"
  elif bash -c 'sudo -v </dev/tty' 2>/dev/null; then
    ok "sudo authenticated"
  elif [ ! -t 0 ]; then
    sudo -S -v >/dev/null 2>&1 || die "sudo failed — password came wrong from stdin"
    ok "sudo authenticated (from stdin)"
  else
    die "sudo failed — run me from a real terminal"
  fi
fi

# ---------------------------------------------------------------- helpers
WARP=""
if command -v warp-cli >/dev/null 2>&1; then
  WARP="$(command -v warp-cli)"
elif [ -x /usr/bin/warp-cli ]; then
  WARP=/usr/bin/warp-cli
elif [ -x /usr/local/bin/warp-cli ]; then
  WARP=/usr/local/bin/warp-cli
fi

sw(){  sudo -n "$WARP" --accept-tos "$@" >/dev/null 2>&1 && return 0; sudo -n "$WARP" "$@" >/dev/null 2>&1; }
swo(){ sudo -n "$WARP" --accept-tos "$@" 2>/dev/null && return 0; sudo -n "$WARP" "$@" 2>/dev/null; }

# ---------------------------------------------------------------- opencode CLI
REAL_OC="$(PYTHONPATH="$SRC/src" python3 -c 'import ouc_common; print(ouc_common.find_opencode_cli() or "")' 2>/dev/null)"
if [ -z "$REAL_OC" ] || [ ! -x "$REAL_OC" ]; then
  if command -v opencode >/dev/null 2>&1; then
    cand="$(command -v opencode)"
    if [ "$cand" != "$SHIM" ] && ! grep -qE 'linux_lane|OUC_REAL_BIN|zen-lane' "$cand" 2>/dev/null; then
      REAL_OC="$cand"
    fi
  fi
fi
if [ -z "$REAL_OC" ] || [ ! -x "$REAL_OC" ]; then
  say "opencode CLI not found — installing (official installer)"
  if curl -fsSL https://opencode.ai/install 2>/dev/null | bash >/dev/null 2>&1; then
    REAL_OC="$(PYTHONPATH="$SRC/src" python3 -c 'import ouc_common; print(ouc_common.find_opencode_cli() or "")' 2>/dev/null)"
  fi
  [ -n "$REAL_OC" ] && [ -x "$REAL_OC" ] || die "opencode install failed — see https://opencode.ai/docs"
  ok "opencode installed"
else
  ok "opencode found: $REAL_OC"
fi

# ---------------------------------------------------------------- cloudflare warp
if [ -z "$WARP" ]; then
  say "warp-cli not found — installing cloudflare-warp"
  PKR=""
  command -v apt-get >/dev/null 2>&1 && PKR=apt
  [ -z "$PKR" ] && command -v dnf >/dev/null 2>&1 && PKR=dnf
  [ -z "$PKR" ] && command -v pacman >/dev/null 2>&1 && PKR=pacman
  [ -z "$PKR" ] && command -v zypper >/dev/null 2>&1 && PKR=zypper
  [ -z "$PKR" ] && command -v nix-env >/dev/null 2>&1 && PKR=nix
  case "$PKR" in
    pacman)
      if command -v yay >/dev/null 2>&1; then
        yay -S --needed --noconfirm cloudflare-warp-bin >/dev/null 2>&1 || warn "yay install returned an error"
      elif command -v paru >/dev/null 2>&1; then
        paru -S --needed --noconfirm cloudflare-warp-bin >/dev/null 2>&1 || warn "paru install returned an error"
      else
        command -v git >/dev/null 2>&1 || die "install git/base-devel or an AUR helper, then re-run"
        tmpaur="$(mktemp -d)"
        git clone https://aur.archlinux.org/cloudflare-warp-bin.git "$tmpaur/cloudflare-warp-bin" >/dev/null 2>&1 \
          && (cd "$tmpaur/cloudflare-warp-bin" && makepkg -si --noconfirm) \
          || die "could not build cloudflare-warp-bin — install yay or paru and re-run"
        rm -rf "$tmpaur"
      fi
      ;;
    apt)
      sudo -n apt-get update -qq >/dev/null 2>&1 || true
      sudo -n apt-get install -y -qq curl gpg lsb-release >/dev/null 2>&1 || true
      curl -fsSL https://pkg.cloudflareclient.com/pubkey.gpg \
        | sudo -n gpg --yes --dearmor -o /usr/share/keyrings/cloudflare-warp-archive-keyring.gpg >/dev/null 2>&1
      echo "deb [signed-by=/usr/share/keyrings/cloudflare-warp-archive-keyring.gpg] https://pkg.cloudflareclient.com/ $(lsb_release -cs) main" \
        | sudo -n tee /etc/apt/sources.list.d/cloudflare-client.list >/dev/null
      sudo -n apt-get update -qq >/dev/null 2>&1
      sudo -n apt-get install -y -qq cloudflare-warp >/dev/null 2>&1
      ;;
    dnf)
      sudo -n dnf -y install gpg >/dev/null 2>&1 || true
      REL=$(curl -fsSL https://api.github.com/repos/cloudflare-warp/cloudflare-warp-rpm/releases/latest 2>/dev/null \
        | python3 -c "import json,sys
try:
    a=json.load(sys.stdin)['assets']
    print(next(x['browser_download_url'] for x in a if 'x86_64.rpm' in x['name']))
except Exception:
    print('')" 2>/dev/null)
      if [ -n "$REL" ]; then
        curl -fsSL "$REL" -o /tmp/warp-install.rpm && sudo -n dnf -y install /tmp/warp-install.rpm >/dev/null 2>&1 && rm -f /tmp/warp-install.rpm
      else
        sudo -n dnf -y install cloudflare-warp >/dev/null 2>&1
      fi
      ;;
    zypper)
      sudo -n zypper install -y cloudflare-warp >/dev/null 2>&1
      ;;
    nix)
      nix-env -iA nixpkgs.cloudflare-warp >/dev/null 2>&1 \
        || die "NixOS: add services.cloudflare-warp.enable = true to configuration.nix, or install cloudflare-warp"
      ;;
    *)
      die "no supported package manager found — install Cloudflare WARP from https://pkg.cloudflareclient.com/ then re-run"
      ;;
  esac
  if command -v warp-cli >/dev/null 2>&1; then
    WARP="$(command -v warp-cli)"
  elif [ -x /usr/bin/warp-cli ]; then
    WARP=/usr/bin/warp-cli
  fi
  [ -n "$WARP" ] && [ -x "$WARP" ] || die "warp-cli install failed — see https://pkg.cloudflareclient.com/"
  ok "cloudflare warp installed: $WARP"
else
  ok "warp-cli found: $WARP"
fi

# ---------------------------------------------------------------- stop legacy root keeper if present
if [ -f "/etc/systemd/system/${BRAND}-keeper.service" ]; then
  sudo -n systemctl disable --now "${BRAND}-keeper.service" >/dev/null 2>&1 || true
  sudo -n rm -f "/etc/systemd/system/${BRAND}-keeper.service" "/usr/local/bin/${BRAND}-keeper"
  sudo -n systemctl daemon-reload >/dev/null 2>&1 || true
  ok "removed legacy root keeper service"
fi

# ---------------------------------------------------------------- install source files
mkdir -p "$DEST/src" "$DEST/scripts" "$HOME/.local/bin"
cp -a "$SRC/src/." "$DEST/src/"
cp -a "$SRC/scripts/." "$DEST/scripts/"
chmod +x "$DEST/scripts/"*.sh 2>/dev/null || true
cp -f "$SRC/LICENSE" "$DEST/LICENSE" 2>/dev/null || true
mkdir -p "$DEST/guard" "$DEST/keeper" "$DEST/lane"
cat > "$DEST/lane/egress_mode.json" <<'JSON'
{"mode": "warp", "warp_scope": "isolated", "custom_proxy": "127.0.0.1:10808", "custom_type": "socks5"}
JSON
# Auto-resume is opt-in on Linux; rotation/deep-reset still run automatically.
[ -f "$DEST/lane/auto_resume.flag" ] || printf '0\n' > "$DEST/lane/auto_resume.flag"
ok "files installed in $DEST"

# ---------------------------------------------------------------- sudoers for passwordless warp-cli + daemon start
SUDOERS_NEED="$USER ALL=(root) NOPASSWD: $WARP
$USER ALL=(root) NOPASSWD: /usr/bin/systemctl start warp-svc.service
$USER ALL=(root) NOPASSWD: /usr/bin/systemctl enable warp-svc.service"
SUDOERS_NOW="$(sudo -n cat "$SUDOERS_FILE" 2>/dev/null || true)"
if [ "$SUDOERS_NOW" != "$SUDOERS_NEED" ]; then
  say "sudoers: passwordless warp-cli + warp-svc start for the keeper/guard services"
  printf '%s\n' "$SUDOERS_NEED" | sudo -n tee "$SUDOERS_FILE" >/dev/null
  sudo -n chmod 440 "$SUDOERS_FILE"
  sudo -n visudo -cf "$SUDOERS_FILE" >/dev/null 2>&1 || { sudo -n rm -f "$SUDOERS_FILE"; die "sudoers validation failed"; }
fi
sudo -n "$WARP" --accept-tos status >/dev/null 2>&1 || sudo -n "$WARP" status >/dev/null 2>&1 \
  && ok "passwordless warp-cli works" \
  || die "passwordless warp-cli failed — check $SUDOERS_FILE"
sudo -n /usr/bin/systemctl start warp-svc.service >/dev/null 2>&1 \
  && ok "passwordless warp-svc auto-start works" \
  || warn "could not test passwordless warp-svc start — check $SUDOERS_FILE"

# ---------------------------------------------------------------- warp service + registration + isolated proxy mode
sudo -n systemctl enable --now warp-svc.service >/dev/null 2>&1 \
  || sudo -n systemctl enable --now warp-svc >/dev/null 2>&1 \
  || warn "could not enable warp-svc — check: systemctl status warp-svc"

for i in $(seq 1 15); do
  swo status >/dev/null 2>&1 && break
  sleep 1
done

say "registering warp + isolated proxy mode (SOCKS5 :40000)"
swo registration new >/dev/null 2>&1 || true
# newer clients require MASQUE for proxy mode
sw tunnel protocol set MASQUE >/dev/null 2>&1 || true
sw mode proxy >/dev/null 2>&1 || warn "could not set mode proxy"
sw proxy port 40000 >/dev/null 2>&1 || warn "could not set proxy port 40000"
sw connect >/dev/null 2>&1 || true
CONNECTED=0
for i in $(seq 1 15); do
  sleep 2
  swo status | head -1 | grep -q Connected && { CONNECTED=1; break; }
done
if [ "$CONNECTED" = 1 ]; then
  ok "warp tunnel connected in isolated proxy mode"
else
  warn "warp not connected yet — the keeper service will keep repairing it"
fi

# ---------------------------------------------------------------- systemd user units
mkdir -p "$UNIT_DIR"
cat > "$UNIT_DIR/$KEEPER_UNIT" <<EOF
[Unit]
Description=Opencode Unlimited keeper (WARP health + local egress proxy)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$DEST
Environment=PYTHONPATH=$DEST/src
Environment=PYTHONUNBUFFERED=1
Environment=OUC_WARP_BIN=$WARP
Environment=OUC_REAL_BIN=$REAL_OC
ExecStart=$(command -v python3) -u $DEST/src/warp_keeper.py
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
EOF

cat > "$UNIT_DIR/$GUARD_UNIT" <<EOF
[Unit]
Description=Opencode Unlimited guard (quota-wall watcher + auto rotation/resume)
After=network-online.target $KEEPER_UNIT
Wants=network-online.target $KEEPER_UNIT

[Service]
Type=simple
WorkingDirectory=$DEST
Environment=PYTHONPATH=$DEST/src
Environment=PYTHONUNBUFFERED=1
Environment=OUC_WARP_BIN=$WARP
Environment=OUC_REAL_BIN=$REAL_OC
ExecStart=$(command -v python3) -u $DEST/src/zen_guard.py
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable "$KEEPER_UNIT" "$GUARD_UNIT" >/dev/null 2>&1
systemctl --user restart "$KEEPER_UNIT" "$GUARD_UNIT"
sleep 2
systemctl --user is-active --quiet "$KEEPER_UNIT" && ok "keeper service (user): running" || warn "keeper service not active yet — check: systemctl --user status ${BRAND}-keeper"
systemctl --user is-active --quiet "$GUARD_UNIT" && ok "guard service (user): running" || warn "guard service not active yet — check: systemctl --user status ${BRAND}-guard"

# ---------------------------------------------------------------- lane shim + helpers
cat > "$SHIM" <<EOF
#!/usr/bin/env bash
export OUC_REAL_BIN="$REAL_OC"
exec $(command -v python3) "$DEST/src/linux_lane.py" "\$@"
EOF
chmod +x "$SHIM"
ok "opencode entry → WARP lane proxy (fresh edge + /64 per rotation)"

cat > "$HOME/.local/bin/${BRAND}-hop" <<EOF
#!/usr/bin/env bash
export OUC_WARP_BIN="$WARP"
export OUC_REAL_BIN="$REAL_OC"
export PYTHONPATH="$DEST/src"
exec $(command -v python3) "$DEST/src/zen_hop.py" "\$@"
EOF
chmod +x "$HOME/.local/bin/${BRAND}-hop"

cat > "$HOME/.local/bin/${BRAND}-doctor" <<EOF
#!/usr/bin/env bash
exec bash "$DEST/scripts/doctor.sh" "\$@"
EOF
chmod +x "$HOME/.local/bin/${BRAND}-doctor"

cat > "$HOME/.local/bin/${BRAND}-clear" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="$DEST/src"
exec $(command -v python3) "$DEST/src/opencode_db.py" "\$@"
EOF
chmod +x "$HOME/.local/bin/${BRAND}-clear"
ok "stored free-limit error cleaner → ${BRAND}-clear"

for ULT in one two; do
cat > "$HOME/.local/bin/opencode-ultimate-$ULT" <<EOF
#!/usr/bin/env bash
exec $(command -v python3) "$DEST/scripts/opencode_ultimate.py" $ULT "\$@"
EOF
chmod +x "$HOME/.local/bin/opencode-ultimate-$ULT"
done
ok "ultimate switcher → opencode-ultimate-one / opencode-ultimate-two"

# ---------------------------------------------------------------- wait for service proxy, verify end-to-end
say "waiting for the local egress proxy on 127.0.0.1:41987…"
PROXY_UP=0
for i in $(seq 1 20); do
  if python3 -c "import socket,sys; socket.create_connection(('127.0.0.1',41987),1).close()" 2>/dev/null; then
    PROXY_UP=1; break
  fi
  sleep 1
done
if [ "$PROXY_UP" = 1 ]; then
  ok "local egress proxy listening on 127.0.0.1:41987"
else
  warn "local egress proxy not up yet — check: systemctl --user status ${BRAND}-keeper"
fi

V6="$(timeout 20 curl -s -m 15 -x http://127.0.0.1:41987 https://api6.ipify.org 2>/dev/null)"
case "$V6" in
  2606:*|2a09:*) ok "egress through lane is cloudflare warp IPv6: $(echo "$V6" | cut -d: -f1-4)::/64" ;;
  "") warn "lane egress check returned nothing yet — WARP may still be connecting; run ${BRAND}-doctor shortly" ;;
  *) bad "lane egress returned unexpected address: $V6 — run ${BRAND}-doctor" ;;
esac

case ":$PATH:" in
  *":$HOME/.local/bin:"*) ok "PATH includes ~/.local/bin" ;;
  *) warn "add this to your shell rc and reopen the terminal: export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
esac

echo ""
ok "DONE. Restart any opencode window you already have open, then run: opencode"
say "health check: ${BRAND}-doctor   ·   fresh WARP /64 now: ${BRAND}-hop"
say "logs: $DEST/guard/guard.log  ·  $DEST/keeper/keeper.log"
echo ""
