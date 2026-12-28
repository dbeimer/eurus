import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Plus } from 'lucide-react'
import { EuCard, EuHeader, Framed } from '../components/EuWindow'
import { PanelContent } from './PanelWindow'
import { createApi } from '../api'
import { PanelApiProvider } from '../hooks/usePanelApi'
import { useTheme } from '../hooks/useTheme'
import { useSharedState } from '../hooks/useSharedState'
import { arrange, gridFor, ordered, projectOf, resize, rowsFor, swap, tabsOf } from '../lib/agentsLayout'
import { useAgentColor } from '../lib/agentColor'
import type { AgentBox, PanelData } from '../types/api'

const baseName = (p: string) => p.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || p

const GAP = 9 // --eu-gap
const MIN = { cols: 260, rows: 140 } // px a box keeps when a line is dragged against it
type Sizes = { cols: number[]; rows: number[] }

// Per viewer conveniences (sizes per tab and box count, minimized boxes): lost storage = defaults.
const load = <T,>(key: string, fallback: T): T => {
  try { const raw = localStorage.getItem(key); return raw ? (JSON.parse(raw) as T) : fallback } catch { return fallback }
}
const save = (key: string, value: unknown) => {
  try { localStorage.setItem(key, JSON.stringify(value)) } catch { /* storage off: defaults next time */ }
}

// Left (or top) edge of the gap after track `i`, as CSS.
const edge = (tracks: number[], i: number) => {
  const total = tracks.reduce((a, b) => a + b, 0)
  const before = tracks.slice(0, i + 1).reduce((a, b) => a + b, 0)
  return `calc((100% - ${GAP * (tracks.length - 1)}px) * ${before / total} + ${GAP * i}px)`
}

// A line between two tracks: drag to resize them, double click for equal sizes.
// ponytail: module state, only one line is pressed at a time.
let lastDown = 0 // time of the last press, for the double click
let endDrag: (() => void) | null = null // the drag in progress, ended before a new press
const Line: React.FC<{ axis: 'cols' | 'rows'; at: string; from: string; tracks: number[]; i: number; onChange: (t: number[]) => void; onDone: (t: number[]) => void; onReset: () => void }> = ({ axis, at, from, tracks, i, onChange, onDone, onReset }) => {
  const vertical = axis === 'cols'
  const down = (e: React.PointerEvent<HTMLDivElement>) => {
    endDrag?.() // a release that never arrived must not move the line later
    // Second press within 350 ms = double click: equal sizes (onDoubleClick missed some).
    if (e.timeStamp - lastDown < 350) { lastDown = 0; onReset(); return }
    lastDown = e.timeStamp
    const box = e.currentTarget.parentElement!.getBoundingClientRect()
    const start = vertical ? e.clientX : e.clientY
    const usable = (vertical ? box.width : box.height) - GAP * (tracks.length - 1)
    let last = tracks
    const move = (ev: PointerEvent) => {
      if (ev.buttons === 0) return up() // released outside the window
      last = resize(tracks, i, (vertical ? ev.clientX : ev.clientY) - start, usable, MIN[axis])
      onChange(last)
    }
    const up = () => {
      endDrag = null
      document.body.classList.remove('eu-resizing')
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      window.removeEventListener('pointercancel', up)
      onDone(last)
    }
    endDrag = up
    // A resize, not a text selection in the boxes beside it (preventDefault would eat the double click).
    document.body.classList.add('eu-resizing')
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
    window.addEventListener('pointercancel', up)
  }
  return (
    <div
      className="eu-grid-line"
      onPointerDown={down}
      title="Arrastra para cambiar el tamaño · doble clic: tamaños iguales"
      style={vertical
        ? { position: 'absolute', left: at, top: from, bottom: 0, width: GAP, cursor: 'col-resize', zIndex: 80 }
        : { position: 'absolute', top: at, left: 0, right: 0, height: GAP, cursor: 'row-resize', zIndex: 80 }}
    />
  )
}

const Box: React.FC<{ session: string; talking: boolean; voice?: string; place: number; wide: boolean; solo: boolean; busy: boolean; worktree: boolean; hidden: boolean; drag?: 'from' | 'over'; lift?: { x: number; y: number }; onFinished: () => void; onMinimize: () => void; onGrab: (e: React.PointerEvent) => void; onTitle: (title: string | null) => void }> = ({ session, talking, voice, place, wide, solo, busy, worktree, hidden, drag, lift, onFinished, onMinimize, onGrab, onTitle }) => {
  const [{ api, connect }] = useState(() => createApi(`panel-${session}`))
  const [panel, setPanel] = useState<PanelData | null>(null)
  const [working, setWorking] = useState(false)
  const worked = useRef(false)
  const [talkError, setTalkError] = useState<string | null>(null)

  useEffect(() => {
    if (!talkError) return
    const t = setTimeout(() => setTalkError(null), 4000)
    return () => clearTimeout(t)
  }, [talkError])
  // Eurus answers by publishing the bridged session, which is what `talking` shows.
  const talk = async () => {
    const r = (await window.eurus!.agentRpc('setBridge', { active: !talking, session }).catch(() => null)) as { ok?: boolean } | null
    setTalkError(r?.ok ? null : r?.ok === false ? 'Sesión no disponible' : 'Eurus no está en llamada')
  }

  useEffect(() => {
    connect()
    api.getPanelData(session).then((data) => data && setPanel(data))
  }, [])

  const onWorking = (on: boolean) => {
    setWorking(on)
    if (on) worked.current = true
    else if (worked.current) onFinished()
  }

  return (
    <PanelApiProvider value={{ api, boxed: true }}>
      <div
        data-box={session}
        data-solo={solo || undefined}
        onPointerDown={() => api.panelFocused()}
        style={{
          display: hidden ? 'none' : undefined, order: place,
          position: 'relative', minWidth: 0, minHeight: 0, gridColumn: wide ? 'span 2' : undefined,
          outline: drag === 'over' ? '2px solid rgb(var(--ink) / 0.55)' : undefined,
          borderRadius: 12,
          // Carried: it follows the pointer above the rest, and lets the pointer see what is under it.
          ...(drag === 'from' && lift
            ? { transform: `translate(${lift.x}px, ${lift.y}px) scale(0.97)`, zIndex: 90, pointerEvents: 'none' as const, opacity: 0.92, boxShadow: 'var(--eu-shadow-lift)' }
            : {}),
          ...(drag === 'over' ? { transform: 'scale(0.985)', transition: 'transform 0.15s' } : {}),
        }}
      >
        {(working || busy) && (
          // Inner ring, on top of the panel: an outer one merges with the neighbours' in the grid.
          <div className="eu-working-rim" />
        )}
        {panel && <PanelContent panel={panel} panelId={session} talk={{ on: talking, voice, error: talkError, toggle: () => { void talk() } }} onWorking={onWorking} hideTitle={!worktree} onMinimize={onMinimize} onGrab={onGrab} onTitle={onTitle} />}
      </div>
    </PanelApiProvider>
  )
}

// Every open code-agent session, one tab per project. The boxes of all tabs stay mounted (hidden)
// so a session keeps running its panel while another tab is in view.
const AgentsWindow: React.FC = () => {
  useTheme()
  const [boxes, setBoxes] = useState<AgentBox[]>([])
  const [bridge, setBridge] = useState<string | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [dots, setDots] = useState<Set<string>>(new Set())
  const [minimized, setMinimized] = useState<string[]>(() => load('agents.minimized', []))
  const [done, setDone] = useState<Set<string>>(new Set()) // minimized boxes whose turn ended
  const [sizes, setSizes] = useState<Record<string, Sizes>>({})
  const [orders, setOrders] = useState<Record<string, string[]>>({})
  const colorOf = useAgentColor()
  const { voiceState } = useSharedState()
  const [titles, setTitles] = useState<Record<string, string | null>>({}) // session → conversation title
  const [drag, setDrag] = useState<{ from: string; over: string | null; x: number; y: number } | null>(null)
  const flip = useRef<Map<HTMLElement, DOMRect> | null>(null) // where boxes were when dropped
  const shown = useRef<Record<string, string[]>>({}) // each tab's boxes as drawn, for a swap
  const known = useRef<Set<string> | null>(null)
  const selectedRef = useRef<string | null>(null)
  selectedRef.current = selected

  const mark = useCallback((project: string) => {
    if (project !== selectedRef.current) setDots((d) => new Set(d).add(project))
  }, [])

  const refresh = useCallback(async () => {
    const { panels, bridge } = await window.eurus!.agentsList()
    setBoxes(panels)
    setBridge(bridge)
    const seen = known.current
    known.current = new Set(panels.map((p) => p.session))
    if (seen) panels.filter((p) => !seen.has(p.session)).forEach((p) => mark(projectOf(p)))
  }, [mark])

  useEffect(() => {
    void refresh()
    const offChanged = window.eurus!.onAgentsChanged(() => { void refresh() })
    const offBridge = window.eurus!.onAgentsBridge(setBridge)
    return () => { offChanged(); offBridge() }
  }, [refresh])

  // The session Eurus focuses (bridges to) brings its tab into view, once per change of focus.
  const followed = useRef<string | null>(null)
  useEffect(() => {
    if (!bridge) { followed.current = null; return }
    const box = boxes.find((b) => b.session === bridge)
    if (!box || followed.current === bridge) return
    followed.current = bridge
    select(projectOf(box))
  }, [bridge, boxes])

  const boxesRef = useRef(boxes)
  boxesRef.current = boxes
  const wanted = useRef<string | null>(null)
  const goTo = () => {
    const box = boxesRef.current.find((b) => b.session === wanted.current)
    if (!box) return
    wanted.current = null
    if (minimized.includes(box.session)) minimize(box.session, false)
    select(projectOf(box))
  }
  const goToRef = useRef(goTo)
  goToRef.current = goTo
  useEffect(() => window.eurus!.onAgentsFocus((session) => { wanted.current = session; goToRef.current() }), [])
  useEffect(() => goToRef.current(), [boxes])

  const tabs = tabsOf(boxes)
  const active = selected && tabs.includes(selected) ? selected : tabs[0] ?? null
  if (active !== selected) setSelected(active)

  const minimize = (session: string, on: boolean) => {
    const next = on ? [...minimized, session] : minimized.filter((s) => s !== session)
    setMinimized(next)
    save('agents.minimized', next)
    if (!on) setDone((d) => { const n = new Set(d); n.delete(session); return n })
  }

  // Track sizes of one tab for its number of visible boxes (each count has its own grid).
  const sizesFor = (key: string, columns: number, rows: number): Sizes => {
    const kept = sizes[key] ?? load<Sizes | null>(`agents.sizes:${key}`, null)
    return kept && kept.cols.length === columns && kept.rows.length === rows
      ? kept
      : { cols: Array(columns).fill(1), rows: Array(rows).fill(1) }
  }
  const setTracks = (key: string, value: Sizes) => setSizes((all) => ({ ...all, [key]: value }))

  const orderOf = (project: string): string[] | null => orders[project] ?? load<string[] | null>(`agents.order:${project}`, null)

  // Carry a box by its title bar and drop it on another one: they swap places.
  const grab = (project: string, session: string) => (e: React.PointerEvent) => {
    if (e.button !== 0) return
    e.preventDefault() // no text selection starts from the title bar
    const x0 = e.clientX, y0 = e.clientY
    let moving = false
    let over: string | null = null
    const move = (ev: PointerEvent) => {
      if (!moving && Math.hypot(ev.clientX - x0, ev.clientY - y0) < 5) return
      if (!moving) {
        // Carrying a box over the chats must not select their text.
        document.body.style.userSelect = 'none'
        window.getSelection()?.removeAllRanges()
      }
      moving = true
      document.body.style.cursor = 'grabbing'
      const hit = document.elementsFromPoint(ev.clientX, ev.clientY)
        .map((n) => n.closest<HTMLElement>('[data-box]')).find(Boolean)
      over = hit?.dataset.box && hit.dataset.box !== session ? hit.dataset.box : null
      setDrag({ from: session, over, x: ev.clientX - x0, y: ev.clientY - y0 })
    }
    const up = () => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      document.body.style.cursor = ''
      document.body.style.userSelect = ''
      if (moving) {
        flip.current = new Map([...document.querySelectorAll<HTMLElement>('[data-box]')].map((el) => [el, el.getBoundingClientRect()]))
      }
      setDrag(null)
      if (!moving || !over) return
      const next = swap(shown.current[project] ?? [], session, over)
      setOrders((all) => ({ ...all, [project]: next }))
      save(`agents.order:${project}`, next)
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
  }

  // FLIP: after a drop each box starts where it was (the carried one, under the pointer) and
  // slides to its new slot.
  useLayoutEffect(() => {
    const before = flip.current
    if (!before || drag) return
    flip.current = null
    before.forEach((was, el) => {
      const now = el.getBoundingClientRect()
      const dx = was.left - now.left, dy = was.top - now.top
      if (!el.isConnected || (Math.abs(dx) < 1 && Math.abs(dy) < 1)) return
      el.style.transition = 'none'
      el.style.transform = `translate(${dx}px, ${dy}px)`
      void el.offsetWidth // commit the start before animating
      el.style.transition = 'transform 0.24s cubic-bezier(0.2, 0.8, 0.2, 1)'
      el.style.transform = ''
      el.addEventListener('transitionend', () => { el.style.transition = '' }, { once: true })
    })
  }, [drag, orders])

  const select = (project: string) => {
    setSelected(project)
    setDots((d) => { const n = new Set(d); n.delete(project); return n })
  }

  return (
    <EuCard>
      <EuHeader
        title="Agentes"
        subtitle={tabs.length === 1 ? baseName(tabs[0]) : undefined} // one project: its name, not a one-tab set
        tabs={tabs.length > 1 && tabs.map((project) => (
          <button key={project} className="eu-tab" data-active={project === active} onClick={() => select(project)} title={project}>
            <span>{baseName(project)}</span>
            {dots.has(project) && <span style={{ width: 6, height: 6, borderRadius: 3, background: 'rgb(var(--ink))' }} />}
          </button>
        ))}
      >
        {/* Lights · title · tabs · actions: the actions go on the right, together. */}
        <button className="eu-ghost" onClick={() => window.eurus!.chatNew(active ?? undefined)} title={active ? `Nueva sesión en ${baseName(active)}` : 'Nueva sesión'}>
          <Plus size={15} strokeWidth={1.5} />
        </button>
      </EuHeader>
      <div className="eu-well eu-bare eu-fill eu-agents" style={{ padding: 0, margin: `0 ${GAP}px ${GAP}px` }}>
        <Framed />
        {tabs.length === 0 && (
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100%', color: 'var(--color-fg-muted)', fontSize: 13 }}>
            Ningún agente abierto
          </div>
        )}
        {tabs.map((project) => {
          const all = boxes.filter((b) => projectOf(b) === project)
          const down = all.filter((b) => minimized.includes(b.session))
          const visible = all.filter((b) => !minimized.includes(b.session))
          const order = orderOf(project)
          // Once the user arranged a tab, their order wins over the bridged-box rule.
          const mine = order ? ordered(visible, order) : arrange(visible, bridge)
          shown.current[project] = [...mine, ...down].map((b) => b.session)
          const { columns: wanted, wideFirst } = gridFor(mine.length)
          const columns = mine.length === 0 ? 1 : wanted
          const rows = rowsFor(mine.length)
          const key = `${project}:${mine.length}`
          const { cols, rows: heights } = sizesFor(key, columns, rows)
          const set = (next: Sizes) => setTracks(key, next)
          const keep = (next: Sizes) => save(`agents.sizes:${key}`, next)
          const reset = () => { const eq = { cols: cols.map(() => 1), rows: heights.map(() => 1) }; set(eq); keep(eq) }
          const wideAt = wideFirst ? 1 : -1 // index of the first row with every column
          return (
            <div key={project} style={{ display: project === active ? 'flex' : 'none', flexDirection: 'column', height: '100%', gap: GAP }}>
              <div
                style={{
                  position: 'relative', flex: 1, minHeight: 0, display: 'grid', gap: GAP,
                  gridTemplateColumns: cols.map((f) => `minmax(0, ${f}fr)`).join(' '),
                  gridTemplateRows: heights.map((f) => `minmax(0, ${f}fr)`).join(' '),
                }}
              >
                {all.map((b) => {
                  const i = mine.indexOf(b)
                  return (
                    <Box
                      key={b.session} session={b.session} talking={bridge === b.session} voice={voiceState} place={i} wide={wideFirst && i === 0} solo={mine.length === 1} busy={b.busy === true || b.state === 'working'} worktree={!!b.repo} hidden={i < 0}
                      drag={drag?.from === b.session ? 'from' : drag?.over === b.session ? 'over' : undefined}
                      lift={drag?.from === b.session ? drag : undefined}
                      onGrab={grab(project, b.session)}
                      onTitle={(t) => setTitles((all) => (all[b.session] === t ? all : { ...all, [b.session]: t }))}
                      onFinished={() => { mark(project); if (i < 0) setDone((d) => new Set(d).add(b.session)) }}
                      onMinimize={() => minimize(b.session, true)}
                    />
                  )
                })}
                {mine.length === 0 && (
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--color-fg-muted)', fontSize: 13 }}>
                    Todos los agentes de este proyecto están minimizados
                  </div>
                )}
                {cols.slice(0, -1).map((_, i) => (
                  <Line key={`c${i}`} axis="cols" i={i} tracks={cols} at={edge(cols, i)} from={wideAt > 0 ? `calc(${edge(heights, 0)} + ${GAP}px)` : '0px'}
                    onChange={(c) => set({ cols: c, rows: heights })} onDone={(c) => keep({ cols: c, rows: heights })} onReset={reset} />
                ))}
                {heights.slice(0, -1).map((_, i) => (
                  <Line key={`r${i}`} axis="rows" i={i} tracks={heights} at={edge(heights, i)} from="0px"
                    onChange={(r) => set({ cols, rows: r })} onDone={(r) => keep({ cols, rows: r })} onReset={reset} />
                ))}
              </div>
              {down.length > 0 && (
                <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', flexShrink: 0 }}>
                  {down.map((b) => (
                    <button key={b.session} className="eu-tab" onClick={() => minimize(b.session, false)} title={`Restaurar · ${b.profileName || 'agente'}${titles[b.session] ? ` · ${titles[b.session]}` : ''}`} style={{ maxWidth: 280 }}>
                      <span className="eu-dot" data-state={b.state === 'working' ? 'connecting' : b.state === 'error' ? 'error' : undefined}
                        style={{
                          ...(colorOf(b.profileName) && b.state !== 'error' ? { background: colorOf(b.profileName)! } : {}),
                          // Needs you / finished: a ring in that state's color around the agent's own.
                          ...(b.state === 'needs_permission' ? { boxShadow: '0 0 0 2px #fff' } : done.has(b.session) ? { boxShadow: '0 0 0 2px rgb(var(--ink) / 0.4)' } : {}),
                        }} />
                      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0 }}>
                        {titles[b.session] || b.profileName || 'agente'}{b.branch ? ` · ${b.branch}` : ''}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )
        })}
      </div>
    </EuCard>
  )
}

export default AgentsWindow
