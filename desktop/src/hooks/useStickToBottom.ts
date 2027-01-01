import { useLayoutEffect, useRef, type RefObject } from 'react'
import { nextStuck } from '../lib/stickToBottom'

/** El chat sigue el final mientras no se suba a leer; enviar un mensaje vuelve a bajar.
 *  Devuelve el `onScroll` del contenedor. */
export function useStickToBottom(
  scrollRef: RefObject<HTMLElement | null>,
  messages: readonly { id: string; role: string }[],
  ...deps: unknown[]
) {
  const stuck = useRef(true)
  const lastTop = useRef(0)
  const lastSent = useRef<string | undefined>(undefined)
  const read = () => {
    const el = scrollRef.current
    if (!el) return
    stuck.current = nextStuck(stuck.current, lastTop.current, el.scrollTop, el.scrollHeight - el.scrollTop - el.clientHeight)
    lastTop.current = el.scrollTop
    // Siguiendo, el anclaje del navegador (al recortar turnos viejos) no debe parecer que subió.
    el.style.overflowAnchor = stuck.current ? 'none' : ''
  }
  // Before painting: after it, each new line shows once cut off and then jumps up.
  useLayoutEffect(() => {
    const el = scrollRef.current
    if (!el) return
    read() // por si subió y el evento aún no llegó
    const sent = [...messages].reverse().find((m) => m.role === 'user')?.id
    if (sent !== lastSent.current) stuck.current = true
    lastSent.current = sent
    if (!stuck.current) return
    el.style.overflowAnchor = 'none'
    el.scrollTop = el.scrollHeight
    lastTop.current = el.scrollTop
  }, [messages, ...deps])
  return read
}
