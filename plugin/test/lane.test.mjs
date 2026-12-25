import assert from "node:assert/strict"
import test from "node:test"
import {
  buildFooterLine,
  buildUsageLines,
  contextPercent,
  countFreeSteps,
  formatCost,
  formatResumeTimer,
  formatTokens,
  formatV6_64,
  parseContextUsage,
  parseGuardState,
  parseStoredErrorCount,
  quotaWindowStart,
} from "../src/lane.ts"

test("parseGuardState reads hops, resets, blacklist, egress, and delayed resume", () => {
  const s = parseGuardState(
    JSON.stringify({
      hops: 4,
      auto_deep_resets: 2,
      blacklist: ["2a09:x::/64"],
      current: "2a09:bac5:4847:2c5a::46b:5b",
      resume_due_at: 1798072293.5,
      resume_session: "ses_target",
    }),
  )
  assert.deepEqual(s, {
    hops: 4,
    deepResets: 2,
    blacklistCount: 1,
    currentEgress: "2a09:bac5:4847:2c5a::46b:5b",
    resumeDueAt: 1798072293.5,
    resumeSession: "ses_target",
  })
})

test("parseGuardState tolerates corrupt or missing input", () => {
  const empty = {
    hops: 0,
    deepResets: 0,
    blacklistCount: 0,
    currentEgress: "",
    resumeDueAt: 0,
    resumeSession: "",
  }
  assert.deepEqual(parseGuardState("not json"), empty)
  assert.deepEqual(parseGuardState(""), empty)
  assert.deepEqual(parseGuardState("{}"), empty)
  assert.deepEqual(
    parseGuardState('{"resume_due_at":"soon","resume_session":42}'),
    empty,
  )
})

test("formatResumeTimer counts down to the delayed continue message", () => {
  assert.equal(formatResumeTimer(1000, 880_000), "continue in 2:00")
  assert.equal(formatResumeTimer(1000, 880_999), "continue in 2:00")
  assert.equal(formatResumeTimer(1000, 881_000), "continue in 1:59")
  assert.equal(formatResumeTimer(1000, 994_400), "continue in 0:06")
  assert.equal(formatResumeTimer(1000, 999_000), "continue in 0:01")
})

test("formatResumeTimer shows due state once countdown reaches zero", () => {
  assert.equal(formatResumeTimer(1000, 1_000_000), "sending continue…")
  assert.equal(formatResumeTimer(1000, 1_005_000), "sending continue…")
})

test("formatResumeTimer returns null when no resume is pending", () => {
  assert.equal(formatResumeTimer(0, 1_000_000), null)
  assert.equal(formatResumeTimer(null, 1_000_000), null)
  assert.equal(formatResumeTimer(undefined, 1_000_000), null)
  assert.equal(formatResumeTimer(Number.NaN, 1_000_000), null)
  assert.equal(formatResumeTimer(Number.POSITIVE_INFINITY, 1_000_000), null)
  assert.equal(formatResumeTimer(1000, Number.NaN), null)
})

test("formatV6_64 keeps first four groups", () => {
  assert.equal(formatV6_64("2a09:bac5:4847:2c5a::46b:5b"), "2a09:bac5:4847:2c5a::/64")
  assert.equal(formatV6_64(""), "—")
  assert.equal(formatV6_64("not-an-ip"), "—")
})

test("formatTokens compacts large counts", () => {
  assert.equal(formatTokens(0), "0")
  assert.equal(formatTokens(999), "999")
  assert.equal(formatTokens(128400), "128k")
  assert.equal(formatTokens(2_500_000), "2.5M")
})

test("formatCost shows dollars, dash for unknown", () => {
  assert.equal(formatCost(0.42), "$0.42")
  assert.equal(formatCost(1.5), "$1.50")
  assert.equal(formatCost(null), "—")
  assert.equal(formatCost(undefined), "—")
})

test("parseStoredErrorCount sums cleared+deleted, null on garbage", () => {
  assert.equal(parseStoredErrorCount('{"cleared":3,"deleted":1}'), 4)
  assert.equal(parseStoredErrorCount('{"cleared":0,"deleted":0}'), 0)
  assert.equal(parseStoredErrorCount("nope"), null)
  assert.equal(parseStoredErrorCount(""), null)
})

test("buildFooterLine joins present parts only", () => {
  assert.equal(
    buildFooterLine({
      tokens: 128400,
      cost: 0.42,
      rotations: 4,
      egress64: "2a09:bac5:4847:2c5a::/64",
      keeperUp: true,
      guardUp: true,
    }),
    "unlimited · 128k tok · $0.42 · rot 4 · 2a09:bac5:4847:2c5a::/64 · keeper ✓ guard ✓",
  )
  assert.equal(buildFooterLine({}), "unlimited")
  assert.equal(
    buildFooterLine({ keeperUp: false, guardUp: false }),
    "unlimited · keeper — guard —",
  )
})

test("contextPercent computes actual used/left from measured and limit", () => {
  assert.deepEqual(contextPercent(26000, 200000), { usedPct: 13, leftPct: 87 })
  assert.deepEqual(contextPercent(0, 200000), { usedPct: 0, leftPct: 100 })
  assert.deepEqual(contextPercent(200000, 200000), { usedPct: 100, leftPct: 0 })
})

test("contextPercent clamps over-limit and rejects invalid input", () => {
  assert.deepEqual(contextPercent(400000, 200000), { usedPct: 100, leftPct: 0 })
  assert.equal(contextPercent(100, 0), null)
  assert.equal(contextPercent(0, 0), null)
  assert.equal(contextPercent(-5, 200000), null)
  assert.equal(contextPercent(100, -1), null)
  assert.equal(contextPercent(null, 200000), null)
  assert.equal(contextPercent(100, undefined), null)
  assert.equal(contextPercent("26k", 200000), null)
  assert.equal(contextPercent(Number.NaN, 200000), null)
})

test("parseContextUsage reads window from context usage payload", () => {
  const info = parseContextUsage({
    sessionID: "ses_1",
    compactionCount: 2,
    window: {
      measured: 26000,
      limit: 200000,
      lastOutput: 900,
      model: { id: "muse-ember-1.1-free", providerID: "opencode", variant: "max" },
    },
  })
  assert.deepEqual(info, {
    measured: 26000,
    limit: 200000,
    usedPct: 13,
    leftPct: 87,
    modelLabel: "opencode / muse-ember-1.1-free (max)",
    compactionCount: 2,
  })
})

test("parseContextUsage unwraps {data} and degrades garbage to nulls", () => {
  const wrapped = parseContextUsage({ data: { window: { measured: 100000, limit: 200000 } } })
  assert.equal(wrapped.leftPct, 50)
  assert.equal(wrapped.modelLabel, "")
  const empty = {
    measured: null,
    limit: null,
    usedPct: null,
    leftPct: null,
    modelLabel: "",
    compactionCount: null,
  }
  assert.deepEqual(parseContextUsage(null), empty)
  assert.deepEqual(parseContextUsage({}), empty)
  assert.deepEqual(parseContextUsage({ window: { measured: "x", limit: 0 } }), empty)
})

test("buildFooterLine shows context left percent when present", () => {
  assert.equal(
    buildFooterLine({ tokens: 249000, contextLeftPct: 87, cost: 0 }),
    "unlimited · 249k tok · ctx 87% left · $0.00",
  )
  assert.equal(buildFooterLine({ tokens: 10, contextLeftPct: null }), "unlimited · 10 tok")
  assert.equal(buildFooterLine({ contextLeftPct: 0 }), "unlimited · ctx 0% left")
})

test("buildUsageLines renders context line from measured/limit", () => {
  const text = buildUsageLines({
    sessionTokensIn: 213000,
    sessionTokensOut: 36000,
    sessionCost: 0,
    modelLines: [],
    contextMeasured: 26000,
    contextLimit: 200000,
    contextUsedPct: 13,
    contextLeftPct: 87,
    contextModel: "opencode / muse-ember-1.1-free (max)",
    rotations: 4,
    deepResets: 2,
    blacklistCount: 0,
    currentEgress: "",
    pinnedEdge: "",
    keeperUp: true,
    guardUp: true,
    laneProxyUp: true,
    warpProxyUp: true,
    autoResume: false,
    storedFreeLimitErrors: 0,
  }).join("\n")
  assert.match(text, /context: 26k of 200k \(13% used · 87% left, opencode \/ muse-ember-1\.1-free \(max\)\)/)
})

test("buildUsageLines renders every section", () => {
  const lines = buildUsageLines({
    sessionTokensIn: 1000,
    sessionTokensOut: 250,
    sessionCost: 0.42,
    modelLines: ["opencode/muse: 1.2k tok"],
    rotations: 4,
    deepResets: 2,
    blacklistCount: 0,
    currentEgress: "2a09:bac5:4847:2c5a::46b:5b",
    pinnedEdge: "2606:4700:20::681a:841",
    keeperUp: true,
    guardUp: true,
    laneProxyUp: true,
    warpProxyUp: true,
    autoResume: false,
    storedFreeLimitErrors: 0,
  })
  const text = lines.join("\n")
  assert.match(text, /Session/)
  assert.match(text, /1\.2k tok|1250/)
  assert.match(text, /opencode\/muse/)
  assert.match(text, /rotations: 4|Rotations: 4/)
  assert.match(text, /2a09:bac5:4847:2c5a::\/64/)
  assert.match(text, /2606:4700:20::681a:841/)
  assert.match(text, /stored free-limit errors: 0/i)
})

test("buildUsageLines reports unknown stored errors as unknown, not zero", () => {
  const lines = buildUsageLines({
    sessionTokensIn: null,
    sessionTokensOut: null,
    sessionCost: null,
    modelLines: [],
    rotations: null,
    deepResets: null,
    blacklistCount: null,
    currentEgress: "",
    pinnedEdge: "",
    keeperUp: null,
    guardUp: null,
    laneProxyUp: null,
    warpProxyUp: null,
    autoResume: null,
    storedFreeLimitErrors: null,
  })
  const text = lines.join("\n")
  assert.match(text, /unknown/i)
  assert.doesNotMatch(text, /stored free-limit errors: 0/i)
})

test("footer labels context percent with ctx prefix", () => {
  const line = buildFooterLine({ tokens: 1000, contextLeftPct: 87, cost: 0 })
  assert.match(line, /ctx 87% left/)
  assert.doesNotMatch(line, /· 87% left/)
})

const BASE_REPORT = {
  sessionTokensIn: 1,
  sessionTokensOut: 2,
  sessionCost: 0,
  modelLines: [],
  rotations: 4,
  deepResets: 2,
  blacklistCount: 0,
  currentEgress: "",
  pinnedEdge: "",
  keeperUp: true,
  guardUp: true,
  laneProxyUp: true,
  warpProxyUp: true,
  autoResume: false,
  storedFreeLimitErrors: 0,
}

test("buildUsageLines shows actual free steps today count", () => {
  const text = buildUsageLines({ ...BASE_REPORT, freeStepsToday: 123 }).join("\n")
  assert.match(text, /free steps today: 123/)
})

test("buildUsageLines shows unknown when free steps today unavailable", () => {
  const text = buildUsageLines({ ...BASE_REPORT, freeStepsToday: null }).join("\n")
  assert.match(text, /free steps today: unknown/)
})

test("quotaWindowStart returns last 2AM local", () => {
  assert.equal(
    quotaWindowStart(new Date(2026, 11, 21, 15, 0).getTime()),
    new Date(2026, 11, 21, 2, 0).getTime(),
  )
  assert.equal(
    quotaWindowStart(new Date(2026, 11, 21, 1, 0).getTime()),
    new Date(2026, 11, 20, 2, 0).getTime(),
  )
  assert.equal(
    quotaWindowStart(new Date(2026, 11, 21, 2, 0).getTime()),
    new Date(2026, 11, 21, 2, 0).getTime(),
  )
})

test("countFreeSteps counts only free-model steps at/after window start", () => {
  const start = new Date(2026, 11, 21, 2, 0).getTime()
  const after = start + 1000
  const before = start - 1000
  const msgs = [
    { model: { id: "muse-ember-1.1-free", providerID: "opencode" }, time: { created: after } },
    { model: { id: "deepseek-v4.1-flash-free", providerID: "opencode" }, time: { created: start } },
    { model: { id: "gpt-5", providerID: "openai" }, time: { created: after } },
    { model: { id: "muse-ember-1.1-free", providerID: "opencode" }, time: { created: before } },
    { model: { id: "muse-ember-1.1-free", providerID: "opencode" } },
    { time: { created: after } },
    null,
    "garbage",
  ]
  assert.equal(countFreeSteps(msgs, start), 2)
  assert.equal(countFreeSteps([], start), 0)
  assert.equal(countFreeSteps(null, start), 0)
})

test("resolveLaneDir uses Windows LocalAppData by default and supports env/option overrides", async () => {
  const { resolveLaneDir } = await import("../src/lane.ts")
  assert.equal(
    resolveLaneDir({}, "win32", { LOCALAPPDATA: "C:\\Users\\me\\AppData\\Local" }, "C:\\Users\\me"),
    "C:\\Users\\me\\AppData\\Local\\opencode-unlimited",
  )
  assert.equal(
    resolveLaneDir({}, "win32", {}, "C:\\Users\\me"),
    "C:\\Users\\me\\AppData\\Local\\opencode-unlimited",
  )
  assert.equal(
    resolveLaneDir({}, "win32", { LOCALAPPDATA: "C:\\L", OUC_LANE_DIR: "D:\\custom" }, "C:\\Users\\me"),
    "D:\\custom",
  )
  assert.equal(
    resolveLaneDir({ laneDir: "E:\\opt" }, "win32", { LOCALAPPDATA: "C:\\L" }, "C:\\Users\\me"),
    "E:\\opt",
  )
})

test("resolveLaneDir keeps Linux defaults and XDG behavior", async () => {
  const { resolveLaneDir } = await import("../src/lane.ts")
  assert.equal(
    resolveLaneDir({}, "linux", {}, "/home/me"),
    "/home/me/.local/share/opencode-unlimited",
  )
  assert.equal(
    resolveLaneDir({}, "linux", { XDG_DATA_HOME: "/data" }, "/home/me"),
    "/data/opencode-unlimited",
  )
})

test("resolveClearBin and resolveHopBin use Windows cmd wrappers under the lane bin dir", async () => {
  const { resolveClearBin, resolveHopBin } = await import("../src/lane.ts")
  const env = { LOCALAPPDATA: "C:\\Users\\me\\AppData\\Local" }
  assert.equal(
    resolveClearBin({}, "win32", env, "C:\\Users\\me"),
    "C:\\Users\\me\\AppData\\Local\\opencode-unlimited\\bin\\opencode-unlimited-clear.cmd",
  )
  assert.equal(
    resolveHopBin({}, "win32", env, "C:\\Users\\me"),
    "C:\\Users\\me\\AppData\\Local\\opencode-unlimited\\bin\\opencode-unlimited-hop.cmd",
  )
  assert.equal(resolveClearBin({}, "linux", {}, "/home/me"), "/home/me/.local/bin/opencode-unlimited-clear")
  assert.equal(resolveHopBin({}, "linux", {}, "/home/me"), "/home/me/.local/bin/opencode-unlimited-hop")
  assert.equal(
    resolveHopBin({ hopBin: "X:\\hop.cmd" }, "win32", env, "C:\\Users\\me"),
    "X:\\hop.cmd",
  )
})

test("scheduledTaskName maps service units to Windows tasks and parser reads status", async () => {
  const { scheduledTaskName, parseScheduledTaskStatus } = await import("../src/lane.ts")
  assert.equal(scheduledTaskName("opencode-unlimited-keeper"), "OpencodeUnlimited-Keeper")
  assert.equal(scheduledTaskName("opencode-unlimited-guard"), "OpencodeUnlimited-Guard")
  assert.equal(scheduledTaskName("other"), null)
  assert.equal(parseScheduledTaskStatus("TaskName: OpencodeUnlimited-Keeper\r\nStatus: Running\r\n"), true)
  assert.equal(parseScheduledTaskStatus("TaskName: X\r\nStatus: Ready\r\n"), false)
  assert.equal(parseScheduledTaskStatus(""), null)
})
