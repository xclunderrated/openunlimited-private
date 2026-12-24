# Opencode Unlimited — Linux top-bar control center + Tor egress

Date: 2026-12-21 · Status: approved · Size: project (feature + Linux Tor port)

## Intent

Give the Linux lane the same control center Windows has, living in the top bar:
one right-hand Waybar item shows whether egress is healthy and opens a dark GTK
popover with every OpenCode Unlimited action that applies on Linux. Add the Tor
Network as a real, first-class alternative to Cloudflare WARP, with the same
auto-heal and rotation behavior and stronger guarantees against leaking outside
the selected egress.

In one place the user should be able to see the current mode, egress identity,
service health, guard state, and logs; switch between WARP, Tor, custom proxy
pools, and clean WARP endpoints; rotate identity now; and repair or toggle the
lane without opening a terminal.

## Goals

1. A native Waybar module plus a GTK3 layer-shell popover, using packages
   already installed (Waybar 0.16, PyGObject/GTK 3.24, `GtkLayerShell 0.1`, no
   new GUI toolkit or webview).
2. Full parity, on Linux, with the existing `avatar_ui.py` / `src/ui/index.html`
   controls: status, WARP, Tor, custom proxy pool, clean endpoints, edge pinning,
   guard stats/blacklist, service toggles, auto-resume (default **OFF**), logs,
   doctor, install/repair, uninstall. “Strict mode” becomes the always-on
   fail-closed policy (no toggle is needed).
3. Tor works on Linux out of the box with a user-space official Tor Expert
   Bundle: install/verify, start/stop, bootstrap progress, exit IP, NEWNYM
   rotation with fresh-exit verification, guard/keeper health, doctor, and
   Ctrl+E restart wait.
4. Egress mode is authoritative for **all lane traffic in every mode**: no
   traffic silently falls back to another provider or the direct network when
   the selected one fails. Switching modes is transactional — prerequisites and
   shared WARP state are prepared/verified and rolled back on failure; the old
   mode and config remain in force unless the new one succeeds.
5. The live lane keeps its installed behavior through upgrade: WARP isolated
   remains active, its remembered `warp_scope` preference, `auto_resume.flag`
   stays `0`, custom pool, clean endpoint preference, guard blacklist, edge
   override, and existing chats/sessions are preserved.

## Non-goals / anti-goals

- No system-wide transparent Tor proxy, Tor bridges/obfs4, relay mode, or
  changes to the system `tor`/Tor Browser (managed Tor is a private instance
  with dedicated ports).
- No Windows-only features faked on Linux. Microsoft Defender firewall
  kill-switch, Scheduled Tasks, `service.json` desktop wiring, `tor.exe`, and
  WebView desktop app are replaced by honest Linux equivalents or shown as
  not applicable (see parity table).
- No root-requiring operations from the GUI. WARP actions keep using the
  existing passwordless helpers; Tor lives entirely under the user's data dir;
  install/repair/uninstall open a real terminal so interactive `sudo` works.
- No edits to the OpenCode plugin package are required. Its existing Ctrl+E
  flow keeps calling `opencode-unlimited-hop`, which becomes mode-aware.
- No fabricated usage/quota numbers. Status comes from real files, processes,
  sockets, systemd, `warp-cli`, Tor control, and probes through the lane proxy.
- No automatic download of Tor inside the keeper/guard daemon loops. Bundle
  setup is an explicit install step or a visible panel action.

## What exists today (constraints discovered)

- Desktop: Hyprland on eDP-1 (1920×1080, scale 1.5), Waybar 0.16 at top, 26px
  high. `~/.config/waybar/config.jsonc` has `modules-left`
  (`hyprland/workspaces`), `modules-center` (`clock`), `modules-right`
  (`wireplumber`, `network`, `bluetooth`, `battery`); clicks launch
  `~/.local/bin/clu-panel` (a fuzzel menu). `style.css` is transparent with a
  dark JetBrainsMono Nerd Font theme.
- Installed GUI stack: Python 3 + `gi` with `Gtk 3.0`, `GtkLayerShell 0.1`,
  `AyatanaAppIndicator3 0.1`; `Adw` only works with GTK4 so it is not used;
  no PyQt/PySide/webview. `kitty` is available for interactive installers.
- Lane: `~/.local/bin/opencode` shim → per-launch fresh machine-id →
  `HTTP(S)_PROXY=http://127.0.0.1:41987`; keeper user service runs the proxy
  and repairs the active egress; guard user service tails `opencode.log`,
  clears stored free-limit errors, rotates egress on quota walls, cooldown
  75s→600s. `auto_resume.flag` is `0` and must stay off by default.
- Egress config lives in `~/.local/share/opencode-unlimited/lane/egress_mode.json`
  (`mode`: `warp|tor|custom|clean`, `warp_scope`: `isolated|tun`,
  `custom_proxy`, `custom_type`). Keeper/guard already branch on `tor` and
  `custom`, but:
  - `proxy_chain.open_multi_egress_upstream()` falls back to WARP when Tor or
    custom fails unless the strict flag is set; `zen_proxy._open_upstream()`
    falls back to `_open_warp_direct` for non-strict Tor/custom; and
    `_open_warp_direct()` can route non-OpenCode traffic via Tor/direct when
    WARP is down. **All of these fallbacks must be removed** so every selected
    mode is authoritative for all lane traffic. `strict_proxy.flag` and
    `OUC_ALLOW_DIRECT` become obsolete on Linux.
  - `clean_endpoint.py` switches WARP to WireGuard while `warp_apply_scope`
    needs MASQUE for isolated mode; the Clean lane, saved endpoint, and
    remembered `warp_scope` preference need one consistent policy shared by
    panel, keeper, guard, hop, and doctor.
  - `zen_hop.py` is WARP-only; `linux_lane._egress_ready()` probes only
    `https://api6.ipify.org` and waits only for "proxy answers", which is
    wrong for IPv4 Tor exits and has no freshness handshake.
  - `scripts/doctor.sh` is WARP-only.
  - `install.sh` copies all `src/`, but overwrites `egress_mode.json` with the
    WARP default on every run; Tor is never provisioned; no Waybar integration.
- Tor: not installed on this host (`tor`, `torsocks`, `tor.service` absent).
  `src/tor_manager.py` already implements SOCKS5, exit probe, bundle download,
  bootstrap, cookie-auth NEWNYM, and tunnel code, but is Windows-first:
  searches `tor.exe`, downloads only Windows bundles, uses
  `CREATE_NO_WINDOW`/`DETACHED_PROCESS`, Windows cookie/data-dir paths and
  `psutil` matching with backslash normalization. System Tor / Tor Browser
  ports (9050/9150) are assumed. Official Linux Expert Bundles exist (e.g.
  `tor-expert-bundle-linux-x86_64-16.0.4.tar.gz`, ~34MB) alongside
  `sha256sums-signed-build.txt` and `.asc`; `gpg`/`gpgv` and `sha256sum` are
  installed.
- Existing control API/UI: `AvatarControlApi` in `src/avatar_ui.py` plus
  `src/ui/index.html` exposes all actions below, but `get_state()` runs
  Windows-centric checks and actions (`schtasks`, `netsh`, registry, UAC,
  WebView desktop) that cannot be reused directly.

## Approaches considered

- **A — Native Waybar module + GTK3 layer-shell popover + shared Python Linux
  control layer (chosen).** The bar shows a compact live state; clicking opens
  a right-aligned dark popover with every control. No new runtime dependency,
  no daemon beyond existing keeper/guard, and the panel talks to the lane
  directly. Trade-off: a popover is narrower than a full window, so content is
  grouped into egress tabs with a scroll area.
- **B — Standalone GTK dashboard window launched from the bar.** More room,
  but not really “in the top bar”; duplicates window-management concerns and
  requires the same backend and Tor work. Rejected by user pick.
- **C — fuzzel/wofi menu driven by the bar click.** Matches `clu-panel` and is
  tiny, but a menu can't show live status, progress (Tor bootstrap, repairs),
  or toggles/form fields comfortably. Rejected.

Chosen details (my calls, open to correction): Waybar custom module with a
long-running producer; GTK3 (not GTK4/Adw); one Python control module shared
by bar, panel, hop and doctor; Tor from the official Linux Expert Bundle under
the user data dir, verified with GPG+SHA-256, on dedicated ports 9250/9251.

## Design

**Resolved design calls (from builder review):**

1. **Mode tabs are navigation, not activation.** Clicking a tab only shows that
   mode's panel. An explicit `Activate` button commits the switch transaction
   (§6); a failed switch stays on the target tab so the user can fix/install,
   with the old mode still active. Non-active tabs allow only non-disruptive
   setup (install/start/stop Tor engine, save Custom pool, ping-test endpoints,
   save Clean endpoint/scope preferences). Shared-WARP mutations (`Connect`,
   `Disconnect`, `Fix WARP`, live `Apply`, rollback-sensitive changes) are
   enabled only on the active WARP/Clean tab.
2. **No fallback at all on Linux.** The selected egress is authoritative for
   all traffic in all modes. Only loopback bypass remains. `strict_proxy.flag`
   and `OUC_ALLOW_DIRECT` are ignored on Linux; the strict toggle is replaced
   by a locked “Fail-closed egress: always on” indicator.
3. **WARP scope is a remembered preference.** `warp_scope` in
   `egress_mode.json` applies to WARP mode only. Clean always uses effective
   TUN + WireGuard and never overwrites `warp_scope`. Activating WARP restores
   the remembered scope; `set_warp_scope` updates the preference and applies it
   live only when WARP is active.
4. **Clean endpoint is owned by the lane.** The chosen endpoint (or `null` =
   official default) is persisted in `lane/clean_endpoint.json`; keeper, guard,
   hop, repair, deep reset, and rotation re-apply it whenever WARP's endpoint
   is reset/keys rotated/re-registered. Nothing silently falls back to the
   default endpoint; auto-heal runs only on explicit user action.
5. **Failed switches roll back.** WARP-family activations snapshot the prior
   effective WARP profile (scope/protocol/mode/endpoint/connected state),
   apply the target, verify readiness, and restore the snapshot if anything
   fails; old `egress_mode.json` stays in force. Tor/Custom activations
   prepare/validate their target before persisting. A failed rollback is
   reported as degraded while the old mode stays authoritative and fail-closed.

### 1. Components and files

New Python modules (under `src/`, copied to the installed data dir by
`install.sh`):

- `src/linux_control.py` — the single Linux control/status layer. Pure Python,
  no GTK imports. Collects state from lane files, processes, sockets, systemd
  user units, `warp-cli`, Tor, and lane-proxy probes; exposes `get_state()`
  and `perform(action, **params)`. Reuses existing modules (`proxy_chain`,
  `warp_keeper`, `tor_manager`, `zen_guard`, `zen_proxy`, `clean_endpoint`,
  `opencode_db`, `ouc_common`, `linux_lane` helpers) instead of duplicating
  their behavior.
- `src/linux_gui.py` — GTK3 panel and Waybar JSON producer. Modes:
  `--bar` (continuous line-JSON for Waybar), `--toggle` (default; opens or
  hides the single-instance panel). Pure formatters are separated so they can
  be tested headlessly.
- `src/linux_doctor.py` — structured health checks (same checks the shell
  doctor and panel use). `scripts/doctor.sh` becomes a thin colored printer
  over it; exit non-zero when any `bad` check exists.

Modified existing files:

- `src/tor_manager.py` — Linux port of bundle setup, binary discovery,
  process lifecycle, health, exit probe, cookie auth, NEWNYM rotation, using
  dedicated ports and paths; Windows branches preserved.
- `src/proxy_chain.py`, `src/zen_proxy.py` — mode-authoritative routing for
  all traffic on Linux: every Tor/custom/WARP failure raises instead of calling
  `warp_fallback_fn`, `_open_warp_direct`, Tor, or direct; only loopback
  bypasses. `warp_scope` stays a preference; Clean has an effective
  TUN/WireGuard profile.
- `src/warp_keeper.py`, `src/zen_guard.py` — Tor mode health/start/rotation
  fixes and logging; keeper starts Tor on login when mode is `tor`; guard never
  touches WARP in Tor/custom modes; in Clean mode all WARP repair/reset paths
  re-apply the saved clean endpoint; auto-resume still gated by the off flag.
- `src/zen_hop.py` — mode-aware manual rotation + hop-state handshake.
- `src/linux_lane.py` — mode-aware fresh-egress wait after Ctrl+E; hop
  completion/fresh-IP verification; correct log messages.
- `src/clean_endpoint.py` — authoritative `lane/clean_endpoint.json` plus one
  shared Clean/WARP profile helper used by keeper, guard, hop, and control so
  saved endpoints are persisted/re-applied and scope/protocol never conflict.
- `scripts/doctor.sh`, `install.sh`, `uninstall.sh` — see §8.

Installed user-visible helpers: `~/.local/bin/opencode-unlimited-panel`
(panel/bar), existing `opencode-unlimited-hop`, `-clear`, `-doctor`.
`install.sh` copies `install.sh`/`uninstall.sh` into the managed data dir so
the panel's Repair/Uninstall buttons can find them.

### 2. Waybar module

Add `custom/unlimited` to the **front of `modules-right`** (left of
`wireplumber`), configured in an included file
`~/.config/waybar/unlimited.jsonc`:

- `exec`: `~/.local/bin/opencode-unlimited-panel --bar` (continuous script, no
  `interval`; prints one JSON object per line and flushes).
- `return-type`: `json`, `escape`: false; emits `text`, `tooltip`, `class`,
  `alt`.
- `on-click`: `~/.local/bin/opencode-unlimited-panel --toggle`.

Bar labels: `<MODE> <dot>` where mode is `WARP`, `CLEAN`, `TOR`, or `CUSTOM`;
dot is `●` healthy (green class `ok`), `◐` while checking/rotating/cooldown or
bootstrapping (amber `warn`), `✕` when the selected egress is unavailable
(red `bad`). The tooltip shows mode, scope/type, egress IP or `/64` (or Tor
exit), keeper/guard state, hops and cooldown, bootstrap progress when
relevant, and “Click to open Opencode Unlimited”.

The bar process runs one loop: it reads cheap local state every 2s, and runs
the external lane-egress probe in a worker thread at most every 20s (or
immediately when the mode/hop generation changes). It emits a new line only
when text/tooltip/class changed. No GTK/window is created in `--bar` mode.
`--bar` exits cleanly on SIGTERM/SIGHUP (Waybar reload). It uses the same
state collector as the panel with `probe_external` scheduled asynchronously;
no slow call blocks a tick.

Panel launch/singleton: `linux_gui.py` is a `Gtk.Application` with a unique
application id. `--toggle` activates the existing instance (which toggles
visibility) or starts a new instance and shows the panel. Hiding keeps the
process resident for instant toggles; it is not a service. On Waybar reload
`--bar` restarts; Waybar watches the command.

### 3. Panel UX

Visual language matches the existing bar: near-black solid panel background
(`#16161a`), `#d7d7de` text, muted `#8a8a94`, accent `#7aa2f7`, green `#9ece6a`,
amber `#e0af68`, red `#f7768e`, JetBrainsMono Nerd Font with Noto Sans
fallback, 11–12px text, thin borders, buttons with hover/checked/disabled
states. No transparency/blur dependence.

Window: GTK3 + `GtkLayerShell` window on the overlay layer, anchored top+right,
margin-top ~32px (below the 26px bar plus gaps), margin-right ~8px; width
~420px, height limited by monitor work area with a scrollable body. Attach to
the monitor containing the pointer when Hyprland reports it, else primary.
Keyboard interactivity is enabled while shown and released on hide; `Escape`
hides it. Close on `focus-out` when the compositor reports it reliably (to be
verified on Hyprland); otherwise the bar click and Escape are the guaranteed
toggles.

Layout (top to bottom):

1. **Header** — “Opencode Unlimited”, overall status pill (e.g. `Protected ·
   WARP isolated`, `Protected · Tor`, `Offline · fail-closed`), last-checked
   age, refresh button (forces external verification).
2. **Mode tabs** — `[WARP] [Tor] [Custom] [Clean]`; a badge marks the active
   tab (`egress_mode.json`). Tabs are **navigation only**: clicking one shows
   its panel without changing the active egress. Each tab has an explicit
   `Activate <mode>` button (disabled while an action is running); only that
   action runs the transactional switch (§6), with inline progress and an
   `Active` badge on success. On failure the old mode/config stay in force,
   the target tab remains open with the error, and setup/fix controls are
   available there (for example, Tor setup when Tor is missing).
3. **Mode panel** (contextual; non-active tabs allow only non-disruptive
   setup, while controls that mutate the shared WARP daemon require WARP or
   Clean to be active):
   - **WARP** — connection status/mode; remembered scope radio `App-only
     (isolated)` / `Full TUN` (saved as the preference; applied live only when
     WARP is active, otherwise captioned “saved for next WARP activation”);
     `Connect`/`Disconnect`/`Fix WARP`; pinned-edge row with current edge,
     `Reroll`, override field with `Set`/`Auto`, `Refresh edge pool`.
   - **Tor** — availability/version, managed-engine running state, bootstrap
     progress, `Start`/`Stop` engine, exit IP, `Rotate circuit`; if missing,
     `Install Tor (official bundle)` with download/verify progress and retry
     (available even while another mode is active). Text states Tor is the only
     egress once activated (no WARP/direct fallback).
   - **Custom** — proxy type `SOCKS5`/`HTTP`, pool text area
     (comma/semicolon/space/newline delimited), `Save`, `Rotate node`, current
     node `n/N`, fail-closed note. Saving while inactive edits config only.
   - **Clean** — explanation that Clean is WARP over a clean Cloudflare
     endpoint using WireGuard/Full TUN (never MASQUE/isolated, and does not
     overwrite the remembered WARP scope); endpoint dropdown, `Ping test`
     (parallel, read-only), endpoint apply/`Auto-heal (fastest)`/`Reset to
     default`; results list with latency/timeout. Endpoint choices persist in
     `clean_endpoint.json`; while Clean is active, apply/reset/auto-heal also
     reconfigure live WARP transactionally, otherwise they update the saved
     selection for the next Clean activation.
4. **Actions row** — `Rotate now` (mode-aware: WARP hop, Tor circuit, custom
   next node), `Deep reset` (clears transient caches, stored free-limit
   errors, guard blacklist/hop counter, auto edge override, then rotates
   current mode; preserves chats), `Open OpenCode` (launches `kitty -e
   ~/.local/bin/opencode`).
5. **Services & switches** — Keeper and Guard rows each with active + enabled
   indicators and a Run/Stop toggle (systemd user start/stop); an “Start at
   login” toggle (`enable`/`disable` both units); a locked, read-only
   “Fail-closed egress: always on” indicator (the strict toggle is removed
   because every mode is always fail-closed); `Auto-resume` toggle with an
   explicit warning and default OFF; account note that the CLI shim is wired
   or needs repair. No fake firewall or desktop-proxy toggle.
6. **Stats** — egress IP/`/64` or exit IP, guard hops, blacklist count (with
   `Clear blacklist`), cooldown/last hop, stored free-limit errors (with
   `Clear stored errors`), DB summary (sessions/tokens/cost if cheaply
   readable via `opencode_db`), pinned edge.
7. **Logs** — compact tabbed viewer for Guard, Keeper, OpenCode, Tor (last
   ~75 lines each, monospace, scroll, refresh on open/poll).
8. **Diagnostics & footer** — collapsible doctor checklist with green/amber/red
   rows and one-line fixes; `Copy diagnostics` (doctor + state summary via
   clipboard); `Open logs folder`; `Repair install` and `Uninstall` with
   confirmations, launching the shipped scripts in `kitty` so output and any
   sudo prompt are visible.
9. **Toast/status line** — last action result or error, plus spinner label for
   long operations (Tor download/bootstrap, WARP repair, endpoint tests).

Behavior rules:

- Local state polls every 2s while visible; external egress verification has
  a 15–20s TTL, runs in worker threads, and never blocks GTK. Refresh, action
  completion, and mode/network transitions force re-verification.
- Actions run in worker threads. Conflicting actions are disabled while a
  mutation is in flight; long jobs show progress from state (Tor setup and
  bootstrap write progress files). Closing/hiding the panel lets an in-flight
  worker finish; reopening reflects the final state.
- Confirmations are required for disruptive/persistent actions: Deep reset,
  Disconnect WARP, Stop Tor/keeper/guard, enabling Auto-resume, and Uninstall.
  Activating a mode uses the explicit `Activate <mode>` button with progress
  (no extra confirm); Ping test, copy, refresh, start/connect, rotate, clear
  are direct.
- Every control shows a one-line hint (tooltip or muted caption) explaining
  what it does, mirroring the existing UI's hover help.

### 4. Control/status layer (`linux_control.py`)

`get_state(force_egress=False)` returns a JSON-friendly dict with sections:
`overall` (`level`: ok/warn/bad/busy, `label`, `detail`), `mode`,
`egress` (`ip`, `family`, `prefix64`, `provider`, `verified`, `checking`,
`error`, `ts`), `services` (keeper/guard `{active, enabled}`, proxy port),
`warp` (`installed`, `connected`, `protocol/mode`, `effective_scope`,
`remembered_scope`, `adapter_v6`, `socks_ready`, `status_text`), `tor`
(`installed`, `version`, `running`, `bootstrapped`, `bootstrap_pct`, `ports`,
`exit_ip`, `family`, `checking`, `error`, `setup`), `custom` (type, parsed
nodes, current index/current node), `clean` (`selected_endpoint` from
`clean_endpoint.json`, `effective_endpoint`, `known`, last `test_results`),
`lane` (`pinned_edge`, `edge_override`, `fail_closed: true`, `auto_resume`,
`shim_wired`), `guard` (hops, blacklist count, last hop, cooldown, auto deep
resets, current `/64`), `db` (stored errors count + summary), `logs` (tails),
and `doctor` (populated on request or cached ~10s). No credential-bearing
input is echoed beyond what the user typed into the pool field. Legacy
`strict_proxy.flag` is not part of state and has no effect on Linux.

Probing rules:

- Local facts (files, ports on localhost, process/pid checks, `systemctl --user
  show/is-active`, config flags) are cheap and read directly with short
  timeouts.
- External probes always go through the lane proxy `127.0.0.1:41987` (or via
  Tor SOCKS for Tor exit info), never direct. Mode-aware endpoints: WARP/Clean
  try `https://api6.ipify.org` then `https://api.ipify.org`; Tor/Custom try
  `https://api.ipify.org` then `https://api64.ipify.org`. Tor verification
  also fetches the exit IP through the managed Tor SOCKS and requires lane
  proxy egress to equal that exit IP (mode-authoritative proof).
- In-memory result caches per process keyed by mode + mode generation, TTL
  ~15–20s; `force_egress=True` bypasses. Concurrent requests coalesce.

`perform(action, **params)` — serialized by a user-level action lock
(`flock` under `lane/` or equivalent existing lock) so two panel actions or
hop/keeper races cannot interleave; returns `{ok, message, code?, state?}`.
Action set (names are design-level; signatures finalized in the plan):

- Egress: `activate_mode(mode)`, `set_warp_scope(scope)`, `rotate_identity()`.
- WARP/Clean: `warp_connect`, `warp_disconnect`, `repair_warp`,
  `reroll_edge`, `set_edge_override(text)`, `refresh_edge_pool`,
  `test_clean_endpoints`, `apply_clean_endpoint`, `reset_clean_endpoint`,
  `auto_heal_clean_endpoint`.
- Tor: `install_tor`, `start_tor`, `stop_tor`, `rotate_tor`.
- Custom: `set_custom_proxy(pool, type)`, `rotate_custom_proxy`.
- Recovery/lane: `deep_reset_identity`, `clear_blacklist`,
  `clear_stored_errors`.
- Controls: `set_auto_resume(bool)`, `set_service_state(name, run)`,
  `set_autostart(bool)`.
- Launchers: `open_opencode` (kitty), `open_logs_folder`, `open_repair`,
  `open_uninstall` (kitty with shipped scripts; confirm first).

Notes: external processes use explicit argv arrays, no `shell=True`, short
timeouts; `warp-cli` calls use existing `run_warp`/`ouc_common` helpers and
the shared Clean/WARP profile helper from §6 (never raw protocol/endpoint
mutations); systemd calls use `systemctl --user`; file writes are atomic;
passwords/sudo never requested in-process. `activate_mode` uses the
transaction/rollback in §6; non-active-tab actions (`install_tor`, Tor
start/stop/rotate, saving Custom, ping test, saving Clean endpoint) never
change `egress_mode.json`, while shared-WARP mutations (`warp_connect`,
`warp_disconnect`, `repair_warp`, `apply_clean_endpoint` live apply,
`set_warp_scope` live apply) are accepted only when the matching active mode
is WARP or Clean. Deep reset calls `clear_transient_opencode_caches` (adapted
to Linux), clears stored limit errors, resets guard blacklist/
hop-since-deep-reset, auto edge override, then rotates the active mode. If the
existing guard rotation is active/paused, mutating actions return a clear busy
message instead of racing (or wait up to a short bound). Linux ignores
`strict_proxy.flag`/`OUC_STRICT_PROXY`/`OUC_ALLOW_DIRECT`: no strict action or
escape hatch exists.

### 5. Tor on Linux

**Provisioning.** `tor_manager` installs the official Linux Expert Bundle into
`~/.local/share/opencode-unlimited/tor/`:

- Detect arch (`x86_64`/`aarch64`); discover the current stable release from
  the Tor Project release metadata, build the official
  `tor-expert-bundle-linux-<arch>-<version>.tar.gz` URL under
  `https://dist.torproject.org/torbrowser/<version>/`; allow a pinned fallback
  version only if metadata discovery fails.
- Download resumably to a temporary file with progress (`setup` state file:
  `downloading`, `verifying`, `extracting`, `done`, `error`; bytes/total).
  Fetch `sha256sums-signed-build.txt` and its `.asc` for the same version;
  verify the checksum file's signature in an isolated `GNUPGHOME` using the
  official Tor Browser signing key fetched by its pinned fingerprint (and
  reject if verification or the pinned fingerprint check fails); verify the
  tarball's SHA-256 against the signed list before extracting. Extract only
  the required regular files (Tor binary, geoip/geoip6, defaults/license
  files as present) with path-traversal protection and executable permissions;
  keep `tor/` data dirs `0700`.
- Binary discovery finds this managed binary only on Linux. A system `tor` or
  Tor Browser is never used or touched. Existing Windows code paths remain
  for Windows.

**Process & ports.** Linux managed Tor runs on dedicated loopback ports
`127.0.0.1:9250` SOCKS5 and `127.0.0.1:9251` Control, avoiding 9050/9150
collisions. Launch with POSIX detached semantics (`start_new_session=True`,
stdin `/dev/null`, stdout/stderr to managed logs, no Windows flags), config
flags: SocksPort 127.0.0.1:9250, ControlPort 127.0.0.1:9251,
CookieAuthentication 1, DataDirectory under `DEST/tor/data`, GeoIP files,
`ClientOnly 1`, log to `DEST/logs/tor.log`. PID/meta files record pid +
process start time + datadir; stop/health only accept a process whose
executable/cmdline matches the managed Tor and datadir (no killing unrelated
Tor/psutil false matches; fix the Windows backslash datadir comparison for
POSIX paths). Cross-process lock around start/stop/rotate; `is_portable_tor_running`
and `get_active_tor_target()` on Linux report only this managed instance and
target (9250). Startup waits for `Bootstrapped 100%` (monotonic deadline ~75s,
bootstrap percentage parsed from the log for UI progress); failure/timeout
records repair backoff and stops the failed process if needed.

**Fresh-exit probes and rotation.** `get_tor_exit_info()` resolves the exit IP
through the managed Tor SOCKS (IPv4 `api.ipify.org` first, then
`api64.ipify.org`/IPv6 fallback; never direct), returning IP, family, target,
error. `rotate_tor_circuit()` ensures Tor is healthy, records old exit IP,
authenticates to ControlPort 9251 using the managed
`data/control_auth_cookie` (cookie hex via `AUTHENTICATE`, no null-auth
fallback required on Linux; never use browser cookies), sends `SIGNAL NEWNYM`,
waits/polls via Tor SOCKS until a new exit IP appears and differs from the old
one (bounded timeout), retries NEWNYM once if unchanged, and falls back to a
clean managed Tor restart (same datadir, new circuits) if still stuck. Success
requires a verified new exit; errors are explicit. It must not fall back to
WARP/direct.

**Keeper/guard integration.** Keeper: in `tor` mode ensure managed Tor is
healthy/started on login and each tick; never call WARP repair in Tor/custom
modes; keep proxy `:41987` running in all modes; log Tor failures. Guard: in
Tor mode, on a quota wall clear stored errors as today, ensure Tor, rotate
circuit with fresh-exit verification, update hops/cooldown/suppression exactly
like other modes, and retry with cooldown on failure; no WARP blacklist
mutations in Tor mode. Auto-resume dispatch remains gated by the existing
off-by-default flag.

**Panel setup path.** The Tor tab always shows setup/start controls
regardless of active mode. If Tor is missing, `activate_mode("tor")` returns
`code: "tor_not_installed"` without changing `egress_mode.json`; the panel
stays on the Tor tab and offers `Install Tor (official bundle)`. Panel calls
`install_tor` as a worker action and polls setup progress. While Tor is
inactive, `start_tor`/`stop_tor`/`rotate_tor` are available as setup/engine
actions without activating Tor egress. During first start the panel shows
bootstrap percent. Retrying activation after setup commits normally.

### 6. Mode-authoritative routing, switching, hop and Ctrl+E

**No fallback on Linux (all modes, all traffic).**
- `proxy_chain.open_multi_egress_upstream()`: Tor uses only managed Tor
  (one health ensure, then raise `ConnectionError` if unavailable); custom
  walks its pool and raises if every node fails. Neither ever calls
  `warp_fallback_fn` or WARP, independent of `strict_proxy.flag` or
  `OUC_STRICT_PROXY`. Linux ignores those flags.
- `zen_proxy._open_upstream()`: loopback bypasses directly; Tor/custom return
  the proxy-chain socket or raise with no `_open_warp_direct` catch. WARP/Clean
  use only `_open_warp_direct`. Remove its active-Tor failover and direct
  fallback for every non-loopback destination, including non-OpenCode hosts;
  remove `OUC_ALLOW_DIRECT`. If WARP is unavailable, raise. Windows may keep
  its existing branch behind platform checks, but Linux has no escape hatch.
- Other helpers that check egress, wait for fresh egress, or integrate with
  keeper/guard/doctor read the active mode and shared Clean/WARP profile
  helper; no `api6`-only assumption and no silent provider switch.

**WARP/Clean profile, scope and endpoint ownership.**
- One shared helper in `clean_endpoint.py` owns validation, persistence and
  application of the WARP/Clean daemon profile (`protocol`, `mode`, endpoint,
  effective scope). `lane/clean_endpoint.json` is authoritative:
  `{"endpoint": "<host:port>" | null, "updated_at": ...}`; `null` means the
  official default endpoint. Only allow-listed Cloudflare clean endpoints are
  accepted. Keeper, guard, hop, repair, rotation and deep reset call this
  helper so a saved endpoint is re-applied after any endpoint reset, key
  rotation, re-registration or reconnect that can discard it. If re-applying
  the saved endpoint fails, report the error and do not connect as if the
  default had been chosen; auto-heal runs only on explicit user action.
- `warp_scope` in `egress_mode.json` is the remembered WARP-mode preference.
  Effective profile: `warp` uses that preference (`isolated` = MASQUE with
  proxy mode on `:40000`; `tun` = WireGuard + Full TUN); `clean` always uses
  Full TUN + WireGuard, the saved clean endpoint (or default), and **never
  overwrites** `warp_scope`. Activating WARP applies the remembered scope, so
  WARP isolated → Clean → WARP returns to isolated/MASQUE.
- `set_warp_scope(scope)` always saves the preference. When WARP is active it
  applies it transactionally (snapshot, apply, verify readiness, restore the
  previous scope on failure); when Tor/Custom/Clean is active it only updates
  the preference (panel captions it “saved for next WARP activation”).
- Clean endpoint actions when Clean is active apply/reset/auto-heal live
  transactionally and persist the selection; when Clean is inactive they only
  validate and persist `clean_endpoint.json` (no shared WARP mutation).

**Transactional mode activation** (`activate_mode(mode)`):
- Validate the target and prepare it before persisting `egress_mode.json`.
  - **Tor:** require installed managed binary, ensure Tor is running and
    bootstrapped; failure leaves the old mode/config (Tor may remain running
    for retry). Missing bundle returns `code: "tor_not_installed"`.
  - **Custom:** validate pool syntax/type and require at least one reachable
    node within a short bound; failure leaves the old mode/config.
  - **WARP/Clean:** require `warp-cli`, snapshot the prior effective WARP
    profile `{profile/scope, protocol, mode, endpoint, connected}` (endpoint
    reconstructed from `clean_endpoint.json` when the prior profile was Clean,
    else default), apply the target profile via the shared helper, then
    verify readiness: status connected, expected protocol/mode, isolated
    SOCKS `:40000` responding or TUN adapter IPv6 present, and bounded
    external verification through WARP when available. If any step fails,
    restore the snapshot (previous protocol/mode/endpoint and reconnect only
    if previously connected), keep the old `egress_mode.json`, and return the
    error. If the config write itself fails after verification, restore the
    snapshot too. If rollback also fails, return a clear degraded error; the
    old mode remains authoritative and fail-closed while keeper repairs.
- On success, persist mode while preserving `warp_scope`, custom pool/type
  and clean endpoint preference; reset caches, bump mode generation, and
  nudge keeper/ensure target immediately so routing changes without waiting
  for the 45s tick. The proxy reads mode per connection, so `:41987` is not
  restarted. Switching to Tor/Custom does not mutate WARP; leaving WARP/Clean
  chooses the target profile as above. Active OpenCode connections may be
  interrupted on switch; new connections use only the newly active egress.
- `set_warp_scope` and live Clean endpoint actions reuse the same snapshot/
  apply/verify/rollback primitive; they never change the active mode.

**Unified rotation (`rotate_identity` / `zen_hop.py`).** One implementation
handles manual rotation and the Ctrl+E helper:
- WARP/Clean: existing `hop_once`/`get_egress_v6` logic under
  `keeper_pause_ctx`, `/64` comparison, clear stored errors. In Clean mode
  re-apply the saved endpoint through the shared helper after key rotation/
  re-registration and before reconnect; failure fails the rotation rather than
  falling back to the default endpoint.
- Tor: `rotate_tor_circuit()`; report old/new exit IP; clear stored errors.
- Custom: `rotate_custom_proxy()` (single-node message); clear stored errors.
Each run writes `lane/hop_state.json` atomically: `{pid, mode, status:
"running"|"done"|"failed", started_at, finished_at, old_ip, new_ip, error}`.
`zen_hop.py` prints old/new identity and fresh/same outcome, exits 0 only when
rotation produced a new identity (or a single-node custom note as today),
non-zero on failure, and always finalizes hop state.

**Ctrl+E fresh-egress handshake.** Plugin behavior is unchanged: writes
`restart_request.json`, spawns `opencode-unlimited-hop`, kills session
processes; the shim reads the fresh marker and relaunches the session.
`linux_lane` changes:
- After consuming a restart marker, pass its `ts` to the wait routine.
- Wait for the hop operation started at/after that timestamp to reach a
  terminal state (`hop_state.json`), showing a mode-specific message
  (`waiting for fresh Tor circuit…` / `WARP egress…`).
- Then verify mode-aware egress through `:41987`: for WARP/Clean reachable on
  `api6` (fallback `api`); for Tor, lane egress equals a live Tor exit IP and
  matches the hop's fresh exit when present (probe via IPv4/dual endpoints,
  never `api6`-only); for Custom, lane proxy reachable. If the hop failed or
  timed out, print the error and open anyway after the bounded timeout — the
  proxy stays fail-closed, so nothing leaks.
- Non-Ctrl+E launches skip the hop wait and only require egress readiness as
  today.

This gives Tor Ctrl+E the same seamless quit → rotate circuit → reopen last
session flow as WARP, with a real guarantee the session starts on the new
exit. `~/.local/bin/opencode-unlimited-hop` remains the entry point used by
the plugin.

**Always fail-closed.** Linux has no strict toggle and no escape environment
variable. `lane/strict_proxy.flag` from older installs is ignored;
`OUC_STRICT_PROXY` and `OUC_ALLOW_DIRECT` have no effect. WARP/Clean
unavailable, Tor unavailable, or every Custom node failing all produce a
connection error rather than using another provider or the direct network.
Only loopback traffic bypasses the active egress.

### 7. Doctor and diagnostics

`linux_doctor.run_checks()` returns ordered checks `{id, status, label,
detail, fix?}` covering:
- keeper/guard active; proxy `:41987` listening; shim wired to lane;
  Waybar module integrated (config entry + panel executable).
- mode-specific egress: WARP (CLI present, connected, remembered scope's
  access path — SOCKS 40000 for isolated or TUN adapter IPv6 — lane egress is
  Cloudflare); Clean (effective TUN/WireGuard profile, saved endpoint or
  default matches what the shared profile should have applied, report saved
  selection/reapply failures, Cloudflare lane egress; never expects isolated
  MASQUE); Tor (bundle installed, managed process running, bootstrap 100%,
  control cookie/NEWNYM auth works, exit IP fetched through Tor, lane egress
  equals that exit, no fallback); Custom (pool non-empty, current node
  reachable through lane; report egress IP/family). Doctor also states that
  fail-closed egress is always on and ignores legacy strict flags.
- guard state parseable, stored free-limit error count, pinned edge file,
  auto-resume flag value (off is shown as OK; on gets a warning), Tor
  availability when inactive is informational (not a failure), optional
  `warp-cli`/Tor bundle availability.
`scripts/doctor.sh` prints these with existing `✓/!/✗` style and exits 1 if
any `bad`; missing but optional Tor in non-Tor mode is not `bad`. Panel's
Diagnostics section uses the same list with fix hints.

### 8. Install, repair, uninstall, Waybar integration

`install.sh` additions (idempotent, run as normal user):
- Preserve existing `egress_mode.json`, `clean_endpoint.json`, WARP scope
  preference, custom pool, guard state and other lane config/state (write the
  WARP default config or `auto_resume.flag=0` only when missing). On repair,
  initialize/repair WARP only through the shared Clean/WARP profile helper and
  only when the active mode is WARP/Clean (applying a saved clean endpoint or
  remembered WARP scope, never resetting them to defaults); do not touch WARP
  when Tor/Custom is active. Install new `src/` files, panel helper, and
  shipped `install.sh`/`uninstall.sh` under DEST. Keep existing
  sudoers/units/shim setup; units now load updated modules (restart
  keeper/guard).
- Attempt Tor bundle setup if missing unless `OUC_SKIP_TOR=1`; show concise
  progress; network/verification failure is a warning (installation continues,
  panel offers retry). Never fail the whole install because Tor download is
  unavailable.
- Waybar integration via a small helper (kept with the installer, also
  testable offline): back up the user's config once, then minimally patch
  `~/.config/waybar/config.jsonc` preserving comments/formatting to (a) add
  `"custom/unlimited"` at the front of `modules-right` if absent, and (b) add
  the include path `~/.config/waybar/unlimited.jsonc` to top-level `include`
  (create string/array as needed, dedupe). Write `unlimited.jsonc` with the
  module definition. Append a marker-wrapped CSS block
  (`/* >>> opencode-unlimited >>> */` … `/* <<< opencode-unlimited <<< */`)
  to `~/.config/waybar/style.css` for the module colors; idempotent.
  If Waybar is running, `pkill -USR2 -x waybar` (or equivalent) reloads it; if
  not installed/config dir missing, warn and skip.
- Do not kill running OpenCode sessions or change their launch args; existing
  windows keep their supervisor until reopened (known behavior).

`uninstall.sh` additions: stop panel/bar helper processes; stop managed Tor
only (never system Tor); remove Waybar module entry, include path, snippet,
and marker CSS block; remove panel helper and shipped scripts; remove DEST
(including Tor bundle/data), sudoers, units/helpers as today; restore shim
and WARP disconnect behavior. No unrelated Waybar edits.

### 9. Security and reliability

- Mode isolation: the selected egress is the only upstream in every mode for
  all non-loopback traffic; no cross-mode or direct fallback, no strict/escape
  flags. Probes never bypass the lane to pretend health.
- Shared WARP daemon changes are transactional with snapshot/verify/rollback;
  saved clean endpoint and remembered WARP scope survive keeper/guard/hop
  repair and reinstall, and failures never silently substitute defaults.
- Official Tor bundle only from Tor Project over HTTPS, GPG-signed checksum +
  SHA-256 verification before extraction; extracted files user-owned under
  DEST; controls on loopback only.
- No network-facing local API: panel and bar are local user processes using
  module calls/locks; no TCP control port. `systemctl --user` and passwordless
  WARP sudoers remain the only privileged helpers; installers run in kitty for
  interactive sudo.
- Action serialization + short timeouts + atomic writes; failures surface
  with actionable text and do not silently change selected mode.
- Privacy defaults preserved: auto-resume off, WARP isolated mode and current
  config untouched by upgrade, no session/project data touched by deep reset.

## Testing and verification

Offline unit tests (temp dirs/mocks, no network/systemd):
- Tor: URL/arch mapping, signed-checksum verification behavior (success,
  bad signature/hash, mismatch, missing tools), safe extraction, Linux
  binary discovery, POSIX launch command/args, managed-process matching
  without Windows path normalization, cookie candidate path, exit parse for
  IPv4/IPv6, NEWNYM rotation success/same-exit retry/restart fallback, no
  direct/WARP fallback on failure. Preserve Windows tests/compat where
  behavior is shared.
- Routing: on Linux every failure (Tor, custom, WARP/Clean, including
  non-OpenCode hosts) raises and never invokes another provider or direct,
  even when legacy `strict_proxy.flag` is absent or `OUC_ALLOW_DIRECT` is
  set; loopback bypass still works. Windows branch compatibility covered.
- Control layer: state assembly from temp lane files, transactional
  `activate_mode` success/failure keeping old config, WARP-family snapshot/
  verify/rollback/rollback-failure reporting, Clean effective TUN/WireGuard
  without overwriting remembered `warp_scope`, WARP restoring remembered
  scope, clean endpoint persistence applied/re-applied by keeper/guard/hop/
  repair/deep reset and failure without default fallback, auto_resume
  default/off, no strict action, service/autostart toggle command
  construction, blacklist/error clearing, deep reset preserves unrelated
  files, caches/TTL, lock serialization, no direct probes in Tor mode.
- Lane Ctrl+E: hop-state handshake wait (running→done, failed, timeout),
  mode-aware readiness (Tor requires matching exit and fresh hop), existing
  restart marker tests remain green.
- Doctor: mode-specific checks and exit status; optional Tor informational.
- GUI helpers: bar label/class/tooltip formatting for every mode/health state,
  JSON escaping, state-diff emission, no GTK needed. Installer Waybar patch
  tests: add/remove/idempotence, comment/format preservation, existing
  include string/array, preserving `egress_mode.json`, `clean_endpoint.json`,
  remembered scope and other state; repair does not rewrite WARP profile in
  Tor/Custom mode or reset saved clean endpoint/scope in WARP/Clean mode.
- Shell syntax (`bash -n install.sh uninstall.sh scripts/doctor.sh`) and
  existing Python test suite (all previously green tests must stay green).

Live verification (safe sequence on this host, restoring WARP isolated at the
end):
1. Run install/repair; confirm mode config unchanged, `auto_resume.flag` still
   `0`, Waybar picks up `custom/unlimited` without breaking other modules,
   panel opens/hides from the bar and renders every tab/control, doctor
   passes in WARP mode.
2. Verify bar/panel WARP status matches doctor; test read-only actions (refresh,
   ping test, copy diagnostics, logs) and mode/scope controls as safely
   possible; restore WARP isolated and confirm Cloudflare IPv6 egress.
3. Tor setup (if not already installed): verify checksum/signature, start,
   bootstrap 100%, exit IP via Tor, lane egress through `:41987` equals Tor
   exit; confirm stopping Tor makes proxied requests fail (no WARP/direct
   leak); rotate circuit and confirm new exit; switch back WARP and confirm new
   connection returns Cloudflare. Ctrl+E in a test session under Tor: old
   process gone, fresh Tor exit differs, last session reopened, auto-resume
   still off, guard clears stored errors.
4. Test service/autostart/auto-resume toggles only as appropriate for the
   live lane, restore defaults, confirm uninstall dry-run/removal (not run
   live unless user asks) leaves Waybar intact according to tests. Legacy
   strict flag is ignored (not a UI control).
5. Regression: existing plugin tests and Python lane tests stay green; plugin
   repo only touched if an actual incompatibility appears.

## Compatibility and rollout

- The live installed tree is updated only by running the updated `install.sh`
  (after implementation review); config/state files are preserved. Running
  installer restarts keeper/guard and reloads Waybar; active OpenCode windows
  keep their existing shim until reopened once.
- New helpers and panel work without Waybar installed; Waybar integration is
  additive and removable.
- Design decisions are recorded here; remaining implementation choices (exact
  icon glyphs, helper names inside modules, test fixture style) are left to
  the plan without changing user-visible behavior.
