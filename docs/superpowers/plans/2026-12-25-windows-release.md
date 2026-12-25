# Windows + Linux Public Release Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Publish both Linux and Windows versions from the single public `xclunderrated/openunlimited-private` repository, with a CI-built Windows installer and a bundled right-sidebar OpenCode Unlimited plugin that works automatically on Windows.

**Architecture:** Keep shared Python runtime modules cross-platform, add shared OpenCode path discovery and fresh-only WARP registration helpers, bundle the plugin under `plugin/` and deploy it through the Windows app integration, remove stale tracked binaries, and add a GitHub Actions Windows build/installer test/release workflow.

**Tech Stack:** Python 3.12, PyInstaller, Inno Setup 7, PowerShell, Node.js/TypeScript plugin (`@opencode/plugin`), GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-25-windows-release-design.md`

## Global Constraints

- Public repo URL: `https://github.com/xclunderrated/openunlimited-private`; release version `2.5.0`, tag `v2.5.0`.
- Never accept a blacklisted/used `/64` prefix on any WARP re-registration path; Deep Reset preserves the blacklist; auto-resume delay remains 10 seconds.
- Keep Linux paths/behavior unchanged; local live serve/TUI/keeper/phone-proxy PIDs must not be restarted; only guard may be restarted for shared guard changes with backup + hash checks.
- Never read/write the live local `opencode.db` directly from shell.
- Plugin renders only in the right sidebar; no UI below chat.
- Tests: Python suite (108 baseline) + plugin `npm test`/`npm run typecheck`.
- No network-heavy WARP/WebView2/OpenCode downloads in CI installer smoke; use `/SKIPPREREQS=1`.

## Review Focus

- Shared fresh helper called while `OpencodeUnlimitedWarpOp` mutex is already held must not deadlock (repair paths vs hop paths).
- Corrupt/commented JSONC OpenCode config must not be overwritten without backup or lose existing plugin entries.
- Windows paths (`%LOCALAPPDATA%`, `%USERPROFILE%`) must resolve for guard log watching, DB cleanup, auto-resume, service discovery, plugin config, and plugin bins.
- Windows installer silent test must skip prereq network actions but still run `--install` integration and uninstall cleanup.
- Windows Ctrl+E restart must not kill unrelated processes or leave the pressing TUI dead without relaunching its session.

---

### Task 1: Shared OpenCode paths and Windows config support

**Files:**
- Create: `src/opencode_integration.py`
- Modify: `src/ouc_common.py`, `src/opencode_db.py`, `src/auto_resume.py`, `src/avatar_ui.py`
- Test: `tests/test_open_code_paths.py`, `tests/test_auto_resume.py`

**Interfaces:**
- `ouc_common.opencode_data_dirs() -> list[Path]`
- `ouc_common.opencode_db_candidates() -> list[Path]`, `opencode_db_path() -> Path`
- `ouc_common.opencode_log_candidates() -> list[Path]`, `opencode_log_file() -> Path`
- `ouc_common.opencode_service_file_candidates() -> list[Path]`, `find_opencode_service_file() -> Path | None`
- `ouc_common.opencode_config_candidates() -> list[Path]`
- `opencode_integration.upsert_opencode_plugin(plugin_path, config_path=None) -> tuple[bool, str, Path|None]`
- `opencode_integration.remove_opencode_plugin(plugin_path, config_path=None) -> tuple[bool, str]`

- [ ] Write failing tests for Windows/Linux candidate resolution, env overrides, and upsert/remove preserving existing `plugins` entries with backup.
- [ ] Implement helpers with Linux paths unchanged and Windows candidates probing `%LOCALAPPDATA%\opencode` plus `.local/share/opencode`.
- [ ] Wire `opencode_db_path`, `auto_resume._opencode_db_path`, `auto_resume._opencode_service_files`, `ouc_common.OPENCODE_LOG_FILE`, and `avatar_ui` DB/service path lookups to helpers.
- [ ] Run targeted tests and commit.

### Task 2: Fresh-only WARP registration everywhere

**Files:**
- Modify: `src/ouc_common.py`, `src/zen_hop.py`, `src/warp_keeper.py`, `src/avatar_ui.py`, `src/zen_guard.py`
- Test: `tests/test_ouc_common.py`, `tests/test_zen_hop.py` (create if absent), `tests/test_zen_guard.py`

**Interfaces:**
- `ouc_common.load_used_prefixes() -> list[str]`
- `ouc_common.is_used_prefix(addr: str) -> bool`
- `ouc_common.remember_used_prefixes(*addrs: str) -> list[str]`
- `ouc_common.seed_used_prefixes_from_guard_log() -> list[str]`
- `ouc_common.hop_fresh_once(warp_bin, max_reg_tries=5, max_attempts=8) -> str`
- `ouc_common.reregister_fresh_locked(warp_bin, max_reg_tries=3, max_attempts=8, wait_ready=8.0) -> tuple[bool, str, str]`

- [ ] Write failing tests proving blacklisted candidate is rejected and retried, all-blacklisted fails closed without recording candidate, old/new prefixes are remembered, and locked helper does not reacquire the named mutex.
- [ ] Refactor `hop_once` to use an internal locked helper; implement fresh wrappers and history seeding.
- [ ] Update `zen_hop`, `warp_keeper._repair_scope` phase 4, and `avatar_ui.hop_now`/`repair_warp_connection`/`deep_reset_identity` to use fresh-only helpers and preserve blacklist; disable destructive `clear_blacklist` and remove UI clear action/tooltips.
- [ ] Run full Python suite and commit.

### Task 3: Windows-compatible tests and path smoke helpers

**Files:**
- Modify: `tests/test_linux_lane_restart.py` and any POSIX-only tests
- Test: `tests/`

**Interfaces:** none.

- [ ] Run/scan tests for POSIX-only imports (`fcntl`, `termios`, `/bin/sh`, signals) and skip Linux-only tests on `win32` cleanly.
- [ ] Add tests asserting `avatar_ui._WORKER_FILES` includes every runtime module, including `opencode_db.py`.
- [ ] Run full suite on Linux and commit.

### Task 4: Plugin cross-platform fixes and Windows Ctrl+E relaunch

**Files:**
- Modify: `plugin/src/index.ts`, `plugin/src/lane.ts`, `plugin/src/tui.tsx`, `plugin/test/lane.test.mjs`, `plugin/README.md`
- Modify: `src/zen_lane.py`
- Test: plugin tests + new lane tests

**Interfaces:**
- Lane helpers for platform-specific data dir/bin paths/scheduled task names.
- `zen_lane` watches `LANE_DIR/restart_request.json`, waits for fresh hop, relaunches `--session <id>` or `--continue` after child exit.

- [ ] Write failing plugin tests for win32 path/task resolution.
- [ ] Implement `laneDir`/`clearBin`/`hopBin` win32 resolution, scheduled-task health, and skip POSIX process kill on win32 while keeping marker+hop spawn.
- [ ] Implement Windows restart marker watcher/relaunch in `zen_lane.py` with timeout/fail-safe.
- [ ] Run `npm test` and `npm run typecheck`; copy plugin tree (excluding `node_modules`) into repo `plugin/`; run tests from repo copy.
- [ ] Commit.

### Task 5: Windows app installs plugin/config/clear wrapper

**Files:**
- Modify: `src/avatar_ui.py`, `src/ui/index.html`, `build.ps1`
- Test: `tests/test_windows_integration.py`

**Interfaces:**
- `avatar_ui._deploy_scripts_and_shims()` copies plugin tree to `DEST_DIR/plugin` and upserts config.
- `avatar_ui._run_cli_mode([" --clear", "--dry-run", "--json"])` prints JSON cleanup result.
- `build.ps1` includes `opencode_db` hidden import and `plugin` data; builds plugin runtime deps if missing.

- [ ] Write failing tests for worker file list, plugin config upsert/remove wiring (using temp dirs/mocks), and `--clear` dispatch.
- [ ] Add `opencode_db.py` to `_WORKER_FILES`; add `opencode-unlimited-clear.cmd` wrapper and `--clear` handler; deploy plugin and upsert config in `install_or_repair`; remove owned plugin/config entry in `uninstall_all`; ensure `auto_resume.flag` defaults to `1`.
- [ ] Update `src/ui/index.html` deep-reset wording and remove clear blacklist action.
- [ ] Update `build.ps1` hidden imports, plugin data packaging, plugin `npm ci --omit=dev` fallback/error, version/icon metadata as needed.
- [ ] Run Python tests and commit.

### Task 6: Repo cleanup, installer, version, README

**Files:**
- Modify: `installer/OpencodeUnlimited-Setup.iss`, `README.md`, `install.sh`, `.gitignore`, `requirements.txt`
- Delete tracked: `OpencodeUnlimited-Multi.exe`, `installer/payload/OpencodeUnlimited-Multi.exe`, `dist/OpencodeUnlimited-Setup.exe`
- Create: `installer/payload/.gitkeep`, `dist/.gitkeep`

**Interfaces:**
- Installer `/SKIPPREREQS=1` skips prerequisite detection/downloads but still runs `RunSystemIntegration --install`.

- [ ] Update installer version to `2.5.0`, repo URLs to `openunlimited-private`, add `IsSkipPrereqs()` and gate prereq detection/download/install pages, keep `RunSystemIntegration`.
- [ ] Update README to public repo, v2.5.0, Release download links, Linux/Windows chooser, right-sidebar plugin, 10s auto-resume, no-reuse blacklist; remove stale private wording/URLs; update stale 50s comments.
- [ ] Remove stale binaries from git, ignore outputs/.venv/build temp dirs, update requirements comment.
- [ ] Run full Python suite and commit.

### Task 7: GitHub Actions Windows build/test/release workflow

**Files:**
- Create: `.github/workflows/windows-release.yml`
- Delete: `docs/github-actions-build.yml` (superseded draft)

**Interfaces:** tag `v*` publishes release assets `OpencodeUnlimited-Setup.exe`, `OpencodeUnlimited-Multi.exe`, Linux source tarball.

- [ ] Workflow jobs: Python tests (Linux + Windows), plugin tests/typecheck, Windows build `./build.ps1 -Installer`, exe smoke, silent installer `/SKIPPREREQS=1 /VERYSILENT` smoke verifying shims/plugin config then uninstall, artifact upload, release job on `v*`.
- [ ] Commit and push `main` to `openunlimited-private`, tag/push `v2.5.0`, watch workflow, fix until green, verify release assets and README links.

### Task 8: Live Linux verification and final report

**Files:** backup/deploy changed shared runtime files to `/home/clu/.local/share/opencode-unlimited/src/`.

- [ ] Back up live changed files under `/home/clu/backups/...`, install matching copies, `py_compile`, sha256 match.
- [ ] Restart only `opencode-unlimited-guard.service` if shared guard/runtime files changed; verify serve/TUI/keeper/phone-proxy PIDs unchanged and QR port 49375 listening.
- [ ] Verify guard state blacklist preserved/history seeded, auto-resume delay 10s, tests green, GitHub workflow/release green.
