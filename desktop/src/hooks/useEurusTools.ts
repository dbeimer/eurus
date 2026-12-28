import { useEffect, useState } from 'react'

// Eurus' tools and the user's groups of them, shared by «Contexto en vivo» and the main window's
// right bar so both switch the same way. Eurus pushes `TOOL_CONTEXT` / `TOOL_GROUPS` on each
// change (`contextEvent`) and replays them on `contextSnapshot`. Contract: ../agent/docs/context-view.md

/** `direct`: with tool search on, published always (`tool_search.core`); else found per request.
 *  `server`: the MCP server it comes from, if any. */
export type Tool = { name: string; on: boolean; off: boolean; direct?: boolean; server?: string | null; contexts: string[] }
export type ToolGroup = { name: string; tools: string[] }
export type GroupChange =
  | { op: 'create'; group: string }
  | { op: 'rename'; group: string; to: string }
  | { op: 'delete'; group: string }
  | { op: 'move'; tool: string; group?: string; index?: number }
export type GroupRecord = GroupChange & { at: string }

const rpc = (method: string, payload: object) => window.eurus?.agentRpc(method, payload).catch(() => null) as Promise<any>

export function useEurusTools() {
  const [tools, setTools] = useState<Tool[] | null>(null)
  const [contexts, setContexts] = useState<string[]>([])
  const [search, setSearch] = useState(false) // tool search on: each tool is direct or found
  const [groups, setGroups] = useState<ToolGroup[]>([])
  const [history, setHistory] = useState<GroupRecord[]>([])

  useEffect(() => {
    return window.eurus?.onContextEvent((raw) => {
      let m: { event: string; payload: any }
      try { m = JSON.parse(raw) } catch { return }
      const p = m.payload ?? {}
      if (m.event === 'TOOL_CONTEXT' && p.tools) { setTools(p.tools); setContexts(p.active ?? []); setSearch(!!p.search) }
      if (m.event === 'TOOL_GROUPS') { setGroups(p.groups ?? []); setHistory(p.history ?? []) }
    })
  }, [])
  // Eurus may not be in the call yet: ask until its state arrives.
  useEffect(() => {
    if (tools) return
    const ask = () => rpc('contextSnapshot', {})
    ask()
    const timer = setInterval(ask, 3000)
    return () => clearInterval(timer)
  }, [tools])

  /** One tool or a whole group; shown at once, Eurus' next `TOOL_CONTEXT` is the truth. */
  const switchTools = (names: string[], enabled: boolean) => {
    setTools((all) => all && all.map((x) => (names.includes(x.name) ? { ...x, off: !enabled, on: enabled && x.on } : x)))
    rpc('toolSet', names.length === 1 ? { name: names[0], enabled } : { names, enabled })
  }
  /** Publish always (`direct`) or leave to tool search; Eurus saves `tool_search.core`. */
  const setDirect = (names: string[], direct: boolean) => {
    setTools((all) => all && all.map((x) => (names.includes(x.name) ? { ...x, direct } : x)))
    rpc('toolSet', { names, direct })
  }
  const changeGroups = async (change: GroupChange) => {
    const r = await rpc('toolGroups', change)
    if (r?.groups) setGroups(r.groups)
    if (r?.ok) setHistory((h) => [...h, { ...change, at: new Date().toISOString() }])
    return !!r?.ok
  }

  return { tools, contexts, search, groups, history, switchTools, setDirect, changeGroups }
}
