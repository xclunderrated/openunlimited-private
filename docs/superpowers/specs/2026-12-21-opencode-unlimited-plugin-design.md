# Opencode Unlimited — OpenCode plugin (status + usage in-app)

Date: 2026-12-21 · Status: awaiting approval · Size: small project (one plugin package + installer wiring)

## Intent

Today unlimited health/usage is only visible outside OpenCode: `opencode-unlimited-doctor`
in a terminal, or log files. The user wants to **see usage from inside OpenCode** —
at a glance, without leaving the session — and get more status (WARP, rotations,
guard/keeper, stored free-limit errors) in the same place.

Chosen surface (user pick, 2026-12-21): **B — persistent sidebar/footer widget
plus on-demand command/tools.** Phase 1 is read-only; actions are a later phase.

## Goals

1. Persistent TUI widget (sidebar slot, fallback home/footer status) refreshing
   every ~5–10s showing:
   - WARP tunnel: connected/disconnected (from local state, never `sudo warp-cli`
     from inside OpenCode — that fails in the lane namespace)
   - Current egress `/64`, rotations so far, last hop time, cooldown remaining
   - Keeper + guard: running or not (port/process/state-file heuristics)
   - Pinned OpenCode edge, auto-resume flag (must show OFF), stored free-limit
     error count in `opencode.db`
   - Model usage: today's tokens/cost/messages and totals (see Data below)
2. On-demand surfaces:
   - Slash command `/unlimited` (and palette entry) → toast/dialog or chat-prompted
     summary with the same snapshot plus last guard/keeper log lines.
   - Agent tools: `unlimited_status` (full snapshot as JSON/text),
     `unlimited_usage` (token/cost aggregates: today / 7d / total, per model if cheap).
3. Degrade silently: if a data source is missing (no state file, DB locked,
   plugin API mismatch), the widget shows `unlimited: n/a` / one-line hints and
   OpenCode startup is never blocked or crashed by this plugin.

## Non-goals / anti-goals

- No auto-resume re-enabling. Phase 1 does not dispatch resume prompts.
- No `hop`/`clear` actions in Phase 1 from inside OpenCode: `sudo warp-cli`
  cannot work inside the OpenCode namespace. Phase 2 (only if requested) routes
  actions host-side via a request file the keeper/guard polls.
- No DB writes in Phase 1. Token usage and stored-error count are read-only.
  Stored-error *clearing* stays with `opencode-unlimited-clear` / guard.
- No new Python services. Reuse existing state files and CLIs.

## Constraints found in recon

- Installed OpenCode: **v2.6.4** (`/usr/bin/opencode`), while
  `~/.config/opencode/node_modules/@opencode-ai/plugin` is **1.18.29** — its
  types expose the V1 shape (`Plugin = (input) => Promise<Hooks>`, `tool()` from
  `/tool`, TUI via `/tui` with slots/dialogs/keymap) and a `v2/` subpath.
  Current Context7 docs describe a V2 `Plugin.define` from `@opencode/plugin`.
  **Builder must spike-verify** which module shape the v2.6.4 binary accepts
  before committing to one; keep the server part plain JS/TS with no build step.
- No `bun` on PATH (OpenCode ships its own runtime; TS/TSX plugins still need
  runtime verification). Prefer plain `.js` server plugin; TSX only if the
  spike proves the TUI part loads.
- Live state already on disk (host user `clu`):
  - `~/.local/share/opencode-unlimited/guard/state.json`
    (`hops`, `last_hop`, `current`, `blacklist`, `hops_since_deep_reset`,
    `auto_deep_resets`, `cooldown_until`, `pending_wall`)
  - `~/.local/share/opencode-unlimited/keeper/repair_state.json`
  - `~/.local/share/opencode-unlimited/lane/auto_resume.flag` (=`0`),
    `last_edge.txt`, `edge_override.txt`, `egress_mode.json`
  - Ports `127.0.0.1:41987` (lane) and `127.0.0.1:40000` (WARP SOCKS5)
  - Logs: `keeper/keeper.log`, `guard/guard.log` (tail only)
- Token/cost usage lives in `~/.local/share/opencode/opencode.db`
  (`message.data` JSON: role/cost/tokens/modelID in the v1 shape;
  `session_message` also exists in v2). Direct DB reads from the agent shell
  are block-listed by a safety rule, but a plugin-side read-only subprocess
  (`python3`/`sqlite3`, `mode=ro`, busy-timeout, short timeout) is the normal
  pattern already used by `avatar_ui._read_db_stats`. Builder must confirm
  the exact JSON keys against the live DB at implementation time and fail
  soft (`usage: n/a`) on any schema mismatch — never guess-crash.
- Health truth without sudo: WARP "connected" is inferred from (a) SOCKS5 port
  40000 accepts + (b) lane port 41987 accepts + (c) fresh egress `/64` in guard
  state / recent keeper success. Doctor (host-side) remains the sudo-capable
  source of truth; the widget must label inferred state honestly
  (e.g. `warp: proxy up`).

## Approaches considered

- **A. Server plugin only** — tools + `/unlimited`, no TUI widget.
  Safest, works headless, but the user asked to *see* usage, so on-demand-only
  misses the point. Rejected as the whole answer; kept as the Phase-1 floor and
  the fallback if the TUI spike fails.
- **B. Server + TUI plugin (chosen)** — tools/command as in A, plus a sidebar
  widget (fallback: home footer status line) refreshed on a timer.
  Best glanceability; risk = TUI API drift between v1/v2. Mitigated by spike
  + graceful degradation (Approach A still works if the widget fails to load).
- **C. Python-backed plugin** — JS shells out to existing Python
  (`doctor.py`, `opencode_db.py`) for every reading. Reuses tested logic but
  slower/path-fragile; `hop` via sudo is impossible inside the namespace, so
  it still ends up read-only. Rejected for Phase 1, except one narrow reuse:
  a read-only `python3 -c` one-liner (or `sqlite3` CLI) for token aggregates
  and stored-error counts, with a JS state-file reader for everything else.

## Design (Phase 1)

Layout in repo, installed by `install.sh` to the global plugin dir:

```
plugin/opencode-unlimited/          (source, mirrors in repo)
  package.json                      (name, plugin entry points if needed)
  index.js  (or .ts after spike)    server part: tools + hooks
  tui.tsx   (or tui.js)             TUI part: widget + /unlimited command
~/.config/opencode/plugins/opencode-unlimited/   (installed copy)
```

- **Shared snapshot module** (plain JS, imported by both parts):
  - `readUnlimitedState()` — parse guard `state.json`, lane files, probe TCP
    ports 41987/40000 (short timeout, cached), tail last lines of guard/keeper
    logs. Pure file/TCP reads; no sudo, no shelling out.
  - `readUsage()` — read-only DB aggregate via subprocess with 2s timeout:
    today (local midnight → now) and total: messages, input/output tokens,
    cost; plus stored free-limit error count using the same markers as
    `src/opencode_db.py`. Any error → `{available:false}` fields.
  - `formatSnapshot()` — one human block for `/unlimited` and tool output.
- **Server part**: registers `unlimited_status` and `unlimited_usage` tools
  (read-only, no args). Tool failures return a short "unlimited: n/a (…)"
  string, never throw into the agent loop.
- **TUI part**: registers sidebar slot (preferred) or `home.footer.status`
  fallback; renders a compact block, e.g.:

  ```
  unlimited  warp ✓ :40000   /64 2a09:bac1:4180:10::/64
  hops 3 · last 12:10 · cooldown 42s · errors 0
  today 128k tok ($0.42) · total 1.2M tok
  keeper ✓ guard ✓ · edge 2606:4700:10::… · auto-resume off
  ```

  Refresh: re-read files every 5s, re-run usage query every 30s (cached),
  pause when TUI hidden if the API allows. Errors render as `n/a`, never
  blank-crash the slot.
- **`/unlimited` command**: opens the same snapshot (dialog/toast per API
  spike) + last ~10 guard log lines.

## Install / uninstall

- `install.sh`: copy `plugin/opencode-unlimited/` →
  `~/.config/opencode/plugins/opencode-unlimited/`, print restart hint.
  Idempotent (safe re-run = repair path also used after WARP reinstall).
- `uninstall.sh`: remove that directory only; never touch `opencode.jsonc`
  plugins of other packages, sessions, or DB.
- README gains a short "OpenCode plugin" section (what it shows, that it is
  read-only, auto-resume stays off).

## Verification (builder checklist)

1. Spike: minimal server + TUI plugin loads under v2.6.4 (check
   `opencode debug`/logs for plugin load errors); pick final module shape.
2. Offline unit tests for the snapshot formatters/parsers against fixture
   state files + a fixture SQLite DB (mirror `tests/test_opencode_db.py` style;
   JS tests via `node --test` if used, else Python/JS fixture checks).
3. Live check: `/unlimited` and tools return numbers matching `doctor.sh`
   (hops 3, current `/64`, errors 0) and DB aggregates; widget visible in
   sidebar/footer; killing guard service flips guard to ✗ within one refresh.
4. Regression: existing Python test suite still green; keeper/guard
   unaffected; OpenCode starts cleanly with plugin present and with it removed.

## Open calls for the builder

- Exact TUI slot name and command registration API (spike decides).
- Whether token aggregates come from `message` or `session_message` in v2
  (inspect live DB keys; support both by probing column/data shape once).
- JS vs TS for the plugin files (default: plain JS unless spike proves TSX
  loads reliably).
