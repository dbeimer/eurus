import { useCallback } from 'react'
import { getCurrentWindow } from '@tauri-apps/api/window'

// The OS moves the window (Tauri startDragging → performWindowDragWithEvent on macOS), so a
// drag costs no IPC per frame. macOS returns from startDragging right away and gives no
// "drag ended" signal, so the drag counts as done once the window stops moving; then
// the backend hears drag-end and saves the final position.
const SETTLE_MS = 300
const NO_MOVE_MS = 1500 // a press that never moved the window: stop listening

const started = new WeakSet<Event>() // one drag per press, if two handlers see it

export async function startNativeDrag(e: PointerEvent) {
    if (e.button !== 0 || started.has(e)) return
    started.add(e)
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
}

export function useNativeDrag() {
  const onPointerDown = useCallback((e: React.PointerEvent) => { void startNativeDrag(e.nativeEvent) }, [])
  return { onPointerDown }
}

// The glass drags the window, like a native one: a press right on a surface that only frames
// the content (window background, sidebars' empty space, the gaps between agent boxes, the
// content window's footer, a header's title). Not inside an agent box (its title bar swaps
// boxes) and not on anything interactive; the bands that already drag (lights, gap, header
// spacer) keep their own handler.
const GLASS = [
  'html', 'body', '#root', '#root > .eu-card', '.eu-split-side', '.eu-split-scroll',
  '.eu-agents', '.eu-agents > div', '.eu-agents > div > div',
  '.eu-footer', '.eu-footer > span', '.eu-header', '.eu-head-start', '.eu-head-end', '.eu-titles', '.eu-title', '.eu-subtitle',
].join(', ')

export function dragFromGlass() {
  document.addEventListener('pointerdown', (e) => {
    const t = e.target as Element | null
    if (!t || !t.matches(GLASS) || t.closest('[data-box]')) return
    void startNativeDrag(e)
  })
}
