import { type NodeProps } from '@xyflow/react'
import { Bot, Check } from 'lucide-react'
import type { AcpProfileNodeData } from '../../../types/configGraph'
import { NodeShell } from './NodeShell'

export function AcpProfileNode({ data, selected }: NodeProps & { data: AcpProfileNodeData }) {
  const cmdPreview = [data.command, ...(data.args || []).slice(0, 1)].filter(Boolean).join(' ')

  return (
    <NodeShell
      kind="acp-profile"
      data={data}
      selected={selected}
      width={200}
      padding="10px 12px"
      borderRadius={10}
      palette={{
        bg: 'rgba(15,12,8,0.55)',
        borderRgb: 'rgba(255,195,110',
        borderAlpha: 0.18,
        selectedBorderAlpha: 0.55,
      }}
      footer="ACP profile"
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <Bot size={12} strokeWidth={1.6} style={{ color: 'rgba(255,195,110,0.85)' }} />
        <span
          style={{
            fontSize: 11,
            color: 'rgba(255,255,255,0.92)',
            fontWeight: 600,
            flex: 1,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          {data.name || data.profileId}
        </span>
        {data.active && (
          <span
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 2,
              fontSize: 8,
              fontWeight: 700,
              color: '#7ee787',
              background: 'rgba(126,231,135,0.12)',
              border: '1px solid rgba(126,231,135,0.35)',
              padding: '1px 5px',
              borderRadius: 4,
              letterSpacing: '0.06em',
              textTransform: 'uppercase',
            }}
          >
            <Check size={8} strokeWidth={2.2} />
            activo
          </span>
        )}
      </div>

      <div
        style={{
          fontSize: 9,
          fontFamily: 'ui-monospace, SFMono-Regular, monospace',
          color: 'rgba(255,255,255,0.55)',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
        }}
      >
        {cmdPreview || <span style={{ fontStyle: 'italic', color: 'rgba(255,255,255,0.3)' }}>sin comando</span>}
      </div>
    </NodeShell>
  )
}
