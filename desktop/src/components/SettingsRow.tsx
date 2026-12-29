import type React from 'react'

export const rowLine: React.CSSProperties = { borderTop: '1px solid transparent', borderImage: 'var(--eu-line)' }

const oneLine: React.CSSProperties = { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }

const clamp = (lines: number): React.CSSProperties => ({ display: '-webkit-box', WebkitBoxOrient: 'vertical', WebkitLineClamp: lines, overflow: 'hidden' })

export function RowText({ title, note, byline, target, description, lines }: {
  title: string
  note?: React.ReactNode
  byline?: string
  target?: string
  description?: string
  /** Lines the description is cut to; all of it without. */
  lines?: number
}) {
  return (
    <span style={{ display: 'block', flex: 1, minWidth: 0, textAlign: 'left' }}>
      <span style={{ display: 'flex', alignItems: 'baseline', gap: 6 }}>
        <span style={{ fontSize: 12, color: 'var(--color-fg-2)', fontWeight: 600, ...oneLine }}>{title}</span>
        {note}
      </span>
      {byline && <span style={{ display: 'block', marginTop: 1, fontSize: 10.5, color: 'var(--color-fg-secondary)', overflowWrap: 'anywhere' }}>{byline}</span>}
      {target != null && <span style={{ display: 'block', marginTop: 1, fontSize: 10.5, color: 'var(--color-fg-placeholder)', fontFamily: 'ui-monospace, monospace', ...oneLine }}>{target}</span>}
      {description && <span style={{ display: 'block', marginTop: 1, fontSize: 11, lineHeight: 1.45, color: 'var(--color-fg-muted)', ...(lines && clamp(lines)) }}>{description}</span>}
    </span>
  )
}
