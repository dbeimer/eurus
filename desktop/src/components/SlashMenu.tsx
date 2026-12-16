import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'

export interface SlashCommand { name: string; description?: string; hint?: string | null }

/**
 * The `/` menu of a text box, the same for Eurus and for a code agent's session: it opens above
 * the box (its nearest positioned ancestor) while `value` is a lone `/word`. Arrows move,
 * Tab/Enter/click take one, Esc hides it until the text changes. `onKeyDown` says if it used the key.
 */
export function useSlashMenu(value: string, commands: SlashCommand[], onPick: (command: SlashCommand) => void): {
  menu: ReactNode
  onKeyDown: (e: KeyboardEvent) => boolean
} {
  const listRef = useRef<HTMLDivElement>(null)
  const [selected, setSelected] = useState(0)
  const [dismissed, setDismissed] = useState<string | null>(null)
  const query = /^\/(\S*)$/.exec(value)?.[1].toLowerCase()
  const starts = (c: SlashCommand) => Number(c.name.toLowerCase().startsWith(query ?? ''))
  const matches = query === undefined || value === dismissed ? [] : commands
    .filter((c) => c.name.toLowerCase().includes(query))
    .sort((a, b) => starts(b) - starts(a))
  const active = Math.min(selected, matches.length - 1)
  useEffect(() => setSelected(0), [query])
  useEffect(() => { if (value !== dismissed) setDismissed(null) }, [value, dismissed])
  useEffect(() => {
    (listRef.current?.children[active] as HTMLElement | undefined)?.scrollIntoView({ block: 'nearest' })
  }, [active])

  const onKeyDown = (e: KeyboardEvent) => {
    if (!matches.length || e.nativeEvent.isComposing) return false
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') setSelected((active + (e.key === 'ArrowDown' ? 1 : matches.length - 1)) % matches.length)
    else if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey)) onPick(matches[active])
    else if (e.key === 'Escape') setDismissed(value)
    else return false
    e.preventDefault()
    return true
  }

  const menu = matches.length > 0 && (
    <div ref={listRef} className="eu-slash" role="listbox" aria-label="Comandos">
      {matches.map((c, i) => (
        <div key={c.name} role="option" aria-selected={i === active} title={c.description}
          onMouseEnter={() => setSelected(i)}
          onMouseDown={(e) => { e.preventDefault(); onPick(c) }}>
          <b>/{c.name}</b>
          {c.hint && <i>{c.hint}</i>}
          {c.description && <span>{c.description}</span>}
        </div>
      ))}
    </div>
  )
  return { menu, onKeyDown }
}
