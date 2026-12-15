// What changed since the last version Eurus made (add-architecture-canvas D7 / viewer-focus).
// Compared by id; phrases in Spanish for the turn note. Pure: runs under node (diff.check.ts).

import { eurus, isArrow, isNode, label, publicId, type El } from './model.ts'

export type Diff = { count: number; text: string[]; changed: string[] }
const MAX_TEXT = 12

export function diff(base: El[], cur: El[]): Diff {
  const live = (els: El[]) => new Map(els.filter((e) => !e.isDeleted).map((e) => [e.id, e]))
  const [b, n] = [live(base), live(cur)]
  const name = (els: El[], e: El) => label(els, e) || publicId(e)
  const ends = (els: El[], m: Map<string, El>, a: El) => {
    const s = m.get(a.startBinding?.elementId ?? '')
    const t = m.get(a.endBinding?.elementId ?? '')
    return s && t ? `${name(els, s)} → ${name(els, t)}` : null
  }
  const text: string[] = []
  const changed = new Set<string>()
  let moved = 0
  for (const [id, e] of n) {
    const old = b.get(id)
    if (isArrow(e)) {
      const now = ends(cur, n, e)
      const was = old && ends(base, b, old)
      if (!old || (!was && now)) { if (now) { text.push(`conectó ${now}`); changed.add(id) } }
      else if (was && now && was !== now) { text.push(`reenganchó ${was} a ${now}`); changed.add(id) }
      else if (was && !now) { text.push(`desconectó ${was}`); changed.add(id) }
      continue
    }
    if (!isNode(e)) continue
    const kind = eurus(e).kind
    if (!old) { text.push(`añadió nodo ${name(cur, e)}${kind ? ` (${kind})` : ''}`); changed.add(id); continue }
    if (name(base, old) !== name(cur, e)) { text.push(`renombró ${name(base, old)} a ${name(cur, e)}`); changed.add(id) }
    if ((eurus(old).kind ?? '') !== (kind ?? '')) { text.push(`cambió el tipo de ${name(cur, e)} a ${kind ?? 'ninguno'}`); changed.add(id) }
    if ((eurus(old).ref ?? '') !== (eurus(e).ref ?? '')) { text.push(`${eurus(e).ref ? 'enlazó' : 'desenlazó'} ${name(cur, e)}${eurus(e).ref ? ` con ${eurus(e).ref}` : ''}`); changed.add(id) }
    if (old.x !== e.x || old.y !== e.y) { moved++; changed.add(id) }
  }
  for (const [id, e] of b) {
    if (n.has(id)) continue
    if (isArrow(e)) { const w = ends(base, b, e); if (w) text.push(`desconectó ${w}`) }
    else if (isNode(e)) text.push(`quitó nodo ${name(base, e)}`)
    else continue
    changed.add(id)
  }
  if (moved) text.push(`movió ${moved} ${moved === 1 ? 'elemento' : 'elementos'}`)
  return { count: text.length, text: text.slice(0, MAX_TEXT), changed: [...changed] }
}
