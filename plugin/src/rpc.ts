import { Rpc } from "@opencode/plugin/rpc"

/** Shared contract between the server part (data) and the TUI part (rendering). */
export const Unlimited = Rpc.define({
  id: "opencode-unlimited",
  methods: {
    getUsage: {
      input: {
        type: "object",
        properties: {
          sessionID: { type: "string" },
        },
        additionalProperties: false,
      },
      output: {
        type: "object",
        properties: {
          sessionTokensIn: { type: ["number", "null"] },
          sessionTokensOut: { type: ["number", "null"] },
          sessionCost: { type: ["number", "null"] },
          modelLines: { type: "array", items: { type: "string" } },
          contextMeasured: { type: ["number", "null"] },
          contextLimit: { type: ["number", "null"] },
          contextUsedPct: { type: ["number", "null"] },
          contextLeftPct: { type: ["number", "null"] },
          contextModel: { type: "string" },
          compactionCount: { type: ["number", "null"] },
          rotations: { type: ["number", "null"] },
          deepResets: { type: ["number", "null"] },
          blacklistCount: { type: ["number", "null"] },
          currentEgress: { type: "string" },
          pinnedEdge: { type: "string" },
          keeperUp: { type: ["boolean", "null"] },
          guardUp: { type: ["boolean", "null"] },
          laneProxyUp: { type: ["boolean", "null"] },
          warpProxyUp: { type: ["boolean", "null"] },
          autoResume: { type: ["boolean", "null"] },
          resumeDueAt: { type: ["number", "null"] },
          resumeSession: { type: "string" },
          storedFreeLimitErrors: { type: ["number", "null"] },
          freeStepsToday: { type: ["number", "null"] },
          lines: { type: "array", items: { type: "string" } },
        },
        required: [
          "sessionTokensIn",
          "sessionTokensOut",
          "sessionCost",
          "modelLines",
          "contextMeasured",
          "contextLimit",
          "contextUsedPct",
          "contextLeftPct",
          "contextModel",
          "compactionCount",
          "rotations",
          "deepResets",
          "blacklistCount",
          "currentEgress",
          "pinnedEdge",
          "keeperUp",
          "guardUp",
          "laneProxyUp",
          "warpProxyUp",
          "autoResume",
          "resumeDueAt",
          "resumeSession",
          "storedFreeLimitErrors",
          "freeStepsToday",
          "lines",
        ],
        additionalProperties: false,
      },
      errors: {},
    },
    requestRestart: {
      input: {
        type: "object",
        properties: {
          sessionID: { type: "string" },
          presserPid: { type: "number" },
        },
        additionalProperties: false,
      },
      output: {
        type: "object",
        properties: {
          ok: { type: "boolean" },
        },
        required: ["ok"],
        additionalProperties: false,
      },
      errors: {},
    },
  },
  events: {},
})

export type RestartResult = {
  ok: boolean
}

export type UsageResult = {
  sessionTokensIn: number | null
  sessionTokensOut: number | null
  sessionCost: number | null
  modelLines: string[]
  contextMeasured: number | null
  contextLimit: number | null
  contextUsedPct: number | null
  contextLeftPct: number | null
  contextModel: string
  compactionCount: number | null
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
  resumeDueAt: number | null
  resumeSession: string
  storedFreeLimitErrors: number | null
  freeStepsToday: number | null
  lines: string[]
}
