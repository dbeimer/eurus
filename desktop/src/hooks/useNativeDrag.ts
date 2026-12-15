import { useCallback } from 'react'
import { getCurrentWindow } from '@tauri-apps/api/window'

// The OS moves the window (Tauri startDragging → performWindowDragWithEvent on macOS), so a
// drag costs no IPC per frame. macOS returns from startDragging right away and gives no
// "drag ended" signal, so the drag counts as done once the window stops moving; then
// the backend hears drag-end and saves the final position.
const SETTLE_MS = 300
const NO_MOVE_MS = 1500 // a press that never moved the window: stop listening

export function useNativeDrag() {
  const onPointerDown = useCallback(async (e: React.PointerEvent) => {
    if (e.button !== 0) return
    if ((e.target as HTMLElement).closest('button, input, textarea, select, a')) return
    const win = getCurrentWindow()
    // Start the drag first: macOS needs the mouse-down that is being dispatched right now.
    const dragging = win.startDragging()
    let moved = false
    let timer: ReturnType<typeof setTimeout>
    const unlisten = await win.onMoved(() => {
      moved = true
      clearTimeout(timer)
      timer = setTimeout(finish, SETTLE_MS)
    })
    function finish() {
      unlisten()
      if (moved) window.eurus?.windowDragEnd?.()
    }
    timer = setTimeout(finish, NO_MOVE_MS)
    dragging.catch((err) => { console.error('[drag]', err); clearTimeout(timer); unlisten() })
  }, [])

  return { onPointerDown }
}
