import { useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { nextCount, TURN_STEP } from '../lib/turnWindow'

/** How many recent turns to paint; `showMore` adds a step and keeps the view where it was. */
export function useTurnWindow(total: number, scrollRef: RefObject<HTMLElement | null>) {
  const [shown, setShown] = useState(TURN_STEP)
  const fromBottom = useRef<number | null>(null)
  const showMore = () => {
    const el = scrollRef.current
    if (el) fromBottom.current = el.scrollHeight - el.scrollTop
    setShown((c) => nextCount(c, total))
  }
  useLayoutEffect(() => {
    const el = scrollRef.current
    if (fromBottom.current != null && el) el.scrollTop = el.scrollHeight - fromBottom.current
    fromBottom.current = null
  }, [shown, scrollRef])
  return { shown, showMore, hasMore: total > shown }
}
