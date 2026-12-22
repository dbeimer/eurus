import { Children } from 'react'
import type React from 'react'

// Building blocks shared by every Settings tab: a section is its title with its state and
// actions on the right, then its data. Tabs stack sections with a divider between them.

export const hintStyle: React.CSSProperties = { fontSize: '10px', color: 'var(--color-fg-muted)', lineHeight: 1.45 }

export function Section({ title, dot, state, actions, children }: {
  title: string
  /** `eu-dot` state (connected, error, disconnected…); none for sections without health. */
  dot?: string | null
  state?: React.ReactNode
  actions?: React.ReactNode
  children?: React.ReactNode
}) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', minHeight: 24 }}>
        <span style={{ fontSize: '10px', color: 'var(--color-fg-tertiary)', textTransform: 'uppercase', letterSpacing: '0.05em', fontWeight: 600, flex: 1 }}>{title}</span>
        {dot && <span className="eu-dot" data-state={dot} />}
        {state && <span style={{ fontSize: '11px', color: 'var(--color-fg-muted)' }}>{state}</span>}
        {actions}
      </div>
      {children}
    </div>
  )
}

export const Divider = () => <div style={{ height: 0.5, background: 'rgb(var(--ink) / 0.08)' }} />

/** A tab: sections with dividers between them, and its footer (Guardar) at the end. */
export function Tab({ children, footer }: { children: React.ReactNode; footer?: React.ReactNode }) {
  const parts = Children.toArray(children)
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '16px', padding: '4px 4px 8px' }}>
      {parts.flatMap((p, i) => (i ? [<Divider key={`d${i}`} />, p] : [p]))}
      {footer}
    </div>
  )
}

export function Toggle({ on, onChange, disabled, label }: { on: boolean; onChange: (on: boolean) => void; disabled?: boolean; label: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={(e) => { e.stopPropagation(); onChange(!on) }}
      style={{
        width: 28, height: 16, borderRadius: 8, position: 'relative', border: 'none', padding: 0, flexShrink: 0,
        background: on ? 'rgb(var(--ink))' : 'var(--color-edge-secondary)', cursor: disabled ? 'not-allowed' : 'pointer',
        opacity: disabled ? 0.4 : 1, transition: 'background 0.2s',
      }}
    >
      <span style={{ width: 12, height: 12, borderRadius: '50%', background: on ? 'rgb(var(--paper))' : '#fff', position: 'absolute', top: 2, left: on ? 14 : 2, transition: 'left 0.2s' }} />
    </button>
  )
}

export function SaveButton({ onClick, saving, savedOk, disabled }: { onClick: () => void; saving: boolean; savedOk?: boolean; disabled?: boolean }) {
  return (
    <button disabled={saving || disabled} onClick={onClick} className="eu-primary" style={{ alignSelf: 'flex-end', height: 28, fontSize: '12px' }}>
      {saving ? 'Guardando...' : savedOk ? '¡Guardado!' : 'Guardar'}
    </button>
  )
}

/** Small header action (Agregar, Iniciar…). */
export function Action({ children, onClick, disabled, title }: { children: React.ReactNode; onClick: () => void; disabled?: boolean; title?: string }) {
  return (
    <button className="eu-text-btn" style={{ fontSize: '11px', display: 'inline-flex', alignItems: 'center', gap: 4 }} disabled={disabled} onClick={onClick} title={title}>
      {children}
    </button>
  )
}
