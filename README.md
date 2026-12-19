# Opencode Unlimited v2.4.0 - Windows fork by cluWu

Automatic rate-limit rotator, multi-egress proxy router, and autonomous session auto-resume controller for **OpenCode Desktop** and **OpenCode CLI**.

This Windows fork is maintained and built by **cluWu** on top of the original Opencode Unlimited by Avatar ([@ShadowySphinX](https://github.com/ShadowySphinX)). Upstream credit is retained in [Credits](#credits) and [LICENSE](LICENSE).

> **New in this fork:** the app now installs the official **Cloudflare WARP** client automatically. You no longer need to download or configure WARP manually before launching Opencode Unlimited in WARP mode.

---

## Quick start (prebuilt executable)

1. Get this repository (clone it, or download the ZIP from GitHub while signed in to an account with access).
2. Open `OpencodeUnlimited-Multi.exe` in the repository root.
3. If Windows SmartScreen appears (the build is unsigned), choose **More info -> Run anyway**.
4. On first launch in WARP mode, the app downloads and installs the official Cloudflare WARP client automatically. Approve the Windows **UAC** prompt once.
5. The Control Center opens, configures WARP in **App Only (Isolated)** mode by default, and starts the local proxy for OpenCode.

OpenCode itself is still required for the integration to be useful: install [OpenCode Desktop or the OpenCode CLI](https://opencode.ai). The prebuilt installer can also install OpenCode Desktop for you.

**Requirements to run the prebuilt app**

- Windows 10/11 x64
- [Microsoft Edge WebView2 Runtime](https://go.microsoft.com/fwlink/p/?LinkId=2124703) (already present on most Windows 10/11 PCs; the installer can install it)
- OpenCode Desktop and/or OpenCode CLI
- Internet access on first launch (to download Cloudflare WARP if it is missing)
- Cloudflare WARP is **not** a manual prerequisite for WARP modes; the app handles it automatically. Tor and Custom Proxy modes do not need WARP at all.

### Prebuilt installer

If `dist\OpencodeUnlimited-Setup.exe` is present (or you build it yourself), run it instead of the raw executable. The installer:

- installs the app per-user under `%LOCALAPPDATA%\Programs\OpencodeUnlimited`;
- detects Cloudflare WARP, WebView2 Runtime, OpenCode Desktop, and OpenCode CLI, and by default downloads/installs missing WARP, WebView2, and OpenCode Desktop from their official sources;
- runs `OpencodeUnlimited-Multi.exe --install` after copying files;
- adds Start Menu/Desktop shortcuts and an uninstaller under **Settings -> Apps**.

---

## Automatic Cloudflare WARP installation

When WARP is the active egress lane (WARP or Clean Endpoint mode) and `warp-cli.exe` is missing, the app automatically:

1. Downloads the official Cloudflare WARP MSI from `https://downloads.cloudflareclient.com/v1/download/windows/ga` (using `curl.exe` with a Python fallback, bypassing the local proxy).
2. Validates the downloaded MSI and installs it silently with `msiexec /i ... /qn /norestart`. Windows shows a single **UAC** prompt because WARP is a system component.
3. Waits for `warp-cli.exe`, starts the `CloudflareWARP` service, then configures registration, protocol, mode, and port automatically.

Automatic installation is triggered from:

- Control Center startup (including first launch of the portable `.exe`),
- the background keeper on startup and periodically if WARP is later removed,
- the **Connect** and **Install / Repair System** actions (these bypass any retry cooldown).

If a download fails or UAC is declined, the app backs off for 15 minutes, doubling up to 6 hours, so it does not loop UAC prompts. Clicking **Connect** or **Install / Repair System** retries immediately. Details are written to `%LOCALAPPDATA%\opencode-unlimited\logs\warp-install.log`.

Tor mode and Custom Proxy mode never require or touch WARP.

---

## Build from source (Windows)

**Requirements:** Windows 10/11 x64, Python 3.10+ (Python 3.12 x64 recommended and tested), Git, and internet access to download build dependencies.

```powershell
git clone https://github.com/<OWNER>/<REPO>.git
cd <REPO>
powershell -ExecutionPolicy Bypass -File .\build_multi_exe.ps1
```

`build_multi_exe.ps1` is self-contained for a fresh clone:

- creates `.venv` if needed (prefers Python 3.12 via the Python launcher, or set `OUC_PYTHON` to a Python 3.10+ executable),
- installs/updates `requirements.txt`,
- runs PyInstaller (`--onefile --windowed`) with the bundled UI, icon, worker scripts, and WebView2 dependencies,
- writes `OpencodeUnlimited-Multi.exe` to the repository root,
- copies the new executable to `installer\payload\OpencodeUnlimited-Multi.exe` for the installer build.

Useful options:

```powershell
# Force reinstall of Python dependencies
powershell -ExecutionPolicy Bypass -File .\build_multi_exe.ps1 -ReinstallDeps

# Build to a different folder without touching the root exe / installer payload
powershell -ExecutionPolicy Bypass -File .\build_multi_exe.ps1 -OutputDir C:\temp\ouc-build
```

### Build the Windows installer

Build the app first, then:

```powershell
powershell -ExecutionPolicy Bypass -File .\installer\build_installer.ps1
```

The script requires Inno Setup 7 and finds `ISCC.exe` automatically in common install folders, `PATH`, and the registry. If it is missing, the script downloads and installs the official Inno Setup 7 per-user installer silently (no UAC), with `winget` as a fallback. Pass `-ISCC "C:\path\to\ISCC.exe"` or set `ISCC_PATH` to override. Output: `dist\OpencodeUnlimited-Setup.exe`.

### Build in GitHub Actions

A ready-to-use workflow template is included at `docs/github-actions-build.yml`. Copy it to `.github/workflows/build.yml` in a fork to build `OpencodeUnlimited-Multi.exe` on `windows-latest` for pushes, pull requests, and manual runs. Download the built executable from the workflow run's **Artifacts**.

### Run the built executable

```powershell
# Open the Control Center (auto-installs WARP if missing)
.\OpencodeUnlimited-Multi.exe

# CLI modes (a console is attached for output)
.\OpencodeUnlimited-Multi.exe --install      # deploy shims, PATH, tasks, service proxy, active lane
.\OpencodeUnlimited-Multi.exe --doctor       # health check
.\OpencodeUnlimited-Multi.exe --hop          # rotate WARP /64 now
.\OpencodeUnlimited-Multi.exe --uninstall    # remove tasks, shims, PATH entry, proxy wiring, state
.\OpencodeUnlimited-Multi.exe --lane --help  # Zen Lane TUI wrapper
```

Do not run `--install` or `--uninstall` while you are relying on an existing running OpenCode session through the app; both reconfigure or remove the local proxy wiring.

---

## What it does

OpenCode applies free-tier limits against your outbound IP identity and Cloudflare edge affinity. Opencode Unlimited:

- watches `opencode.log` in real time (**Zen Guard**),
- catches quota/rate-limit errors as they appear,
- cycles the network identity (new WARP IPv6 `/64` registration, fresh Tor circuit, next custom proxy node, or clean WireGuard endpoint),
- automatically sends **"continue"** to the running session so generation resumes while you are away,
- runs in **fail-closed strict mode** so traffic does not leak around an unavailable tunnel.

### Egress modes

| Mode | Public identity | Reset mechanism | Typical time |
|---|---|---|---|
| WARP - App Only (Isolated) | Cloudflare IPv6 `/64` | New SOCKS5 connection to `127.0.0.1:40000` + fresh `/64` | ~10-12 s |
| WARP - Full System TUN | Cloudflare IPv6 `/64` | Re-register on the WARP adapter | ~10-12 s |
| Clean endpoint | WireGuard IP + `/64` | Bind to the selected unblocked WireGuard node | ~10-12 s |
| Tor network | Tor exit IPv4 | `SIGNAL NEWNYM` + fresh 3-hop circuit | < 1 s |
| Custom proxy pool | Proxy public IP | Round-robin to the next proxy node | Instant |

### Routing overview

App Only (Isolated) uses WARP's local SOCKS5 proxy (`127.0.0.1:40000` in WARP proxy mode with MASQUE). It does not install WARP TUN default routes, so games and other apps keep using the normal network path.

```text
[ OpenCode Desktop / CLI ]
            |
            | HTTP / HTTPS via service.json
            v
[ 127.0.0.1:41987 (Zen Proxy) ]
            |
            +-- WARP isolated  -> 127.0.0.1:40000 SOCKS5 -> Cloudflare edge
            +-- WARP full TUN  -> Wintun adapter (system-wide)
            +-- Tor            -> 127.0.0.1:9050 (or 9150) -> fresh circuit
            +-- Proxy pool     -> node #1 -> node #2 -> ...
            +-- Clean endpoint -> WireGuard IP:2408 -> unblocked edge
```

### First-run checklist

1. Launch the Control Center (or installer).
2. Approve the UAC prompt if WARP needs to be installed automatically.
3. Install OpenCode Desktop/CLI if you have not already.
4. Click **Install / Repair System** once. Defaults enable **WARP Keeper**, **Zen Guard**, **Desktop App Proxy**, **Auto-Resume on Bypass**, and **Strict fail-closed mode**.
5. Pick the egress mode:
   - **WARP (IPv6)** - default; choose **App Only (Isolated)** (recommended) or **Full System TUN**.
   - **Tor Network** - click **Start Tor** / **Rotate Circuit**; no WARP needed.
   - **Custom Proxy** - paste one or more SOCKS5/HTTP proxies (comma, semicolon, or newline separated) and apply.
   - **Clean Endpoint** - run **Ping Test**, choose a node, then **Apply Endpoint**.
6. Use OpenCode normally. On a limit hit, the app rotates identity and auto-resumes the session.

---

## Operations and troubleshooting

- **Logs:** `%LOCALAPPDATA%\opencode-unlimited\logs\` (keeper, guard, Tor, install) and `%LOCALAPPDATA%\opencode-unlimited\keeper\keeper.log`, `guard\guard.log`. WARP auto-install logs to `logs\warp-install.log`.
- **Shims:** `%LOCALAPPDATA%\opencode-unlimited\bin`; deployed worker copies live in `%LOCALAPPDATA%\opencode-unlimited\scripts`.
- **OpenCode service config:** `%USERPROFILE%\.config\opencode\service.json` is pointed at `http://127.0.0.1:41987`.
- **Uninstall:** Windows **Settings -> Apps -> Opencode Unlimited -> Uninstall**, or `.\OpencodeUnlimited-Multi.exe --uninstall`.
- **Diagnostics:** `.\OpencodeUnlimited-Multi.exe --doctor`.

Common issues:

- **`CF_HAPPY_EYEBALLS_MITM_FAILURE` / WARP blocked** - stale WARP keys or blocked protocol. The app self-heals in the background; click **Fix WARP (Reset Keys)** if needed.
- **`ECONNREFUSED: Unable to connect`** - OpenCode is pointed at `127.0.0.1:41987`, but the keeper/Control Center is not running. Start `OpencodeUnlimited-Multi.exe` or click **Install / Repair System**.
- **`opencode-cli.exe not found`** - install OpenCode Desktop or CLI, then click **Install / Repair System**.
- **WARP auto-install did not finish** - check `logs\warp-install.log`; approve the UAC prompt, verify internet access, then click **Connect** or **Install / Repair System** to retry immediately.
- **Game latency / voice drops during rotation** - WARP is in Full System TUN mode. Switch to **App Only (Isolated)**.
- **WARP stuck on "VERIFYING IPv6"** - sync Windows clock: **Settings -> Time & Language -> Date & Time -> Sync now**.
- **Blank/black window** - install the [WebView2 Runtime](https://go.microsoft.com/fwlink/p/?LinkId=2124703) and reopen.
- **Tor will not start in a restricted network** - Tor needs outbound access to directory authorities/relays, or configure bridges in a custom `torrc`; see `tor.log` and `tor-manager.log`.

---

## Linux / VPS setup (legacy shell tooling)

The upstream shell scripts remain in `scripts/` and can be installed with:

```bash
bash install.sh
```

They support Debian, Ubuntu, Fedora, Arch Linux, NixOS, and openSUSE, configure systemd units `opencode-unlimited-keeper` and `opencode-unlimited-guard`, and whitelist SSH with isolated proxy mode. The Windows auto-install feature applies to the Windows executable/installer.

---

## Project layout

```text
OpencodeUnlimited-Multi.exe       prebuilt Windows GUI/CLI executable
build_multi_exe.ps1               one-command app build (creates .venv, installs deps, builds exe)
installer/
  OpencodeUnlimited-Setup.iss     Inno Setup installer script
  build_installer.ps1             locates/installs Inno Setup and builds dist\OpencodeUnlimited-Setup.exe
  payload/OpencodeUnlimited-Multi.exe
src/
  avatar_ui.py                    Control Center backend + CLI modes
  warp_installer.py               automatic official Cloudflare WARP download/install
  ouc_common.py                   shared config, WARP controls, paths
  warp_keeper.py                  background WARP/Tor lane keeper
  zen_guard.py                    log watcher and auto-rotation/auto-resume
  zen_proxy.py / proxy_chain.py   local Zen proxy and egress modes
  tor_manager.py / clean_endpoint.py / auto_resume.py / doctor.py / ...
  ui/index.html                   embedded Control Center UI
  assets/avatar.ico               application icon
install.ps1 / install.bat         legacy/manual Windows installer scripts
install.sh / uninstall.sh         Linux/VPS scripts
.github/workflows/build.yml       GitHub Actions Windows build
```

`docs\` and GitHub Pages are not part of this private repository; use the built executable, installer, or Actions artifact.

---

## Credits and license

This fork is crafted and maintained by **cluWu** on top of **Opencode Unlimited** by **[@ShadowySphinX](https://github.com/ShadowySphinX)**. Original implementation credit belongs to the upstream author. See [LICENSE](LICENSE) for the MIT license and fork modification notice.

## Disclaimer

This project is provided for educational and local-development purposes only. It changes network routing and system task/firewall configuration on your own machine. Use it at your own risk and in line with the terms of service of any service you connect to. The authors accept no liability for account actions, data loss, or system changes resulting from its use.
