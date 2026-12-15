import { useEffect, useState, useCallback, useRef } from 'react'
import type { GitSnapshot } from '../types/api'

// Subscribes to the git model for `cwd` while the component is mounted.
// Mirrors Warp's per-pane LocalDiffStateModelRepositorySubscriber: one
// subscription per renderer, model in main process keeps the watcher.
export function useGitRepo(cwd: string | null | undefined) {
  const [snapshot, setSnapshot] = useState<GitSnapshot | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  // Track the cwd we actually subscribed to so we can re-subscribe on change.
  const activeCwdRef = useRef<string | null>(null)

  useEffect(() => {
    const api = window.eurus
    if (!api?.gitSubscribe) return
    if (!cwd) {
      setSnapshot(null)
      setError(null)
      return
    }
    let cancelled = false
    setLoading(true)
    setError(null)

    const offStatus = api.onGitStatus((snap) => {
      if (cancelled) return
      // Filter snapshots that arrive late from a previous cwd subscription.
      if (snap.cwd !== activeCwdRef.current) return
      setSnapshot(snap)
    })

    api.gitSubscribe(cwd).then((res) => {
      if (cancelled) return
      setLoading(false)
      if (res.ok) {
        activeCwdRef.current = res.snapshot.cwd
        setSnapshot(res.snapshot)
      } else {
        setError(res.reason || 'unknown')
        setSnapshot(null)
      }
    }).catch((e) => {
      if (!cancelled) {
        setLoading(false)
        setError(String(e?.message || e))
      }
    })

    return () => {
      cancelled = true
      offStatus()
      api.gitUnsubscribe?.().catch(() => {})
      activeCwdRef.current = null
    }
  }, [cwd])

  const getDiff = useCallback(async (filePath: string) => {
    const res = await window.eurus?.gitGetDiff(filePath)
    if (!res || !res.ok) return null
    return res.diff
  }, [])

  const getFileContents = useCallback(async (filePath: string) => {
    const res = await window.eurus?.gitGetFileContents(filePath)
    if (!res || !res.ok) return null
    return { original: res.original, current: res.current }
  }, [])

  const revertFile = useCallback(async (filePath: string) => {
    const res = await window.eurus?.gitRevertFile(filePath)
    return !!res?.ok
  }, [])

  const applyHunk = useCallback(async (patchText: string, mode: 'stage' | 'discard' | 'unstage') => {
    const res = await window.eurus?.gitApplyHunk(patchText, mode)
    return res ?? { ok: false, reason: 'no-api' }
  }, [])

  return { snapshot, loading, error, getDiff, getFileContents, revertFile, applyHunk }
}
