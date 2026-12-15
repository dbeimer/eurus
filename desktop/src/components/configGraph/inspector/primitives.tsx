import { useEffect, useState, type CSSProperties, type ReactNode } from 'react'
import type { ConfigGraph, ConfigGraphNode, GraphAnnotations } from '../../../types/configGraph'

// Shared props interface for every inspector view.
export interface NodeInspectorProps {
  node: ConfigGraphNode
  graph: ConfigGraph
  onUpdate: (
    id: string,
    kind: ConfigGraphNode['kind'],
    patch: Record<string, unknown>,
  ) => Promise<void>
  onDelete: (id: string) => Promise<void>
}

export const inputStyle: CSSProperties = {
  background: 'rgba(0,0,0,0.32)',
  border: '1px solid rgba(255,255,255,0.1)',
  borderRadius: 6,
  padding: '6px 8px',
  fontSize: 11,
  color: 'rgba(255,255,255,0.9)',
  fontFamily: 'inherit',
  outline: 'none',
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
      <span
        style={{
          fontSize: 8,
          fontWeight: 700,
          color: 'rgba(255,195,110,0.6)',
          letterSpacing: '0.1em',
          textTransform: 'uppercase',
        }}
      >
        {label}
      </span>
      {children}
    </label>
  )
}

export function TextField({
  value,
  onCommit,
  placeholder,
  mono,
}: {
  value: string
  onCommit: (v: string) => void
  placeholder?: string
  mono?: boolean
}) {
  const [local, setLocal] = useState(value)
  useEffect(() => setLocal(value), [value])
  return (
    <input
      type="text"
      value={local}
      placeholder={placeholder}
      onChange={(e) => setLocal(e.target.value)}
      onBlur={() => {
        if (local !== value) onCommit(local)
      }}
      onKeyDown={(e) => {
        if (e.key === 'Enter') (e.target as HTMLInputElement).blur()
        if (e.key === 'Escape') {
          setLocal(value)
          ;(e.target as HTMLInputElement).blur()
        }
      }}
      style={{
        ...inputStyle,
        fontFamily: mono ? 'ui-monospace, SFMono-Regular, monospace' : 'inherit',
      }}
    />
  )
}

export function MultilineField({
  value,
  onCommit,
  placeholder,
  rows = 3,
}: {
  value: string
  onCommit: (v: string) => void
  placeholder?: string
  rows?: number
}) {
  const [local, setLocal] = useState(value)
  useEffect(() => setLocal(value), [value])
  return (
    <textarea
      value={local}
      placeholder={placeholder}
      rows={rows}
      onChange={(e) => setLocal(e.target.value)}
      onBlur={() => {
        if (local !== value) onCommit(local)
      }}
      style={{
        ...inputStyle,
        fontFamily: 'ui-monospace, SFMono-Regular, monospace',
        resize: 'vertical',
        minHeight: 60,
      }}
    />
  )
}

export function ReadOnlyValue({ children, mono }: { children: ReactNode; mono?: boolean }) {
  return (
    <div
      style={{
        ...inputStyle,
        cursor: 'default',
        userSelect: 'text',
        fontFamily: mono ? 'ui-monospace, SFMono-Regular, monospace' : 'inherit',
      }}
    >
      {children}
    </div>
  )
}

export function StaticBadge() {
  return (
    <div
      style={{
        alignSelf: 'flex-start',
        fontSize: 8,
        fontWeight: 700,
        letterSpacing: '0.1em',
        textTransform: 'uppercase',
        padding: '2px 6px',
        background: 'rgba(140,180,220,0.1)',
        border: '1px solid rgba(140,180,220,0.3)',
        borderRadius: 4,
        color: 'rgba(180,210,235,0.85)',
      }}
    >
      Read-only · derivado del código
    </div>
  )
}

export function Annotations({ ann }: { ann?: GraphAnnotations }) {
  if (!ann || (!ann.group && !ann.summary)) return null
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      {ann.group && (
        <Field label="Grupo">
          <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.9)' }}>{ann.group}</div>
        </Field>
      )}
      {ann.summary && (
        <Field label="Resumen">
          <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.85)', lineHeight: 1.4 }}>
            {ann.summary}
          </div>
        </Field>
      )}
    </div>
  )
}

const PILL_PALETTES = {
  green: { bg: 'rgba(160,220,160,0.08)', border: 'rgba(160,220,160,0.25)' },
  orange: { bg: 'rgba(255,170,120,0.08)', border: 'rgba(255,170,120,0.28)' },
  blue: { bg: 'rgba(140,200,220,0.08)', border: 'rgba(140,200,220,0.25)' },
  amber: { bg: 'rgba(220,200,160,0.08)', border: 'rgba(220,200,160,0.25)' },
  purple: { bg: 'rgba(167,113,247,0.08)', border: 'rgba(167,113,247,0.25)' },
} as const

export type PillColor = keyof typeof PILL_PALETTES

export function Pill({
  children,
  color = 'amber',
}: {
  children: ReactNode
  color?: PillColor
}) {
  const palette = PILL_PALETTES[color]
  return (
    <span
      style={{
        fontSize: 10,
        padding: '2px 6px',
        background: palette.bg,
        border: `1px solid ${palette.border}`,
        borderRadius: 4,
        color: 'rgba(255,255,255,0.85)',
        fontFamily: 'ui-monospace, SFMono-Regular, monospace',
      }}
    >
      {children}
    </span>
  )
}

// KEY=value lines ⇄ Record<string,string>
export function recordToLines(record: Record<string, string> | undefined): string {
  if (!record) return ''
  return Object.entries(record).map(([k, v]) => `${k}=${v}`).join('\n')
}
export function linesToRecord(text: string): Record<string, string> {
  const out: Record<string, string> = {}
  for (const raw of text.split('\n')) {
    const line = raw.trim()
    if (!line || line.startsWith('#')) continue
    const eq = line.indexOf('=')
    if (eq < 0) continue
    out[line.slice(0, eq).trim()] = line.slice(eq + 1)
  }
  return out
}
