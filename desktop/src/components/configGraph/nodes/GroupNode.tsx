import { type NodeProps } from '@xyflow/react'

export interface GroupNodeData extends Record<string, unknown> {
  label: string
  count: number
  width: number
  height: number
  accent: string // rgba border color (sin alfa al final aceptado)
  countBg: string // rgba para el badge
}

export function GroupNode({ data, selected }: NodeProps & { data: GroupNodeData }) {
  return (
    <div
      style={{
        width: data.width,
        height: data.height,
        borderRadius: 14,
        background: 'rgba(0,0,0,0.18)',
        border: `1px solid ${selected ? data.accent.replace('0.22', '0.5') : data.accent}`,
        boxShadow: selected
          ? '0 0 0 1px rgba(255,255,255,0.04), 0 12px 32px rgba(0,0,0,0.35)'
          : '0 6px 22px rgba(0,0,0,0.25)',
        position: 'relative',
        // Group nodes must not block events for the children inside.
        pointerEvents: 'all',
      }}
    >
      <div
        style={{
          position: 'absolute',
          top: 8,
          left: 14,
          display: 'flex',
          alignItems: 'center',
          gap: 6,
          fontSize: 9,
          letterSpacing: '0.12em',
          textTransform: 'uppercase',
          fontWeight: 700,
          color: 'rgba(255,255,255,0.85)',
          // Visible above any node painting itself near the top.
          pointerEvents: 'none',
        }}
      >
        <span>{data.label}</span>
        <span
          style={{
            fontSize: 9,
            fontWeight: 700,
            padding: '1px 6px',
            borderRadius: 999,
            background: data.countBg,
            color: 'rgba(255,255,255,0.92)',
            letterSpacing: '0.04em',
          }}
        >
          {data.count}
        </span>
      </div>
    </div>
  )
}
