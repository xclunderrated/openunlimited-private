# Opencode Unlimited (Windows)

Keeps your OpenCode sessions going when you hit rate limits. It automatically switches to a fresh connection and sends **"continue"** so your session picks back up.

Only OpenCode uses the WARP connection in **App Only (Isolated)** mode, so games and everything else keep using your normal internet. ( might not work properly)

---

## Install

**Recommended: use the offline installer — everything is included.**

1. Download **[OpencodeUnlimited-Setup-Offline.exe](https://github.com/xclunderrated/opencode-unlimited-fixed/releases/latest)** from the Releases page.
2. Run it.
3. If Windows SmartScreen appears (the app is unsigned), click **More info -> Run anyway**.
4. Approve the **UAC** prompt if Windows asks. Cloudflare WARP needs it.
5. Follow the installer, then open **Opencode Unlimited** from the Start Menu or Desktop.

The offline installer sets up everything needed for a fresh PC:

- Cloudflare WARP
- Microsoft Edge WebView2
- OpenCode Desktop
- OpenCode CLI

You can uncheck anything you already have. The installer does not download anything during setup.

> This GitHub repository is private. Sign in to GitHub with the account that was invited, otherwise the download link will show 404.

### Other ways to run it

- **Online installer (in this repo):** run `dist\OpencodeUnlimited-Setup.exe`. Same install, but it downloads missing pieces from the internet during setup.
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
- To uninstall: **Windows Settings -> Apps -> Opencode Unlimited -> Uninstall**.
- Blank/black window? Use the offline installer so WebView2 gets installed.
- Game ping changed? Switch the mode back to **App Only (Isolated)**.

---

## Build it yourself (optional)

Needs Windows 10/11 x64, Python 3.10+ (3.12 recommended), and internet access. There is one build script: `build.ps1`.

```powershell
# Build the portable app (OpencodeUnlimited-Multi.exe)
powershell -ExecutionPolicy Bypass -File .\build.ps1

# Build the offline installer with all prerequisites included (recommended)
powershell -ExecutionPolicy Bypass -File .\build.ps1 -Bundled

# Build the small online installer (downloads missing pieces during setup)
powershell -ExecutionPolicy Bypass -File .\build.ps1 -Installer
```

- Offline installer output: `dist\OpencodeUnlimited-Setup-Offline.exe`
- Online installer output: `dist\OpencodeUnlimited-Setup.exe`
- Already built the app and only changed installer files? Add `-InstallerOnly` to skip rebuilding the app.

---

## Credits

Windows fork by **cluWu**, based on the original **Opencode Unlimited** by **ShadowySphinX**. Licensed under the [MIT License](LICENSE).
