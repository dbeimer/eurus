import { type NodeProps } from '@xyflow/react'
import { Brain } from 'lucide-react'
import type { BrainNodeData } from '../../../types/configGraph'
import { NodeShell } from './NodeShell'

export function BrainNode({ data, selected }: NodeProps & { data: BrainNodeData }) {
  const mcpCount = data.mcpServerIds?.length || 0
  const hasAcp = !!data.acpProfileId
  const cwdLabel = data.cwd
    ? data.cwd.replace(/^\/Users\/[^/]+/, '~')
    : 'sin cwd'

  return (
    <NodeShell
      kind="brain"
      data={data}
      selected={selected}
      width={220}
      padding="12px 14px"
      borderRadius={12}
      palette={{
        bg: 'rgba(20,15,30,0.65)',
        borderRgb: 'rgba(255,150,220',
        borderAlpha: 0.28,
        selectedBorderAlpha: 0.55,
        blur: 24,
        shadow:
          '0 8px 22px rgba(0,0,0,0.45), 0 0 24px rgba(255,150,220,0.08)',
      }}
      footer="Voice agent · brain"
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <Brain size={14} strokeWidth={1.6} style={{ color: 'rgba(255,150,220,0.95)' }} />
        <span
          style={{
            fontSize: 12,
            color: 'rgba(255,255,255,0.95)',
            fontWeight: 700,
            letterSpacing: '0.02em',
          }}
        >
          Cerebro
        </span>
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
        <Row label="ACP" value={hasAcp ? data.acpProfileId! : '— sin asignar —'} dim={!hasAcp} />
        <Row label="Modelo" value={data.modelId || '—'} dim={!data.modelId} />
        <Row label="cwd" value={cwdLabel} dim={!data.cwd} mono />
        <Row label="MCPs" value={`${mcpCount}`} dim={mcpCount === 0} />
      </div>
    </NodeShell>
  )
}

function Row({ label, value, dim, mono }: { label: string; value: string; dim?: boolean; mono?: boolean }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 10 }}>
      <span
        style={{
          color: 'rgba(255,150,220,0.55)',
          fontWeight: 600,
          letterSpacing: '0.06em',
          textTransform: 'uppercase',
          fontSize: 8,
          width: 44,
          flexShrink: 0,
        }}
      >
        {label}
      </span>
      <span
        style={{
          color: dim ? 'rgba(255,255,255,0.4)' : 'rgba(255,255,255,0.85)',
          fontFamily: mono ? 'ui-monospace, SFMono-Regular, monospace' : undefined,
          fontStyle: dim ? 'italic' : undefined,
          flex: 1,
          minWidth: 0,
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
        }}
      >
        {value}
      </span>
    </div>
  )
}
