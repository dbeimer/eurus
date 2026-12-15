import React from 'react'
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

// Header: [mark] | title / subtitle … [controls] | pin. The native traffic lights (top-left) close, minimise and zoom. The empty middle drags the window.
export const EuHeader: React.FC<{
  mark?: React.ReactNode
  title: React.ReactNode
  subtitle?: React.ReactNode
  /** Tab strip after the title (agents, flows). */
  tabs?: React.ReactNode
  /** Tabs in the middle of the row (filters), not next to the title. */
  centerTabs?: boolean
  /** Ghost buttons on the right, before pin/close. */
  children?: React.ReactNode
  /** Room for the native traffic lights: false in windows without a native titlebar (confirmation). */
  lights?: boolean
}> = ({ mark, title, subtitle, tabs, centerTabs, children, lights = true }) => {
  const drag = useNativeDrag()
  return (
    <div className={`eu-header ${lights ? 'eu-lights' : ''}`}>
      {mark && (
        <>
          <div className="eu-mark">{mark}</div>
          <div className="eu-sep" />
        </>
      )}
      <div className="eu-titles" style={{ minWidth: 0 }}>
        <span className="eu-title">{title}</span>
        {subtitle && <span className="eu-subtitle">{subtitle}</span>}
      </div>
      {tabs && (
        <>
          {centerTabs && <div {...drag} style={{ flex: 1, alignSelf: 'stretch', cursor: 'grab' }} />}
          <div className="eu-sep" />
          <div className="eu-tabs">{tabs}</div>
        </>
      )}
      <div {...drag} style={{ flex: 1, alignSelf: 'stretch', cursor: 'grab', minWidth: 8 }} />
      {children && (
        <>
          <div className="eu-menu">{children}</div>
          <div className="eu-sep" />
        </>
      )}
      <PinButton className="eu-ghost" size={15} />
    </div>
  )
}

// Window with a sidebar: the sidebar runs the full height and the native traffic lights sit over
// it; the pane on the right has the window's header (`<EuHeader lights={false} />`) and its
// content. The band under the lights drags the window.
export const EuSplit: React.FC<{
  side: React.ReactNode
  sideLabel: string
  width?: number
  header: React.ReactNode
  children: React.ReactNode
}> = ({ side, sideLabel, width = 232, header, children }) => {
  const drag = useNativeDrag()
  return (
    <div className="eu-split">
      <nav className="eu-split-side" style={{ width }} aria-label={sideLabel}>
        <div {...drag} className="eu-split-lights" />
        <div className="eu-split-scroll">{side}</div>
      </nav>
      <div className="eu-split-main">
        {header}
        {children}
      </div>
    </div>
  )
}
