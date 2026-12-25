# Periodic automatic hop — design

Date: 2026-12-25
Status: approved by user (guard-integrated approach, quiet-gated)

## Intent

OpenCode Unlimited should hop (rotate egress identity) on its own every
~20 minutes — proactively, before the free-limit wall strands sessions —
but only at moments when no session work is in flight. If a free-limit
wall still appears right after a hop, the existing automatic
rotate-and-resume path must take over and keep retrying until it works.

## Goals

- Every 1200s without a successful hop, the guard performs one hop
  automatically, using the same rotation machinery as the wall path
  (mode dispatch warp/tor/custom, /64 blacklist, keeper pause,
  deep-reset counting, state persistence).
- The hop fires only when it is provably quiet: no sessions active at
  all (main sessions and subagents/children alike), no wall pending,
  no auto-resume queued, and rotation cooldown elapsed.
- Wall or manual hops reset the 20-minute clock (any successful hop
  counts).
- A free-limit wall after any hop still triggers the existing
  rotate → wait 50s → `continue` per session, with cooldown backoff
  and the wall staying queued until rotation succeeds.
- Failure to determine activity (API down, 401, import error) fails
  closed: no hop that poll; retry next poll.

## Non-goals

- No new daemon, systemd timer, or config flag. The guard's existing
  10s poll loop owns scheduling.
- No change to wall detection, stale/fresh classification, resume
  timers, or the 50s delay.
- The keeper stays health-only; the standalone hop CLI stays manual.

## Constraints found in current code

- `/api/session/active` returns `{session_id: {"type": "running"}}`
  for every active session including child (subagent) sessions whose
  root parent is not listed — verified live. `auto_resume.py` checks
  only one session today; a thin all-sessions helper is needed.
- `_rotate()` with no targets queues a "latest session" auto-resume
  after 50s. A periodic idle hop must not spuriously send `continue`,
  so rotation needs a no-resume variant.
- `_rotate` failure branches and `_mark_failed_attempt()` set
  `pending_wall=True`. A failed periodic hop must not turn into a
  queued wall; backoff applies, the flag does not.
- Manual UI hop updates `last_hop` but not `last_hop_done_at`;
  periodicity must use `max(last_hop_done_at, last_hop)`.
- Never restart OpenCode serve (PID 1811 at last check) or the TUI;
  only the guard user service may restart for deployment.

## Approaches considered

1. **Inside the guard loop (chosen).** Reuses rotation, blacklist,
   backoff, deep-reset and state. Periodic check sits after due-resume
   dispatch and the cooldown computation; wall `pending_wall` and
   queued resumes naturally outrank it.
2. Separate systemd timer calling `zen_hop.py`. Simpler scheduling
   but WARP-only, ignores guard state/blacklist, no resume/retry
   integration.
3. Keeper daemon. Wrong home: health-only, no rotation state logic.

## Design

- `auto_resume.has_active_sessions() -> bool`: `True` if any entry in
  `/api/session/active` has type `running`/`busy`/`working`
  (mirrors `_session_activity_since` semantics); `True` on any
  discovery/API/shape failure (fail-closed).
- Guard wrapper `_any_session_active() -> bool` imports it lazily;
  import failure → `True`.
- `PERIODIC_HOP_SECONDS = 1200`.
- `_periodic_hop_due(state, now, cooldown_until) -> bool`: due when
  `now - max(last_hop_done_at, last_hop) >= 1200` (or no hop recorded),
  `now >= cooldown_until`, `pending_wall` false, and
  `resume_due_at <= 0`.
- `_maybe_periodic_hop(state, warp_bin, now, cooldown_until) -> bool`:
  if not due → `False`. If any session active → `False` (no log spam;
  rechecked next poll). Otherwise log the periodic hop and call
  `_rotate(state, warp_bin, "", [], queue_resume=False)`; on exception
  or failure-flag leftovers, apply `_mark_failed_attempt` backoff,
  force `pending_wall=False`, save, log retry. Returns `True` when an
  attempt was made.
- `_rotate(..., queue_resume: bool = True)`: the three success
  branches skip `_queue_auto_resume` when `queue_resume` is `False`.
  Everything else (blacklist, keeper pause, counters, stored-error
  cleanup, deep reset) unchanged.
- `main()` wiring: after `cooldown_until` is computed, before wall
  promotion: `if not wall and _maybe_periodic_hop(...): continue`.
  A wall detected the same poll always wins.

## Reliability after a hop

Fresh wall lines (timestamp after `last_hop_done_at`) still request a
new rotation through the existing path; stale lines queue `continue`
on the current identity. Rotation exceptions keep the wall queued
with doubling cooldown (75s → 600s cap). Periodic-hop failures back
off the same way without masquerading as walls, and the next due
window retries — so the loop is: quiet → hop → (wall? hop again +
resume) until sessions are running again.

## Testing / deploy

TDD in `tests/test_auto_resume.py` (activity helper) and
`tests/test_zen_guard.py` (due gating, blocked-by-activity, success
with no resume queued, failure backoff without `pending_wall`,
clock reset, main-loop wiring). Deploy: backup installed
`zen_guard.py`/`auto_resume.py`/`state.json`, install, `py_compile`,
restart only `opencode-unlimited-guard.service`, verify log/state
and untouched OpenCode PIDs.
