/** Pure parsing/formatting helpers for the OpenCode Unlimited plugin. */
import { homedir } from "node:os"
import { join, win32 } from "node:path"


export interface GuardState {
  hops: number
  deepResets: number
  blacklistCount: number
  currentEgress: string
  resumeDueAt: number
  resumeSession: string
}

export interface ContextUsageInfo {
  measured: number | null
  limit: number | null
  usedPct: number | null
  leftPct: number | null
  modelLabel: string
  compactionCount: number | null
}

export interface UsageReport {
  sessionTokensIn: number | null
  sessionTokensOut: number | null
  sessionCost: number | null
  modelLines: string[]
  contextMeasured?: number | null
  contextLimit?: number | null
  contextUsedPct?: number | null
  contextLeftPct?: number | null
  contextModel?: string
  compactionCount?: number | null
  rotations: number | null
  deepResets: number | null
  blacklistCount: number | null
  currentEgress: string
  pinnedEdge: string
  keeperUp: boolean | null
  guardUp: boolean | null
  laneProxyUp: boolean | null
  warpProxyUp: boolean | null
  autoResume: boolean | null
  storedFreeLimitErrors: number | null
  freeStepsToday?: number | null
  resumeDueAt?: number | null
  resumeSession?: string
}

export interface FooterParts {
  tokens?: number | null
  contextLeftPct?: number | null
  cost?: number | null
  rotations?: number | null
  egress64?: string
  keeperUp?: boolean | null
  guardUp?: boolean | null
}

const EMPTY_GUARD: GuardState = {
  hops: 0,
  deepResets: 0,
  blacklistCount: 0,
  currentEgress: "",
  resumeDueAt: 0,
  resumeSession: "",
}

export function parseGuardState(text: string): GuardState {
  try {
    const data = JSON.parse(text) as Record<string, unknown>
    if (!data || typeof data !== "object") return { ...EMPTY_GUARD }
    const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : 0)
    return {
      hops: num(data.hops),
      deepResets: num(data.auto_deep_resets),
      blacklistCount: Array.isArray(data.blacklist) ? data.blacklist.length : 0,
      currentEgress: typeof data.current === "string" ? data.current : "",
      resumeDueAt: Math.max(0, num(data.resume_due_at)),
      resumeSession: typeof data.resume_session === "string" ? data.resume_session : "",
    }
  } catch {
    return { ...EMPTY_GUARD }
  }
}

/** Countdown line for the right sidebar; null when no delayed continue is pending. */
export function formatResumeTimer(dueAt: number | null | undefined, nowMs: number): string | null {
  if (typeof dueAt !== "number" || !Number.isFinite(dueAt) || dueAt <= 0) return null
  if (!Number.isFinite(nowMs)) return null
  const remaining = dueAt - nowMs / 1000
  if (remaining <= 0) return "sending continue…"
  const totalSeconds = Math.max(1, Math.ceil(remaining))
  const minutes = Math.floor(totalSeconds / 60)
  const seconds = String(totalSeconds % 60).padStart(2, "0")
  return `continue in ${minutes}:${seconds}`
}

export function formatV6_64(ip: string): string {
  const clean = (ip ?? "").trim()
  if (!clean) return "—"
  // IPv6 only in the lane; require at least 4 groups (or a compressed :: form).
  if (!/^[0-9a-fA-F:]+$/.test(clean) || !clean.includes(":")) return "—"
  const head = clean.split("::")[0]
  const groups = head.split(":").filter(Boolean)
  if (groups.length >= 4) return `${groups.slice(0, 4).join(":")}::/64`
  if (clean.includes("::") && groups.length >= 1 && groups.length < 4) {
    // Compressed form with too few explicit groups to derive a /64.
    return "—"
  }
  return "—"
}

export function formatTokens(n: number): string {
  if (!Number.isFinite(n) || n < 0) return "—"
  if (n < 1000) return String(Math.round(n))
  if (n < 1_000_000) return `${n < 10_000 ? trimNum(n / 1000) : Math.round(n / 1000)}k`
  return `${trimNum(n / 1_000_000)}M`
}

function trimNum(v: number): string {
  const r = Math.round(v * 10) / 10
  return Number.isInteger(r) ? String(r) : r.toFixed(1)
}

export function formatCost(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return "—"
  return `$${n.toFixed(2)}`
}

function finiteNum(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null
}

/** Actual context occupancy percent from measured/limit. Null when not knowable. */
export function contextPercent(
  measured: unknown,
  limit: unknown,
): { usedPct: number; leftPct: number } | null {
  const m = finiteNum(measured)
  const l = finiteNum(limit)
  if (m === null || l === null || m < 0 || l <= 0) return null
  const usedPct = Math.min(100, Math.max(0, Math.round((100 * m) / l)))
  return { usedPct, leftPct: 100 - usedPct }
}

/** Parse a session.contextUsage payload defensively; garbage -> all null/"". */
export function parseContextUsage(raw: unknown): ContextUsageInfo {
  const empty: ContextUsageInfo = {
    measured: null,
    limit: null,
    usedPct: null,
    leftPct: null,
    modelLabel: "",
    compactionCount: null,
  }
  if (!raw || typeof raw !== "object") return empty
  const unwrapped: any = Array.isArray((raw as any).data) ? raw : (raw as any).data && typeof (raw as any).data === "object" && ((raw as any).data.window || (raw as any).window === undefined) ? (raw as any).data : raw
  const win = unwrapped?.window
  if (!win || typeof win !== "object") return empty
  const measured = finiteNum(win.measured)
  const limit = finiteNum(win.limit)
  const pct = contextPercent(measured, limit)
  const model = win.model
  const modelLabel =
    model && typeof model === "object" && (typeof model.id === "string" || typeof model.providerID === "string")
      ? `${typeof model.providerID === "string" ? model.providerID : "?"} / ${typeof model.id === "string" ? model.id : "?"}${typeof model.variant === "string" && model.variant ? ` (${model.variant})` : ""}`
      : ""
  return {
    measured: pct ? measured : null,
    limit: pct ? limit : null,
    usedPct: pct?.usedPct ?? null,
    leftPct: pct?.leftPct ?? null,
    modelLabel,
    compactionCount: finiteNum(unwrapped?.compactionCount),
  }
}

/** Start of the current free-quota window: last 2:00 AM local (provider reset time). */
export function quotaWindowStart(nowMs: number): number {
  const now = new Date(Number.isFinite(nowMs) ? nowMs : Date.now())
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 2, 0, 0, 0)
  if (now.getTime() < start.getTime()) start.setDate(start.getDate() - 1)
  return start.getTime()
}

/**
 * Count free-model steps (messages carrying a model) created at/after the
 * window start. Same population the by-model aggregation counts. Actual
 * local history only — the provider publishes no quota total or remaining %.
 */
export function countFreeSteps(messages: unknown, windowStartMs: number): number {
  if (!Array.isArray(messages) || !Number.isFinite(windowStartMs)) return 0
  let n = 0
  for (const msg of messages) {
    if (!msg || typeof msg !== "object") continue
    const m: any = msg
    const id = m.model?.id
    const created = m.time?.created
    if (typeof id !== "string" || !id.endsWith("-free")) continue
    if (typeof created !== "number" || !Number.isFinite(created)) continue
    if (created >= windowStartMs) n += 1
  }
  return n
}

export function parseStoredErrorCount(text: string): number | null {
  try {
    const data = JSON.parse(text) as Record<string, unknown>
    const cleared = typeof data.cleared === "number" ? data.cleared : NaN
    const deleted = typeof data.deleted === "number" ? data.deleted : 0
    if (!Number.isFinite(cleared)) return null
    return cleared + deleted
  } catch {
    return null
  }
}

export function buildFooterLine(parts: FooterParts): string {
  const out: string[] = ["unlimited"]
  if (parts.tokens !== null && parts.tokens !== undefined) {
    out.push(`${formatTokens(parts.tokens)} tok`)
  }
  if (parts.contextLeftPct !== null && parts.contextLeftPct !== undefined && Number.isFinite(parts.contextLeftPct)) {
    out.push(`ctx ${Math.round(parts.contextLeftPct)}% left`)
  }
  if (parts.cost !== null && parts.cost !== undefined) {
    out.push(formatCost(parts.cost))
  }
  if (parts.rotations !== null && parts.rotations !== undefined) {
    out.push(`rot ${parts.rotations}`)
  }
  if (parts.egress64) out.push(parts.egress64)
  const health: string[] = []
  if (parts.keeperUp !== null && parts.keeperUp !== undefined) {
    health.push(parts.keeperUp ? "keeper ✓" : "keeper —")
  }
  if (parts.guardUp !== null && parts.guardUp !== undefined) {
    health.push(parts.guardUp ? "guard ✓" : "guard —")
  }
  if (health.length > 0) out.push(health.join(" "))
  return out.join(" · ")
}

function numOrUnknown(v: number | null): string {
  return v === null ? "unknown" : String(v)
}

export function buildUsageLines(r: UsageReport): string[] {
  const lines: string[] = []
  lines.push("OpenCode Unlimited — usage")
  lines.push("")
  lines.push("Session")
  const total =
    r.sessionTokensIn === null || r.sessionTokensOut === null
      ? null
      : r.sessionTokensIn + r.sessionTokensOut
  lines.push(
    `  tokens: in ${r.sessionTokensIn === null ? "unknown" : formatTokens(r.sessionTokensIn)} · out ${r.sessionTokensOut === null ? "unknown" : formatTokens(r.sessionTokensOut)} · total ${total === null ? "unknown" : formatTokens(total)}`,
  )
  lines.push(`  cost: ${formatCost(r.sessionCost)}`)
  if (
    r.contextMeasured !== null &&
    r.contextMeasured !== undefined &&
    r.contextLimit !== null &&
    r.contextLimit !== undefined &&
    r.contextUsedPct !== null &&
    r.contextUsedPct !== undefined &&
    r.contextLeftPct !== null &&
    r.contextLeftPct !== undefined
  ) {
    const modelPart = r.contextModel ? `, ${r.contextModel}` : ""
    const compactPart =
      typeof r.compactionCount === "number" && r.compactionCount > 0 ? ` · compacted ${r.compactionCount}×` : ""
    lines.push(
      `  context: ${formatTokens(r.contextMeasured)} of ${formatTokens(r.contextLimit)} (${r.contextUsedPct}% used · ${r.contextLeftPct}% left${modelPart})${compactPart}`,
    )
  } else {
    lines.push("  context: unknown")
  }
  if (r.modelLines.length > 0) {
    lines.push("  by model:")
    for (const line of r.modelLines) lines.push(`    ${line}`)
  } else {
    lines.push("  by model: unknown")
  }
  lines.push("")
  lines.push("Lane")
  lines.push(`  rotations: ${numOrUnknown(r.rotations)}`)
  lines.push(
    `  free steps today: ${r.freeStepsToday === null || r.freeStepsToday === undefined ? "unknown" : r.freeStepsToday}`,
  )
  lines.push(`  auto deep resets: ${numOrUnknown(r.deepResets)}`)
  lines.push(`  blacklisted /64s: ${numOrUnknown(r.blacklistCount)}`)
  lines.push(`  egress: ${r.currentEgress ? formatV6_64(r.currentEgress) : "unknown"} (${r.currentEgress || "—"})`)
  lines.push(`  pinned edge: ${r.pinnedEdge || "unknown"}`)
  lines.push(`  stored free-limit errors: ${r.storedFreeLimitErrors === null ? "unknown" : r.storedFreeLimitErrors}`)
  lines.push("")
  lines.push("Health")
  const yn = (v: boolean | null) => (v === null ? "unknown" : v ? "up" : "down")
  lines.push(`  keeper: ${yn(r.keeperUp)} · guard: ${yn(r.guardUp)}`)
  lines.push(`  lane proxy :41987: ${yn(r.laneProxyUp)} · warp SOCKS5 :40000: ${yn(r.warpProxyUp)}`)
  lines.push(`  auto-resume: ${r.autoResume === null ? "unknown" : r.autoResume ? "enabled" : "disabled"}`)
  return lines
}

function envText(value: unknown): string {
  return typeof value === "string" ? value.trim() : ""
}

export function resolveLaneDir(
  options: Record<string, any> = {},
  platform: string = process.platform,
  env: Record<string, string | undefined> = process.env,
  home: string = homedir(),
): string {
  const fromEnv = envText(env.OUC_LANE_DIR)
  if (fromEnv) return fromEnv
  const fromOpt = envText(options.laneDir)
  if (fromOpt) return fromOpt
  if (platform === "win32") {
    const local = envText(env.LOCALAPPDATA)
    const base = local || win32.join(home, "AppData", "Local")
    return win32.join(base, "opencode-unlimited")
  }
  const xdg = envText(env.XDG_DATA_HOME)
  const base = xdg ? join(xdg) : join(home, ".local", "share")
  return join(base, "opencode-unlimited")
}

export function resolveClearBin(
  options: Record<string, any> = {},
  platform: string = process.platform,
  env: Record<string, string | undefined> = process.env,
  home: string = homedir(),
): string {
  const fromEnv = envText(env.OUC_CLEAR_BIN)
  if (fromEnv) return fromEnv
  const fromOpt = envText(options.clearBin)
  if (fromOpt) return fromOpt
  if (platform === "win32") {
    return win32.join(resolveLaneDir(options, platform, env, home), "bin", "opencode-unlimited-clear.cmd")
  }
  return join(home, ".local", "bin", "opencode-unlimited-clear")
}

export function resolveHopBin(
  options: Record<string, any> = {},
  platform: string = process.platform,
  env: Record<string, string | undefined> = process.env,
  home: string = homedir(),
): string {
  const fromEnv = envText(env.OUC_HOP_BIN)
  if (fromEnv) return fromEnv
  const fromOpt = envText(options.hopBin)
  if (fromOpt) return fromOpt
  if (platform === "win32") {
    return win32.join(resolveLaneDir(options, platform, env, home), "bin", "opencode-unlimited-hop.cmd")
  }
  return join(home, ".local", "bin", "opencode-unlimited-hop")
}

export function scheduledTaskName(unit: string): string | null {
  const normalized = unit.trim().toLowerCase()
  if (normalized === "opencode-unlimited-keeper") return "OpencodeUnlimited-Keeper"
  if (normalized === "opencode-unlimited-guard") return "OpencodeUnlimited-Guard"
  return null
}

export function parseScheduledTaskStatus(stdout: string): boolean | null {
  const match = /^\s*Status:\s*([^\r\n]+)/im.exec(stdout)
  if (!match) return null
  return match[1].trim().toLowerCase() === "running"
}
