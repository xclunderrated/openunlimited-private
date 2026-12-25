# Windows + Linux Public Release Design

Date: 2026-12-25
Status: Awaiting user approval

## Intent

Ship both supported versions from one public GitHub repository:

- **Linux** — already working in this repo; upload/publish it as-is.
- **Windows** — make the Windows app/installer seamlessly provide the same current behavior: fresh WARP `/64` per rotation with no reused IPs, 10s auto-resume, right-sidebar-only OpenCode Unlimited plugin UI, and a fresh downloadable installer built by CI.

The chosen approach is one public repo with the plugin bundled, fresh Windows release automation, and no parallel Windows repo to keep in sync.

## Goals

1. Keep `xclunderrated/openunlimited-private` as the single public repository and update all README/installer/docs links from the stale private `openunlimited` repo.
2. Add a real GitHub Actions workflow that builds the Windows executable and Inno Setup installer on `windows-latest`, runs tests/smoke checks, and publishes release assets for a tagged release (`v2.5.0`).
3. Bundle the `opencode-unlimited-plugin` source into the repo and have the Windows installer deploy/configure it automatically so the right-sidebar UI and `/unlimited-usage` work on Windows without manual file editing.
4. Bring every WARP re-registration path (Windows UI manual hop/Deep Reset, automatic guard, keeper/repair, and manual `opencode-unlimited-hop`) onto the same no-reuse policy: used `/64` prefixes are remembered and never accepted; Deep Reset preserves the blacklist; auto-resume is 10 seconds.
5. Ensure the packaged Windows app contains every runtime module it needs (`opencode_db.py` is currently missing from the deployed worker/shim file list), resolves all OpenCode data/log/config paths correctly on Windows as well as Linux, and that shared tests run on Windows CI.
6. Keep Linux behavior and local live Linux services/windows untouched (guard-only deployment if any shared guard code changes).

## Non-goals

- macOS support.
- Changing Linux installer/service behavior (Linux version is already done; repo/plugin upload and documentation are the only Linux-facing changes).
- Resetting, deleting, or migrating user OpenCode sessions/config/history.
- Restarting a user's currently running OpenCode serve/TUI processes during development/deployment.

## Constraints

- Existing public repo `xclunderrated/openunlimited-private`, default branch `main`, contains Linux fixes through `c38b2a4`.
- Local live environment must keep serve/TUI/keeper/phone-proxy PIDs running; only guard may be restarted if shared guard code changes, with backup + hash checks.
- Plugin tests: `npm test`, `npm run typecheck`; Python baseline: 108 tests OK on Linux.
- Windows CI cannot interactively test the WebView2 GUI, but can build the real exe/installer and smoke-test bundled CLI entry points.
- Never read/write the live local `opencode.db` directly from shell.

## Approaches Considered

- **Single public repo + bundled plugin (chosen):** one place for shared Python modules, Linux + Windows docs, plugin source, CI, and releases. Avoids divergence and gives one download page.
- **Separate Windows repository:** clearer ownership but duplicates shared modules (`zen_guard`, `zen_hop`, `zen_proxy`, `auto_resume`, etc.) and guarantees drift.
- **One repo with long-lived Linux/Windows branches:** confusing download UX and merge overhead; release assets per branch do not fit the request for two ready versions.

## Design

### 1. Repository and release shape

- Keep the public repo URL `https://github.com/xclunderrated/openunlimited-private`; update the README title/intro (no longer "private"), Windows installer publisher URLs, and all stale `xclunderrated/openunlimited` links.
- Copy the plugin project (`package.json`, `tsconfig.json`, `README.md`, `src/`, `test/`, `package-lock.json`; exclude `node_modules`) into `plugin/` in the main repo. Keep its right-sidebar-only UI and current fixes.
- Bump the release version to **2.5.0** in installer metadata, UI window title, and packaging docs; publish tag `v2.5.0`.
- Stop tracking the stale prebuilt binaries (`OpencodeUnlimited-Multi.exe`, `installer/payload/OpencodeUnlimited-Multi.exe`, `dist/OpencodeUnlimited-Setup.exe`); ignore build outputs so CI builds fresh 2.5.0 artifacts and the repo no longer ships misleading old downloads.
- Release assets:
  - Windows installer: `OpencodeUnlimited-Setup.exe`
  - Windows portable exe: `OpencodeUnlimited-Multi.exe`
  - Linux: repo/source `install.sh` (documented in README; optionally attach a source tarball/install script asset to the same release for a clear two-platform download page).
- Update README top-level chooser: Linux instructions and Windows installer link pointing at the public repo/release.

### 2. GitHub Actions Windows build/release

- Add `.github/workflows/windows-release.yml` (replacing the unused draft pattern in `docs/github-actions-build.yml`):
  - Triggers: push to `main`, pull request, `workflow_dispatch`, and tags `v*`.
  - Windows job: checkout, Python 3.12 x64, run Python unit tests, run `./build.ps1 -Installer` (Inno Setup 7 resolved automatically by the existing script), smoke-test the built exe (`--lane --help` and offline import checks), run a real silent installer install with a dedicated `SKIPPREREQS` test flag that skips downloading/installing WARP, WebView2, and OpenCode, verify installed shims/plugin config, then uninstall and verify cleanup, and upload artifacts.
  - Plugin job: Node setup, `npm test`, `npm run typecheck` in `plugin/`.
  - Release job on version tags: download built artifacts, create/update GitHub Release with assets using `GITHUB_TOKEN` and `contents: write`.
- Keep workflow output reproducible and avoid requiring repo secrets beyond built-in token.

### 3. Windows app/installer seamless behavior

- Fix packaging completeness: add `opencode_db.py` to `avatar_ui._WORKER_FILES` and `build.ps1` hidden imports; verify every lazy import used by guard/hop/plugin count paths is bundled in frozen mode and deployed in scripts dir.
- Centralize OpenCode path resolution for DB, log, config, `service.json`, and lane/data dirs so Windows and Linux both probe their known locations and env overrides (`OPENCODE_DB`, `XDG_DATA_HOME`/`LOCALAPPDATA`/`USERPROFILE` equivalents). Keep Linux results unchanged and test both branches with mocked OS vars.
- Windows installer already invokes `OpencodeUnlimited-Multi.exe --install` after install via its `RunSystemIntegration` step, so the app's `install_or_repair()` action owns the following (covering GUI Install/Repair and silent installs):
  - Deploys the bundled plugin into `%LOCALAPPDATA%\opencode-unlimited\plugin` (or equivalent stable location).
  - Idempotently adds that path to the OpenCode config (`~/.config/opencode/opencode.jsonc` / matching existing config key), preserving existing plugins and backing up the config before changes; uninstall removes only the entry/files it owns if safe.
  - Ensures `auto_resume.flag` defaults to enabled (`1`) like Linux.
  - Adds an `opencode-unlimited-clear.cmd` wrapper and `--clear` CLI mode (or equivalent) so the plugin can read/clear stored free-limit errors on Windows.
- Keep guard/keeper scheduled-task flow and shims; update UI/tooltips/README wording so Deep Reset preserves the `/64` blacklist.

### 4. Fresh-IP-only rotation on Windows

- Add a shared fresh-only rotation helper used by every WARP re-registration path: Windows UI `hop_now`/`deep_reset_identity`, `avatar_ui.repair_warp_connection`, keeper `warp_keeper._repair_scope`, automatic guard, and manual `zen_hop`. It rejects blacklisted candidate `/64`s up to a retry cap, records old+new prefixes, and fails closed rather than accepting a reused prefix.
- Deep Reset must not clear the `/64` blacklist; remove/disable the destructive "Clear Blacklist" path from the UI/API (or make it restore history) so no app action can cause reuse of a used IP.
- Ensure the Windows guard is seeded from any existing guard log history and preserves blacklist across auto deep resets, matching Linux `c38b2a4`.

### 5. Plugin cross-platform parity

- `laneDir`: on `win32` resolve `%LOCALAPPDATA%\opencode-unlimited` (matching `ouc_common.DEST_DIR`), with existing env/plugin option overrides intact.
- Windows binary paths: `opencode-unlimited-hop.cmd` / `opencode-unlimited-clear.cmd` under the app bin dir; service health uses scheduled tasks (`OpencodeUnlimited-Keeper`, `OpencodeUnlimited-Guard`) plus existing port probes instead of `systemctl`.
- Ctrl+E / restart support on Windows: either implement the equivalent hop + close/reopen flow using the Windows lane shim, or gracefully keep the sidebar/usage features working and avoid destructive half-behavior if full restart cannot be reliable. No silent failure or forced kill without relaunch.
- Verify the bundled plugin loads from its installed folder without relying on dev `node_modules` (vendor/resolve runtime deps as needed; document/test).

### 6. Tests and verification

- Linux: full Python suite (≥108 tests) + plugin tests/typecheck; add regression tests for any new shared helpers (fresh-only UI hop helper, plugin path/health helpers, Windows-only branches where testable via mocks).
- Windows CI: Python suite (with POSIX-only tests skipped cleanly on Windows), build exe/installer, smoke-run the built exe CLI entry points, and run a silent installer test with `SKIPPREREQS` verifying deployed shims/plugin config and uninstall cleanup.
- GitHub verification: workflow green, tag `v2.5.0` release assets downloadable from public URLs, README links valid.
- Local live verification: if guard/shared files changed, deploy guard-only with backup/hash/py_compile and confirm serve/TUI/keeper/phone-proxy PIDs and QR port 49375 remain untouched.

## Resolved implementation calls

- **Plugin runtime dependencies:** bundle/compile the plugin so the installed plugin does not depend on the dev `node_modules` directory; no npm install is required on the user's Windows machine. Keep source + tests in `plugin/` for CI.
- **Windows Ctrl+E reload:** implement the equivalent detached hop + lane relaunch using the Windows shims, or if OS-level window closing is not reliably automatable, keep the sidebar/usage features working and perform the safe restart request path without a destructive half-action; no silent failure.
- **Linux release asset:** attach an install/source archive alongside the Windows installer and portable exe on the `v2.5.0` release page so both versions are downloadable from one place; Linux keeps using repo `install.sh`.
