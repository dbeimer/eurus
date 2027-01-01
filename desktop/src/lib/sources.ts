// The notes a reply of Eurus rests on: the `sources` event of `eurus/tool`
// (agent/docs/tool-events.md), and which links the app opens outside itself.

export interface Source {
  note: string
  heading: string
  /** The exact text of the note. */
  text: string
  /** `obsidian://open?…`, empty for a note outside a vault. */
  link: string
}

export const isSources = (p: { type: string; title?: string; toolCallId?: string }): boolean =>
  p.type === 'tool_call' && p.title === 'sources' && !!p.toolCallId?.startsWith('sources_')

export const sourceName = (s: Source): string => (s.heading ? `${s.note} › ${s.heading}` : s.note)

/** The sources of the events of one message, each once; what cannot be read is left out. */
export function parseSources(outputs: unknown[]): Source[] {
  const found = new Map<string, Source>()
  for (const raw of outputs) {
    let list: unknown
    try { list = JSON.parse(String(raw)) } catch { continue }
    if (!Array.isArray(list)) continue
    for (const s of list) {
      if (typeof s?.note !== 'string' || typeof s.text !== 'string') continue
      const source = { note: s.note, heading: String(s.heading ?? ''), text: s.text, link: String(s.link ?? '') }
      found.set(JSON.stringify(source), source)
    }
  }
  return [...found.values()]
}

/** What goes to the system's `open`: web, mail, and Obsidian's «open a note» only (its other
 *  actions create and change notes). The same rule as `link:open` in the app (ipc.rs). */
export const opensOutside = (url: string): boolean => /^(https?:|mailto:|obsidian:\/\/open\?)/i.test(url)
