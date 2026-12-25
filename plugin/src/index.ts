import { Plugin } from "@opencode/plugin"
import { execFile } from "node:child_process"
import { connect } from "node:net"
import { mkdir, readFile, rename, writeFile } from "node:fs/promises"
import { join } from "node:path"
import {
  buildUsageLines,
  countFreeSteps,
  formatCost,
  formatTokens,
  parseContextUsage,
  parseGuardState,
  parseScheduledTaskStatus,
  parseStoredErrorCount,
  quotaWindowStart,
  resolveClearBin,
  resolveHopBin,
  resolveLaneDir,
  scheduledTaskName,
  type UsageReport,
} from "./lane.ts"
import { Unlimited, type UsageResult } from "./rpc.ts"

const RPC_ID = "opencode-unlimited"

const IS_WINDOWS = process.platform === "win32"

function laneDir(options: Record<string, any>): string {
  return resolveLaneDir(options)
}

function clearBin(options: Record<string, any>): string {
  return resolveClearBin(options)
}

function hopBin(options: Record<string, any>): string {
  return resolveHopBin(options)
}

async function readText(path: string): Promise<string> {
  try {
    return await readFile(path, "utf8")
  } catch {
    return ""
  }
}

function portUp(port: number, timeoutMs = 1200): Promise<boolean | null> {
  return new Promise((resolve) => {
    let done = false
    const finish = (v: boolean | null) => {
      if (!done) {
        done = true
        try {
          socket.destroy()
        } catch {}
        resolve(v)
      }
    }
    const socket = connect({ host: "127.0.0.1", port })
    socket.setTimeout(timeoutMs)
    socket.once("connect", () => finish(true))
    socket.once("timeout", () => finish(false))
    socket.once("error", (err: NodeJS.ErrnoException) => finish(err.code === "ECONNREFUSED" ? false : null))
  })
}

function runFile(cmd: string, args: string[], timeoutMs: number): Promise<{ stdout: string; ok: boolean }> {
  return new Promise((resolve) => {
    const isBatch = IS_WINDOWS && /\.(cmd|bat)$/i.test(cmd)
    execFile(
      cmd,
      args,
      { timeout: timeoutMs, shell: isBatch, windowsHide: true },
      (error, stdout) => {
        resolve({ stdout: stdout ?? "", ok: !error })
      },
    )
  })
}

async function serviceUp(unit: string): Promise<boolean | null> {
  if (IS_WINDOWS) {
    const task = scheduledTaskName(unit)
    if (!task) return null
    const { stdout, ok } = await runFile("schtasks.exe", ["/Query", "/TN", task, "/FO", "LIST"], 4000)
    const status = parseScheduledTaskStatus(stdout)
    if (status !== null) return status
    if (ok) return null
    if (/cannot find|does not exist|not found|no such/i.test(stdout)) return false
    return null
  }
  const { stdout, ok } = await runFile("systemctl", ["--user", "is-active", unit], 3000)
  const text = stdout.trim()
  if (text === "active") return true
  if (!ok && (text === "inactive" || text === "failed" || text === "unknown")) return false
  if (text === "inactive" || text === "failed") return false
  return null
}

interface SessionAgg {
  tokensIn: number | null
  tokensOut: number | null
  cost: number | null
  modelLines: string[]
}

function aggregateMessages(raw: unknown): SessionAgg {
  const messages: any[] = Array.isArray(raw)
    ? raw
    : Array.isArray((raw as any)?.data)
      ? (raw as any).data
      : []
  let tokensIn = 0
  let tokensOut = 0
  let cost = 0
  let sawTokens = false
  let sawCost = false
  const byModel = new Map<string, { calls: number; tokensIn: number; tokensOut: number; cost: number }>()

  for (const m of messages) {
    if (!m || typeof m !== "object") continue
    const type = typeof m.type === "string" ? m.type : ""
    // Assistant messages carry tokens/cost; other types (compaction) may too.
    const tokens = m.tokens
    const msgCost = typeof m.cost === "number" && Number.isFinite(m.cost) ? m.cost : null
    if (tokens && typeof tokens === "object") {
      const tin = typeof tokens.input === "number" && Number.isFinite(tokens.input) ? tokens.input : null
      const tout = typeof tokens.output === "number" && Number.isFinite(tokens.output) ? tokens.output : null
      if (tin !== null || tout !== null) {
        sawTokens = true
        tokensIn += tin ?? 0
        tokensOut += tout ?? 0
      }
    }
    if (msgCost !== null) {
      sawCost = true
      cost += msgCost
    }
    const model = m.model
    if (model && typeof model === "object" && (typeof model.id === "string" || typeof model.providerID === "string")) {
      const label = `${typeof model.providerID === "string" ? model.providerID : "?"} / ${typeof model.id === "string" ? model.id : "?"}${typeof model.variant === "string" && model.variant ? ` (${model.variant})` : ""}`
      const entry = byModel.get(label) ?? { calls: 0, tokensIn: 0, tokensOut: 0, cost: 0 }
      entry.calls += 1
      if (tokens && typeof tokens === "object") {
        if (typeof tokens.input === "number") entry.tokensIn += tokens.input
        if (typeof tokens.output === "number") entry.tokensOut += tokens.output
      }
      if (msgCost !== null) entry.cost += msgCost
      byModel.set(label, entry)
    }
    void type
  }

  const modelLines = [...byModel.entries()]
    .sort((a, b) => b[1].tokensIn + b[1].tokensOut - (a[1].tokensIn + a[1].tokensOut))
    .slice(0, 8)
    .map(([label, e]) => {
      const total = e.tokensIn + e.tokensOut
      return `${label} — ${e.calls} step${e.calls === 1 ? "" : "s"} · ${formatTokens(total)} tok · ${formatCost(e.cost)}`
    })

  return {
    tokensIn: sawTokens ? tokensIn : null,
    tokensOut: sawTokens ? tokensOut : null,
    cost: sawCost ? cost : null,
    modelLines,
  }
}

let freeStepsCache: { at: number; value: number | null } = { at: 0, value: null }

async function freeStepsToday(ctx: any): Promise<number | null> {
  const now = Date.now()
  if (now - freeStepsCache.at < 60_000) return freeStepsCache.value
  let value: number | null = null
  try {
    const start = quotaWindowStart(now)
    const raw: any = await ctx.session.list()
    const sessions: any[] = Array.isArray(raw) ? raw : Array.isArray(raw?.data) ? raw.data : []
    let total = 0
    for (const s of sessions) {
      const id = typeof s?.id === "string" ? s.id : ""
      if (!id) continue
      const updated = s?.time?.updated
      // Skip sessions untouched since the window opened; include when the
      // timestamp is missing (countFreeSteps applies the real filter).
      if (typeof updated === "number" && Number.isFinite(updated) && updated < start) continue
      try {
        const msgs: any = await ctx.session.context({ sessionID: id })
        const list = Array.isArray(msgs) ? msgs : Array.isArray(msgs?.data) ? msgs.data : []
        total += countFreeSteps(list, start)
      } catch {}
    }
    value = total
  } catch (e) {
    console.error(`[${RPC_ID}] freeStepsToday failed:`, e)
    value = null
  }
  freeStepsCache = { at: now, value }
  return value
}

async function collectUsage(ctx: any, sessionID: string | undefined): Promise<UsageResult> {
  const options = (ctx?.options ?? {}) as Record<string, any>
  const dir = laneDir(options)

  const [guardText, edgeText, flagText] = await Promise.all([
    readText(join(dir, "guard", "state.json")),
    readText(join(dir, "lane", "last_edge.txt")),
    readText(join(dir, "lane", "auto_resume.flag")),
  ])
  const guard = parseGuardState(guardText)
  const hasGuardState = guardText.trim().length > 0

  let autoResume: boolean | null = null
  if (flagText.trim().length > 0) autoResume = flagText.trim() === "1"

  const [laneProxyUp, warpProxyUp, keeperSvc, guardSvc] = await Promise.all([
    portUp(41987),
    portUp(40000),
    serviceUp("opencode-unlimited-keeper"),
    serviceUp("opencode-unlimited-guard"),
  ])

  let storedFreeLimitErrors: number | null = null
  try {
    const { stdout, ok } = await runFile(clearBin(options), ["--dry-run", "--json"], 8000)
    if (ok || stdout.trim().startsWith("{")) storedFreeLimitErrors = parseStoredErrorCount(stdout)
  } catch {
    storedFreeLimitErrors = null
  }

  let agg: SessionAgg = { tokensIn: null, tokensOut: null, cost: null, modelLines: [] }
  let ctxUsage = parseContextUsage(null)
  if (sessionID) {
    try {
      const raw = await ctx.session.context({ sessionID })
      agg = aggregateMessages(raw)
    } catch {
      agg = { tokensIn: null, tokensOut: null, cost: null, modelLines: [] }
    }
    // Actual context-window occupancy from OpenCode's own context-usage
    // endpoint (not exposed on the typed SessionDomain, hence the cast).
    // Any failure leaves ctxUsage empty -> null % (never estimated).
    try {
      // The typed SessionDomain excludes contextUsage; it lives on the full
      // client at experimental.session.contextUsage. Try every plausible
      // runtime path defensively — the TUI fetches it authoritatively.
      const candidates: Array<() => Promise<unknown>> = [
        () => (ctx as any)?.client?.experimental?.session?.contextUsage?.({ sessionID }),
        () => (ctx.session as any)?.contextUsage?.({ sessionID }),
        () => (ctx as any)?.experimental?.session?.contextUsage?.({ sessionID }),
      ]
      for (const call of candidates) {
        try {
          const raw = await call()
          if (raw && typeof raw === "object") {
            const parsed = parseContextUsage(raw)
            if (parsed.leftPct !== null) {
              ctxUsage = parsed
              break
            }
          }
        } catch {}
      }
    } catch (e) {
      console.error(`[${RPC_ID}] contextUsage failed:`, e)
    }
  }

  const report: UsageReport = {
    sessionTokensIn: agg.tokensIn,
    sessionTokensOut: agg.tokensOut,
    sessionCost: agg.cost,
    modelLines: agg.modelLines,
    contextMeasured: ctxUsage.measured,
    contextLimit: ctxUsage.limit,
    contextUsedPct: ctxUsage.usedPct,
    contextLeftPct: ctxUsage.leftPct,
    contextModel: ctxUsage.modelLabel,
    compactionCount: ctxUsage.compactionCount,
    rotations: hasGuardState ? guard.hops : null,
    deepResets: hasGuardState ? guard.deepResets : null,
    blacklistCount: hasGuardState ? guard.blacklistCount : null,
    currentEgress: guard.currentEgress,
    pinnedEdge: edgeText.trim(),
    keeperUp: keeperSvc ?? laneProxyUp,
    guardUp: guardSvc,
    laneProxyUp,
    warpProxyUp,
    autoResume,
    resumeDueAt: hasGuardState && guard.resumeDueAt > 0 ? guard.resumeDueAt : null,
    resumeSession: hasGuardState ? guard.resumeSession : "",
    storedFreeLimitErrors,
    freeStepsToday: await freeStepsToday(ctx),
  }

  return {
    ...report,
    contextMeasured: report.contextMeasured ?? null,
    contextLimit: report.contextLimit ?? null,
    contextUsedPct: report.contextUsedPct ?? null,
    contextLeftPct: report.contextLeftPct ?? null,
    contextModel: report.contextModel ?? "",
    compactionCount: report.compactionCount ?? null,
    resumeDueAt: report.resumeDueAt ?? null,
    resumeSession: report.resumeSession ?? "",
    freeStepsToday: report.freeStepsToday ?? null,
    lines: buildUsageLines(report),
  }
}

export default Plugin.define({
  id: "opencode-unlimited",
  async setup(ctx) {
    // RPC for the TUI part.
    try {
      await ctx.rpc.register(Unlimited, {
        getUsage: async (input: any) => {
          const sessionID = input && typeof input === "object" && typeof input.sessionID === "string" ? input.sessionID : undefined
          return collectUsage(ctx, sessionID)
        },
        requestRestart: async (input: any) => {
          try {
            const raw = input && typeof input === "object" && typeof input.sessionID === "string" ? input.sessionID : ""
            const sessionID = /^ses_[A-Za-z0-9]+$/.test(raw) ? raw : null
            const ppidRaw = input && typeof input === "object" ? input.presserPid : undefined
            const presserPid =
              typeof ppidRaw === "number" && Number.isFinite(ppidRaw) && ppidRaw > 1 ? Math.floor(ppidRaw) : undefined
            const dir = join(laneDir(((ctx as any).options ?? {}) as Record<string, any>), "lane")
            await mkdir(dir, { recursive: true })
            const marker = join(dir, "restart_request.json")
            const tmp = `${marker}.tmp-${process.pid}`
            const payload: Record<string, any> = { sessionID, ts: Date.now() }
            if (presserPid) payload.presserPid = presserPid
            await writeFile(tmp, JSON.stringify(payload), "utf8")
            await rename(tmp, marker)
            // Ctrl+E = full reset: close every opencode process for this user
            // (all TUIs + the shared service). Snapshot PIDs now — the
            // relaunched pressing window gets a fresh PID and is immune.
            // Shim supervisors are python3 and unaffected. OUC_NO_CLOSE_ALL=1
            // disables the kills (standalone smoke safety guard).
            if (process.env.OUC_NO_CLOSE_ALL !== "1") {
              // Full unlimited reset: rotate the WARP identity first (hop also
              // clears stored free-limit errors from opencode.db). Detached so
              // it survives this service being killed below; the pressing
              // window's shim polls lane egress before reopening. Failure here
              // must never fail the restart itself.
              try {
                const hopPath = hopBin(((ctx as any).options ?? {}) as Record<string, any>)
                const child = execFile(
                  hopPath,
                  [],
                  { detached: true, stdio: "ignore", shell: IS_WINDOWS, windowsHide: true } as any,
                  (err: any) => {
                    if (err) console.error(`[${RPC_ID}] warp hop failed:`, err.message)
                  },
                )
                child.unref?.()
              } catch (hopErr) {
                console.error(`[${RPC_ID}] warp hop spawn failed:`, hopErr)
              }
              if (!IS_WINDOWS) {
                try {
                  const uid = typeof process.getuid === "function" ? process.getuid() : 1000
                  execFile("pgrep", ["-u", String(uid), "-x", "opencode"], (err, stdout) => {
                    if (err) return
                    const pids = String(stdout)
                      .split(/\s+/)
                      .map((s) => parseInt(s, 10))
                      .filter((n) => Number.isFinite(n) && n > 1)
                    if (pids.length === 0) return
                    const sweep = (signal: NodeJS.Signals) => {
                      for (const pid of pids) {
                        try {
                          process.kill(pid, signal)
                        } catch {}
                      }
                    }
                    const t1 = setTimeout(() => sweep("SIGTERM"), 800)
                    const t2 = setTimeout(() => sweep("SIGKILL"), 1600)
                    ;(t1 as any).unref?.()
                    ;(t2 as any).unref?.()
                  })
                } catch {}
              }
            }
            return { ok: true }
          } catch (e) {
            console.error(`[${RPC_ID}] requestRestart failed:`, e)
            return { ok: false }
          }
        },
      })
    } catch (e) {
      console.error(`[${RPC_ID}] RPC register failed:`, e)
    }

    // Agent tool: unlimited_usage
    try {
      await ctx.tool.transform((editor: any) => {
        editor.add({
          name: "unlimited_usage",
          description:
            "Show OpenCode Unlimited usage: this session's tokens/cost by model, WARP lane rotations/egress, guard/keeper health, and stored free-limit error count. Read-only; makes no model calls.",
          input: {
            type: "object",
            properties: {},
            additionalProperties: false,
          },
          execute: async (_input: any, toolCtx: any) => {
            const sessionID = toolCtx?.sessionID
            const usage = await collectUsage(ctx, typeof sessionID === "string" ? sessionID : undefined)
            return { content: usage.lines.join("\n") }
          },
        })
      })
    } catch (e) {
      console.error(`[${RPC_ID}] tool register failed:`, e)
    }

    // Slash command: /unlimited-usage (posts a synthetic, non-model message)
    try {
      await ctx.command.transform((editor: any) => {
        editor.add({
          name: "unlimited-usage",
          description: "Show OpenCode Unlimited session usage + lane status",
          execute: async (input: any) => {
            const sessionID = input?.sessionID
            const usage = await collectUsage(ctx, typeof sessionID === "string" ? sessionID : undefined)
            const text = usage.lines.join("\n")
            try {
              await ctx.session.synthetic({
                sessionID,
                text,
                description: "Unlimited usage",
                resume: false,
                delivery: input?.delivery ?? "steer",
              })
            } catch {
              // Fall back to a normal prompt carrying the same text (no-op-ish).
              try {
                await ctx.session.prompt({
                  sessionID,
                  text: `Here is the current OpenCode Unlimited usage — relay it verbatim and make no changes:\n\n${text}`,
                  delivery: input?.delivery ?? "steer",
                })
              } catch (e) {
                console.error(`[${RPC_ID}] command execute failed:`, e)
              }
            }
          },
        })
      })
    } catch (e) {
      console.error(`[${RPC_ID}] command register failed:`, e)
    }
  },
})
