# Opencode Unlimited v2.4.0 — fork by cluWu

Automatic rate-limit rotator, multi-egress proxy router, and autonomous session auto-resume controller for **OpenCode Desktop** and **OpenCode CLI**. This Windows fork is crafted & built by **cluWu** on top of the original Opencode Unlimited by Avatar ([@ShadowySphinX](https://github.com/ShadowySphinX)). The upstream implementation credit stays with its author — see [Credits](#credits).

[![Project page](https://img.shields.io/badge/GitHub%20Pages-acapyb.github.io%2Fopencode--unlimited-2ea44f?logo=github)](https://acapyb.github.io/opencode-unlimited/)
![Windows](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D4)
![Linux](https://img.shields.io/badge/platform-Linux%20%2F%20VPS-FCC624?logo=linux&logoColor=black)
![License](https://img.shields.io/badge/license-MIT-blue)

---

## Choose how to install

Two options are offered on the [GitHub Pages site](https://acapyb.github.io/opencode-unlimited/) and in this repository:

### Option A — one-click Windows installer (recommended)

Download **`OpencodeUnlimited-Setup.exe`** from the project page
([`docs/assets/OpencodeUnlimited-Setup.exe`](docs/assets/OpencodeUnlimited-Setup.exe))
or from [GitHub Releases](https://github.com/acapyb/opencode-unlimited/releases/latest).

The installer:

- installs the branded Control Center (`OpencodeUnlimited-Multi.exe`) per-user under `%LOCALAPPDATA%\Programs\OpencodeUnlimited` with Desktop and Start Menu shortcuts and a proper uninstaller in **Apps & features**;
- checks your prerequisites and offers to download/install anything missing from the official sources:
  - **Cloudflare WARP** (`warp-cli.exe`, required for WARP modes; the official MSI is installed silently with UAC elevation);
  - **Microsoft Edge WebView2 Runtime** (required to render the UI);
  - **OpenCode Desktop** (official installer, includes `opencode-cli.exe`) and/or the **standalone OpenCode CLI** (`%USERPROFILE%\.opencode\bin\opencode.exe`);
- runs `OpencodeUnlimited-Multi.exe --install` after copying files, which deploys the self-contained shims, prepends the shim directory to your user `PATH`, registers the **WARP Keeper** and **Zen Guard** logon tasks, wires OpenCode's background service to `127.0.0.1:41987`, and starts/repairs the selected egress lane;
- launches the Control Center when finished. **No manual Cloudflare WARP GUI login/click is required** — the app auto-connects and auto-repairs WARP in the background;
- uninstalling from **Apps & features** runs `--uninstall` first, removing tasks, shims, `PATH` entry, Desktop service proxy overrides, optional firewall rule, and app state.

> Windows may show a SmartScreen prompt because the fork build is unsigned: choose **More info → Run anyway**.

### Option B — build it yourself from source

Requirements: Windows 10/11 x64, Python 3.10+ (3.12 tested), internet access to download build dependencies, and optionally [Inno Setup 7](https://jrsoftware.org/isdl.php) to build the installer.

```powershell
git clone https://github.com/acapyb/opencode-unlimited.git
cd opencode-unlimited
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File .\build_multi_exe.ps1
```

The build script produces `OpencodeUnlimited-Multi.exe` in the repository root. To also build the installer:

```powershell
powershell -ExecutionPolicy Bypass -File .\installer\build_installer.ps1
```

`build_installer.ps1` locates `ISCC.exe` (Inno Setup 7) via `-ISCC` / `ISCC_PATH`, common install folders, or downloads the official Inno Setup installer into a temp folder. The result is `dist\OpencodeUnlimited-Setup.exe`. See [Building the installer](#building-the-installer).

---

## What it does

OpenCode enforces free-tier message limits against your inbound public IP (`/64` prefix on IPv6, `/32` on IPv4) and Cloudflare edge affinity. Opencode Unlimited:

- watches `opencode.log` in real time (**Zen Guard**),
- catches quota / rate-limit errors the moment they appear,
- cycles your network identity (fresh WARP IPv6 `/64`, Tor circuit, clean endpoint, or proxy-pool node),
- **automatically sends "continue"** to your running session so generation resumes without you being at the keyboard,
- **fails closed** if the tunnel drops, so your real IP never leaks.

### What this fork adds

| Feature | Description |
|---|---|
| **No Cloudflare GUI needed** | WARP is registered/connected/repaired in the background through `warp-cli.exe` by the keeper and the app's startup self-heal. You never need to open the Cloudflare WARP window. |
| **App-Only (isolated) works out of the box** | Fresh installs default to `warp_scope=isolated`: the app configures WARP in proxy mode on `127.0.0.1:40000`, wires OpenCode to the local Zen proxy on `127.0.0.1:41987`, and leaves games/browsers on your normal connection. Existing saved scope (including Full TUN) is preserved unless you change it in the UI. |
| **Tor Network end-to-end** | Portable Tor Expert Bundle download and start/bootstrap, SOCKS5 lane routing, `SIGNAL NEWNYM` circuit rotation, live exit-IP probe and status, keeper health checks, and `doctor` support. Tor exit probes always use `socks5h://` through the Tor SOCKS proxy and never fall back to a direct probe. |
| **Mode-aware backend & UI** | Switching between WARP, Tor, Custom Proxy, and Clean Endpoint is reflected everywhere. Tor/Custom modes skip WARP edge-pool lookups and direct egress probes; provider/quota reporting follows the active egress lane. |
| **Redesigned Control Center** | Cleaner dashboard, clearer egress-mode cards, live Tor/WARP/egress status, improved log viewer and diagnostics — visibly branded **made by cluWu**. |
| **One-click installer + GitHub Pages** | Inno Setup installer (`OpencodeUnlimited-Setup.exe`) and a static project page in `docs/` with both installer-download and build-from-source options. |

---

## Quick start (installed app)

1. Run the installer (or the prebuilt `OpencodeUnlimited-Multi.exe`).
2. If SmartScreen appears, choose **More info → Run anyway**.
3. The Control Center opens. On first launch, use **Install / Repair System** if you didn't use the installer; defaults enable **WARP Keeper**, **Zen Guard**, **Desktop App Proxy**, **Auto-Resume on Bypass**, and **Strict fail-closed mode** as shown in the UI.
4. Pick an egress mode:
   - **WARP (IPv6)** — default; choose **App Only (Isolated)** or **Full System TUN**. WARP is connected automatically.
   - **Tor Network** — click **Start Tor** / **Rotate Circuit**; no WARP required.
   - **Custom Proxy** — enter a SOCKS5/HTTP proxy (or comma/newline-separated pool) and apply.
   - **Clean Endpoint** — ping-test and lock a WireGuard endpoint.
5. Launch OpenCode Desktop or CLI from the Control Center (or run `opencode` in a new terminal).
6. Use OpenCode normally. On a limit hit, the app rotates your identity and auto-resumes the session.

### Daily use

- **Desktop app** — click **Launch OpenCode Desktop**. Existing chats and projects are untouched.
- **CLI** — click **Launch OpenCode CLI**, or run `opencode` in any terminal.
- **Need a new identity now?** Use **Rotate /64 Now (Hop)**, **Rotate Tor Circuit**, **Re-roll**, or **Fix WARP (Reset Keys)**.

### Command-line modes

```powershell
.\OpencodeUnlimited-Multi.exe --install      # deploy shims/PATH/tasks/service and start active lane
.\OpencodeUnlimited-Multi.exe --uninstall    # remove tasks, shims, PATH entry, proxy wiring and state
.\OpencodeUnlimited-Multi.exe --doctor       # diagnostics
.\OpencodeUnlimited-Multi.exe --hop          # rotate WARP /64 now
.\OpencodeUnlimited-Multi.exe --lane --help  # Zen Lane TUI wrapper
```

---

## Egress modes

| Mode | Public identifier | Reset mechanism | Duration |
|---|---|---|---|
| **WARP (isolated)** | Cloudflare IPv6 `/64` | New SOCKS5 client on `127.0.0.1:40000`; fresh `/64` | ~10–12 s |
| **WARP (Full TUN)** | Cloudflare IPv6 `/64` | Re-register client on virtual adapter | ~10–12 s |
| **Clean endpoint** | Clean WireGuard IP + `/64` | Bind to an unblocked WireGuard node | ~10–12 s |
| **Tor network** | Tor exit IPv4 | `SIGNAL NEWNYM` → fresh 3-hop circuit | < 1 s |
| **Custom proxy pool** | Proxy server public IP | Advance to next node round-robin | Instant |

Routing overview:

```
[ OpenCode Desktop / CLI ]
            │  HTTP / HTTPS via service.json
            ▼
[ 127.0.0.1:41987 (Zen Proxy) ]
            │
   ├── WARP isolated  → 127.0.0.1:40000 SOCKS5 → CF edge
   ├── WARP full TUN  → Wintun adapter → system-wide VPN
   ├── Tor            → 127.0.0.1:9050 (or 9150) → fresh circuit
   ├── Proxy pool     → node #1 → node #2 → ...
   └── Clean endpoint → WireGuard IP:2408 → unblocked edge
```

---

## Restricted networks (Russia, Iran, China, etc.)

If your ISP blocks Cloudflare WARP UDP traffic:

1. **Clean endpoints** — open the **Clean Endpoint** tab, click **Ping Test**, pick the lowest-latency node, then **Apply Endpoint**.
2. **Tor** — open the **Tor Network** tab and click **Start Tor** (or use the toggle). No WARP required.
3. **Custom proxy** — open the **Custom Proxy** tab, paste your Clash/V2Ray/Xray/sing-box address (`127.0.0.1:7890`, etc.), choose SOCKS5 or HTTP, then **Apply & Route**. Paste multiple proxies (comma, semicolon, or newline separated) to enable round-robin cycling.

---

## Requirements

- **Windows 10/11 64-bit** for the GUI/installer, **or** a supported Linux distro for the legacy shell tooling/VPS use
- **OpenCode Desktop and/or CLI** — [opencode.ai](https://opencode.ai) (the installer can install either)
- **Cloudflare WARP** — [1.1.1.1](https://one.one.one.one/) (needed for WARP modes only; the installer can install it)
- **Microsoft Edge WebView2 Runtime** — [download](https://go.microsoft.com/fwlink/p/?LinkId=2124703) (preinstalled on most Windows 10/11; required for the Control Center UI; the installer can install it)

**Python is not required on Windows for the prebuilt executable or installer.** Python 3.10+ is only needed to build from source.

---

## Operations & recovery

- **Keeper / Guard logs:** `%LOCALAPPDATA%\opencode-unlimited\logs\keeper.log`, `guard.log`, `tor.log`, `tor-manager.log`, `install.log` (installer CLI output).
- **Shims & scripts:** `%LOCALAPPDATA%\opencode-unlimited\bin` and `scripts`; the frozen executable re-enters itself for wrappers/workers, so it never depends on a system Python.
- **OpenCode service config:** `%USERPROFILE%\.config\opencode\service.json` is wired to `http://127.0.0.1:41987` when Desktop App Proxy / install runs.
- **Uninstall:** Windows **Settings → Apps → Opencode Unlimited → Uninstall** (runs `--uninstall`), or run `.\OpencodeUnlimited-Multi.exe --uninstall` manually.

### Troubleshooting

**`CF_HAPPY_EYEBALLS_MITM_FAILURE` / WARP blocked** — stale WARP keys or protocol mismatch. The app self-heals on launch and the keeper retries in the background; you can also click **Fix WARP (Reset Keys)**.

**`ECONNREFUSED: Unable to connect`** — OpenCode is pointed at `127.0.0.1:41987` while the Control Center/keeper is not running. Start `OpencodeUnlimited-Multi.exe` or click **Install / Repair System**.

**`opencode-cli.exe not found`** — install OpenCode Desktop or CLI, then click **Install / Repair System**. The app checks `%LOCALAPPDATA%\Programs\ai.opencode.desktop\opencode-cli.exe`, `%USERPROFILE%\.opencode\bin\opencode.exe`, npm/bun installs, and `PATH`.

**Game latency / Discord voice drops during rotation** — WARP is in Full System TUN mode. Switch to **App Only (Isolated)** in the WARP tab.

**WARP stuck on "VERIFYING IPv6"** — sync your clock: Settings → Time & Language → Date & Time → **Sync now**.

**Blank or black window on launch** — install the [WebView2 Runtime](https://go.microsoft.com/fwlink/p/?LinkId=2124703) and reopen.

**Tor won't start in a restricted network** — Tor needs outbound access to the Tor directory authorities/relays, or configure bridges/pluggable transports in a custom `torrc`; check `tor.log` and `tor-manager.log`. Exit-IP probing only uses the Tor SOCKS5 proxy, so a failed probe means the Tor lane itself is not usable.

**Diagnostics**

```powershell
.\OpencodeUnlimited-Multi.exe --doctor
```

---

## Linux / VPS setup (legacy shell scripts)

The original shell scripts remain in `scripts/` and can be installed with:

```bash
bash install.sh
```

- Supports Debian, Ubuntu, Fedora, Arch Linux, NixOS, and openSUSE.
- Configures systemd units `opencode-unlimited-keeper` and `opencode-unlimited-guard`.
- Whitelists SSH and uses isolated proxy mode, so you never get locked out.

Uninstall with `bash uninstall.sh`.

---

## Building from source

```powershell
git clone https://github.com/acapyb/opencode-unlimited.git
cd opencode-unlimited
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File .\build_multi_exe.ps1
```

`build_multi_exe.ps1` builds `OpencodeUnlimited-Multi.exe` in the repo root with PyInstaller (`--onefile --windowed`), embedding the UI (`src/ui/index.html`), icon (`src/assets/avatar.ico`), and all Python worker modules. Source lives in `src/`:

- `avatar_ui.py` — Control Center backend and `--install` / `--uninstall` / `--worker` / `--lane` / `--hop` / `--doctor` CLI modes
- `ouc_common.py`, `proxy_chain.py`, `zen_proxy.py` — shared config, egress modes, local Zen proxy
- `warp_keeper.py`, `tor_manager.py`, `clean_endpoint.py`, `doctor.py`, `zen_hop.py`, `zen_lane.py`, `zen_guard.py`, `auto_resume.py`, `ouc_firewall.py`
- `ui/index.html` — the Control Center UI (branded **made by cluWu**)

### Building the installer

```powershell
powershell -ExecutionPolicy Bypass -File .\installer\build_installer.ps1
```

The script uses Inno Setup 7 (`ISCC.exe`) to compile `installer\OpencodeUnlimited-Setup.iss` into `dist\OpencodeUnlimited-Setup.exe`. Pass `-ISCC "C:\path\to\ISCC.exe"` or set `ISCC_PATH` if Inno Setup is installed in a non-standard location. The app must be built first (`dist\OpencodeUnlimited-Multi.exe` or repo-root `OpencodeUnlimited-Multi.exe`; the build script copies it to `installer\payload\`).

What the installer does:

- **Install location:** `%LOCALAPPDATA%\Programs\OpencodeUnlimited` (per-user app files, shortcuts, uninstaller).
- **Prerequisites page:** detects Cloudflare WARP, WebView2 Runtime, OpenCode Desktop (including `opencode-cli.exe`), and OpenCode CLI (`%USERPROFILE%\.opencode\bin\opencode.exe`), and lets you choose which missing ones to download from official URLs during setup.
- **Silent prerequisite installs:** WARP MSI via elevated `msiexec /qn` (triggers UAC only for that step), WebView2 Evergreen bootstrapper `/silent /install`, OpenCode Desktop installer `--silent`, and the OpenCode CLI zip extracted to `%USERPROFILE%\.opencode\bin`.
- **Post-install:** runs `OpencodeUnlimited-Multi.exe --install` (deploys shims, PATH, logon tasks, service proxy wiring, and starts the selected WARP/Tor/Custom lane) and then launches the Control Center.
- **Uninstall:** `[UninstallRun]` runs `OpencodeUnlimited-Multi.exe --uninstall` before deleting app files.

---

## GitHub Pages

The static project page lives in `docs/`:

- `docs/index.html`, `docs/styles.css` — landing page with both options (installer download or build from source)
- `docs/assets/OpencodeUnlimited-Setup.exe` — built installer offered directly by the page
- `docs/assets/ui-preview.png`, `docs/assets/avatar.ico` — preview and icon
- `docs/.nojekyll` — serve files as-is

`.github/workflows/pages.yml` publishes `docs/` to GitHub Pages on every push to `main` (or manual run). To enable it for the repository: **Settings → Pages → Build and deployment → Source: GitHub Actions**, then run the workflow (or push to `main`). The page will be available at `https://acapyb.github.io/opencode-unlimited/`.

`.github/workflows/release.yml` builds `OpencodeUnlimited-Multi.exe` and `OpencodeUnlimited-Setup.exe` on a version tag (`v*`) or manual dispatch and attaches them to a GitHub Release; the page's installer button can also point at the latest release asset.

---

## Disclaimer

This project is provided for educational and local-development purposes only. It modifies network routing and system firewall/task configuration on your own machine. Use it at your own risk and in line with the terms of service of any service you connect to. The authors accept no liability for account actions, data loss, or system changes resulting from its use.

---

## Credits

This fork is **crafted & built by [cluWu](https://github.com/acapyb)** on top of the original **Opencode Unlimited** work by **[@ShadowySphinX](https://github.com/ShadowySphinX)** — [ShadowySphinX/Opencode-Unlimited-Limit-Bypass](https://github.com/ShadowySphinX/Opencode-Unlimited-Limit-Bypass-).

All credit for the original implementation goes to the upstream author. This repository is an unofficial fork and does not claim authorship of the original work. The upstream MIT copyright notice is retained in [LICENSE](LICENSE) together with the fork modification notice. Please keep the original credits intact when redistributing.

## License

MIT License. See [LICENSE](LICENSE) for details.
