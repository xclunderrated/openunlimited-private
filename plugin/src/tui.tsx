import { Plugin } from "@opencode/plugin/tui"
import { createSignal, onCleanup, onMount } from "solid-js"
import { buildFooterLine, formatResumeTimer, formatTokens, formatV6_64, parseContextUsage, type ContextUsageInfo } from "./lane.ts"
import { Unlimited, type UsageResult } from "./rpc.ts"

function tokensForSession(context: any, sessionID: string | undefined): number | null {
  if (!sessionID) return null
  try {
    const messages: any[] = context.data.session.message.list(sessionID) ?? []
    let total = 0
    let saw = false
    for (const m of messages) {
      const t = m?.tokens
      if (t && typeof t === "object") {
        if (typeof t.input === "number") {
          total += t.input
          saw = true
        }
        if (typeof t.output === "number") {
          total += t.output
          saw = true
        }
      }
    }
    return saw ? total : null
  } catch {
    return null
  }
}

function costForSession(context: any, sessionID: string | undefined): number | null {
  if (!sessionID) return null
  try {
    const c = context.data.session.cost(sessionID)
    return typeof c === "number" && Number.isFinite(c) ? c : null
  } catch {
    return null
  }
}

export default Plugin.define({
  id: "opencode-unlimited.cli",
  setup(context) {
    const [usage, setUsage] = createSignal<UsageResult | null>(null)
    const [ctxInfo, setCtxInfo] = createSignal<ContextUsageInfo | null>(null)
    const [nowMs, setNowMs] = createSignal(Date.now())
    let lastSessionID: string | undefined

    // Authoritative context occupancy via the TUI's full client
    // (client.experimental.session.contextUsage). Failures -> null (no %).
    const fetchContext = async (sessionID?: string) => {
      if (!sessionID) return
      try {
        const fn = (context.client as any)?.experimental?.session?.contextUsage
        if (typeof fn !== "function") return
        const parsed = parseContextUsage(await fn.call((context.client as any).experimental.session, { sessionID }))
        if (parsed.leftPct !== null) setCtxInfo(parsed)
      } catch {}
    }

    const fetchUsage = async (sessionID?: string) => {
      lastSessionID = sessionID
      try {
        const rpc = (context.client as any).rpc(Unlimited)
        const result = await rpc.getUsage(sessionID ? { sessionID } : {})
        if (result && typeof result === "object") setUsage(result as UsageResult)
      } catch {
        // RPC unavailable (server part not loaded) — sidebar degrades to session-only.
      }
    }

    onMount(() => {
      void fetchUsage()
      const timer = setInterval(() => {
        void fetchUsage(lastSessionID)
        void fetchContext(lastSessionID)
      }, 10_000)
      const clock = setInterval(() => setNowMs(Date.now()), 1_000)
      onCleanup(() => {
        clearInterval(timer)
        clearInterval(clock)
      })
    })

    const openUsage = async (sessionID?: string) => {
      try {
        const rpc = (context.client as any).rpc(Unlimited)
        const result = (await rpc.getUsage(sessionID ? { sessionID } : {})) as UsageResult
        let lines = Array.isArray(result?.lines) ? [...result.lines] : []
        // Server may not expose contextUsage; the TUI client does. Replace
        // the server's "context: unknown" line with the actual occupancy.
        if (sessionID) {
          try {
            const fn = (context.client as any)?.experimental?.session?.contextUsage
            if (typeof fn === "function") {
              const parsed = parseContextUsage(await fn.call((context.client as any).experimental.session, { sessionID }))
              if (parsed.leftPct !== null && parsed.measured !== null && parsed.limit !== null) {
                const modelPart = parsed.modelLabel ? `, ${parsed.modelLabel}` : ""
                const compactPart = parsed.compactionCount && parsed.compactionCount > 0 ? ` · compacted ${parsed.compactionCount}×` : ""
                const line = `  context: ${formatTokens(parsed.measured)} of ${formatTokens(parsed.limit)} (${parsed.usedPct}% used · ${parsed.leftPct}% left${modelPart})${compactPart}`
                const idx = lines.findIndex((l) => l.startsWith("  context:"))
                if (idx >= 0) lines[idx] = line
                else lines.splice(2, 0, line)
              }
            }
          } catch {}
        }
        const message = lines.length > 0 ? lines.join("\n") : "Usage unavailable"
        await context.ui.dialog.alert({ title: "OpenCode Unlimited — usage", message })
      } catch {
        try {
          context.ui.toast.show({ message: "Unlimited usage unavailable (server part not loaded?)", variant: "warning" })
        } catch {}
      }
    }

    // Sidebar content (session-aware, same data).
    context.ui.slot({
      append: "sidebar.content",
      render: (input: { sessionID: string }) => {
        if (input.sessionID && input.sessionID !== lastSessionID) {
          void fetchUsage(input.sessionID)
          void fetchContext(input.sessionID)
        }
        const u = usage()
        const tokens = tokensForSession(context, input.sessionID)
        const cost = costForSession(context, input.sessionID) ?? u?.sessionCost ?? null
        const resumeTimer = formatResumeTimer(u?.resumeDueAt, nowMs())
        return (
          <box>
            <text>
              {buildFooterLine({
                tokens,
                contextLeftPct: ctxInfo()?.leftPct ?? u?.contextLeftPct ?? null,
                cost,
                rotations: u?.rotations ?? null,
                egress64: u?.currentEgress ? formatV6_64(u.currentEgress) : undefined,
                keeperUp: u?.keeperUp ?? null,
                guardUp: u?.guardUp ?? null,
              })}
            </text>
            {resumeTimer ? <text>{resumeTimer}</text> : null}
          </box>
        )
      },
    })

    // Slash command + palette entry.
    context.keymap.layer(() => ({
      mode: "global",
      priority: 10,
      commands: [
        {
          id: "opencode-unlimited.usage",
          title: "Unlimited usage",
          group: "OpenCode Unlimited",
          palette: true,
          slash: { name: "unlimited-usage", aliases: ["unlimited"] },
          run: async () => {
            const route: any = (() => {
              try {
                return context.ui.router.current()
              } catch {
                return undefined
              }
            })()
            const sessionID = route?.type === "session" ? route.sessionID : undefined
            await openUsage(sessionID)
          },
        },
        {
          id: "opencode-unlimited.restart",
          title: "Restart OpenCode (close all, reopen this session)",
          group: "OpenCode Unlimited",
          palette: true,
          bind: "ctrl+e",
          run: async () => {
            const route: any = (() => {
              try {
                return context.ui.router.current()
              } catch {
                return undefined
              }
            })()
            const sessionID = route?.type === "session" ? route.sessionID : undefined
            // Shim supervisor is our direct parent on the userns path; tagging
            // the marker with its pid makes only this window relaunch.
            const ppidRaw = (globalThis as any).process?.ppid
            const presserPid =
              typeof ppidRaw === "number" && Number.isFinite(ppidRaw) && ppidRaw > 1 ? ppidRaw : undefined
            let ok = false
            try {
              const rpc: any = (context.client as any).rpc(Unlimited)
              const result: any = await rpc.requestRestart({
                ...(sessionID ? { sessionID } : {}),
                ...(presserPid ? { presserPid } : {}),
              })
              ok = result?.ok === true
            } catch {
              ok = false
            }
            if (!ok) {
              try {
                context.ui.toast.show({ message: "Restart request failed — staying in this session", variant: "error" })
              } catch {}
              return
            }
            try {
              context.keymap.dispatch("app.exit")
            } catch {}
            setTimeout(() => {
              try {
                ;(globalThis as any).process?.exit?.(0)
              } catch {}
            }, 900)
          },
        },
      ],
      bindings: ["opencode-unlimited.usage", "opencode-unlimited.restart"],
    }))
  },
})
