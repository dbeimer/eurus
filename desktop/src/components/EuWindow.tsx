import React, { useEffect } from 'react'
import { createPortal } from 'react-dom'
import { useNativeDrag } from '../hooks/useNativeDrag'
import PinButton from './PinButton'

// Shell shared by every window: the Eurus glass card from index.css (`.eu-*`).
// The cursor light (`.eu-card::after`) follows --mx/--my. Its background is `fixed`, so they are
// viewport coordinates, set on the root: every card in the window (the boxes in `agents`) lights up
// by the same cursor, also the one next to it.
export const EuCard: React.FC<React.ComponentProps<'div'>> = ({ className = '', style, children, ...rest }) => (
  <div
    {...rest}
    className={`eu-card ${className}`}
    onPointerMove={(e) => {
      document.documentElement.style.setProperty('--mx', `${e.clientX}px`)
      document.documentElement.style.setProperty('--my', `${e.clientY}px`)
      rest.onPointerMove?.(e)
    }}
    style={{ width: '100%', height: '100%', display: 'flex', flexDirection: 'column', overflow: 'hidden', position: 'relative', ...style }}
  >
    {children}
  </div>
)

// Header: three groups spread apart (space-between): [lights · mark · title] [tabs] [actions · pin].
// The two outer groups share the free width equally, so the tabs sit in the middle of the row.
// The native traffic lights (top-left) close, minimise and zoom. The empty space drags the window.
export const EuHeader: React.FC<{
  mark?: React.ReactNode
  title: React.ReactNode
  subtitle?: React.ReactNode
  /** Tab strip after the title (agents, flows). */
  tabs?: React.ReactNode
  /** Ghost buttons on the right, before pin/close. */
  children?: React.ReactNode
  /** Room for the native traffic lights: false in windows without a native titlebar (confirmation). */
  lights?: boolean
}> = ({ mark, title, subtitle, tabs, children, lights = true }) => {
  const drag = useNativeDrag()
  const grab = <div {...drag} style={{ flex: 1, alignSelf: 'stretch', cursor: 'grab', minWidth: 8 }} />
  return (
    <div className={`eu-header ${lights ? 'eu-lights' : ''}`}>
      <div className="eu-head-start">
        {mark && (
          <>
            <div className="eu-mark">{mark}</div>
            <div className="eu-sep" />
          </>
        )}
        <div className="eu-titles" style={{ minWidth: 0 }}>
          <span className="eu-title">{title}</span>
          {subtitle && <span className="eu-subtitle">{typeof subtitle === 'string' ? <span>{subtitle}</span> : subtitle}</span>}
        </div>
        {grab}
      </div>
      {tabs && <div className="eu-tabs">{tabs}</div>}
      <div className="eu-head-end">
        {grab}
        {children && (
          <>
            <div className="eu-menu">{children}</div>
            <div className="eu-sep" />
          </>
        )}
        <PinButton className="eu-ghost" size={15} />
      </div>
    </div>
  )
}

// Window with a sidebar: the sidebar runs the full height and the native traffic lights sit over
// it; the pane on the right has the window's header (`<EuHeader lights={false} />`) and its
// content. The band under the lights drags the window. Without `side` (hidden), the header goes
// under the lights (`<EuHeader lights />`).
const ASIDE_W = 260
/** The width of a bar dragged by its edge (like NSSplitView's divider), kept in localStorage. */
// ponytail: one divider (the right bar); take a key and default when a second one comes.
function useGrip() {
  const key = 'eu.asideWidth'
  const [width, setWidth] = React.useState(() => Number(localStorage.getItem(key)) || ASIDE_W)
  React.useEffect(() => localStorage.setItem(key, String(width)), [width])
  const handlers = {
    onPointerDown: (e: React.PointerEvent<HTMLDivElement>) => {
      e.preventDefault()
      e.stopPropagation()
      const el = e.currentTarget
      el.setPointerCapture(e.pointerId)
      const x0 = e.clientX, w0 = width
      // The bar is on the right: dragging left makes it wider. Never past half the window.
      const move = (m: PointerEvent) => setWidth(Math.round(Math.min(Math.max(200, w0 + x0 - m.clientX), window.innerWidth / 2)))
      const up = () => { el.removeEventListener('pointermove', move); el.removeEventListener('pointerup', up) }
      el.addEventListener('pointermove', move)
      el.addEventListener('pointerup', up)
    },
    onDoubleClick: () => setWidth(ASIDE_W),
  }
  return { width, handlers }
}

/** Marks the window as framed (`html.eu-framed`: tinted boxes on the native glass, index.css)
 *  while mounted. A class, not `:has()`: a `:has()` over a streaming chat made WebKit stop painting. */
export const Framed: React.FC = () => {
  useEffect(() => {
    document.documentElement.classList.add('eu-framed')
    return () => document.documentElement.classList.remove('eu-framed')
  }, [])
  return null
}

/** When the right bar lies over the pane: the same width as in index.css (`.eu-split-aside`). */
const ASIDE_OVER = '(max-width: 860px)'

const AsideLeadSlot = React.createContext<HTMLElement | null>(null)

/** What leads the right bar (a way back, its tabs): drawn in its top band, left of `asideBar`. */
export const AsideLead: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const slot = React.useContext(AsideLeadSlot)
  return slot && createPortal(children, slot)
}

export const EuSplit: React.FC<{
  side: React.ReactNode | null
  /** Buttons next to the native lights, over the sidebar. */
  sideBar?: React.ReactNode
  sideLabel: string
  width?: number
  header: React.ReactNode
  children: React.ReactNode
  /** A bar on the right, drawn like the sidebar (full height, same tint and line); `asideBar`
   *  goes in its top band, level with the header. */
  aside?: React.ReactNode
  asideBar?: React.ReactNode
  /** A click on the pane while the right bar lies over it (narrow window). */
  onAsideDismiss?: () => void
  /** The window's header has tabs: it stays on the window's glass and the content box starts under it. */
  tabbed?: boolean
}> = ({ side, sideBar, sideLabel, width = 232, header, children, aside, asideBar, onAsideDismiss, tabbed }) => {
  const drag = useNativeDrag()
  const asideW = useGrip()
  const [lead, setLead] = React.useState<HTMLElement | null>(null)
  // On capture, so a button in the pane that opens the bar still wins. The header is left out (it
  // drags the window), and so is what the pane draws in the bar: a portal's clicks come here too.
  const dismiss = (e: React.MouseEvent<HTMLDivElement>) => {
    const t = e.target as Element
    if (!aside || !onAsideDismiss || !e.currentTarget.contains(t) || t.closest('.eu-header')) return
    if (window.matchMedia(ASIDE_OVER).matches) onAsideDismiss()
  }
  return (
    <div className="eu-split" onPointerDown={(e) => { if (e.target === e.currentTarget) drag.onPointerDown(e) }}>
      <Framed />
      {side && (
        <nav className="eu-split-side" style={{ width }} aria-label={sideLabel}>
          <div {...drag} className="eu-split-lights">{sideBar}</div>
          <div className="eu-split-scroll">{side}</div>
        </nav>
      )}
      <div className={`eu-split-main ${tabbed ? 'eu-tabbed' : ''}`} onClickCapture={dismiss}>
        {header}
        {children}
      </div>
      {aside && (
        <div className="eu-split-side eu-split-aside" style={{ width: asideW.width }}>
          <div className="eu-split-grip" role="separator" aria-orientation="vertical" aria-label="Cambiar el ancho"
            title="Arrastra para cambiar el ancho · doble clic: ancho normal" {...asideW.handlers} />
          <div {...drag} className="eu-split-lights"><div ref={setLead} className="eu-aside-lead" />{asideBar}</div>
          <AsideLeadSlot.Provider value={lead}>{aside}</AsideLeadSlot.Provider>
        </div>
      )}
    </div>
  )
}
