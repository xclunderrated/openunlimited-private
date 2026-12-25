# Periodic automatic hop Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The guard automatically hops egress identity every 1200s since the last successful hop, only when no session (root or subagent) is active and nothing is queued; free-limit walls after a hop keep using the existing rotate-and-resume retry loop.

**Architecture:** Add a fail-closed `has_active_sessions()` helper to `auto_resume.py` over `/api/session/active`. In `zen_guard.py`, add a 1200s periodic gate evaluated each poll after due-resume dispatch and the cooldown computation; when due and quiet, call `_rotate(..., queue_resume=False)` so no spurious `continue` is queued. Wall/manual hops reset the clock via `last_hop`/`last_hop_done_at`.

**Tech Stack:** Python 3 stdlib only; `unittest` (existing suite: `python3 -m unittest discover -s tests`).

**Spec:** `docs/superpowers/specs/2026-12-25-periodic-hop-design.md`

## Global Constraints

- `PERIODIC_HOP_SECONDS = 1200` exactly; guard poll stays `POLL_SECONDS = 10`.
- Activity probe fails closed: any discovery/API/shape failure means "active" (no hop).
- Periodic hop never queues an auto-resume; wall path semantics (50s delay, per-session timers) unchanged.
- Periodic failure applies cooldown backoff but must leave `pending_wall = False`.
- Never restart OpenCode serve/TUI processes; deployment restarts only `opencode-unlimited-guard.service` after backing up installed copies.
- Installed copies live in `/home/clu/.local/share/opencode-unlimited/src/`; repo copy is `/home/clu/Projects/openunlimited/src/`.

## Review Focus

- `/api/session/active` unreachable or non-200 (401/down): expect no hop, ever, until probe succeeds — Task 1 tests pin fail-closed `True`.
- Wall detected in the same poll the periodic hop comes due: expect the wall path to win and the periodic hop to be skipped — Task 2 main-wiring test pins `not wall` gate plus `pending_wall` blocker in `_periodic_hop_due`.
- Rotation itself fails (exception or exhausted tries): expect backoff cooldown, `pending_wall` stays `False`, no crash, next due window retries — Task 2 failure test.
- Hop succeeds, then a fresh free-limit wall lands: expect existing fresh-wall rotation + per-session resume (regression: existing stale/fresh and resume-timer tests stay green) — full-suite run in Task 3.
- Legacy state without `last_hop_done_at` (manual UI hops, pre-upgrade state): expect due computed from `last_hop`; both zero → due when quiet — Task 2 due tests.

---

### Task 1: `auto_resume.has_active_sessions()` fail-closed helper

**Files:**
- Modify: `src/auto_resume.py` (add after `_session_activity_since`, currently ends ~line 850)
- Test: `tests/test_auto_resume.py`

**Interfaces:**
- Consumes: existing `discover_opencode_service() -> dict` (falsy when undiscovered) and `_api_request(service, method, path, timeout=...) -> (status, body, headers)` as used at `auto_resume.py:818`.
- Produces: `has_active_sessions() -> bool` — `True` if any `/api/session/active` entry has type in `{"running", "busy", "working"}` (case-insensitive), and `True` on any failure/shape anomaly (fail-closed).

- [ ] **Step 1: Write the failing tests** (mirror existing `/api/session/active` mocking patterns in `tests/test_auto_resume.py`, e.g. the running-skip test ~line 479)

```python
def test_has_active_sessions_true_when_root_running(self) -> None:
    svc = {"port": 1}
    with mock.patch.object(ar, "discover_opencode_service", return_value=svc), \
         mock.patch.object(ar, "_api_request", return_value=(200, {"data": {"ses_root": {"type": "running"}}}, {})):
        self.assertTrue(ar.has_active_sessions())

def test_has_active_sessions_true_when_only_subagent_running(self) -> None:
    svc = {"port": 1}
    with mock.patch.object(ar, "discover_opencode_service", return_value=svc), \
         mock.patch.object(ar, "_api_request", return_value=(200, {"data": {"ses_child": {"type": "busy"}}}, {})):
        self.assertTrue(ar.has_active_sessions())

def test_has_active_sessions_false_when_none_active(self) -> None:
    svc = {"port": 1}
    with mock.patch.object(ar, "discover_opencode_service", return_value=svc), \
         mock.patch.object(ar, "_api_request", return_value=(200, {"data": {}}, {})):
        self.assertFalse(ar.has_active_sessions())

def test_has_active_sessions_fail_closed_on_api_error(self) -> None:
    svc = {"port": 1}
    with mock.patch.object(ar, "discover_opencode_service", return_value=svc), \
         mock.patch.object(ar, "_api_request", return_value=(401, {}, {})):
        self.assertTrue(ar.has_active_sessions())
    with mock.patch.object(ar, "discover_opencode_service", return_value=svc), \
         mock.patch.object(ar, "_api_request", side_effect=RuntimeError("down")):
        self.assertTrue(ar.has_active_sessions())
    with mock.patch.object(ar, "discover_opencode_service", return_value=None):
        self.assertTrue(ar.has_active_sessions())
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_auto_resume -v` (from repo root; adjust module path to however the suite is invoked — `python3 -m unittest discover -s tests -v` must work)
Expected: FAIL — `has_active_sessions` missing (AttributeError).

- [ ] **Step 3: Implement `has_active_sessions()` in `src/auto_resume.py`**

Reuse the probe shape of `_session_activity_since` (lines 817-831): discover service (falsy → `True`), `GET /api/session/active` timeout 3.0, require status 200 and `body["data"]` dict (else `True`), return `True` iff any entry's type (dict `entry.get("type")` or the entry itself) is a string in `{"running", "busy", "working"}` lowercased/stripped; all exceptions → `True`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest discover -s tests -v`
Expected: PASS (whole suite; new tests green, no regressions).

- [ ] **Step 5: Commit**

```bash
git add tests/test_auto_resume.py src/auto_resume.py
git commit -m "feat(auto-resume): add fail-closed any-session-active probe"
```

---

### Task 2: Guard periodic hop (gating, no-resume rotation, main wiring)

**Files:**
- Modify: `src/zen_guard.py` — constants near line 39 (`AUTO_RESUME_DELAY_SECONDS`), wrapper near `_auto_resume_enabled` (line 288), `_rotate` signature (line 808) + success-branch `_queue_auto_resume` calls (lines 875, 906, 981), new `_periodic_hop_due`/`_maybe_periodic_hop` before `main()` (line 1024), wiring in `main()` after line 1086
- Test: `tests/test_zen_guard.py`

**Interfaces:**
- Consumes: Task 1's `auto_resume.has_active_sessions() -> bool`; existing `_rotate(state, warp_bin, session_id, session_ids)`, `_mark_failed_attempt(state, now) -> int`, `_next_cooldown` (sets `pending_wall=False`), `append_log`, `GUARD_LOG_FILE`.
- Produces: `PERIODIC_HOP_SECONDS = 1200`; `_any_session_active() -> bool` (fail-closed `True` on import error); `_periodic_hop_due(state, now, cooldown_until) -> bool`; `_maybe_periodic_hop(state, warp_bin, now, cooldown_until) -> bool`; `_rotate(..., queue_resume: bool = True)`.

- [ ] **Step 1: Write the failing tests** in `tests/test_zen_guard.py`

```python
def test_periodic_hop_due_after_1200s_since_last_hop(self) -> None:
    state = zg._default_state()
    state["last_hop_done_at"] = 1000.0
    self.assertFalse(zg._periodic_hop_due(state, 2199.0, 0.0))
    self.assertTrue(zg._periodic_hop_due(state, 2200.0, 0.0))

def test_periodic_hop_due_uses_last_hop_fallback_and_zero_state(self) -> None:
    state = zg._default_state()
    state["last_hop"] = 1000  # legacy/manual hop: no last_hop_done_at
    self.assertFalse(zg._periodic_hop_due(state, 2199.0, 0.0))
    self.assertTrue(zg._periodic_hop_due(state, 2200.0, 0.0))
    fresh = zg._default_state()
    self.assertTrue(zg._periodic_hop_due(fresh, 5000.0, 0.0))

def test_periodic_hop_blocked_by_wall_resume_and_cooldown(self) -> None:
    state = zg._default_state()
    state["last_hop_done_at"] = 1000.0
    state["pending_wall"] = True
    self.assertFalse(zg._periodic_hop_due(state, 5000.0, 0.0))
    state["pending_wall"] = False
    state["resume_due_at"] = 6000.0
    self.assertFalse(zg._periodic_hop_due(state, 5000.0, 0.0))
    state["resume_due_at"] = 0.0
    self.assertFalse(zg._periodic_hop_due(state, 5000.0, 6000.0))

def test_maybe_periodic_hop_skips_when_session_active(self) -> None:
    state = zg._default_state()
    state["last_hop_done_at"] = 1000.0
    with mock.patch.object(zg, "_any_session_active", return_value=True), \
         mock.patch.object(zg, "_rotate") as rotate:
        self.assertFalse(zg._maybe_periodic_hop(state, None, 2200.0, 0.0))
    rotate.assert_not_called()

def test_maybe_periodic_hop_rotates_without_queueing_resume(self) -> None:
    state = zg._default_state()
    state["last_hop_done_at"] = 1000.0
    with mock.patch.object(zg, "_any_session_active", return_value=False), \
         mock.patch.object(zg, "_rotate") as rotate, \
         mock.patch.object(zg, "append_log"):
        self.assertTrue(zg._maybe_periodic_hop(state, None, 2200.0, 0.0))
    rotate.assert_called_once_with(state, None, "", [], queue_resume=False)

def test_maybe_periodic_hop_failure_backs_off_without_pending_wall(self) -> None:
    state = zg._default_state()
    state["last_hop_done_at"] = 1000.0
    with mock.patch.object(zg, "_any_session_active", return_value=False), \
         mock.patch.object(zg, "_rotate", side_effect=RuntimeError("boom")), \
         mock.patch.object(zg, "_save_state"), \
         mock.patch.object(zg, "append_log"):
        self.assertTrue(zg._maybe_periodic_hop(state, None, 2200.0, 0.0))
    self.assertFalse(state["pending_wall"])
    self.assertGreater(float(state["cooldown_until"]), 2200.0)
    self.assertEqual(state.get("resume_sessions"), [])

def test_rotate_periodic_success_queues_no_resume_and_resets_clock(self) -> None:
    # Mirror test_rotate_queues_delayed_auto_resume_for_stopped_session (tor mocks),
    # calling zg._rotate(state, None, "", [], queue_resume=False) at time 1000.0.
    # Assert: hops == 1, last_hop_done_at == 1000.0, resume_due_at == 0.0,
    # resume_sessions == [], and _periodic_hop_due(state, 2199.0, 0.0) is False
    # while _periodic_hop_due(state, 2200.0, 0.0) is True.

def test_main_periodic_hop_runs_only_when_no_wall(self) -> None:
    # Mirror the existing main-loop test (~line 504): _process_wall_events -> False,
    # _dispatch_due_auto_resume mocked, _maybe_periodic_hop mocked -> True,
    # _attempt_rotation mocked. Assert _maybe_periodic_hop called once and
    # _attempt_rotation not called in that poll.
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest discover -s tests -v`
Expected: FAIL — `_periodic_hop_due`/`_maybe_periodic_hop` missing, `_rotate` rejects `queue_resume`.

- [ ] **Step 3: Implement in `src/zen_guard.py`**

1. Add `PERIODIC_HOP_SECONDS = 1200` beside `AUTO_RESUME_DELAY_SECONDS`.
2. Add `_any_session_active()` next to `_auto_resume_enabled`: lazy `from auto_resume import has_active_sessions`, any exception → `True`.
3. `_rotate`: add keyword `queue_resume: bool = True`; wrap each success-branch `_queue_auto_resume(state, sid, targets)` (tor ~875, custom ~906, warp ~981) in `if queue_resume:`.
4. Add `_periodic_hop_due(state, now, cooldown_until)`: coerce floats defensively; `last = max(last_hop_done_at or 0, last_hop or 0)`; due iff (`last <= 0` or `now - last >= PERIODIC_HOP_SECONDS`) and `now >= cooldown_until` and not `pending_wall` and `float(resume_due_at or 0) <= 0`.
5. Add `_maybe_periodic_hop(state, warp_bin, now, cooldown_until) -> bool`: not due → `False`; `_any_session_active()` → `False` (no log); else `append_log` a `[periodic-hop] due … rotating` line, `try: _rotate(state, warp_bin, "", [], queue_resume=False)` / `except Exception as exc:` log + `_mark_failed_attempt(state, time.time())`; finally if `state.get("pending_wall")`: set `False`, `_save_state(state)`, log retry-after-cooldown. Return `True`.
6. Wire in `main()` immediately after the `cooldown_until` computation (after line 1086, before the `pending_wall` promotion at 1088):

```python
            if not wall and _maybe_periodic_hop(state, warp_bin, now, cooldown_until):
                continue
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest discover -s tests -v`
Expected: PASS — all prior tests (wall/resume/stale regression) plus new periodic tests.

- [ ] **Step 5: Commit**

```bash
git add tests/test_zen_guard.py src/zen_guard.py
git commit -m "feat(guard): periodic 20-minute hop when no sessions are running"
```

---

### Task 3: Full verification and guarded deploy

**Files:**
- Modify (installed copies only): `/home/clu/.local/share/opencode-unlimited/src/zen_guard.py`, `/home/clu/.local/share/opencode-unlimited/src/auto_resume.py`

**Interfaces:**
- Consumes: Tasks 1–2 committed in repo.
- Produces: live guard running the new code; OpenCode serve/TUI PIDs unchanged.

- [ ] **Step 1: Full suite + compile**

Run: `python3 -m unittest discover -s tests -v` and `python3 -m py_compile src/zen_guard.py src/auto_resume.py`
Expected: all tests OK; compile clean.

- [ ] **Step 2: Record protected PIDs, back up, install**

```bash
ps -o pid,lstart,cmd -p <opencode-serve-pid>,<opencode-tui-pid>  # discover via: ps -eo pid,lstart,cmd | grep -E 'opencode serve|/usr/bin/opencode$'
cp -a installed zen_guard.py auto_resume.py guard/state.json lane/auto_resume.flag -> /home/clu/.local/share/opencode-unlimited/backups/periodic-hop-<UTC timestamp>/
install -m 644 src/zen_guard.py src/auto_resume.py into installed src/
sha256sum repo vs installed (must match); python3 -m py_compile installed copies
```

- [ ] **Step 3: Restart ONLY the guard and verify**

```bash
systemctl --user restart opencode-unlimited-guard.service
sleep 12
systemctl --user is-active opencode-unlimited-guard.service
tail guard.log  # expect fresh "guard up" line, no "guard error"
cat guard/state.json  # pending_wall false, resume queue empty
cat lane/auto_resume.flag  # expect 1
ps -o pid,lstart,cmd -p <recorded serve pid>,<recorded tui pid>  # unchanged start times
```

Expected: guard active with new MainPID; protected PIDs identical; no errors in log tail.

- [ ] **Step 4: Commit and push**

```bash
git add docs/superpowers/specs/2026-12-25-periodic-hop-design.md docs/superpowers/plans/2026-12-25-periodic-hop.md
git commit -m "docs: periodic hop design and plan"
git push private main
```

(Amended/adjusted to actual commit flow used in Tasks 1–2; final HEAD pushed to `private/main`.)
