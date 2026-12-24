# Linux Top-Bar Control Center + Managed Tor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the Linux lane a Waybar status module plus a GTK3 layer-shell control panel covering every applicable OpenCode Unlimited action, and add a real managed user-space Tor egress mode that is authoritative, fail-closed, rotatable, and compatible with Ctrl+E.

**Architecture:** New pure-Python modules (`linux_control`, `linux_gui`, `linux_doctor`, `linux_waybar`) sit over the existing lane modules. Routing and rotation are made mode-authoritative on Linux, `clean_endpoint` becomes the single owner of the shared WARP/Clean profile and saved endpoint, and `tor_manager` gains a Linux-only managed Expert Bundle/daemon path. `linux_gui` provides a persistent Waybar JSON producer and a GTK3 `GtkLayerShell` popover; `install.sh`/`uninstall.sh` wire and unwind the integration additively.

**Tech Stack:** Python 3 (stdlib + PyGObject/GTK 3.24 + `GtkLayerShell 0.1`), Bash, Waybar 0.16 `custom` module, `systemd --user`, official Linux Tor Expert Bundle, `gpg`/`sha256sum`, `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-21-linux-topbar-gui-tor-design.md`

## Global Constraints

- Repo working directory: `/home/clu/Projects/openunlimited`. Do not commit the existing untracked `docs/superpowers/` tree; only add the plan file there.
- Run tests offline from the repo root with `python3 -m unittest discover -s tests -p '<pattern>' -v`. Tests must use temp directories and mocks; no live systemd, WARP, Tor, network, or installed-lane mutation.
- Live lane install path is `/home/clu/.local/share/opencode-unlimited`; its `lane/auto_resume.flag` stays `0` and live config/services are only updated by a reviewed `install.sh` run, never by tests.
- Plugin repo `/home/clu/Projects/opencode-unlimited-plugin` is not modified. Preserve the Ctrl+E contract (`restart_request.json`, detached `opencode-unlimited-hop`, shim marker consumption).
- Linux has no cross-provider or direct fallback and ignores `strict_proxy.flag`, `OUC_STRICT_PROXY`, and `OUC_ALLOW_DIRECT`. Only loopback bypasses the lane. Windows code paths must keep their existing behavior.
- No `shell=True`, no sudo/password prompts in `linux_control`/`linux_gui`, no network-facing local control API, no new third-party GUI libraries, and no fake controls for Windows-only features (Defender firewall, Scheduled Tasks, `service.json`, `tor.exe`, WebView).
- Preserve existing `egress_mode.json`, `clean_endpoint.json`, WARP scope preference, custom pool, guard state, and sessions. Atomic JSON writes use `ouc_common.write_json_atomic`.

## Review Focus

Five input classes the spec implies but which ordinary happy-path tests miss; each has explicit tests in the owning task:

1. **Preference drift across shared-WARP resets** — saved clean endpoint and remembered `warp_scope` must survive endpoint reset, key rotation, re-registration, keeper/guard recipes, hop, repair and failed activation rollback; reapply failure must surface instead of silently substituting defaults (Tasks 4, 5, 6, 8).
2. **Quiet leaks through failure paths** — partial failures, missing strict flag, set `OUC_ALLOW_DIRECT`, and non-OpenCode hosts must never reach direct/Tor/WARP from the wrong mode (Task 3).
3. **Stale/foreign hop or Tor state** — Ctrl+E must ignore old hop state, reject non-matching Tor exit, and time out fail-closed; managed Tor stop/health must reject PID-reused or foreign processes (Tasks 2, 6).
4. **Destructive shell/config integration** — Waybar JSONC patch must preserve comments/format and avoid duplicate includes; repair must not overwrite `egress_mode.json`/preferences; uninstall must remove only owned edits (Tasks 4, 8, 11, 12).
5. **Non-authoritative or fabricated health UI** — external probes must go through the lane proxy (or managed Tor SOCKS) with mode-correct endpoints, never direct; bar/panel must show busy/bad honestly and never block GTK; Tor progress comes from state/logs (Tasks 7, 9, 10, 11).

## File Structure

| Path | Action | Responsibility |
| --- | --- | --- |
| `src/tor_manager.py` | modify | Linux Expert Bundle verification/install, managed daemon lifecycle, exit probes, NEWNYM rotation; preserve Windows branches |
| `src/proxy_chain.py` | modify | Mode-authoritative Linux routing: no Tor/custom fallback to WARP/direct |
| `src/zen_proxy.py` | modify | Linux `:41987` upstream uses only active egress; remove Tor/direct/`OUC_ALLOW_DIRECT` fallbacks |
| `src/clean_endpoint.py` | modify | Authoritative `clean_endpoint.json`, shared WARP/Clean profile snapshot/apply/verify/restore/ensure helpers |
| `src/warp_keeper.py` | modify | Mode-aware ensure: Tor in tor mode, cleanup profile in clean mode, no WARP mutations in tor/custom, no silent auto-heal |
| `src/zen_guard.py` | modify | Tor/custom/clean rotation fixes, stored error cleanup, clean endpoint reapply, auto-resume flag gating |
| `src/zen_hop.py` | modify | Mode-aware rotation + atomic `hop_state.json` lifecycle |
| `src/linux_lane.py` | modify | Marker timestamp capture, hop-state wait, mode-aware fresh egress verification |
| `src/auto_resume.py` | modify | Linux missing-flag default OFF and atomic flag writes; preserve Windows behavior |
| `src/linux_control.py` | create | State collection, external probes/caching, serialized actions + transactional activation; lane default init CLI |
| `src/linux_doctor.py` | create | Structured mode-aware checks and colored CLI printer |
| `src/linux_gui.py` | create | Pure bar formatters/tracker/confirmations + GTK3 layer-shell panel and `--bar`/`--toggle` |
| `src/linux_waybar.py` | create | Comment-preserving Waybar config/CSS patch/unpatch + install/uninstall CLI |
| `scripts/doctor.sh` | modify | Thin colored wrapper over `linux_doctor.py` |
| `install.sh` / `uninstall.sh` | modify | Preserve config, install panel/scripts/Tor attempt/Waybar patch; remove owned pieces |
| `tests/test_linux_tor.py` | create | Tor package, process, probe, rotation tests |
| `tests/test_linux_routing.py` | create | Mode-authoritative routing tests |
| `tests/test_clean_profile.py` | create | Clean endpoint/profile transaction tests |
| `tests/test_linux_mode_services.py` | create | Keeper/guard mode integration tests |
| `tests/test_zen_hop.py` | create | Unified rotation/hop state tests |
| `tests/test_linux_lane_restart.py` | modify | Marker timestamp + hop-state/mode-aware wait tests |
| `tests/test_linux_control.py` | create | State/action/rollback/locking tests |
| `tests/test_linux_doctor.py` | create | Check derivation and exit behavior tests |
| `tests/test_linux_gui.py` | create | Formatter, tracker, confirmation, lazy-GTK tests |
| `tests/test_linux_waybar.py` | create | Waybar JSONC/CSS patch tests |
| `tests/test_linux_install.py` | create | Default preservation, static script assertions, shell syntax |

---

### Task 1: Linux Tor bundle provisioning and verification

**Files:**
- Modify: `src/tor_manager.py`
- Test: `tests/test_linux_tor.py`

**Interfaces:**

Consumes: `DEST_DIR`, `TOR_DIR`, `ensure_dirs`, `write_json_atomic` from `ouc_common`.

Produces in `src/tor_manager.py`:
- `TOR_LINUX_DIR = TOR_DIR` (binary layout `tor/tor`, `tor/geoip`, `tor/geoip6`, data under `tor/data`; reuse `TOR_DIR`)
- `TOR_LINUX_SOCKS_PORT = 9250`, `TOR_LINUX_CONTROL_PORT = 9251`
- `TOR_SETUP_STATE_FILE = TOR_DIR / "setup_state.json"`
- `TOR_SIGNING_KEY_FPR = "EF6E286DDA85EA2A4BA7DE684E2C6E8793298290"`
- `TOR_PINNED_FALLBACK_VERSION = "16.0.4"`
- `TOR_KEY_URL = "https://keys.openpgp.org/vks/v1/by-fingerprint/" + TOR_SIGNING_KEY_FPR`
- `class TorSetupError(RuntimeError)`
- `linux_tor_platform() -> str | None` (`x86_64`/`amd64` → `"x86_64"`, `aarch64`/`arm64` → `"aarch64"`, else `None`)
- `linux_tor_version_url(version: str) -> str` returning `https://dist.torproject.org/torbrowser/<version>/`
- `linux_tor_bundle_url(version: str, arch: str) -> str` returning `https://dist.torproject.org/torbrowser/<version>/tor-expert-bundle-linux-<arch>-<version>.tar.gz`
- `pick_latest_tor_version(index_html: str) -> str | None` — extract `href="<X.Y.Z>/"` relative directory links, ignore alpha/beta/rc suffixes, return highest numeric tuple
- `verify_signed_tor_checksums(checksums_text: bytes, signature_bytes: bytes, key_bytes: bytes, *, workdir: Path) -> str` — create isolated `0700` GNUPGHOME under `workdir`, import key bytes, assert exactly one primary key fingerprint equals `TOR_SIGNING_KEY_FPR`, write checksum/sig files, run `gpg --homedir ... --status-fd 1 --verify`; return verified checksum text or raise `TorSetupError`
- `extract_linux_tor_bundle(tar_path: Path, dest_dir: Path, expected_sha256: str) -> Path` — verify SHA-256 first; extract only regular files whose normalized names are `tor/tor`, `tor/geoip`, `tor/geoip6`, or `tor/legal/*`/`tor/LICENSE*`; reject absolute paths, `..`, links/devices; chmod `tor/tor` `0755`; return `dest_dir / "tor" / "tor"`
- `run_linux_tor_install(*, dest_dir: Path = TOR_LINUX_DIR, opener=None, version: str | None = None, arch: str | None = None) -> tuple[bool, str]` — writes setup states `downloading`/`verifying`/`extracting`/`done`/`error` to `dest_dir / "setup_state.json"` with `{state, version, arch, bytes_done, bytes_total, error, updated_at}`; downloads to `*.part`, resumes with HTTP Range when supported, fetches checksum text, `.asc`, and key, verifies, hashes, extracts, marks done. Any failure writes `error` and returns `(False, message)`.
- `read_linux_tor_setup_state() -> dict` (safe default `{"state": "missing", ...}`)

- [ ] **Step 1: Write failing package tests** in `tests/test_linux_tor.py`:

```python
class LinuxTorPackageTests(unittest.TestCase):
    def test_arch_mapping_and_urls(self):
        with mock.patch("platform.machine", return_value="aarch64"):
            self.assertEqual(tm.linux_tor_platform(), "aarch64")
        self.assertEqual(
            tm.linux_tor_bundle_url("16.0.4", "x86_64"),
            "https://dist.torproject.org/torbrowser/16.0.4/tor-expert-bundle-linux-x86_64-16.0.4.tar.gz",
        )
        self.assertEqual(tm.pick_latest_tor_version('<a href="16.0.4/">'), "16.0.4")

    def test_latest_version_ignores_non_release_dirs(self):
        html = '<a href="../">../</a><a href="16.0.4/">16.0.4/</a><a href="16.1.0a1/">x</a><a href="15.9.9/">old</a>'
        self.assertEqual(tm.pick_latest_tor_version(html), "16.0.4")

    def test_verify_rejects_fingerprint_mismatch_or_bad_sig(self):
        # isolated GNUPGHOME + fake key import reports a different fingerprint
        # and gpg --status-fd 1 returns BADSIG -> TorSetupError
        ...

    def test_extract_rejects_traversal_and_extracts_only_allowed_files(self):
        # build tar with tor/tor, tor/geoip, ../evil, /abs, symlink; expected sha256
        # result contains tor/tor (0755)+geoip, not evil/abs/symlink
        ...

    def test_install_writes_progress_and_verifies_before_extract(self):
        # fake opener serves index, signed checksums, signature, key, tarball
        # patch verify_signed_tor_checksums + extract_linux_tor_bundle
        # assert call order: verify -> hash -> extract; state ends "done"
        ...
```

Include concrete fake opener helper returning an object supporting `read`, `headers.get`, `status`; for signature tests patch `subprocess.run` returning key listing/fingerprint and `[GNUPG:] GOODSIG`/`VALIDSIG` or non-zero. Also a failure test that state file ends `error` and `run_linux_tor_install` returns `(False, msg)`.

- [ ] **Step 2: Run test to verify red**

Run: `python3 -m unittest discover -s tests -p 'test_linux_tor.py' -v`
Expected: import errors/missing attributes (`linux_tor_platform`, etc.).

- [ ] **Step 3: Implement Linux provisioning helpers** in `src/tor_manager.py`, keeping `download_and_extract_tor()` and Windows paths untouched. Use `hashlib.sha256`, `tarfile`, `urllib.request`, temporary directories, and `write_json_atomic` for setup state. CLI at module bottom: `if __name__ == "__main__"` supports `install-linux` (calls `run_linux_tor_install`, prints result, exits 0/1); leave existing behavior when imported.

- [ ] **Step 4: Re-run tests green**

Run: `python3 -m unittest discover -s tests -p 'test_linux_tor.py' -v`
Expected: all package tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/tor_manager.py tests/test_linux_tor.py
git commit -m "feat(linux): verify and install official Tor Expert Bundle"
```

### Task 2: Managed Linux Tor daemon, probes, and NEWNYM rotation

**Files:**
- Modify: `src/tor_manager.py`
- Test: `tests/test_linux_tor.py`

**Interfaces:**

Consumes: Task 1 helpers and `ouc_common.IS_WINDOWS`, `named_mutex_lock`, `run_hidden`.

Produces in `src/tor_manager.py` (Linux dispatch guarded by `IS_LINUX = sys.platform.startswith("linux")`; Windows branches call existing code unchanged):
- `linux_tor_binary() -> Path | None` — only `TOR_LINUX_DIR / "tor" / "tor"` if executable file; `find_tor_exe()` returns this on Linux and never searches PATH/system Tor/Tor Browser.
- `parse_tor_bootstrap_pct(log_text: str) -> int` — last `Bootstrapped (\d+)%` clamp 0–100, default 0.
- `linux_tor_command(exe: Path, data_dir: Path, geoip_dir: Path, log_file: Path) -> list[str]`
  returning `[str(exe), "SocksPort", "127.0.0.1:9250", "ControlPort", "127.0.0.1:9251", "CookieAuthentication", "1", "DataDirectory", str(data_dir), "GeoIPFile", str(geoip_dir/"geoip"), "GeoIPv6File", str(geoip_dir/"geoip6"), "ClientOnly", "1", "Log", f"notice file {log_file}"]`.
- `_linux_proc_cmdline(pid: int) -> list[str]` (NUL split `/proc/<pid>/cmdline`), `_linux_proc_starttime(pid: int) -> int | None` (field 22 after final `) ` in `/proc/<pid>/stat`), `_linux_pid_matches_tor(pid: int, meta: dict) -> bool` (executable path equals managed binary, `--DataDirectory`/`DataDirectory` value normalizes to meta data dir, recorded starttime matches), `read_linux_tor_meta() -> dict`, `_write_linux_tor_meta(pid: int, data_dir: Path) -> None`, `_find_managed_linux_tor_pid() -> int | None`.
- `_wait_for_linux_tor_bootstrap(proc, log_file: Path, timeout: float = TOR_BOOTSTRAP_TIMEOUT) -> tuple[bool, str]` — parse log percent until 100%, process exits, or timeout.
- Public dispatch updates: `get_active_tor_target()` on Linux returns `("127.0.0.1", 9250)` only when `test_socks5_alive(9250)` and managed pid validates, else `None`; `is_portable_tor_running()` on Linux means validated managed process exists; `start_portable_tor()` on Linux takes `named_mutex_lock("OpencodeUnlimitedTorOp", timeout=30.0)` + `_TOR_LOCK`, creates `data`/log with `0700` dirs, launches `subprocess.Popen(cmd, stdin=DEVNULL, stdout=log_handle, stderr=STDOUT, start_new_session=True, close_fds=True)`, writes meta, waits bootstrap (stops failed process); `stop_portable_tor()` sends `SIGTERM` only to validated managed PID, waits ≤5s, then `SIGKILL`, removes pid/meta; `get_tor_exit_info(target=None, timeout=8.0)` on Linux probes only `https://api.ipify.org` then `https://api64.ipify.org` through managed SOCKS5 (no direct, no `api6` first); `ensure_portable_tor_healthy()` starts if managed binary exists and not healthy, records errors/backoff in `TOR_REPAIR_STATE_FILE`, never downloads; `rotate_tor_circuit()` on Linux ensures healthy, records old exit, authenticates and signals NEWNYM.
- `linux_control_cookie_path() -> Path` — only `TOR_LINUX_DIR / "data" / "control_auth_cookie"`.
- `linux_control_auth(cookie: Path | None = None, timeout: float = 3.0) -> socket.socket | None` — connects `127.0.0.1:9251`, reads cookie bytes, sends `AUTHENTICATE <hex>\r\n`, returns socket only on `250 ` response, else closes/returns `None`; closed by caller.
- `signal_tor_newnym(control_port: int | None = None) -> bool` — on Linux uses `linux_control_auth()` and sends `SIGNAL NEWNYM\r\n`; never null-auth or Windows cookie locations.
- `_rotate_linux_tor_locked() -> tuple[bool, str]`: old exit required; NEWNYM; poll through managed Tor SOCKS up to 25s (1.0s interval) until exit IP differs; retry ONE NEWNYM if unchanged; if still unchanged perform clean managed restart (same data dir) and poll; return failure without touching WARP/direct if no verified new exit.

- [ ] **Step 1: Write failing daemon/rotation tests** in `tests/test_linux_tor.py`:

```python
@mock.patch.object(tm, "IS_LINUX", True)
class LinuxTorDaemonTests(unittest.TestCase):
    def test_command_has_dedicated_ports_cookie_clientonly_geofiles(self):
        cmd = tm.linux_tor_command(Path("/x/tor/tor"), Path("/x/data"), Path("/x/tor"), Path("/x/tor.log"))
        joined = " ".join(cmd)
        for needle in ("SocksPort 127.0.0.1:9250", "ControlPort 127.0.0.1:9251",
                       "CookieAuthentication 1", "ClientOnly 1", "DataDirectory /x/data"):
            self.assertIn(needle, joined)

    def test_bootstrap_pct_parses_last_value(self):
        self.assertEqual(tm.parse_tor_bootstrap_pct("Bootstrapped 10%\nBootstrapped 100%"), 100)

    def test_pid_match_rejects_foreign_or_reused_pid(self):
        meta = {"pid": 42, "starttime": 111, "data_dir": "/x/data", "exe": "/x/tor/tor"}
        with mock.patch.object(tm, "_linux_proc_starttime", return_value=111), \
             mock.patch.object(tm, "_linux_proc_cmdline", return_value=["/x/tor/tor", "DataDirectory", "/x/data"]):
            self.assertTrue(tm._linux_pid_matches_tor(42, meta))
        with mock.patch.object(tm, "_linux_proc_starttime", return_value=999):
            self.assertFalse(tm._linux_pid_matches_tor(42, meta))

    def test_start_is_posix_detached_and_stop_refuses_foreign_pid(self):
        # patch Popen/Popen.wait, _wait_for_linux_tor_bootstrap, proc helpers, meta path
        # assert start_new_session=True, stdin is DEVNULL, no shell
        # foreign cmdline: stop_portable_tor does not call os.kill/os.killpg

    def test_active_target_and_exit_probe_use_only_managed_9250(self):
        # patch test_socks5_alive True for 9250 only, no managed pid => None
        # exit probe failure returns empty ip/error and never calls direct urlopen

    def test_rotate_success_retry_and_clean_restart_fallback(self):
        # success: old 1.1.1.1 -> 2.2.2.2, asserts NEWNYM control exchange
        # retry: same exit twice -> second NEWNYM -> different exit
        # fallback: unchanged after retry -> stop/start then new exit; all failure: (False, ...)

    def test_rotate_failure_never_calls_warp_or_direct(self):
        # patch rotation failure; assert proxy_chain/warp functions not called
```

- [ ] **Step 2: Run to red**

Run: `python3 -m unittest discover -s tests -p 'test_linux_tor.py' -v`
Expected: new daemon tests fail with `AttributeError`/dispatch assertions.

- [ ] **Step 3: Implement Linux process/probe/rotation branches** in `src/tor_manager.py`; keep existing shared helper signatures and Windows tests intact. Use `AT_FDCWD`-free stdlib only (`os.kill`, `os.killpg`), `socket`, `subprocess`, `select`; ensure no thread lock deadlocks when start calls `_wait_for_linux_tor_bootstrap` under lock.

- [ ] **Step 4: Run green**

Run: `python3 -m unittest discover -s tests -p 'test_linux_tor.py' -v`
Expected: all Tor tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/tor_manager.py tests/test_linux_tor.py
git commit -m "feat(linux): manage dedicated Tor daemon, probes, and NEWNYM rotation"
```

---

### Task 3: Mode-authoritative fail-closed routing on Linux

**Files:**
- Modify: `src/proxy_chain.py`, `src/zen_proxy.py`
- Test: `tests/test_linux_routing.py`

**Interfaces:**

Consumes: `ouc_common.IS_WINDOWS`, `LANE_DIR`, Tor helpers.

Produces:
- In `src/proxy_chain.py`: `parse_proxy_entries(raw: str) -> list[tuple[str, int]]` (empty list for empty/unparseable input); keep `parse_proxy_list(raw)` returning entries or legacy default `[("127.0.0.1", 10808)]` for existing callers.
- `open_multi_egress_upstream(host: str, port: int, warp_fallback_fn=None) -> socket.socket`:
  - Linux `tor`: call `get_active_tor_target()`; if absent call `ensure_portable_tor_healthy()` once and re-read; if still absent raise `ConnectionError(f"Could not connect via Tor: {msg}")`; return `open_socks5_tunnel(host, port, target[0], target[1], timeout=10.0)`; on tunnel error raise `ConnectionError(f"Tor upstream failed: {exc}")`; never call `warp_fallback_fn`.
  - Linux `custom`: read `parse_proxy_entries(cfg["custom_proxy"])`; empty → `ConnectionError("Custom proxy pool is empty")`; walk pool using only configured type (`socks5` → `open_socks5_tunnel`, `http` → `open_http_proxy_tunnel`, no SOCKS→HTTP cross-protocol retry); rotate/advance path as existing; if all fail raise `ConnectionError(...)`; never call `warp_fallback_fn`.
  - Linux `warp`/`clean`: require `warp_fallback_fn` and return it; if missing raise `ConnectionRefusedError`.
  - `IS_WINDOWS` keeps existing fallback code path unchanged.
- In `src/zen_proxy.py`:
  - `_open_warp_direct` Linux branch uses only WARP (isolated: pinned-edge SOCKS5 `127.0.0.1:40000`, one auto-heal `ensure_connected()` retry then `ConnectionRefusedError`; tun: adapter/pinned v6 or WARP local SOCKS5 `:40000`, then `ConnectionRefusedError` if unavailable). Remove Tor/direct fallback and all `strict_proxy.flag` / `OUC_ALLOW_DIRECT` gates on Linux; keep legacy behavior in `_open_warp_direct_windows(...)` guarded by `IS_WINDOWS`.
  - `_open_upstream`: loopback only direct; `tor`/`custom` call `open_multi_egress_upstream(clean_host, port, None)` and propagate errors (no `_open_warp_direct` catch); `warp`/`clean` call `_open_warp_direct`; unknown mode fails closed via `ConnectionRefusedError`.
- Remove Linux use of `strict_proxy.flag`, `OUC_STRICT_PROXY`, `OUC_ALLOW_DIRECT` from routing modules.

- [ ] **Step 1: Write failing routing tests** in `tests/test_linux_routing.py`:

```python
class ProxyChainRoutingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.lane = Path(self.tmp.name)
        self.patches = [mock.patch.object(pc, "IS_WINDOWS", False),
                        mock.patch.object(pc, "LANE_DIR", self.lane),
                        mock.patch.object(pc, "EGRESS_CONFIG_FILE", self.lane / "egress_mode.json")]
        for p in self.patches: p.start(); self.addCleanup(p.stop)

    def test_tor_missing_or_tunnel_error_raises_without_warp_fallback(self):
        (self.lane / "egress_mode.json").write_text('{"mode":"tor"}')
        fallback = mock.Mock()
        with mock.patch.object(pc, "get_active_tor_target", return_value=None), \
             mock.patch.object(pc, "ensure_portable_tor_healthy", return_value=(False, "no tor")):
            with self.assertRaises(ConnectionError): pc.open_multi_egress_upstream("example.com", 443, fallback)
        fallback.assert_not_called()

    def test_custom_configured_type_only_and_no_warp_fallback(self):
        # mode custom, type socks5, two nodes; open_socks5_tunnel raises;
        # open_http_proxy_tunnel and fallback must not be called
        ...

    def test_clean_uses_selected_warp_fn_only(self):
        # mode clean -> calls provided warp fn; missing fn raises
        ...

class ZenProxyRoutingTests(unittest.TestCase):
    def test_tor_failure_propagates_without_warp_or_direct(self):
        # patch proxy_chain.open_multi_egress_upstream -> ConnectionError
        # patch _open_warp_direct + socket.create_connection; assert not called
        ...

    def test_warp_failure_never_falls_back_to_tor_or_direct(self):
        # patch _open_warp_direct -> ConnectionRefusedError; patch tor manager + socket
        # assert tor helpers and socket.create_connection not called
        ...

    def test_loopback_bypasses_and_allow_direct_env_is_ignored(self):
        # env OUC_ALLOW_DIRECT=1, OUC_STRICT_PROXY=0; tor mode still raises
        # loopback call returns socket from socket.create_connection
        ...
```

Also statically assert no `OUC_ALLOW_DIRECT` in Linux branches (grep-style test or direct source inspection with `inspect.getsource`).

- [ ] **Step 2: Run to red**

Run: `python3 -m unittest discover -s tests -p 'test_linux_routing.py' -v`
Expected: existing fallback paths make tests fail because fallback is called/direct opens.

- [ ] **Step 3: Refactor routing** in `src/proxy_chain.py` and `src/zen_proxy.py` as specified; update existing callers if signature compatibility needs `warp_fallback_fn=None`. Do not alter plugin repo or Windows logic.

- [ ] **Step 4: Run routing tests green**

Run: `python3 -m unittest discover -s tests -p 'test_linux_routing.py' -v`
Expected: all routing tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/proxy_chain.py src/zen_proxy.py tests/test_linux_routing.py
git commit -m "fix(linux): make active egress authoritative with no cross-provider fallback"
```

---

### Task 4: Shared WARP/Clean profile and authoritative clean endpoint

**Files:**
- Modify: `src/clean_endpoint.py`
- Test: `tests/test_clean_profile.py`

**Interfaces:**

Consumes: `ouc_common.IS_WINDOWS`, `LANE_DIR`, `find_warp_cli`, `run_warp`, `warp_status`, `warp_tunnel_protocol`, `warp_mode`, `warp_scope_ready`, `get_egress_v6`, `write_json_atomic`.

Produces in `src/clean_endpoint.py`:
- `IS_LINUX = platform.system() == "Linux"`
- `CLEAN_ENDPOINT_FILE = LANE_DIR / "clean_endpoint.json"`
- `class CleanProfileError(RuntimeError)`
- `read_clean_endpoint_selection(path: Path | None = None) -> dict` — missing file returns `{"endpoint": None, "updated_at": None}` (`None` = official default). Malformed JSON, non-string endpoint, or endpoint not in `KNOWN_CLEAN_ENDPOINTS` raises `CleanProfileError`; never defaults silently.
- `save_clean_endpoint_selection(endpoint: str | None, path: Path | None = None) -> dict` — validate `None` or known endpoint, write `{"endpoint": endpoint, "updated_at": time.time()}` atomically.
- `remembered_warp_scope(cfg: dict | None = None) -> str` (`"isolated"` default, `"tun"` when configured) and `effective_scope(mode: str, cfg: dict | None = None) -> str` — returns `"tun"` for `"clean"`, otherwise `remembered_warp_scope(cfg)`. Never writes config.
- `effective_warp_profile(mode: str, cfg: dict | None = None, *, path: Path | None = None) -> dict` returning exactly:
  - keys `egress_mode`, `scope`, `protocol`, `warp_mode`, `proxy_port`, `endpoint`.
  - `warp` + remembered `isolated` → `{"egress_mode":"warp","scope":"isolated","protocol":"masque","warp_mode":"proxy","proxy_port":40000,"endpoint":None}`.
  - `warp` + remembered `tun` → `{"egress_mode":"warp","scope":"tun","protocol":"wireguard","warp_mode":"warp","proxy_port":None,"endpoint":None}`.
  - `clean` → `{"egress_mode":"clean","scope":"tun","protocol":"wireguard","warp_mode":"warp","proxy_port":None,"endpoint":<saved endpoint or None>}`, regardless of remembered `warp_scope`; reading a corrupt/invalid saved endpoint raises `CleanProfileError`.
- `snapshot_warp_profile(mode: str | None = None, cfg: dict | None = None) -> dict` — profile plus `"connected": bool` from `warp_status()`; mode from argument or current `get_egress_config()["mode"]`.
- `apply_warp_profile(profile: dict, *, connect: bool = True, verify: bool = True, verify_egress: bool = False, warp_bin: str | None = None) -> tuple[bool, str]` — runs commands in this exact order via `run_warp`: `disconnect`; `tunnel protocol set MASQUE|WireGuard`; `tunnel endpoint set <endpoint>` or `tunnel endpoint reset` when endpoint is `None`; `proxy port 40000` only for isolated; `mode proxy` (isolated) or `mode warp` (tun/clean); `tunnel rotate-keys`; `connect` only when `connect=True`. Verification requires expected connected state, `warp_tunnel_protocol() == profile["protocol"]`, `warp_mode() == profile["warp_mode"]`, and `warp_scope_ready(scope, check_socks=True)` when connected. With `verify_egress=True`, also require non-empty `get_egress_v6(timeout=8.0)`. Any failed command or verification returns `(False, message)`.
- `restore_warp_profile(snapshot: dict) -> tuple[bool, str]` — re-applies snapshot with `connect=snapshot["connected"]`, verifying connected state/profile; when snapshot was disconnected, verify WARP is disconnected instead of requiring egress.
- `ensure_clean_profile(*, verify_egress: bool = False) -> tuple[bool, str]` — build `effective_warp_profile("clean")` (propagating `CleanProfileError` as `(False, ...)`) and call `apply_warp_profile(..., connect=True, verify=True, verify_egress=verify_egress)`. Re-applies the saved endpoint; never substitutes the default on failure.
- Linux wrappers for existing API:
  - `set_custom_endpoint(endpoint: str) -> tuple[bool, str]` — requires a known endpoint. If active mode is `clean`: snapshot, build clean profile with requested endpoint, apply + verify, persist selection only after verification; on any failure restore snapshot (append `"; rollback failed: ..."` when restore fails) and keep the old selection. If active mode is not `clean`: persist selection only and do not run WARP commands.
  - `reset_custom_endpoint() -> tuple[bool, str]` — Linux delegates to `set_custom_endpoint(None)` selection behavior (`None` = official default).
  - `auto_heal_warp_endpoint(timeout: float = 1.0) -> tuple[bool, str]` — benchmark as today, then on Linux call `set_custom_endpoint(fastest_ep)`; no responsive endpoint returns `(False, "No responsive clean endpoints found.")` without writing selection. On Windows all three functions keep their existing behavior unchanged.

- [ ] **Step 1: Write failing profile tests** in `tests/test_clean_profile.py`:

```python
class CleanEndpointSelectionTests(unittest.TestCase):
    def test_missing_is_default_and_round_trip(self):
        p = Path(self.tmp.name) / "clean_endpoint.json"
        self.assertEqual(ce.read_clean_endpoint_selection(p)["endpoint"], None)
        ce.save_clean_endpoint_selection(ce.KNOWN_CLEAN_ENDPOINTS[0], p)
        self.assertEqual(ce.read_clean_endpoint_selection(p)["endpoint"], ce.KNOWN_CLEAN_ENDPOINTS[0])
        ce.save_clean_endpoint_selection(None, p)
        self.assertIsNone(ce.read_clean_endpoint_selection(p)["endpoint"])

    def test_corrupt_or_unlisted_saved_endpoint_raises(self):
        p = Path(self.tmp.name) / "clean_endpoint.json"
        p.write_text("{bad", encoding="utf-8")
        with self.assertRaises(ce.CleanProfileError):
            ce.read_clean_endpoint_selection(p)
        p.write_text('{"endpoint":"evil.example:1","updated_at":1}', encoding="utf-8")
        with self.assertRaises(ce.CleanProfileError):
            ce.read_clean_endpoint_selection(p)

class EffectiveProfileTests(unittest.TestCase):
    def test_warp_scope_memory_and_clean_does_not_overwrite_it(self):
        cfg = {"mode": "warp", "warp_scope": "isolated"}
        self.assertEqual(ce.effective_warp_profile("warp", cfg)["protocol"], "masque")
        clean = ce.effective_warp_profile("clean", cfg, path=self.empty_path)
        self.assertEqual((clean["scope"], clean["protocol"], clean["warp_mode"]), ("tun", "wireguard", "warp"))
        self.assertEqual(ce.remembered_warp_scope(cfg), "isolated")
        self.assertEqual(ce.effective_scope("clean", {"warp_scope": "isolated"}), "tun")
        self.assertEqual(ce.effective_scope("warp", {"warp_scope": "tun"}), "tun")

    def test_clean_uses_saved_endpoint_and_warp_never_does(self):
        p = Path(self.tmp.name) / "clean_endpoint.json"
        ep = ce.KNOWN_CLEAN_ENDPOINTS[1]
        ce.save_clean_endpoint_selection(ep, p)
        self.assertEqual(ce.effective_warp_profile("clean", {}, path=p)["endpoint"], ep)
        self.assertIsNone(ce.effective_warp_profile("warp", {"warp_scope": "tun"}, path=p)["endpoint"])
```

Also include `ApplyProfileTests` with patched `find_warp_cli`/`run_warp`/verification helpers:
- `test_apply_isolated_command_order_and_verify`: profile isolated; assert recorded argv lists contain `disconnect`, `tunnel protocol set MASQUE`, `tunnel endpoint reset`, `proxy port 40000`, `mode proxy`, `tunnel rotate-keys`, `connect` in that order, and verification helpers are called with `"masque"`, `"proxy"`, `"isolated"`. Assert clean profile records `tunnel endpoint set <ep>`, `tunnel protocol set WireGuard`, `mode warp`, `connect` and never `proxy port`.
- `test_apply_failed_verification_returns_false`: `warp_scope_ready` False → `(False, ...)`.
- `test_snapshot_and_restore_warp_profile`: snapshot clean with saved ep and connected False; restore disconnect/does not connect, uses saved ep; rollback failure returns False.
- `test_set_endpoint_inactive_only_persists_without_touching_warp`: mode warp; patch `run_warp`; call `set_custom_endpoint(ep)`; selection file has ep, `run_warp.assert_not_called()`.
- `test_set_endpoint_live_success_persists_after_verify`: mode clean; patch apply/verify true; selection saved and snapshot captured before apply.
- `test_set_endpoint_live_failure_restores_snapshot_and_keeps_old_selection`: start with old ep; force apply/verification failure; restored profile has old ep; selection file still old ep; message mentions verify failure.
- `test_invalid_saved_endpoint_ensure_clean_fails_without_default_apply`: write invalid file, patch apply mock; `ensure_clean_profile()` False and apply mock not called.
- `test_auto_heal_linux_only_persists_choice` / when clean active applies chosen endpoint; no responsive endpoints writes nothing.
- `test_windows_entrypoints_unchanged`: patch `IS_LINUX=False`; mock `run_warp` and assert `set_custom_endpoint` still invokes the legacy WireGuard/connect sequence.

- [ ] **Step 2: Run to red**

Run: `python3 -m unittest discover -s tests -p 'test_clean_profile.py' -v`
Expected: missing `CleanProfileError`/profile helpers fail.

- [ ] **Step 3: Implement in `src/clean_endpoint.py`**

Keep `KNOWN_CLEAN_ENDPOINTS`, `test_endpoint_latency`, and Windows behavior. Extract legacy `set_custom_endpoint`/`reset_custom_endpoint` bodies behind `if not IS_LINUX:` and add Linux selection/profile helpers above them. Use `write_json_atomic` for `clean_endpoint.json`; read current mode via `proxy_chain.get_egress_config()`; no `shell=True`. `apply_warp_profile` must not write `egress_mode.json` or `clean_endpoint.json` — callers own persistence/rollback.

- [ ] **Step 4: Run green**

Run: `python3 -m unittest discover -s tests -p 'test_clean_profile.py' -v`
Expected: all profile and rollback tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/clean_endpoint.py tests/test_clean_profile.py
git commit -m "feat(linux): own shared WARP/Clean profile and saved clean endpoint"
```

---

### Task 5: Mode-aware keeper and guard services

**Files:**
- Modify: `src/warp_keeper.py`, `src/zen_guard.py`
- Test: `tests/test_linux_mode_services.py`

**Interfaces:**

Consumes: `clean_endpoint.effective_scope`, `effective_warp_profile`, `ensure_clean_profile`, `CleanProfileError`, `tor_manager.ensure_portable_tor_healthy`, `rotate_tor_circuit`, `get_egress_v6`.

Produces:
- In `src/warp_keeper.py`:
  - `_scope() -> str` reads current config and returns `clean_endpoint.effective_scope(mode, cfg)`: `clean` always yields `"tun"`; `warp` yields remembered `warp_scope`; never writes `warp_scope`.
  - `_ensure_clean_mode() -> bool` calls `clean_endpoint.ensure_clean_profile()` (no `get_egress_v6` requirement), logs failures, records keeper failure/backoff, returns result. Called from `ensure_connected()` after mutex acquisition when `_egress_mode() == "clean"` (after the fast `_ready(warp_bin, "tun")` check) and from `_repair_scope()` as a guard if mode is `clean`; it must never run WARP isolated/MASQUE repair commands or call `auto_heal_warp_endpoint`.
  - `_repair_scope()` removes the best-effort `auto_heal_warp_endpoint` call on registration failure; keep existing WARP isolated/tun reconnect/re-register steps for mode `warp`. Proxy/direct health is not touched.
  - `main()` dispatches once per tick: `warp`/`clean` may touch WARP as above; `tor` calls only `_ensure_tor_mode()` (managed Tor only, gated by keeper pause); `custom` performs no WARP/Tor mutations. Startup WARP service initialization remains restricted to `startup_mode in ("warp", "clean")`, and startup Tor is ensured when `startup_mode == "tor"`.
  - Existing backoff keys/mutexes (`OpencodeUnlimitedWarpOp`) and `:41987` proxy startup are preserved.
- In `src/zen_guard.py`:
  - In `_rotate`, compute `effective_scope(mode, cfg)` for scope. Tor branch: rotate via `tor_manager` only, clear stored errors, update cooldown/hops/last_hop/current not required, no WARP blacklist or endpoint calls, auto-resume still gated by `auto_resume.py`.
  - Custom branch: `rotate_custom_proxy()` only; no WARP/Tor calls.
  - Clean branch (`mode == "clean"`): record `old_v6 = get_egress_v6(timeout=8.0) or get_warp_local_v6() or ""`, call `ensure_clean_profile()` under `keeper_pause_ctx`; if it fails, do not blacklist/add hop and record failed attempt. Re-read `new_v6 = get_egress_v6(timeout=8.0) or get_warp_local_v6() or ""`; success requires non-empty new address differing from old (`new_v6 != old_v6`), otherwise treat as failed rotation. Never call `hop_once`, never reset endpoint to default, never use MASQUE expectation. On success update blacklist/current/hops/cooldown exactly like WARP branch and reapply saved endpoint remains in force.
  - WARP branch remains existing `/64` hop logic using effective remembered scope for mode `warp`.
  - `_dispatch_auto_resume` remains a no-op when `is_auto_resume_enabled()` is False.

- [ ] **Step 1: Write failing service tests** in `tests/test_linux_mode_services.py`:

```python
class KeeperModeTests(unittest.TestCase):
    def test_scope_clean_is_tun_and_warp_remembers_scope(self):
        with mock.patch.object(wk, "get_egress_config", return_value={"mode": "clean", "warp_scope": "isolated"}):
            self.assertEqual(wk._scope(), "tun")
        with mock.patch.object(wk, "get_egress_config", return_value={"mode": "warp", "warp_scope": "tun"}):
            self.assertEqual(wk._scope(), "tun")

    def test_ensure_connected_clean_uses_saved_profile_only(self):
        # patch _egress_mode -> clean, _ready -> False, _ensure_warp_service -> False,
        # backoff 0, named_mutex_lock acquired, ensure_clean_profile -> (False, "saved endpoint refused")
        # assert ensure_clean_profile called, run_warp/warp_apply_scope/auto_heal not called
        ...

    def test_repair_scope_registration_failure_never_auto_heals(self):
        # patch _ready False, run_warp, warp_apply_scope, warp_reregister -> (False, "err"),
        # auto_heal mock; assert not called.
        ...

    def test_main_dispatches_tor_and_custom_without_warp_calls(self):
        # call one loop iteration using side-effect time.sleep raising StopIteration,
        # patch config mode tor then custom; assert _ensure_tor_mode only in tor,
        # ensure_connected/run_warp not called in either.
        ...

class GuardModeTests(unittest.TestCase):
    def test_clean_rotation_reapplies_saved_endpoint_and_requires_new_ip(self):
        # cfg mode clean, scope isolated (must compute tun), old 2606:1::1, new 2606:2::1
        # patch ensure_clean_profile -> (True, "ok"), get_egress_v6 side_effect [old, new],
        # hop_once mock, _save_state/_maybe_auto_deep_reset/_dispatch_auto_resume mocks
        # assert ensure_clean_profile called, hop_once not called, hops incremented, no default reset
        ...

    def test_clean_rotation_failure_or_unchanged_ip_does_not_count_hop(self):
        # ensure_clean_profile False OR new == old; hops unchanged, failed attempt recorded,
        # old endpoint selection retained; no auto-heal/default endpoint commands.
        ...

    def test_tor_and_custom_never_touch_warp_blacklist_or_endpoint(self):
        # patch rotate_tor_circuit / rotate_custom_proxy success; assert
        # _blacklist_add, run_warp, ensure_clean_profile, hop_once not called;
        # hops increment and stored cleanup happens.
        ...

    def test_auto_resume_stays_off_when_flag_false(self):
        # patch is_auto_resume_enabled False; resume_active_session mock; assert not called.
        ...
```

- [ ] **Step 2: Run to red**

Run: `python3 -m unittest discover -s tests -p 'test_linux_mode_services.py' -v`
Expected: clean scope/ensure/rotation assertions fail against current WARP-only branches.

- [ ] **Step 3: Implement keeper/guard integration** in `src/warp_keeper.py` and `src/zen_guard.py`. Import clean helpers lazily inside functions to avoid circular imports and keep Windows paths untouched. Route Linux clean mode through `ensure_clean_profile` only; do not alter `TICK_SECONDS`, backoff thresholds, or Windows-only code.

- [ ] **Step 4: Run service tests and existing guard tests green**

Run: `python3 -m unittest discover -s tests -p 'test_linux_mode_services.py' -v`
Run: `python3 -m unittest discover -s tests -p 'test_zen_guard.py' -v`
Expected: both suites pass.

- [ ] **Step 5: Commit**

```bash
git add src/warp_keeper.py src/zen_guard.py tests/test_linux_mode_services.py
git commit -m "feat(linux): make keeper and guard mode-aware for Tor, custom, and clean WARP"
```

---

### Task 6: Unified hop state and Ctrl+E fresh-egress handshake

**Files:**
- Modify: `src/zen_hop.py`, `src/linux_lane.py`
- Test: `tests/test_zen_hop.py`, update `tests/test_linux_lane_restart.py`

**Interfaces:**

Consumes: `ouc_common.LANE_DIR`, `write_json_atomic`, `keeper_pause_ctx`, `get_egress_v6`, `get_warp_local_v6`, `normalize_v6_64`, `hop_once`, `find_warp_cli`; `clean_endpoint.ensure_clean_profile`; `tor_manager.rotate_tor_circuit`, `get_tor_exit_info`; `proxy_chain` mode/config/custom helpers; `opencode_db.strip_free_limit_errors`.

Produces in `src/zen_hop.py`:
- `HOP_STATE_FILE = LANE_DIR / "hop_state.json"`.
- `_proc_start_ticks(pid: int) -> int | None` reading field 22 of `/proc/<pid>/stat`; `write_hop_state(status: str, *, mode: str, started_at: int, old_ip: str = "", new_ip: str = "", error: str = "", finished_at: int | None = None, pid: int | None = None, pid_start: int | None = None, path: Path | None = None) -> dict` writes atomically `{pid, pid_start, mode, status, started_at, finished_at, old_ip, new_ip, error}`; `started_at`/`finished_at` are epoch milliseconds.
- `rotate_active_identity() -> tuple[bool, str, str, str]` returning `(ok, message, old_ip, new_ip)` without writing state:
  - `warp`: existing WARP `/64` hop under `keeper_pause_ctx("zen-hop", seconds=180)`, success only when non-empty `new_v6` differs from non-empty `old_v6` (or old unavailable and new present); clear stored limit errors; message retains fresh `/64`/IPv6 wording.
  - `clean`: `old_v6 = get_egress_v6(timeout=8.0) or get_warp_local_v6() or ""`; under `keeper_pause_ctx` call `ensure_clean_profile()`; on failure return failure; re-read `new_v6`; success only when `new_v6` non-empty and different from `old_v6`. Never call `hop_once`, never reset endpoint to default, never fall back to WARP alternate profile.
  - `tor`: `old_ip = get_tor_exit_info().get("ip","")`; call `rotate_tor_circuit()`; `new_ip = get_tor_exit_info().get("ip","")`; success only when rotation succeeded, `new_ip` non-empty, and differs from `old_ip`. No WARP/direct calls.
  - `custom`: parse configured pool; single-node pool succeeds with informational message `"Single-node custom pool — no alternate node to rotate"` (no fresh identity claim); multi-node requires `rotate_custom_proxy()` success and current node changed, returning old/new `host:port`. No Tor/WARP calls.
  - Unknown mode returns failure.
- `main() -> int`: resolve mode, capture `pid=os.getpid()` and `pid_start=_proc_start_ticks(pid)`, `started_at=int(time.time()*1000)`, write `running` state immediately; run rotation inside try/except; always write terminal `done` or `failed` state with `finished_at` and `error`; print message to stdout/stderr; exit 0 only on success. Keep executable CLI behavior (`python3 src/zen_hop.py`).

In `src/linux_lane.py`:
- `HOP_STATE_FILE = LANE_DIR / "hop_state.json"`.
- `_consume_restart_marker_with_ts(path=None, now_ms=None, max_age_ms=30_000, own_pid=None) -> tuple[str | None, int | None]` returning `(session_sentinel_or_None, marker_ts)` with identical freshness/foreign-pid/deletion rules; `_consume_restart_marker(...)` remains wrapper returning only the session.
- `_proc_start_ticks(pid)`, `_hop_process_alive(state) -> bool` (current PID starttime must equal stored `pid_start`; missing `/proc`/mismatch/dead is False), `_read_hop_state(path=None) -> dict | None`.
- `_wait_for_hop(marker_ts: int, timeout_s: float = 75.0, interval_s: float = 0.5, path: Path | None = None) -> tuple[str, dict]` returns `("done"|"failed"|"timeout", state)`. Ignore missing/corrupt state and any state whose `started_at < marker_ts` (stale hop from an earlier restart). Return terminal `done`/`failed` directly. For `running`, treat dead or PID-reused/mismatched process as `("failed", {...error: "hop process exited without a result"})`. On timeout return `("timeout", last_matching_state_or_empty)`.
- Mode-aware probe helpers:
  - `_egress_endpoints_for_mode(mode) -> tuple[str, ...]`: `warp`/`clean` → `("https://api6.ipify.org", "https://api.ipify.org")`; `tor`/`custom` → `("https://api.ipify.org", "https://api64.ipify.org")`; unknown → empty.
  - `_probe_via_lane(url, timeout=5.0) -> str` using `urllib.request.ProxyHandler` for `http` and `https` to `http://127.0.0.1:<SERVICE_PROXY_PORT>` only (never direct); `_probe_lane_ip(mode, timeout=5.0) -> str` tries mode endpoints and returns first non-empty body.
  - `_fresh_egress_ok(mode=None, hop_state=None) -> bool`: mode from `get_egress_config()` when omitted; require non-empty lane IP; for Tor require `get_tor_exit_info().get("ip")` equals lane IP and, when `hop_state["new_ip"]` is non-empty, equals it too; for other modes reachable IP is sufficient. No direct network calls.
  - `_egress_ready()` delegates to `_fresh_egress_ok()` for backward compatibility.
- `_wait_for_fresh_egress(check=None, timeout_s=60.0, interval_s=1.0, marker_ts=None) -> bool`:
  - When `marker_ts` is provided, wait for `_wait_for_hop(marker_ts, timeout_s=min(75.0, max(timeout_s, 5.0)))`; on `failed`/`timeout`, print a clear mode-specific error that the identity rotation did not complete and return False immediately (the caller still relaunches because the lane is fail-closed). On `done`, poll fresh mode-aware egress (including hop `new_ip` constraints).
  - Poll `check or (lambda: _fresh_egress_ok(hop_state=hop_state))` until ready or timeout; use a mode-specific waiting message (Tor circuit/Tor exit equality, WARP/Clean egress, Custom proxy) and timeout message `opening anyway (fail-closed)`. Preserve `check=` and positional `(check, timeout_s, interval_s)` call compatibility.
- `_supervise(args, run_once, wait_fn=None)`: consume marker via `_consume_restart_marker_with_ts(own_pid=os.getpid())`; if session is None return rc; apply session; call `wait(marker_ts)` (fall back to `wait()` only when `wait_fn` accepts no arg is NOT required — update tests/callers to optional arg). Startup marker path in `main()` uses `_consume_restart_marker_with_ts()` and calls `_wait_for_fresh_egress(marker_ts=startup_ts)`.

- [ ] **Step 1: Write failing hop tests** in `tests/test_zen_hop.py`:

```python
class ZenHopModeTests(unittest.TestCase):
    def test_clean_rotation_reapplies_saved_endpoint_and_rejects_same_ip(self):
        # patch get_egress_v6 side_effect ["2606:1::1", "2606:2::1"],
        # keeper_pause_ctx contextmanager, ensure_clean_profile -> (True, "ok"), hop_once mock
        # assert ok True, old/new returned, hop_once not called
        # second case new == old => ok False

    def test_tor_rotation_requires_new_verified_exit(self):
        # patch get_tor_exit_info side_effect [{"ip":"1.1.1.1"},{"ip":"2.2.2.2"}],
        # rotate_tor_circuit -> (True,"rotated")
        # assert (True, ..., "1.1.1.1", "2.2.2.2"); unchanged exit => False

    def test_custom_single_node_is_informational_and_multi_node_requires_change(self):
        # cfg custom_proxy single node -> ok True message mentions single-node
        # two nodes, get_current_custom_proxy side effects (a,0,2),(b,1,2), rotate_custom_proxy True
        # => ok True old a new b; unchanged => False

    def test_warp_rotation_keeps_existing_fresh_v6_semantics(self):
        # patch get_egress_v6/get_warp_local_v6/hop_once new different -> ok
        # hop_once None -> fail

    def test_main_always_writes_terminal_hop_state(self):
        # patch HOP_STATE_FILE to temp, rotate_active_identity -> success then raise
        # assert running write occurred (capture write_hop_state mocks) and final status done/failed
        # exception case returns 1 and failed error is persisted; pid_start captured
```

- [ ] **Step 2: Write failing lane handshake tests** appended to `tests/test_linux_lane_restart.py`:

```python
class HopStateHandshakeTests(unittest.TestCase):
    def test_wait_for_hop_ignores_stale_and_reused_pid_states(self):
        # temp path; stale state started_at < marker_ts; then matching running
        # patch _proc_start_ticks -> 999 while state pid_start 111 => ("failed", ...)
        # patch matching start -> still running until timeout => ("timeout", ...)

    def test_wait_for_hop_returns_done_and_failed(self):
        # write done {started_at: marker_ts, ...} => ("done", state)
        # write failed => ("failed", state)

    def test_fresh_egress_uses_mode_specific_endpoints_and_tor_equality(self):
        # patch _probe_lane_ip / get_tor_exit_info / get_egress_config
        # warp tries api6 then api; tor/custom tries api then api64
        # tor lane ip mismatch exit or hop new_ip => False; equal => True
        # warp/clean reachable => True; proxy empty => False (never direct)

    def test_wait_for_fresh_egress_marker_waits_for_hop_then_checks_egress(self):
        # patch _wait_for_hop -> ("done", {"new_ip":"2.2.2.2"}),
        # _fresh_egress_ok returns True after two polls => True and messages include Tor/reopen
        # failed hop => returns False without polling _fresh_egress_ok

    def test_supervise_passes_marker_ts_to_wait_and_relaunches(self):
        # marker ts NOW_MS; wait_fn(ts=None) records ts and asserts ts == NOW_MS
        # update existing fakes to accept optional ts and verify startup marker path passes ts
```

Update existing `SuperviseTests`/`WaitForFreshEgressTests` monkeypatches to patch `_consume_restart_marker_with_ts` (or keep `_consume_restart_marker` assertions passing) and change `wait_fn` signatures to `lambda marker_ts=None: ...`, and `events.append(("wait", marker_ts))` where checking propagation.

- [ ] **Step 3: Run to red**

Run: `python3 -m unittest discover -s tests -p 'test_zen_hop.py' -v`
Run: `python3 -m unittest discover -s tests -p 'test_linux_lane_restart.py' -v`
Expected: missing hop-state/marker-with-ts and WARP-only assumptions fail.

- [ ] **Step 4: Implement mode-aware hop and shim handshake** in `src/zen_hop.py` and `src/linux_lane.py`. In `linux_lane`, build proxy opener explicitly per probe; never call `urllib.request.urlopen` without the lane proxy. Ensure marker is still consumed before waiting and hop state writes are atomic. Preserve `--session`/`--continue` application, close-all `presserPid` behavior, and fail-closed startup error path.

- [ ] **Step 5: Run new and existing lane tests green**

Run: `python3 -m unittest discover -s tests -p 'test_zen_hop.py' -v`
Run: `python3 -m unittest discover -s tests -p 'test_linux_lane_restart.py' -v`
Expected: all hop, marker, session, supervise, and wait tests pass.

- [ ] **Step 6: Commit**

```bash
git add src/zen_hop.py src/linux_lane.py tests/test_zen_hop.py tests/test_linux_lane_restart.py
git commit -m "feat(linux): mode-aware hop state and Ctrl+E fresh-egress handshake"
```

---

### Task 7: Control state layer (`src/linux_control.py`)

**Files:**
- Create: `src/linux_control.py`
- Create: `tests/test_linux_control.py`

**Interfaces:**
- Consumes: `ouc_common` paths/constants and `get_egress_config`, `get_current_custom_proxy`; `clean_endpoint` selection/profile helpers; `tor_manager` status/setup helpers; `opencode_db.strip_free_limit_errors(dry_run=True)`; `linux_lane._find_real_opencode` conventions.
- Produces:
  - `ROOT = Path(__file__).resolve().parents[1]`, `LINUX = os.name == "posix"`, `EGRESS_TTL_SECONDS = 17.0`, `DOCTOR_CACHE_SECONDS = 10.0`, `LOG_TAIL_LINES = 75`.
  - `invalidate_caches() -> None`, `clear_local_caches() -> None`.
  - `probe_egress(force: bool = False) -> dict` with keys `ip,family,prefix64,provider,verified,checking,error,ts`.
  - `get_state_local() -> dict`, `get_state(force_egress: bool = False) -> dict`.
  - Section shapes are frozen: `overall{level,label,detail}`, `mode`, `egress`, `services{keeper,guard,proxy_port}` (each service `{active,enabled,unit}`), `warp{installed,connected,protocol,mode,effective_scope,remembered_scope,adapter_v6,socks_ready,status_text}`, `tor{installed,version,running,bootstrapped,bootstrap_pct,ports,exit_ip,family,checking,error,setup}`, `custom{type,nodes,current_index,current_node}`, `clean{selected_endpoint,effective_endpoint,known,test_results,error}`, `lane{pinned_edge,edge_override,fail_closed,auto_resume,shim_wired}`, `guard{hops,blacklist_count,last_hop,cooldown,auto_deep_resets,current}`, `db{stored_errors,summary}`, `logs{tails}`, `doctor{cached}`. `lane.fail_closed` is always `True`. No strict flag, quota, or context-percent field exists.

**Design basis (Review Focus 5):**
- All external egress checks go through the lane proxy `127.0.0.1:<SERVICE_PROXY_PORT>` with an explicit proxy opener. A Tor exit-IP probe may go through the managed Tor SOCKS port (`9250`) only. Nothing ever calls a URL directly from this module.
- Mode-aware endpoint order matches Task 6: `warp`/`clean` try `https://api6.ipify.org` then `https://api.ipify.org`; `tor`/`custom` try `https://api.ipify.org` then `https://api64.ipify.org`.
- In `tor` mode the lane-observed IP must equal the managed Tor exit IP (`tor_manager.get_tor_exit_info()`). A mismatch is `verified: False` with a clear error, not a green status.
- A local-only poll never blocks on network. External probes use a 17 s TTL keyed by `(mode, mode_generation, egress_generation)`, coalesce concurrent callers, and `force=True` bypasses the TTL once.

- [ ] **Step 1: Write failing state/probe tests**

```python
class EgressProbeTests(unittest.TestCase):
    def test_warp_and_clean_try_api6_then_api_via_lane_proxy(self):
        # patch _lane_get_json(url, timeout=...) recording URLs and returning
        # {"ip": "2a09:...", "family": "ipv6"} for api6
        # assert warp/clean URLs == ["https://api6.ipify.org"] and provider == "warp"
        # when api6 raises, assert api.ipify.org is tried and proxy opener still used

    def test_tor_requires_lane_ip_to_equal_managed_tor_exit(self):
        # mode tor; patch _lane_get_json -> {"ip":"185.1.1.1"}, tor exit info -> {"ip":"185.1.1.1"}
        # assert verified True, provider "tor", ip "185.1.1.1"
        # change exit to "185.2.2.2" => verified False, error mentions mismatch

    def test_proxy_down_is_bad_and_never_falls_back_direct(self):
        # patch _lane_get_json to raise OSError; patch urllib.request.build_opener
        # assert verified False; assert the only opener handler proxy is 127.0.0.1:41987
        # and no handler with ProxyHandler({}) was constructed

    def test_ttl_cache_force_and_mode_change_invalidate(self):
        # two probes inside TTL => one network call; force=True => second call
        # set_egress_config mode tor => cache key changes and new endpoints used

class StateAssemblyTests(unittest.TestCase):
    def test_state_sections_and_defaults_from_temp_lane(self):
        # temp LANE_DIR with default egress_mode.json + auto_resume.flag "0"
        # local state has fail_closed True, auto_resume False, clean selected None,
        # services keys, guard/db/logs/doctor keys; mode == "warp"

    def test_auto_resume_off_is_default_and_never_flipped_by_state(self):
        # missing flag => auto_resume False; file "1" => True; reading state does not write

    def test_guard_and_db_summaries_are_read_only_and_safe(self):
        # malformed guard state does not raise; strip_free_limit_errors(dry_run=True)
        # mocked; summary carries counts only; db file bytes unchanged

    def test_logs_return_last_75_lines_and_bound_huge_files(self):
        # write 5000-line guard.log with invalid UTF-8; tails["guard"] has <= 75 lines
        # and does not raise; huge file returns bounded last chunk

    def test_legacy_strict_flag_is_ignored(self):
        # write lane/strict_proxy.flag "0" and set OUC_ALLOW_DIRECT=1
        # lane.fail_closed is still True and state has no strict key
```

- [ ] **Step 2: Run to red**

Run: `python3 -m unittest discover -s tests -p 'test_linux_control.py' -v`
Expected: `ModuleNotFoundError: No module named 'linux_control'`.

- [ ] **Step 3: Implement the state layer** in `src/linux_control.py`:
  - Keep modules importable headlessly; only stdlib + repo modules; no `gi`, `Gtk`, `tkinter`, or `subprocess` shell strings.
  - `_read_json_safe(path)` returns `None` on missing/corrupt files; `_tail_lines(path, limit=75)` reads a bounded suffix (for example last 256 KiB), decodes with replacement, and returns at most 75 lines.
  - `_systemctl_user_show(unit)` calls `systemctl --user show -p ActiveState -p UnitFileState <unit>` with a short timeout and parses `active`/`enabled`; failure is `{active: False, enabled: False, unit: unit}`.
  - `warp_info(mode, cfg)`: installed via `find_warp_cli()`, status via `warp_status()`, protocol/mode via existing helpers, `effective_scope = effective_scope(mode, cfg)`, `remembered_scope = remembered_warp_scope(cfg)`, adapter v6 via `get_warp_local_v6()` without raising; `socks_ready` is a cheap localhost TCP connect check to `127.0.0.1:40000` only for isolated WARP; status text is honest (“connected”, “disconnected”, “warp-cli missing”).
  - `tor_info(...)`: use Task 1–2 helpers (`linux_tor_binary`, `is_portable_tor_running`, setup state, bootstrap percent, managed ports 9250/9251); never launch or install Tor here.
  - `custom_info(cfg)`: `parse_proxy_entries(cfg)` and `get_current_custom_proxy()` guarded so an empty/invalid pool returns `nodes: []`, `current_node: ""`.
  - `clean_info(mode)`: read selection through `read_clean_endpoint_selection` (capture `CleanProfileError` into `clean.error`), expose known endpoints, effective endpoint (selection when `mode == "clean"`, otherwise `None`), last results file if present.
  - `guard_info()`: read `GUARD_STATE_FILE`; count `blacklist`, compute remaining cooldown from `cooldown_until`, expose numeric fields with safe defaults.
  - `db_info()`: call `strip_free_limit_errors(dry_run=True)`; `stored_errors = cleared + deleted + idle_reset`, `summary` carries the safe counts/error only.
  - `doctor_info()`: cached `linux_doctor.run_checks(...)` result (imported lazily); cache TTL 10 s; never raises into `get_state`.
  - `overall` is derived from verified health: `bad` when the active egress fails verification, required local services are down, or Tor is active and unhealthy; `warn` for degraded-but-using-active-egress conditions such as cooldown/stored errors/legacy auto-resume on; `ok` only when the active mode is verified and services are healthy. Label examples: `Protected · WARP isolated`, `Protected · Tor`, `Offline · fail-closed`.
  - `probe_egress` builds the proxy opener explicitly with `urllib.request.ProxyHandler({"http": proxy, "https": proxy})`; for Tor it also compares against `get_tor_exit_info()`. Never read `OUC_ALLOW_DIRECT`, `strict_proxy.flag`, or `OUC_STRICT_PROXY`.

- [ ] **Step 4: Run state tests green**

Run: `python3 -m unittest discover -s tests -p 'test_linux_control.py' -v`
Expected: all state/probe/cache/read-only tests pass offline.

- [ ] **Step 5: Commit**

```bash
git add src/linux_control.py tests/test_linux_control.py
git commit -m "feat(linux): add mode-aware control state and lane-only egress probes"
```

---

### Task 8: Control actions, transactions and lane defaults (`src/linux_control.py`)

**Files:**
- Modify: `src/linux_control.py`
- Modify: `src/auto_resume.py` (Linux missing-flag default off; atomic flag writes)
- Modify: `src/zen_guard.py`, `src/zen_hop.py` (shared rotation mutex so actions can report busy)
- Modify: `tests/test_linux_control.py`
- Modify: `tests/test_auto_resume.py` only if a Windows expectation needs preserving

**Interfaces:**
- Consumes: `proxy_chain.get_egress_config/set_egress_config/parse_proxy_entries/rotate_custom_proxy/get_current_custom_proxy`, `clean_endpoint` profile/selection helpers, `tor_manager` Linux setup/start/stop/rotate/exit helpers, `ouc_common` locks/atomic writes/`clear_transient_opencode_caches`, `opencode_db.strip_free_limit_errors`, `zen_hop.rotate_active_identity`, `auto_resume.set_auto_resume`, `warp_keeper.ensure_connected`.
- Produces:
  - `ROTATION_LOCK_NAME = "opencode-unlimited-rotation"`, `ACTION_LOCK_NAME = "opencode-unlimited-control-action"`.
  - `perform(action: str, **params) -> dict` returning `{"ok": bool, "message": str}` plus optional `code` (`busy`, `bad_request`, `mode_mismatch`, `tor_not_installed`, `not_found`) and `state` (fresh local state).
  - Supported actions (no strict/escape action exists): `activate_mode(mode)`, `set_warp_scope(scope)`, `rotate_identity()`, `warp_connect()`, `warp_disconnect()`, `repair_warp()`, `reroll_edge()`, `set_edge_override(text)`, `refresh_edge_pool()`, `test_clean_endpoints()`, `apply_clean_endpoint(endpoint)`, `reset_clean_endpoint()`, `auto_heal_clean_endpoint()`, `install_tor()`, `start_tor()`, `stop_tor()`, `rotate_tor()`, `set_custom_proxy(pool, type)`, `rotate_custom_proxy()`, `deep_reset_identity()`, `clear_blacklist()`, `clear_stored_errors()`, `set_auto_resume(enabled)`, `set_service_state(name, run)`, `set_autostart(enabled)`, `open_opencode()`, `open_logs_folder()`, `open_repair()`, `open_uninstall()`.
  - `init_lane_defaults(lane_dir: Path = LANE_DIR) -> dict` and CLI `python3 src/linux_control.py init-lane`.
  - `is_auto_resume_enabled()` on Linux returns `True` only when `lane/auto_resume.flag` exists with trimmed value other than `0`; missing/unreadable is `False` (Windows behavior untouched).

**Action semantics (Review Focus 1, 2, 4):**
- `perform` serializes with `named_mutex_lock(ACTION_LOCK_NAME, timeout=1.0)`; when another action owns it return `code: "busy"`. Guard/hop/rotation actions use the shared `ROTATION_LOCK_NAME`; `perform` waits at most 0.25 s for it and otherwise returns `code: "busy"` without mutating. `zen_guard._rotate` and `zen_hop.main` take the same rotation lock around rotation work.
- Configuration writes use `set_egress_config`/`write_json_atomic`; every persisted mode/selection write is followed by `invalidate_caches()` and a touched `lane/mode_change.json` marker (no keeper restart; proxy reads config per connection).
- `activate_mode(mode)`:
  1. Validate `mode in {"warp","clean","tor","custom"}`.
  2. `tor`: require `linux_tor_binary()` (else `code: "tor_not_installed"`), start/ensure Tor and verify bootstrap; failure keeps old config. Never touch WARP.
  3. `custom`: require `parse_proxy_entries` non-empty, allowed type, and at least one node reachable via `_custom_node_reachable(node)` (a direct TCP connect to the proxy node only, never a destination probe); failure keeps old config. Never touch WARP.
  4. `warp`/`clean`: require `find_warp_cli()`; snapshot prior profile with `clean_endpoint.snapshot_warp_profile(mode=old_mode if old_mode in ("warp","clean") else "warp", cfg=old_cfg)`; build/apply target via `clean_endpoint.effective_warp_profile(mode, new_cfg)` and `apply_warp_profile(..., connect=True, verify=True, verify_egress=True)`; require WARP readiness. Persist `egress_mode.json` only after verification. On any failure, including config write failure, call `restore_warp_profile(snapshot)` and keep old config; if restore fails append “degraded: rollback failed” to the message. New config preserves `warp_scope`, custom pool/type, clean selection and all unrelated keys.
  5. After success update in-memory mode generation; Tor/Custom leave WARP daemon untouched.
- `set_warp_scope(scope)`: validate `isolated|tun`; always persist it as remembered preference. If active mode is `warp`, apply via snapshot/profile/verify/rollback; if active is `clean` or `tor`/`custom`, save preference only and do not touch WARP.
- Shared-WARP actions (`warp_connect`, `warp_disconnect`, `repair_warp`, live Clean endpoints) return `code: "mode_mismatch"` unless active mode is `warp`/`clean` matching the panel rule. `warp_connect` applies the active WARP/Clean effective profile, verifies, rolls back on failure; `warp_disconnect` runs `warp-cli disconnect` only in WARP/Clean mode; `repair_warp` calls `warp_keeper.ensure_connected(force=True)` and reports its result.
- Clean actions delegate to Task 4 wrappers: `test_clean_endpoints` only benchmarks and stores `last_test_results` in memory/cache (no selection change, no WARP mutation); `apply_clean_endpoint`, `reset_clean_endpoint`, `auto_heal_clean_endpoint` persist-only when Clean is inactive and run the transactional profile path when Clean is active.
- Tor actions: `install_tor` calls `run_linux_tor_install()` (explicit user request only, never automatic here); `start_tor`, `stop_tor`, `rotate_tor` call managed process helpers only.
- Custom actions: `set_custom_proxy` validates and writes `custom_proxy`/`custom_type` preserving other config keys; active custom mode resets proxy index through `parse_proxy_entries`/index file and keeps lane live (proxy reads per connection); `rotate_custom_proxy` calls `proxy_chain.rotate_custom_proxy()`.
- Edge actions write `lane/edge_override.txt` (`auto` or validated IPv6/host) and `lane/edge_reroll` atomically; `refresh_edge_pool` calls `fetch_opencode_aaaa_pool()` and reports count.
- `clear_blacklist` resets guard blacklist/current/current prefix under `state_file_lock`; `clear_stored_errors` calls `strip_free_limit_errors()`; `deep_reset_identity` clears transient caches (`clear_transient_opencode_caches`), stored limit errors, guard blacklist/hop/deep-reset fields, and edge override (`auto`), then calls `rotate_active_identity()` while preserving chats/projects/unrelated files.
- `set_auto_resume(True)` writes flag atomically; GUI owns the confirmation. `set_service_state` accepts only `keeper`/`guard` and runs `systemctl --user start|stop opencode-unlimited-<name>.service`; `set_autostart` runs `enable|disable` on both units. Return non-zero output as `ok: False` with stderr.
- Launchers use explicit argv: `open_opencode` → `["kitty", "-e", str(Path.home()/".local/bin/opencode")]`; `open_logs_folder` → `["xdg-open", str(DEST_DIR/"logs")]`; `open_repair` → `["kitty", "-e", str(DEST_DIR/"install.sh")]`; `open_uninstall` → `["kitty", "-e", str(DEST_DIR/"uninstall.sh")]`. Check target exists; spawn detached with `Popen` and no shell. GUI asks confirmation before uninstall/repair-sensitive actions.
- `init_lane_defaults` creates `lane/` and writes default `egress_mode.json` only when missing, writes `auto_resume.flag` `"0\n"` only when missing, and touches nothing else. CLI invoked by `install.sh`.

- [ ] **Step 1: Write failing action tests**

```python
class ActionTransactionTests(unittest.TestCase):
    def test_activate_tor_missing_bundle_keeps_config(self):
        # old mode warp config; patch linux_tor_binary None
        # res = perform("activate_mode", mode="tor")
        # assert ok False, code tor_not_installed, egress config unchanged

    def test_activate_clean_success_persists_only_after_verify_and_keeps_scope(self):
        # cfg warp/isolated; mock snapshot, effective_warp_profile, apply_warp_profile True,
        # set_egress_config; assert mode clean persisted, warp_scope isolated unchanged

    def test_activate_warp_rolls_back_on_apply_failure_and_config_write_failure(self):
        # apply returns False => restore snapshot called; old mode stays warp
        # apply True then set_egress_config raises => restore called; old config unchanged
        # restore returns False => message contains degraded/rollback

    def test_tor_and_custom_activation_do_not_touch_warp(self):
        # patch run_warp; custom valid node; assert run_warp not called

    def test_set_warp_scope_inactive_saves_only_and_live_rolls_back(self):
        # mode clean -> no run_warp/apply calls, preference updated
        # mode warp -> snapshot/apply called; failed apply restores previous scope

    def test_shared_warp_mutations_rejected_outside_warp_or_clean(self):
        # mode tor; perform("warp_disconnect") -> ok False code mode_mismatch
```

```python
class ActionSafetyTests(unittest.TestCase):
    def test_busy_lock_and_bad_action_do_not_mutate(self):
        # hold rotation lock -> perform("rotate_identity") code busy
        # unknown action -> bad_request; no set_strict attribute/action

    def test_deep_reset_preserves_unrelated_files_and_clears_state(self):
        # temp lane with chat marker file; guard state blacklist/hops; edge_override
        # patch clear_transient_opencode_caches, strip_free_limit_errors, rotate_active_identity
        # assert marker still exists, guard blacklist cleared, edge auto, rotation called

    def test_service_and_autostart_use_systemctl_user_argv(self):
        # patch subprocess.run; set_service_state("keeper", True)
        # assert argv == ["systemctl","--user","start","opencode-unlimited-keeper.service"]
        # set_autostart(False) disables both units; shell=False

    def test_launchers_use_kitty_argv_and_missing_files_error(self):
        # patch Popen/makedirs; assert exact argv for open_opencode/open_repair/open_uninstall
        # open_logs_folder uses xdg-open; missing script -> ok False not_found

    def test_linux_auto_resume_missing_flag_is_off_and_flag_writes_are_atomic(self):
        # temp LANE_DIR no flag -> is_auto_resume_enabled False
        # set_auto_resume(True) -> "1\n"; False -> "0\n"; no temp file left
```

- [ ] **Step 2: Run to red**

Run: `python3 -m unittest discover -s tests -p 'test_linux_control.py' -v`
Expected: missing `perform`, transaction, and missing-flag-default tests fail.

- [ ] **Step 3: Implement actions and the shared locks** in `src/linux_control.py`, `src/auto_resume.py`, `src/zen_guard.py`, `src/zen_hop.py`. Keep `perform` total: catch exceptions and return `{"ok": False, "message": f"{type(exc).__name__}: {exc}"}`. Never call `sudo`, never use `shell=True`, never write `strict_proxy.flag`, and never launch installers directly in-process except `install_tor` (which is the explicit bundled Tor setup). Do not touch live lane files from tests.

- [ ] **Step 4: Run action + auto-resume tests green**

Run: `python3 -m unittest discover -s tests -p 'test_linux_control.py' -v`
Run: `python3 -m unittest discover -s tests -p 'test_auto_resume.py' -v`
Run: `python3 -m unittest discover -s tests -p 'test_zen_guard.py' -v`
Expected: all pass; auto-resume remains default OFF on Linux.

- [ ] **Step 5: Commit**

```bash
git add src/linux_control.py src/auto_resume.py src/zen_guard.py src/zen_hop.py tests/test_linux_control.py tests/test_auto_resume.py
git commit -m "feat(linux): transactional control actions, safe launchers, and fail-closed rotation lock"
```

---

### Task 9: Mode-aware doctor (`src/linux_doctor.py`, `scripts/doctor.sh`)

**Files:**
- Create: `src/linux_doctor.py`
- Modify: `scripts/doctor.sh`
- Create: `tests/test_linux_doctor.py`

**Interfaces:**
- Consumes: `linux_control.get_state(force_egress=True)`; optional injected `state` dict; lane paths; CLI `--json`, `--no-color`.
- Produces:
  - `run_checks(state: dict | None = None, lane_dir: Path | None = None) -> list[dict]` with ordered checks `{id, status: "ok"|"warn"|"bad"|"info", label, detail, fix?}`.
  - `format_checks(checks, color: bool = True) -> str` using `✓` (`ok`/`info`), `!` (`warn`), `✗` (`bad`).
  - `exit_code(checks) -> int` returns `1` only if any `status == "bad"`, else `0`.
  - `main(argv=None) -> int` supports `--json` and `--no-color`.
- `scripts/doctor.sh` is a thin executable wrapper resolving `DEST=${OUC_DEST:-$HOME/.local/share/opencode-unlimited}` and running `python3 "$DEST/src/linux_doctor.py" "$@"`; if the installed module is missing it prints a clear “reinstall opencode-unlimited” error and exits 1. It contains no WARP-only probing logic.

**Check list:**
- Always: keeper/guard services active; lane proxy `127.0.0.1:41987` listening; CLI shim wired (`~/.local/bin/opencode` points at lane shim / real binary discoverable); Waybar integration present (module `custom/unlimited` in config/include + panel helper executable); fail-closed indicator (`lane.fail_closed is True`) and legacy strict flag ignored.
- Active mode-specific:
  - `warp`: `warp-cli` present; connected; effective scope matches remembered scope; access path matches (`isolated` => `127.0.0.1:40000` SOCKS ready; `tun` => WARP adapter IPv6 present); lane egress verified and is Cloudflare/WARP.
  - `clean`: no `warp-cli` missing; effective TUN + WireGuard profile reported by shared helper; saved clean endpoint (or default) matches effective endpoint; saved-selection errors surface as `bad`; Cloudflare lane egress verified; doctor must not expect isolated MASQUE.
  - `tor`: managed bundle installed; managed process running; bootstrap 100%; control/cookie auth/NEWNYM capability reported; exit IP fetched through Tor only; lane egress equals exit IP; no fallback.
  - `custom`: pool non-empty; current node index/current node reachable state from control; lane egress reachable/verified where available.
- Shared health: guard state parseable; stored error count (zero `ok`, non-zero `warn` with clear action); pinned/override edge state; auto-resume flag (off `ok`; on `warn` with “auto-resume is ON”); inactive Tor bundle availability is `info`, not a failure; optional `warp-cli` availability outside WARP/Clean is `info`.

- [ ] **Step 1: Write failing doctor tests**

```python
class DoctorChecksTests(unittest.TestCase):
    def test_tor_mode_checks_exit_equality_and_no_warp_requirement(self):
        state = _state(mode="tor", ...)  # egress ip == tor exit_ip
        checks = ld.run_checks(state)
        by_id = {c["id"]: c for c in checks}
        assert by_id["tor-installed"]["status"] == "ok"
        assert by_id["tor-egress-match"]["status"] == "ok"
        assert all(c["status"] != "bad" for c in checks)
        assert not any("warp-cli" in c["id"] for c in checks if c["status"] == "bad")

    def test_clean_rejects_masque_or_endpoint_mismatch(self):
        state = _state(mode="clean", clean={"selected_endpoint": "ep1", "effective_endpoint": "ep2", "error": ""})
        checks = ld.run_checks(state)
        assert any(c["id"] == "clean-endpoint" and c["status"] == "bad" for c in checks)

    def test_inactive_tor_is_informational_not_bad(self):
        checks = ld.run_checks(_state(mode="warp", tor={"installed": False, ...}))
        tor_unavail = next(c for c in checks if c["id"] == "tor-available")
        assert tor_unavail["status"] == "info"

    def test_auto_resume_on_is_warn_and_bad_sets_exit_1(self):
        checks = ld.run_checks(_state(auto_resume=True))
        assert any(c["id"] == "auto-resume" and c["status"] == "warn" for c in checks)
        self.assertEqual(ld.exit_code([{"status": "warn"}]), 0)
        self.assertEqual(ld.exit_code([{"status": "bad"}]), 1)

    def test_missing_state_uses_control_get_state(self):
        with mock.patch.object(ld.linux_control, "get_state", return_value=_state()) as gs:
            ld.run_checks()
            gs.assert_called_once_with(force_egress=True)

    def test_formatter_uses_symbols_and_script_is_thin_wrapper(self):
        out = ld.format_checks([{"id":"x","status":"ok","label":"X","detail":"d"}], color=False)
        assert "✓ X" in out
        script = (ROOT/"scripts/doctor.sh").read_text()
        assert "linux_doctor.py" in script and "warp status" not in script
```

- [ ] **Step 2: Run to red**

Run: `python3 -m unittest discover -s tests -p 'test_linux_doctor.py' -v`
Expected: missing module and old WARP-only `doctor.sh` assertions fail.

- [ ] **Step 3: Implement doctor and replace `scripts/doctor.sh`**. Use only state/control helpers where possible; any real CLI check must be read-only (`warp-cli --version/status` via existing helpers, port connect, file stat) and never perform network probes outside `linux_control`. Preserve the shebang and executable bit on `scripts/doctor.sh`.

- [ ] **Step 4: Run green + syntax**

Run: `python3 -m unittest discover -s tests -p 'test_linux_doctor.py' -v`
Run: `bash -n scripts/doctor.sh`
Expected: tests pass, syntax check exits 0.

- [ ] **Step 5: Commit**

```bash
git add src/linux_doctor.py scripts/doctor.sh tests/test_linux_doctor.py
git commit -m "feat(linux): mode-aware structured doctor and thin shell wrapper"
```

---

### Task 10: GTK-independent GUI helpers and Waybar JSON producer (`src/linux_gui.py`)

**Files:**
- Create: `src/linux_gui.py`
- Create: `tests/test_linux_gui.py`

**Interfaces:**
- Must import cleanly with no display and without importing `gi`/`Gtk` (all GTK imports stay inside panel-only functions).
- Produces:
  - `MODE_LABELS = {"warp": "WARP", "tor": "TOR", "custom": "CUSTOM", "clean": "CLEAN"}`.
  - `bar_payload(state: dict) -> dict` with exactly `text`, `tooltip`, `class`, `alt`: `text` is `<MODE_LABEL> <dot>` where dot is `●` for verified healthy (`class: "ok"`), `◐` for checking/rotating/cooldown/bootstrapping/degraded (`class: "warn"`), `✕` for unavailable/unverified/error (`class: "bad"`); `alt` is the uppercase mode label; `tooltip` is a compact multi-line plain-text status summary (mode, effective scope/type, egress IP/exit, provider, keeper/guard, hops/cooldown, Tor bootstrap or error, “Click to open control center”). Unknown mode falls back to `WARP` only for label rendering; state must still report its real mode.
  - `BarStateTracker` with `line_for(state: dict, now: float | None = None) -> str | None` returning compact `json.dumps(payload, ensure_ascii=False, separators=(",", ":"))` only when one of `text`/`tooltip`/`class`/`alt` changed from the previous emitted payload; otherwise `None`.
  - `run_bar(interval: float = 2.0, external_ttl: float = 17.0, stream=None) -> int`: non-GTK continuous Waybar producer. Poll `linux_control.get_state_local()` every `interval` seconds; refresh the external probe in a background worker respecting `external_ttl` and triggering immediately when active mode or `hop_state.json` generation changes; flush the latest line to `stream` (default stdout) with newline and flush; exit 0 cleanly on SIGTERM/SIGHUP. It never blocks local updates on the background probe and never prints anything except JSON module lines to stdout.
  - `kitty_command(script: str | Path, *args: str) -> list[str]` returning `["kitty", "-e", str(Path(script).expanduser()), *args]`.
  - `confirmation_for(action: str, **params) -> dict | None` returning `{title, message}` only for disruptive/persistent actions: `deep_reset_identity`, `warp_disconnect`, `stop_tor`, `open_uninstall`, `set_service_state` when `run is False` for `keeper`/`guard`, and `set_auto_resume` when `enabled is True`; all other actions return `None`. Messages must state the concrete effect and irreversibility/off-default as applicable.

- [ ] **Step 1: Write failing helper tests**

```python
class BarPayloadTests(unittest.TestCase):
    def test_mode_health_labels_classes_and_alt(self):
        # verified warp -> "WARP ●", class ok, alt WARP
        # checking tor -> "TOR ◐", class warn
        # failed clean -> "CLEAN ✕", class bad
        # custom verified -> "CUSTOM ●"; unknown mode still renders safely
        # tooltip contains mode, scope/type, egress, keeper/guard, click hint

    def test_json_escaping_and_tracker_dedupes_until_change(self):
        # tooltip with quotes/newline/unicode -> valid round-trip JSON, ensure_ascii False
        # tracker.line_for first returns compact JSON; second identical state returns None
        # change tooltip/class returns new line; alt-only change returns new line

    def test_kitty_command_uses_expanded_path_and_argv(self):
        # kitty_command("~/x.sh", "a b") == ["kitty","-e",str(Path.home()/"x.sh"),"a b"]

    def test_confirmations_only_for_destructive_or_persistent_actions(self):
        # deep_reset_identity/warp_disconnect/stop_tor/open_uninstall/
        # set_service_state(run=False)/set_auto_resume(enabled=True) have title+message
        # start/refresh/rotate/open_opencode/set_auto_resume(False) return None

    def test_module_import_does_not_require_gtk(self):
        # import linux_gui fresh while blocking gi in sys.modules
        # assert "gi" not in sys.modules
```

- [ ] **Step 2: Run to red**

Run: `python3 -m unittest discover -s tests -p 'test_linux_gui.py' -v`
Expected: missing module/helpers fail.

- [ ] **Step 3: Implement the pure helpers and bar loop** in `src/linux_gui.py`. Do not import GTK in this step. Use `threading.Event`/one daemon probe worker, signal handlers installed only in `main`/`run_bar`, and `time.monotonic()` for timers. `run_bar` catches state exceptions so a transient error renders an honest `bad` payload rather than crashing Waybar, and never opens network sockets itself.

- [ ] **Step 4: Run helper tests green**

Run: `python3 -m unittest discover -s tests -p 'test_linux_gui.py' -v`
Run: `python3 -c "import sys; sys.path.insert(0,'src'); import linux_gui; assert 'gi' not in sys.modules"`
Expected: all tests pass and import check exits 0.

- [ ] **Step 5: Commit**

```bash
git add src/linux_gui.py tests/test_linux_gui.py
git commit -m "feat(linux): Waybar bar payload helpers and headless JSON producer"
```

---

### Task 11: GTK3 + layer-shell control center (`src/linux_gui.py`)

**Files:**
- Modify: `src/linux_gui.py`
- Modify: `tests/test_linux_gui.py`

**Interfaces:**
- CLI in `main(argv=None) -> int`: `--bar` (runs Task 10 producer), `--toggle` (single-instance panel toggle), no args/`--panel` (show panel or toggle existing). GTK imports occur only after `--bar` handling.
- `Gtk.Application` id `com.opencodeunlimited.LinuxPanel` with `Gio.ApplicationFlags.HANDLES_COMMAND_LINE`; a second `--toggle` call to the existing instance toggles visibility; first `--toggle` opens visible. `GtkLayerShell` on the overlay layer, anchored top+right, margin-top 32, margin-right 8, width 420, height capped to the selected monitor work area, scrollable body; monitor selection uses Hyprland focused monitor when available else primary; keyboard interactivity enabled on show and released on hide; Escape hides; focus-out hides best effort (guarded against transient child focus). Never steals focus on periodic refresh.
- Pure helper `action_availability(mode: str, action: str) -> tuple[bool, str]` (no GTK) returns disabled reason for shared-WARP mutations when mode is not `warp`/`clean`; setup actions (`install_tor`, `start_tor`, `stop_tor`, `rotate_tor`, saving custom proxy, testing/saving Clean endpoints, `set_warp_scope`) remain available on non-active tabs. Tested headlessly.
- Palette: `#16161a` background, `#d7d7de` text, `#8a8a94` muted, `#7aa2f7` accent, `#9ece6a` green, `#e0af68` amber, `#f7768e` red; JetBrainsMono Nerd Font with Noto Sans fallback, 11–12 px, thin borders, hover/checked/disabled states, opaque (no blur dependency). Inline `Gtk.CssProvider` loaded in the application.

**Layout and behavior (must cover every approved control; no fake switches):**
1. **Header**: title “Opencode Unlimited”, overall status pill colored by `overall.level`, honest label, “last checked” age, refresh button forces external verification in a worker.
2. **Mode tabs** `[WARP] [Tor] [Custom] [Clean]`: click only selects the visible panel; badge marks `state["mode"]`. Each panel has an explicit `Activate <mode>` button that calls `perform("activate_mode", mode=...)`; disabling during pending actions; inline spinner/progress; on failure remain on target tab and show error; old mode/config stays active; on success update active badge. Do not call `activate_mode` from tab clicks, startup, or refresh.
3. **WARP panel**: connection status, protocol/mode, current scope; remembered-scope radios `App-only (isolated)` / `Full TUN` saving preference via `set_warp_scope` (caption “saved for next WARP activation” when mode is not warp); buttons `Connect`, `Disconnect`, `Fix WARP` (shared-WARP mutations disabled unless active mode is WARP/Clean per `action_availability`; Disconnect uses confirmation); pinned-edge section current edge, `Reroll`, override entry with `Set`/`Auto`, `Refresh edge pool`.
4. **Tor panel**: availability/version, managed-engine running state, bootstrap percent/progress, `Start engine`/`Stop engine`, exit IP/family, `Rotate circuit`; if unavailable `Install Tor (official bundle)` with setup state (`downloading`/`verifying`/`extracting`/`done`/`error`), progress bar from setup state bytes/pct, retry button; show explanation that Tor is the only egress once active (no WARP/direct fallback). Controls available even when another mode is active; engine start/stop/rotate never activates Tor mode.
5. **Custom panel**: type selector `SOCKS5`/`HTTP`, multiline pool entry, `Save` (config-only when inactive; validates non-empty parseable pool), `Rotate node`; current node `n/N` + address; fail-closed explanation for empty/all-failed pool.
6. **Clean panel**: explanation that Clean uses WARP WireGuard + Full TUN over a clean endpoint (never MASQUE/isolated, never overwrites remembered WARP scope); endpoint dropdown from known endpoints (plus default), `Ping test` parallel read-only, results list (latency/timeout), `Apply`, `Auto-heal (fastest)` explicit, `Reset to default`. While inactive, Apply/Reset/Auto-heal only validate/persist selection and the caption says so; while active they run the transactional live path. Show saved selection errors verbatim.
7. **Quick actions**: `Rotate now`, `Deep reset`, `Open OpenCode` (`kitty -e ~/.local/bin/opencode`). Use confirmation helper before `deep_reset_identity`; show worker progress/result.
8. **Services & switches**: Keeper and Guard rows each with active/enabled badges and `Run`/`Stop` toggle (`set_service_state`; Stop confirms); `Start at login` toggle (`set_autostart`); locked read-only “Fail-closed egress: always on” indicator (never a toggle, never a strict control); `Auto-resume` toggle default OFF with explicit warning/confirmation when turning ON; CLI shim wired/needs-repair status. No firewall/desktop-proxy fake toggles, no Windows-only UI, no sudo prompt.
9. **Health/stats**: active egress IP/family/prefix or Tor exit; remembered/effective scope or Custom type; guard hops, blacklist count with Clear, cooldown, last hop, auto deep resets, current; stored error count with Clear; DB summary; pinned edge. All values come from `get_state`/`perform` results, never fabricated. Show “checking…” while a probe is pending.
10. **Logs**: tabbed viewer Guard / Keeper / OpenCode / Tor with ~75-line tails, monospace, read-only scroll, refresh with local state; no log writes from GUI.
11. **Diagnostics/footer**: render `state["doctor"]` checklist with status icons/detail/fix; `Copy diagnostics` (clipboard text, no network); `Open logs folder`; `Repair` and `Uninstall` launch the installed scripts via `kitty` after confirmation, never run sudo in the panel. Version/source note and close hint.

**Threading/rules:** All `get_state(force_egress=True)`, `probe_egress`, external `perform` actions, and periodic local state collection run in worker threads; only `GLib.idle_add` mutates widgets. One action at a time in the panel; button feedback via spinner/toast; closing/hiding the panel while a worker runs must not crash, and the worker result is dropped if widgets are gone. Periodic refresh uses local state every 2 s; external state on TTL/refresh. Never use `shell=True` or invoke `sudo`; never write `strict_proxy.flag`. Action results update state/error banner immediately.

- [ ] **Step 1: Add failing pure availability tests to `tests/test_linux_gui.py`**

```python
class ActionAvailabilityTests(unittest.TestCase):
    def test_shared_warp_actions_disabled_outside_warp_or_clean(self):
        ok, why = lg.action_availability("tor", "warp_disconnect")
        assert not ok and "WARP or Clean" in why
        ok, _ = lg.action_availability("clean", "warp_connect")
        assert ok

    def test_setup_actions_available_while_inactive(self):
        for action in ("install_tor", "start_tor", "stop_tor", "set_warp_scope",
                       "test_clean_endpoints", "set_custom_proxy"):
            assert lg.action_availability("warp", action)[0]

    def test_gtk_not_imported_by_helpers(self):
        # import linux_gui and call helpers; assert "gi" not in sys.modules
```

- [ ] **Step 2: Run to red**

Run: `python3 -m unittest discover -s tests -p 'test_linux_gui.py' -v`
Expected: `action_availability` missing.

- [ ] **Step 3: Implement the panel** in `src/linux_gui.py` using PyGObject (`gi.require_version("Gtk","3.0")`, `GtkLayerShell`), with guarded imports and a clear stderr message if GTK/layer-shell packages are absent. Keep all state/action work routed through `linux_control.get_state*`/`perform`; the GUI owns only presentation, confirmations, worker scheduling, and launcher invocations. Use exact palette/typography above. Build widgets once and update labels/states on refresh rather than rebuilding the whole tree (preserve focus/entry text). Pack long panels in `Gtk.ScrolledWindow`.

- [ ] **Step 4: Verify headless tests and GUI startup smoke (no live config mutation)**

Run: `python3 -m unittest discover -s tests -p 'test_linux_gui.py' -v`
Run: `python3 -m py_compile src/linux_gui.py`
Expected: tests pass, compile exits 0. Live panel smoke is deferred to the final live rollout checklist; do not modify live config here.

- [ ] **Step 5: Commit**

```bash
git add src/linux_gui.py tests/test_linux_gui.py
git commit -m "feat(linux): GTK3 layer-shell control center popover"
```

---

### Task 12: Waybar integration helper and installer/uninstaller (`src/linux_waybar.py`, `install.sh`, `uninstall.sh`)

**Files:**
- Create: `src/linux_waybar.py`
- Modify: `install.sh`
- Modify: `uninstall.sh`
- Create: `tests/test_linux_waybar.py`
- Create: `tests/test_linux_install.py`

**Interfaces:**
- Consumes: `LINUX`/paths from `ouc_common`, `linux_control.init_lane_defaults`, `tor_manager` Linux install/stop helpers, stdlib `subprocess` without `shell=True`.
- Produces in `src/linux_waybar.py`:
  - `MODULE_NAME = "custom/unlimited"`, `CSS_START = "/* >>> opencode-unlimited >>> */"`, `CSS_END = "/* <<< opencode-unlimited <<< */"`.
  - `patch_waybar_config(text: str, *, module_name: str = MODULE_NAME, include_path: str) -> str`: preserves comments, whitespace, key order, and unrelated formatting; adds `module_name` as the first entry of `modules-right` if not already present (if `modules-right` is absent, insert it with a sensible existing-indentation object member), and adds `include_path` to `include` if absent (string → array only when another include already exists, array → append, missing → add). If the key already has a malformed/non-array `modules-right` value, raise `ValueError` rather than corrupting the file. Scan outside strings/comments so keys inside strings/comments are ignored.
  - `unpatch_waybar_config(text: str, *, module_name: str = MODULE_NAME, include_path: str) -> str`: removes only those added entries; leaves an existing `include` usable and preserves all other content.
  - `patch_css(text: str, css_block: str) -> str` and `unpatch_css(text: str) -> str`: idempotently add/remove exactly the marker-wrapped block, preserving everything outside it.
  - `waybar_module_json(panel_exec: str) -> str`: snippet containing `"custom/unlimited"` with `exec: "<panel_exec> --bar"`, `return-type: "json"`, `escape: false`, `tooltip: true`, `on-click: "<panel_exec> --toggle"`.
  - CLI `python3 src/linux_waybar.py install|uninstall [--config-dir DIR] [--no-reload]` (default `~/.config/waybar`; resolve `unlimited.jsonc` as an absolute include path). Install: warn/skip if config dir missing; back up `config.jsonc` once to `config.jsonc.bak-opencode-unlimited` only if backup absent; patch config comment-preservingly; write `unlimited.jsonc` atomically; add CSS block to `style.css` (create if needed); reload Waybar with `pkill -USR2 -x waybar` best effort unless `--no-reload`. Uninstall: remove snippet, patch config/CSS to remove owned edits only, reload best effort. Exit 0 on missing config dir with warning, non-zero only on malformed owned config.
- `install.sh` changes:
  - Copy `src/` and `scripts/` as today; also copy shipped `install.sh` and `uninstall.sh` into `$DEST/` preserving executable bits (guard against copying a file onto itself).
  - Replace the unconditional `cat > "$DEST/lane/egress_mode.json"` and direct auto-resume write with `PYTHONPATH="$DEST/src" python3 "$DEST/src/linux_control.py" init-lane`; this creates defaults only when missing and preserves existing `egress_mode.json`, `warp_scope`, custom pool, `clean_endpoint.json`, guard/state and sessions.
  - Install `~/.local/bin/opencode-unlimited-panel` wrapper (`export PYTHONPATH="$DEST/src"` and `exec python3 "$DEST/src/linux_gui.py" "$@"`, chmod +x). Keep the existing hop/doctor/clear/shim helper creation; keep systemd units pointing at `$DEST/src/warp_keeper.py` and `zen_guard.py`.
  - Determine active mode from existing `egress_mode.json` (default `warp` on fresh install). Keep `warp-cli` detection/package installation and sudoers flow where applicable, but **do not** unconditionally register, set MASQUE/proxy mode/port, or `connect` WARP. For active `warp`/`clean`, repair through installed shared helpers (`warp_keeper.ensure_connected(force=True)` with `PYTHONPATH="$DEST/src"`/`OUC_WARP_BIN`; Clean routes through `ensure_clean_profile`), preserving remembered scope and saved Clean endpoint. For active `tor`/`custom`, skip WARP daemon start/configuration/connection entirely (leave any existing WARP install untouched).
  - After source/config/units are installed and restarted, if active mode is `warp`/`clean`, run the shared repair helper above and report honestly; never reset endpoint/scope. Never kill opencode sessions.
  - Attempt Tor setup when the managed binary `$DEST/tor/tor/tor` is absent and `OUC_SKIP_TOR` != `1`: invoke `PYTHONPATH="$DEST/src" python3` calling `tor_manager.run_linux_tor_install()` (using installed package), print concise progress/result; failure is a `warn` and installation continues. `OUC_SKIP_TOR=1` skips with a notice. Never download Tor automatically from keeper/guard.
  - Run `PYTHONPATH="$DEST/src" python3 "$DEST/src/linux_waybar.py" install` (warn/continue on failure) after helpers are in place; if Waybar is not installed this is a harmless warning.
  - Replace the final hard-coded `curl ... api6.ipify.org` verification with the mode-aware installed doctor/probe (`linux_control.get_state(force_egress=True)`/`linux_doctor.py`), so Tor/custom installs are not falsely marked bad for not returning Cloudflare IPv6. Update final hints to mention the top-bar panel, `opencode-unlimited-panel`, and `opencode-unlimited-doctor`; keep `-hop` hint as mode-aware rotation.
- `uninstall.sh` changes (order matters):
  1. Disable/stop and remove the two user units first (as today) so nothing restarts services; restore legacy cleanup.
  2. Stop only owned panel/bar/helper processes whose command line is the installed `$DEST/src/linux_gui.py` or `$DEST/src/linux_waybar.py` (verify command line before killing; never broad `pkill python3`). Kill background `--bar` and panel helper.
  3. If `$DEST/src/tor_manager.py` exists and `$DEST/src` is present, stop only the managed Tor process via `tor_manager.stop_portable_tor()` (no system Tor, no kill by name); then run `linux_waybar.py uninstall` before deleting `$DEST` so Waybar config/CSS/snippet are cleaned.
  4. Restore shim and remove `~/.local/bin/opencode-unlimited-panel`, `-hop`, `-doctor`, `-clear` helpers; remove `$DEST` (including managed Tor bundle/data), sudoers entry, and disconnect WARP as today. Never touch unrelated files, sessions, Waybar edits, or installed packages.

- [ ] **Step 1: Write failing Waybar helper tests** in `tests/test_linux_waybar.py`

```python
class WaybarPatchTests(unittest.TestCase):
    def test_patch_adds_module_to_front_and_include_preserving_comments(self):
        text = '{\n  // keep me\n  "modules-right": ["network", "clock"], // tail\n  "layer": "top"\n}\n'
        out = patch_waybar_config(text, include_path="/home/x/.config/waybar/unlimited.jsonc")
        assert "// keep me" in out and "// tail" in out
        # modules-right array starts with "custom/unlimited" then original entries
        # include string added; idempotent second patch unchanged

    def test_patch_handles_existing_include_string_and_array_without_duplicates(self):
        # existing '"include": "a.jsonc"' -> array includes both paths preserving order
        # existing '"include": ["a", "b"]' -> appends new path once
        # existing path already present -> unchanged

    def test_patch_ignores_keys_inside_strings_and_comments(self):
        # comment/text containing '"modules-right": ["fake"]' does not confuse scanner

    def test_unpatch_removes_only_owned_module_and_include(self):
        # patch then unpatch leaves original unrelated comments/modules/includes intact

    def test_css_block_patch_unpatch_idempotent(self):
        # markers exactly once; unrelated CSS preserved; removing returns original (modulo whitespace)

    def test_cli_install_backup_once_and_uninstall_temp_config(self):
        # temp config-dir with config.jsonc/style.css; install --no-reload creates backup,
        # unlimited.jsonc, module + include + CSS; second install keeps original backup
        # uninstall --no-reload removes owned edits/snippet/CSS and preserves unrelated config
```

- [ ] **Step 2: Write failing installer tests** in `tests/test_linux_install.py`

```python
class InstallPreservationTests(unittest.TestCase):
    def test_init_lane_defaults_preserves_existing_config_and_creates_defaults_only_if_missing(self):
        # temp lane with existing egress_mode.json (clean, remembered scope tun, custom pool),
        # clean_endpoint.json, guard state, auto_resume.flag "0"
        # init_lane_defaults(lane) => files byte-identical
        # empty lane => default warp isolated + auto_resume "0" only

    def test_init_lane_never_creates_clean_endpoint_or_enables_auto_resume(self):
        # empty lane -> no clean_endpoint.json, auto_resume.flag content "0"
        # existing auto_resume.flag "1" stays untouched

    def test_install_script_static_guarantees(self):
        text = (ROOT/"install.sh").read_text()
        assert "linux_control.py\" init-lane" in text or "linux_control.py init-lane" in text
        assert 'cat > "$DEST/lane/egress_mode.json"' not in text
        assert "OUC_SKIP_TOR" in text
        assert "run_linux_tor_install" in text or "install-linux" in text
        assert "linux_waybar.py" in text and "opencode-unlimited-panel" in text
        assert "warp_keeper.ensure_connected" in text
        assert "registration new" not in text or guarded under active warp/clean shared helper
        assert "install.sh" in text and "uninstall.sh" in text  # shipped copies under DEST

    def test_uninstall_script_removes_only_owned_pieces_in_safe_order(self):
        text = (ROOT/"uninstall.sh").read_text()
        # service stop precedes tor stop; linux_waybar.py uninstall precedes DEST removal
        # panel helper removed; no broad pkill python3 / system tor kill
        assert "stop_portable_tor" in text or "tor_manager" in text
        assert "linux_waybar.py" in text and "opencode-unlimited-panel" in text
        assert "pkill python3" not in text and "killall tor" not in text

    def test_shell_scripts_syntax(self):
        for name in ("install.sh", "uninstall.sh", "scripts/doctor.sh"):
            subprocess.run(["bash", "-n", str(ROOT/name)], check=True)
```

- [ ] **Step 3: Run to red**

Run: `python3 -m unittest discover -s tests -p 'test_linux_waybar.py' -v`
Run: `python3 -m unittest discover -s tests -p 'test_linux_install.py' -v`
Expected: missing `linux_waybar` and old overwrite/static assertions fail.

- [ ] **Step 4: Implement helper, then update scripts**. For JSONC edits, implement a small scanner tracking string escapes, `//` line comments, and `/* ... */` block comments to locate top-level key/value spans; operate on spans only. Use `write_json_atomic` (or write temp + `os.replace`) for generated JSON files. `install.sh` must stay runnable via `curl | bash` when `$SRC` is not inside repo (shipped copies available only when source files exist); wrap optional copy with existence checks. Keep `set -u` style, `bash -n` clean, and never use `eval` on user config.

- [ ] **Step 5: Run green and syntax checks**

Run: `python3 -m unittest discover -s tests -p 'test_linux_waybar.py' -v`
Run: `python3 -m unittest discover -s tests -p 'test_linux_install.py' -v`
Run: `bash -n install.sh uninstall.sh scripts/doctor.sh`
Expected: all pass, syntax checks exit 0.

- [ ] **Step 6: Commit**

```bash
git add src/linux_waybar.py install.sh uninstall.sh tests/test_linux_waybar.py tests/test_linux_install.py
git commit -m "feat(linux): Waybar integration and config-preserving install/uninstall"
```

---

## Final Verification and Rollout

- [ ] **Step 1: Run the full offline Python suite**

Run: `python3 -m unittest discover -s tests -v`
Expected: all existing and new tests pass; no test touches live `~/.local/share/opencode-unlimited`, systemd, WARP, Tor, or the network.

- [ ] **Step 2: Run syntax/compile and plugin non-regression checks**

Run: `python3 -m compileall -q src tests`
Run: `bash -n install.sh uninstall.sh scripts/doctor.sh`
Expected: exit 0. Confirm plugin repo is unchanged (`git -C /home/clu/Projects/opencode-unlimited-plugin status --short`); if needed only run existing `node --test test/` and `npx tsc --noEmit` there without edits.

- [ ] **Step 3: Self-review against the approved design**

Review every section of the design against the diff: components, Waybar integration, panel controls, state schema, all actions, Tor provisioning/lifecycle/rotation, no-fallback routing, hop/Ctrl+E handshake, doctor, installer/uninstaller, security, tests. Confirm no `strict` toggle/escape env, no direct network probes, no fabricated quota/context %, no `shell=True`, no sudo in GUI/control, no overwrite of egress/clean/scope/guard state, no untracked `docs/superpowers/` staged or committed. Commit fixes for any gap using a focused commit.

- [ ] **Step 4: Live rollout checklist — only after code review/approval (do not execute during plan/test tasks)**

When approved, back up/inspect existing lane, keep `lane/auto_resume.flag` = `0`, and run the updated `install.sh` to sync the live tree. Verify: existing `egress_mode.json`/scope/custom pool/clean selection/auto-resume unchanged; Waybar shows `custom/unlimited`; panel opens/toggles from bar and Escape; WARP isolated still works and doctor green; install Tor from panel or setup step, verify signature/SHA-256, start/bootstrap, exit IP, lane egress equals Tor exit, proxy fails closed when Tor stops (no direct/WARP leak), rotate produces a new verified exit; Ctrl+E under Tor leaves no old process, waits for fresh exit, reopens last session, guard clears stored errors, auto-resume stays off; switching Clean/WARP preserves saved endpoint/scope and rollback path tested only with mocked/offline failure or safe reversible checks; restore WARP isolated and rerun doctor. Do not run uninstall live unless user explicitly asks.

