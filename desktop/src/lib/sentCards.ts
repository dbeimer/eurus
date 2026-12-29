// What was sent of each card Eurus wrote in its chat, so it stays in place as it was left, like a
// session's. ponytail: found by title and labels; two identical cards would share it.
import { isShown, type CardPart, type CardValue } from './eurusCard'

const sent = new Map<string, Record<string, CardValue>>()
const listeners = new Set<() => void>()
// The parts arrive as written from Eurus and normalised from the history: labelled alike here.
const key = (title: string, parts: CardPart[] = []) => JSON.stringify([title,
  parts.filter((p) => p.label || p.id || isShown(p)).map((p) => String(p.label || (isShown(p) ? '' : p.id)))])

export const sentOfCard = (title: string, parts?: CardPart[]) => sent.get(key(title, parts))
export function keepSent(title: string, parts: CardPart[], values: Record<string, CardValue>) {
  sent.set(key(title, parts), values)
  listeners.forEach((l) => l())
}
export function watchSent(listener: () => void) {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}
