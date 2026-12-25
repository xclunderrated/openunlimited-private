# Opencode Unlimited — usage plugin

A read-only [OpenCode](https://opencode.ai/docs/build/plugins) plugin that shows
your session usage and the health of your local Unlimited lane (WARP egress
proxy) directly inside the OpenCode terminal UI.

**Status: v1, bundled with Opencode Unlimited on Linux and Windows.** The
Windows installer adds this plugin to OpenCode's `plugins` configuration
automatically. Usage displays are read-only: no rotations, no DB writes, no
model calls, no auto-resume. The one exception is Ctrl+E, which writes a small
restart-marker file so the lane shim can relaunch this session and triggers the
`opencode-unlimited-hop` rotation helper.

## What you see

- **Right sidebar**:
  `unlimited · 128k tok · ctx 82% left · $0.42 · rot 4 · 2a09:bac5:4844::/64 · keeper ✓ guard ✓`

  The usage line lives only in the right sidebar; no footer UI is rendered
  below the chat.

  The `ctx % left` is the session's actual context-window occupancy from
  OpenCode's context-usage endpoint (`100 × (1 − measured ÷ limit)`) — it is
  NOT the free-tier quota (the provider publishes no remaining-% for free
  models). A new session starts below 100% because system prompt + tools
  already occupy context. If the endpoint is unavailable the segment is
  omitted, not faked.
- **`/unlimited-usage`** (alias `/unlimited`) opens a dialog with:
  - Session tokens (in/out), estimated cost, context occupancy, models used this session
  - Lane: rotations, free-model steps today (actual count since last 2:00 AM
    local across all sessions), deep resets, blacklisted /64s, current egress /64, pinned edge
  - Health: keeper/guard services, lane proxy `:41987`, WARP SOCKS5 `:40000`,
    stored free-limit errors in `opencode.db`, auto-resume flag
- **Right-sidebar continue timer** — while a delayed auto-resume is scheduled
  after a limit rotation, the sidebar shows a live countdown
  (`continue in 0:10`, then `sending continue…`) until the guard dispatches it.
- **`unlimited_usage` tool** — the agent can call it to report the same lines,
  and the matching server command posts them into the session.
- **Ctrl+E restarts OpenCode and reopens this session** — full reset:
  writes a PID-tagged restart marker via RPC and spawns
  `opencode-unlimited-hop` detached (rotates the WARP identity to a fresh /64
  and clears stored free-limit errors). On Linux the plugin also closes every
  `opencode` process for your user (all TUIs + the shared background service;
  PIDs are snapshotted at press time so the relaunched window is immune) and
  the lane shim of the pressing window relaunches with `--session <id>` (or
  `--continue`) after waiting for fresh WARP egress. On Windows only the
  pressing window's lane shim consumes the marker and relaunches its session
  after the hop; other OpenCode windows are left open (no POSIX process kill
  sweep). Notes: this overrides Ctrl+E's default cursor-to-end; cumulative
  token/cost and ctx % come from the DB so they persist accurately across the
  restart. `OUC_NO_CLOSE_ALL=1` disables the hop and kills (marker only).

Unknown values always render as `—` / `unknown` — never a fabricated zero.

## How it gets the data

| Piece | Source |
|---|---|
| Session tokens/cost/models | OpenCode TUI data / server `session.context` messages |
| Context % left | `client.experimental.session.contextUsage` (experimental context-usage endpoint) |
| Free steps today | Server session list + messages; free-model steps since last 2:00 AM local (cached 60s) |
| Rotations, egress, resets | `~/.local/share/opencode-unlimited/guard/state.json` |
| Pinned edge | `…/lane/last_edge.txt` |
| Stored free-limit errors | `opencode-unlimited-clear --dry-run --json` (read-only) |
| Keeper/guard up | Linux: `systemctl --user is-active …`; Windows: `schtasks /Query /TN OpencodeUnlimited-Keeper\|Guard` (fallback: port probes) |

The TUI talks to the server plugin over a typed RPC method
(`opencode-unlimited.getUsage`, see `src/rpc.ts`).

## Layout

- `src/lane.ts` — pure helpers (guard-state parsing, formatting, sidebar/lines) + unit tests in `test/lane.test.mjs`
- `src/rpc.ts` — RPC definition shared by server and TUI
- `src/index.ts` — server plugin: RPC impl, `unlimited_usage` tool, `unlimited-usage` command
- `src/tui.tsx` — TUI plugin: right-sidebar slot + `/unlimited-usage` dialog

## Configuration (environment / plugin options)

- `OUC_LANE_DIR` — lane state dir (Linux default `~/.local/share/opencode-unlimited`,
  XDG-aware; Windows default `%LOCALAPPDATA%\opencode-unlimited`)
- `OUC_CLEAR_BIN` — path to the read-only cleaner (Linux default
  `~/.local/bin/opencode-unlimited-clear`; Windows default
  `%LOCALAPPDATA%\opencode-unlimited\bin\opencode-unlimited-clear.cmd`)
- `OUC_HOP_BIN` — path to the rotation helper (Linux default
  `~/.local/bin/opencode-unlimited-hop`; Windows default
  `%LOCALAPPDATA%\opencode-unlimited\bin\opencode-unlimited-hop.cmd`)

## Develop / verify

```sh
npm install
node --test test/      # unit tests for the pure helpers
npx tsc --noEmit       # typecheck against @opencode/plugin 2.6.x
```

## Installing globally

On Windows, Opencode Unlimited's **Install / Repair** action deploys the bundled
plugin under `%LOCALAPPDATA%\opencode-unlimited\plugin` and adds that path to
the `plugins` array in OpenCode's config (`opencode.jsonc` / `opencode.json`
under `%APPDATA%\opencode` or `%USERPROFILE%\.config\opencode`), preserving
existing entries and writing a `.bak` backup first. Uninstall removes only the
owned plugin path.

Manual Linux config (`~/.config/opencode/opencode.jsonc`):

```jsonc
{
  "plugins": ["/home/you/.local/share/opencode-unlimited/plugin"]
}
```

OpenCode watches config files and reloads plugins on save — no restart needed.
