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
  | { type: 'edits'; items: { part: ToolCallPart; index: number }[]; path: string; running: boolean }

// An edit's changes: the call's `diff` content, or its arguments where history kept only those.
export function diffsOf(part: ToolCallPart): { path: string; oldText?: string; newText: string }[] {
  const sent = (part.content ?? []).flatMap((c) => (c.type === 'diff' ? [c] : []))
  if (sent.length) return sent
  const { file_path: path, old_string: oldText, new_string: newText } = (part.rawInput ?? {}) as Record<string, unknown>
  return typeof path === 'string' && typeof oldText === 'string' && typeof newText === 'string' ? [{ path, oldText, newText }] : []
}

/** A call that waits for the user's approval, or did not get it: never inside a group. */
export const HELD_LABEL: Record<string, string> = {
  needs_approval: 'Esperando aprobación',
  rejected: 'Rechazada',
  cancelled: 'Sin aprobar',
}

/** The file a call edited, when it can join the edits next to it. */
function editedFile(p: Part): string | undefined {
  if (p.type !== 'tool_call' || p.status === 'failed' || p.status === 'error' || p.status in HELD_LABEL) return
  const diffs = diffsOf(p)
  return diffs.every((d) => d.path === diffs[0]?.path) ? diffs[0]?.path : undefined
}

function isGroupable(p: Part): p is ToolCallPart & Part {
  return (
    p.type === 'tool_call' &&
    (GROUPABLE_KINDS as readonly string[]).includes(p.kind ?? '') &&
    p.status !== 'failed' &&
    !(p.status in HELD_LABEL) &&
    !p.subagent &&
    p.meta?.toolName !== 'Agent'
  )
}

const isRunning = (status: string) =>
  status === 'pending' || status === 'in_progress' || status === 'running'

/** One name per state for the chat's calls and ACP's (`in_progress`, `failed`). */
export const toolState = (status: string): string =>
  isRunning(status) ? 'running' : status === 'failed' ? 'error' : status

export function groupToolRuns(parts: Part[]): ToolRunSegment[] {
  const out: ToolRunSegment[] = []
  let run: { part: ToolCallPart; index: number }[] = []
  let edits: { part: ToolCallPart; index: number }[] = []
  let file: string | undefined
  const flushEdits = () => {
    if (edits.length >= 2) out.push({ type: 'edits', items: edits, path: file!, running: edits.some(({ part }) => isRunning(part.status)) })
    else for (const { part, index } of edits) out.push({ type: 'part', part, index })
    edits = []
  }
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
    const edited = editedFile(part)
    if (edited === undefined || edited !== file) flushEdits()
    file = edited
    if (edited !== undefined) {
      flush()
      edits.push({ part: part as ToolCallPart, index })
    } else if (isGroupable(part)) run.push({ part, index })
    else {
      flush()
      out.push({ type: 'part', part, index })
    }
  })
  flushEdits()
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
