// Presentation-only grouping of consecutive exploration tool calls (read, search, run, MCP...).
// `parts` stay untouched; MessageBubble renders each run as one collapsible row.
import type { Part, ToolCallPart } from '../types/acp'

export const GROUPABLE_KINDS = ['read', 'search', 'execute', 'fetch', 'think', 'other'] as const
export type GroupableKind = (typeof GROUPABLE_KINDS)[number]

export type ToolRunSegment =
  | { type: 'part'; part: Part; index: number }
  | {
      type: 'group'
      items: { part: ToolCallPart; index: number }[]
      counts: Partial<Record<GroupableKind, number>>
      running: boolean
    }

function isGroupable(p: Part): p is ToolCallPart & Part {
  return (
    p.type === 'tool_call' &&
    (GROUPABLE_KINDS as readonly string[]).includes(p.kind ?? '') &&
    p.status !== 'failed' &&
    !p.subagent &&
    p.meta?.toolName !== 'Agent'
  )
}

const isRunning = (status: string) =>
  status === 'pending' || status === 'in_progress' || status === 'running'

export function groupToolRuns(parts: Part[]): ToolRunSegment[] {
  const out: ToolRunSegment[] = []
  let run: { part: ToolCallPart; index: number }[] = []
  const flush = () => {
    if (run.length >= 2) {
      const counts: Partial<Record<GroupableKind, number>> = {}
      for (const { part } of run) {
        const k = part.kind as GroupableKind
        counts[k] = (counts[k] ?? 0) + 1
      }
      out.push({ type: 'group', items: run, counts, running: run.some(({ part }) => isRunning(part.status)) })
    } else {
      for (const { part, index } of run) out.push({ type: 'part', part, index })
    }
    run = []
  }
  parts.forEach((part, index) => {
    if (isGroupable(part)) run.push({ part, index })
    else {
      flush()
      out.push({ type: 'part', part, index })
    }
  })
  flush()
  return out
}

const LABELS: Record<GroupableKind, (n: number) => string> = {
  read: (n) => `leyó ${n}`,
  search: (n) => `buscó ${n}`,
  execute: (n) => `ejecutó ${n} ${n === 1 ? 'comando' : 'comandos'}`,
  fetch: (n) => `consultó ${n} ${n === 1 ? 'web' : 'webs'}`,
  think: (n) => `pensó ${n}`,
  other: (n) => `usó ${n} ${n === 1 ? 'herramienta' : 'herramientas'}`,
}

// "leyó 8 · ejecutó 3 comandos", in GROUPABLE_KINDS order.
export function summarizeCounts(counts: Partial<Record<GroupableKind, number>>): string {
  return GROUPABLE_KINDS.filter((k) => counts[k]).map((k) => LABELS[k](counts[k]!)).join(' · ')
}
