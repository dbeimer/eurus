import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent, type ReactNode } from 'react'
import { GripVertical, Plus, X } from 'lucide-react'
import { moveItem, type CardOp, type CardPart, type CardRow, type CardValue } from '../lib/eurusCard'
import TextField from './TextField'

/** Without a value the card waits for the host's: a new row has no id until it gives it one. */
type Edit = (value: CardValue | undefined, op: CardOp) => void

/** Rows put in order by dragging their handle, or with the arrow keys on it. */
function useDrag(keys: string[], onMove: (from: number, to: number) => void) {
  const [drag, setDrag] = useState<{ from: string; over: string } | null>(null)
  const last = useRef({ keys, onMove }) // the card may change while a row is held
  last.current = { keys, onMove }
  const stop = useRef<(() => void) | null>(null)
  useEffect(() => () => stop.current?.(), [])
  const start = (from: string, e: ReactPointerEvent<HTMLButtonElement>) => {
    if (e.button !== 0) return
    e.preventDefault() // no text selection while it moves
    e.currentTarget.focus()
    const list = e.currentTarget.closest('ol')!
    let over = from
    // ponytail: no scrolling at the edges, the wheel does it; add it if long lists ask for it
    const onPoint = (ev: PointerEvent) => {
      const rows = [...list.children] as HTMLElement[]
      over = (rows.find((r) => r.getBoundingClientRect().bottom > ev.clientY) ?? rows[rows.length - 1])?.dataset.key ?? from
      setDrag({ from, over })
    }
    const end = () => {
      window.removeEventListener('pointermove', onPoint)
      window.removeEventListener('pointerup', drop)
      window.removeEventListener('pointercancel', end)
      document.body.style.cursor = ''
      stop.current = null
      setDrag(null)
    }
    const drop = () => {
      end()
      const { keys, onMove } = last.current
      onMove(keys.indexOf(from), keys.indexOf(over))
    }
    window.addEventListener('pointermove', onPoint)
    window.addEventListener('pointerup', drop)
    window.addEventListener('pointercancel', end)
    document.body.style.cursor = 'grabbing'
    setDrag({ from, over })
  }
  return (key: string, name: string) => {
    const at = keys.indexOf(key)
    return {
      id: key,
      mark: !drag ? undefined : key === drag.from ? 'from' : key !== drag.over ? undefined : at < keys.indexOf(drag.from) ? 'before' : 'after',
      grip: (
        <button type="button" className="eu-grip" title="Arrastrar para mover" aria-label={`Mover ${name}: arrastra o usa las flechas`} disabled={keys.length < 2}
          onPointerDown={(e) => start(key, e)}
          onKeyDown={(e) => {
            const way = e.key === 'ArrowUp' ? -1 : e.key === 'ArrowDown' ? 1 : 0
            if (!way) return
            e.preventDefault()
            const button = e.currentTarget
            onMove(at, at + way)
            requestAnimationFrame(() => button.focus()) // moving its row took the focus away
          }}><GripVertical size={14} /></button>
      ),
    }
  }
}

/** One row with what moves it, its number and what takes it out. */
function Row({ n, name, selected, drag, remove, children }: {
  n: number; name: string; selected?: boolean; drag: { id: string; mark?: string; grip: ReactNode }; remove?: () => void; children: ReactNode
}) {
  return (
    <li className="eu-row" aria-current={selected || undefined} data-key={drag.id} data-mark={drag.mark}>
      {drag.grip}
      <span className="eu-form-n">{n}</span>
      {children}
      {remove ? (
        <span className="eu-row-tools">
          <button type="button" className="eu-ghost" title="Quitar" aria-label={`Quitar ${name}`} onClick={remove}><X size={13} /></button>
        </span>
      ) : null}
    </li>
  )
}

/** Options to put in order. */
export function OrderField({ part, value, onEdit }: { part: CardPart; value: string[]; onEdit: Edit }) {
  const drag = useDrag(value, (from, to) => {
    const next = moveItem(part.id, value, from, to, String)
    if (next) onEdit(next.items, next.op)
  })
  return (
    <ol className="eu-rows">
      {value.map((option, i) => (
        <Row key={option} n={i + 1} name={option} drag={drag(option, option)}><span className="eu-row-text">{option}</span></Row>
      ))}
    </ol>
  )
}

/** A list or a table whose rows are written, added, moved and taken out. */
export default function RowsField({ part, value, selected, onEdit, onType, onFlush }: {
  part: CardPart; value: CardRow[]; selected?: string | null; onEdit: Edit; onType: (at: string, text: string) => void; onFlush: () => void
}) {
  const [fresh, setFresh] = useState('')
  const list = part.type === 'list'
  const columns = part.columns ?? []
  const drag = useDrag(value.map((r) => r.id), (from, to) => {
    const next = moveItem(part.id, value, from, to, (r) => r.id)
    if (next) onEdit(next.items, next.op)
  })
  const add = () => {
    if (!list) onEdit(undefined, { op: 'add', at: part.id, value: {} })
    else if (fresh.trim()) { onEdit(undefined, { op: 'add', at: part.id, value: fresh.trim() }); setFresh('') }
  }
  return (
    <div className="eu-rows-box" data-table={!list || undefined}>
      {!list && value.length ? <div className="eu-row eu-row-head" aria-hidden><span className="eu-grip" /><span className="eu-form-n" /><span className="eu-cells">{columns.map((c) => <span key={c.id}>{c.label}</span>)}</span><span className="eu-row-tools" /></div> : null}
      <ol className="eu-rows">
        {value.map((row, i) => {
          const at = `${part.id}.${row.id}`
          const name = row[columns[0]?.id] || `la fila ${i + 1}`
          return (
            <Row key={row.id} n={i + 1} name={name} selected={selected === at} drag={drag(row.id, name)}
              remove={() => onEdit(value.filter((r) => r !== row), { op: 'remove', at })}>
              <span className="eu-cells">
                {columns.map((c) => (
                  <label key={c.id}>
                    {list ? null : <span className="eu-cell-name">{c.label}</span>}
                    {c.options ? (
                      <select className="eu-field" value={row[c.id]} aria-label={`${c.label} de ${name}`}
                        onChange={(e) => onEdit(value.map((r) => (r === row ? { ...r, [c.id]: e.target.value } : r)), { op: 'set', at: `${at}.${c.id}`, value: e.target.value })}>
                        <option value="">Sin elegir</option>
                        {c.options.map((o) => <option key={o}>{o}</option>)}
                      </select>
                    ) : <TextField line required={list} max={500} label={list ? `Fila ${i + 1}` : `${c.label}, fila ${i + 1}`} value={row[c.id]} onType={(text) => onType(`${at}.${c.id}`, text)} onFlush={onFlush} />}
                  </label>
                ))}
              </span>
            </Row>
          )
        })}
      </ol>
      <div className="eu-rows-foot">
        {list ? (
          <input className="eu-field" value={fresh} maxLength={500} aria-label={`Añadir a ${part.label}`} placeholder="Añadir…" onChange={(e) => setFresh(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) { e.preventDefault(); add() } }} />
        ) : null}
        <button type="button" className="eu-text-btn" disabled={list && !fresh.trim()} onClick={add}><Plus size={12} /> {list ? 'Añadir' : 'Añadir fila'}</button>
        {value.length > 1 ? <button type="button" className="eu-text-btn" onClick={() => onEdit([], { op: 'set', at: part.id, value: [] })}>Quitar todas</button> : null}
      </div>
    </div>
  )
}
