import { useEffect, useRef, useState, type RefObject } from 'react'
import { getCurrentWebview } from '@tauri-apps/api/webview'

/**
 * Files dragged from Finder onto `ref`'s element. The webview's HTML drop has no paths, so this
 * listens to Tauri's native drag-drop and keeps the drops that land inside the element (the
 * agents window hosts several panels in one webview). Returns whether a drag hovers it.
 */
export function useFileDrop(ref: RefObject<HTMLElement | null>, onPaths: (paths: string[]) => void): boolean {
  const [over, setOver] = useState(false)
  const cb = useRef(onPaths)
  cb.current = onPaths
  useEffect(() => {
    const inside = (p: { x: number; y: number }) => {
      const r = ref.current?.getBoundingClientRect()
      const x = p.x / window.devicePixelRatio, y = p.y / window.devicePixelRatio
      return !!r && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom
    }
    const off = getCurrentWebview().onDragDropEvent(({ payload }) => {
      if (payload.type === 'leave') return setOver(false)
      const hit = inside(payload.position)
      if (payload.type === 'drop') {
        setOver(false)
        if (hit && payload.paths.length) cb.current(payload.paths)
      } else setOver(hit)
    })
    return () => { off.then((f) => f()) }
  }, [ref])
  return over
}
