# Opencode Unlimited (Windows)

Keeps your OpenCode sessions going when you hit rate limits. It automatically switches to a fresh connection and sends **"continue"** so your session picks back up.

Only OpenCode uses the WARP connection in **App Only (Isolated)** mode, so games and everything else keep using your normal internet. ( might not work properly)

---

## Linux (Arch, Debian/Ubuntu, Fedora)

The Linux port runs the same WARP App Only (Isolated) behavior through user systemd services — no root keeper daemon needed.

```bash
git clone https://github.com/xclunderrated/openunlimited-private
cd openunlimited
bash install.sh
```

Then **restart any opencode window that was already open** and keep using `opencode` normally.

What `install.sh` sets up:

- **Cloudflare WARP** in isolated proxy mode (MASQUE, SOCKS5 on `127.0.0.1:40000`), with passwordless `warp-cli` for the user services via `/etc/sudoers.d/opencode-unlimited`.
- **`opencode-unlimited-keeper`** (user service): keeps WARP healthy and serves the local lane proxy on `127.0.0.1:41987`, pinning `opencode.ai` to a rotating Cloudflare edge.
- **`opencode-unlimited-guard`** (user service): watches the OpenCode log for quota walls (including "You've used today's free messages."), rotates the WARP identity, rerolls the edge, clears stale `provider.free-limit` error records from `opencode.db`, and deep-resets caches. Auto-resume is **enabled by default** on Linux: 50 seconds after a free-limit rotation it sends `continue` to the session that hit the limit and resumes any paused `/goal` interrupted by the failure or a server restart (disable with `echo 0 > ~/.local/share/opencode-unlimited/lane/auto_resume.flag`, re-enable with `echo 1 > ...`).
- **`~/.local/bin/opencode`** shim: launches the real binary through the lane proxy with a fresh machine-id inside a private mount namespace.

Helpers:

```bash
opencode-unlimited-doctor   # health check (services, WARP, lane egress, guard state)
opencode-unlimited-hop      # manual WARP identity rotation + stored free-limit error cleanup
opencode-unlimited-clear    # strip stuck provider.free-limit errors from opencode.db
bash uninstall.sh           # clean removal (opencode + sessions untouched)
```

Logs live in `~/.local/share/opencode-unlimited/{keeper,guard}/`.

---

## Install

**Use the online installer: [OpencodeUnlimited-Setup.exe](https://github.com/xclunderrated/openunlimited-private/raw/main/dist/OpencodeUnlimited-Setup.exe)**

1. Download and run `OpencodeUnlimited-Setup.exe`. If Opencode Unlimited is already installed, run it again: the installer finds your existing installation and updates it in place, keeping your settings and sessions.
2. If Windows SmartScreen appears (the app is unsigned), click **More info -> Run anyway**.
3. Follow the installer. It downloads and installs any missing requirements automatically:
   - Cloudflare WARP
   - Microsoft Edge WebView2
   - OpenCode Desktop
   - OpenCode CLI
4. Approve the **UAC** prompt if Windows asks. Cloudflare WARP needs it.
5. Open **Opencode Unlimited** from the Start Menu or Desktop.

You can uncheck anything you already have. Keep an internet connection during setup so missing requirements can be downloaded.

> This GitHub repository is private. Sign in to GitHub with the account that was invited, otherwise the download link will show 404.

### Other way to run it

- **Portable app:** run `OpencodeUnlimited-Multi.exe`. It installs Cloudflare WARP automatically on first launch.

---

## After installing

1. Open **Opencode Unlimited**.
2. Click **Install / Repair System** once.
3. Keep the mode on **WARP -> App Only (Isolated)** (recommended).
4. Open **OpenCode** and use it normally. If you hit a limit, the app rotates and resumes your session automatically.

**Good to know**

- **App Only (Isolated)** does not change your system-wide internet route, so games and other apps should not lag.
- **Full System TUN** routes all PC traffic through WARP. Use it only if you need it.
- On first run, approve the UAC prompt if WARP needs to be installed or repaired.
- **Deep Reset** clears transient local caches, resets the /64 blacklist and edge pin, and rotates the active route. After every 2 automatic rotations the guard also clears transient caches and resets the edge pin, but keeps the /64 blacklist so recently rate-limited prefixes are never reused. Chat sessions are preserved; it does not reset OpenCode's session/project headers or make your client anonymous.
- To uninstall: **Windows Settings -> Apps -> Opencode Unlimited -> Uninstall**.
- Blank/black window? Run the installer again so WebView2 gets installed, then reopen the app.
- Game ping changed? Switch the mode back to **App Only (Isolated)**.

---

## Build it yourself (optional)

Needs Windows 10/11 x64, Python 3.10+ (3.12 recommended), and internet access. There is one build script: `build.ps1`.

```powershell
# Build the portable app (OpencodeUnlimited-Multi.exe)
powershell -ExecutionPolicy Bypass -File .\build.ps1

# Build the online installer (downloads missing pieces during setup)
powershell -ExecutionPolicy Bypass -File .\build.ps1 -Installer
```

- Installer output: `dist\OpencodeUnlimited-Setup.exe`
- Already built the app and only changed installer files? Add `-InstallerOnly` to skip rebuilding the app.

---

## Credits

Windows fork by **cluWu**, based on the original **Opencode Unlimited** by **ShadowySphinX**. Licensed under the [MIT License](LICENSE).
