# Bundled installer prerequisites

`..\..\build.ps1 -Bundled` downloads these official packages into this folder and embeds them in `dist\OpencodeUnlimited-Setup-Offline.exe`:

| File | Source |
| --- | --- |
| `Cloudflare_WARP_Release-x64.msi` | [Cloudflare WARP for Windows](https://downloads.cloudflareclient.com/v1/download/windows/ga) |
| `MicrosoftEdgeWebview2Setup.exe` | [Microsoft Edge WebView2 Runtime - Evergreen Standalone Installer (x64)](https://go.microsoft.com/fwlink/?linkid=2124701) |
| `OpencodeDesktop-Setup.exe` | [OpenCode Desktop for Windows](https://opencode.ai/update/api/latest/desktop/opencode/opencode-desktop-win-x64.exe) (fallback: [OpenCode GitHub releases](https://github.com/anomalyco/opencode/releases/latest/download/opencode-desktop-win-x64.exe)) |
| `opencode-windows-x64.zip` | [OpenCode CLI for Windows](https://opencode.ai/update/api/latest/cli/opencode/opencode-windows-x64.zip) (fallback: [OpenCode GitHub releases](https://github.com/anomalyco/opencode/releases/latest/download/opencode-windows-x64.zip)) |

The downloaded binaries are large, so they are ignored by Git. `build.ps1 -Bundled` (or `build.ps1 -InstallerOnly -Bundled`) reuses valid files and downloads missing packages in parallel, falling back to the alternate official host if a download fails. Run `build.ps1 -InstallerOnly -Bundled -ForcePrereqDownload` to refresh them, or delete this folder to fetch everything again. `manifest.json` records the source URLs, sizes, and SHA-256 hashes of each package used for the last build.
