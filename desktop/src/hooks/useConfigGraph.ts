import { useCallback, useEffect, useRef, useState } from 'react'
import type {
  ConfigGraph,
  CreateNodeRequest,
  NodeKind,
} from '../types/configGraph'

export interface UseConfigGraphResult {
  graph: ConfigGraph | null
  isLoading: boolean
  error: string | null
  refresh: () => Promise<void>
  updateNode: (
    id: string,
    kind: NodeKind,
    patch: Record<string, unknown>,
  ) => Promise<void>
  createNode: (req: CreateNodeRequest) => Promise<string>
  deleteNode: (id: string) => Promise<void>
}

// Single source of truth for the React Flow UI. Loads the graph on mount,
// re-loads whenever the main process broadcasts `config:changed` (either
// because we mutated the store from the UI or because someone edited
// acp-settings.json externally). Mutations resolve when the IPC roundtrip
// completes, but the actual UI refresh comes from the broadcast — so the
// caller doesn't need to optimistically merge state.
export function useConfigGraph(): UseConfigGraphResult {
  const [graph, setGraph] = useState<ConfigGraph | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const mountedRef = useRef(true)

  const refresh = useCallback(async () => {
    try {
      const next = await window.eurus!.configGraphGet()
      if (!mountedRef.current) return
      setGraph(next)
      setError(null)
    } catch (e) {
      if (!mountedRef.current) return
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      if (mountedRef.current) setIsLoading(false)
    }
  }, [])

  useEffect(() => {
    mountedRef.current = true
    refresh()
    const off = window.eurus!.onConfigGraphChanged(() => {
      refresh()
    })
    return () => {
      mountedRef.current = false
      off?.()
    }
  }, [refresh])

  const updateNode = useCallback(
    async (id: string, kind: NodeKind, patch: Record<string, unknown>) => {
      await window.eurus!.configGraphUpdateNode({ id, kind, patch })
    },
    [],
  )

  const createNode = useCallback(async (req: CreateNodeRequest) => {
    const result = await window.eurus!.configGraphCreateNode(req)
    return result.id
  }, [])

  const deleteNode = useCallback(async (id: string) => {
    await window.eurus!.configGraphDeleteNode({ id })
  }, [])

  return { graph, isLoading, error, refresh, updateNode, createNode, deleteNode }
}
