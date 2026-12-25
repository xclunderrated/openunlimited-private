# Opencode Unlimited v2.5.0

Keeps your OpenCode sessions going when you hit rate limits. When a quota wall appears, it rotates to a fresh WARP `/64` and sends **"continue"** so your session picks back up — with a 10-second auto-resume default on Linux and Windows.

Only OpenCode uses the WARP connection in **App Only (Isolated)** mode, so games and everything else keep using your normal internet. (Full System TUN mode is available if you need all traffic routed.)

**Choose your platform:**

- [**Windows**](#windows) — download the installer or portable exe below.
- [**Linux**](#linux) — clone the public repo and run `bash install.sh`.

Public repository: <https://github.com/xclunderrated/openunlimited-private> · [Latest release](https://github.com/xclunderrated/openunlimited-private/releases/latest)

---

## Windows

**Recommended — download the online installer:**

[**OpencodeUnlimited-Setup.exe v2.5.0**](https://github.com/xclunderrated/openunlimited-private/releases/latest/download/OpencodeUnlimited-Setup.exe)

**Portable app:**

[**OpencodeUnlimited-Multi.exe v2.5.0**](https://github.com/xclunderrated/openunlimited-private/releases/latest/download/OpencodeUnlimited-Multi.exe)

1. Download and run `OpencodeUnlimited-Setup.exe`. If Opencode Unlimited is already installed, run it again: the installer updates it in place, keeping your settings and sessions.
2. If Windows SmartScreen appears (the app is unsigned), click **More info -> Run anyway**.
3. Follow the installer. It downloads and installs any missing requirements automatically (unless you pass `/SKIPPREREQS=1` for an offline/self-managed setup):
   - Cloudflare WARP
   - Microsoft Edge WebView2
   - OpenCode Desktop
   - OpenCode CLI
4. Approve the **UAC** prompt if Windows asks. Cloudflare WARP needs it.
5. Open **Opencode Unlimited** from the Start Menu or Desktop.

After setup, **OpenCode Unlimited** appears only in OpenCode's **right sidebar** — no panel is added below the chat. The usage display and `/unlimited-usage` command are read-only. The bundled plugin is deployed and configured automatically by the installer and by **Install / Repair System**:

- Plugin files live under `%LOCALAPPDATA%\opencode-unlimited\plugin`.
- The installer and **Install / Repair System** add that path to OpenCode's `plugins` array (`opencode.jsonc` / `opencode.json`), preserving existing entries and writing a `.bak` backup first.
- `auto_resume.flag` is created as `1` if missing. Auto-resume fires **10 seconds** after a free-limit rotation (disable with `echo 0 > %LOCALAPPDATA%\opencode-unlimited\lane\auto_resume.flag`).
- Uninstall removes only the owned plugin path/configuration entry; existing OpenCode config and other plugins are left untouched.

### After installing

1. Open **Opencode Unlimited**.
2. Click **Install / Repair System** once.
3. Keep the mode on **WARP -> App Only (Isolated)** (recommended).
4. Open **OpenCode** and use it normally. If you hit a limit, the app rotates and resumes your session automatically.

**Good to know**

- **Fresh-only `/64` rotation:** every WARP re-registration path rejects previously used `/64` prefixes, records used prefixes in the permanent blacklist, and never reuses them. **Deep Reset** rotates to a fresh edge route while **preserving the used `/64` blacklist** and history; there is no destructive "Clear Blacklist" action.
- **App Only (Isolated)** does not change your system-wide internet route, so games and other apps should not lag.
- **Full System TUN** routes all PC traffic through WARP. Use it only if you need it.
- On first run, approve the UAC prompt if WARP needs to be installed or repaired.
- **Ctrl+E** restarts the pressing OpenCode window through the lane: the plugin writes a restart marker and spawns the hop helper (`opencode-unlimited-hop.cmd`). The Windows lane shim waits for fresh WARP egress and relaunches the same session (`--session <id>` or `--continue`). Other OpenCode windows are left open on Windows (there is no POSIX process-kill sweep).
- Stored free-limit errors can be cleaned manually with `%LOCALAPPDATA%\opencode-unlimited\bin\opencode-unlimited-clear.cmd` (or `OpencodeUnlimited-Multi.exe --clear`; supports `--dry-run --json`).
- To uninstall: **Windows Settings -> Apps -> Opencode Unlimited -> Uninstall**.
- Blank/black window? Run the installer again so WebView2 gets installed, then reopen the app.
- Game ping changed? Switch the mode back to **App Only (Isolated)**.

### Build it yourself (optional)

Needs Windows 10/11 x64, Python 3.10+ (3.12 recommended), Node.js/npm, and internet access. There is one build script: `build.ps1`. It installs the plugin's runtime dependencies (`npm ci --omit=dev` in `plugin\`) and bundles the plugin into the executable.

```powershell
# Build the portable app (OpencodeUnlimited-Multi.exe)
powershell -ExecutionPolicy Bypass -File .\build.ps1

# Build the online installer (downloads missing pieces during setup)
powershell -ExecutionPolicy Bypass -File .\build.ps1 -Installer
```

- Installer output: `dist\OpencodeUnlimited-Setup.exe`
- Already built the app and only changed installer files? Add `-InstallerOnly` to skip rebuilding the app.
- Repository `plugin\` holds the bundled plugin source/tests without `node_modules`; run `npm test` and `npm run typecheck` inside `plugin\` after installing dev dependencies (`npm ci`).

---

## Linux

Download the source tarball asset or clone the public repo:

- [**opencode-unlimited-linux.tar.gz v2.5.0**](https://github.com/xclunderrated/openunlimited-private/releases/latest/download/opencode-unlimited-linux.tar.gz) (extract and run `bash install.sh`)
- Or clone directly:

```bash
git clone https://github.com/xclunderrated/openunlimited-private
cd openunlimited-private
bash install.sh
```

Then **restart any opencode window that was already open** and keep using `opencode` normally.

The Linux install runs the same WARP App Only (Isolated) behavior through user systemd services — no root keeper daemon needed. The bundled right-sidebar-only plugin is available from the repo's `plugin/` directory and can be referenced manually in `~/.config/opencode/opencode.jsonc` (`"plugins": ["/path/to/openunlimited-private/plugin"]`).

What `install.sh` sets up:

- **Cloudflare WARP** in isolated proxy mode (MASQUE, SOCKS5 on `127.0.0.1:40000`), with passwordless `warp-cli` for the user services via `/etc/sudoers.d/opencode-unlimited`.
- **`opencode-unlimited-keeper`** (user service): keeps WARP healthy and serves the local lane proxy on `127.0.0.1:41987`, pinning `opencode.ai` to a rotating Cloudflare edge.
- **`opencode-unlimited-guard`** (user service): watches the OpenCode log for quota walls (including "You've used today's free messages."), rotates the WARP identity to a fresh `/64` (rejecting used prefixes; history/blacklist is preserved permanently), rerolls the edge, clears stale `provider.free-limit` error records from `opencode.db`, and deep-resets caches. Auto-resume is **enabled by default** on Linux: **10 seconds** after a free-limit rotation it sends `continue` to the session that hit the limit and resumes any paused `/goal` interrupted by the failure or a server restart (disable with `echo 0 > ~/.local/share/opencode-unlimited/lane/auto_resume.flag`, re-enable with `echo 1 > ...`).
- **`~/.local/bin/opencode`** shim: launches the real binary through the lane proxy with a fresh machine-id inside a private mount namespace.
- **Ctrl+E** closes all user `opencode` windows and relaunches the pressing session after fresh WARP egress (other windows fall back to their shell prompt; set `OUC_NO_CLOSE_ALL=1` to disable the hop/kill).

Helpers:

```bash
opencode-unlimited-doctor   # health check (services, WARP, lane egress, guard state)
opencode-unlimited-hop      # manual fresh WARP /64 rotation + stored free-limit error cleanup
opencode-unlimited-clear    # strip stuck provider.free-limit errors from opencode.db
bash uninstall.sh           # clean removal (opencode + sessions untouched)
```

Logs live in `~/.local/share/opencode-unlimited/{keeper,guard}/`.

---

## Credits

Windows fork by **cluWu**, based on the original **Opencode Unlimited** by **ShadowySphinX**. Licensed under the [MIT License](LICENSE).
