import { type NodeProps } from '@xyflow/react'
import { ArrowRightLeft } from 'lucide-react'
import type { BridgeEndpointNodeData } from '../../../types/configGraph'
import { NodeShell } from './NodeShell'

const METHOD_COLORS: Record<string, { fg: string; bg: string; border: string }> = {
  GET: { fg: '#7ee787', bg: 'rgba(126,231,135,0.1)', border: 'rgba(126,231,135,0.3)' },
  POST: { fg: '#ffd76e', bg: 'rgba(255,215,110,0.1)', border: 'rgba(255,215,110,0.3)' },
  PUT: { fg: '#a771f7', bg: 'rgba(167,113,247,0.1)', border: 'rgba(167,113,247,0.3)' },
  DELETE: { fg: '#ff7b7b', bg: 'rgba(255,123,123,0.1)', border: 'rgba(255,123,123,0.3)' },
}

export function BridgeEndpointNode({ data, selected }: NodeProps & { data: BridgeEndpointNodeData }) {
  const palette = METHOD_COLORS[data.method] || METHOD_COLORS.POST
  const depsLabel = data.depsCalls.length > 0
    ? `→ deps.${data.depsCalls[0]}${data.depsCalls.length > 1 ? '+' + (data.depsCalls.length - 1) : ''}`
    : null

  return (
    <NodeShell
      kind="bridge-endpoint"
      data={data}
      selected={selected}
      width={200}
      padding="8px 10px"
      borderRadius={8}
      palette={{
        bg: 'rgba(18,16,12,0.55)',
        borderRgb: 'rgba(220,180,140',
        borderAlpha: 0.22,
        selectedBorderAlpha: 0.55,
        borderStyle: 'dashed',
        blur: 18,
      }}
      footer="Bridge HTTP · static"
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <ArrowRightLeft size={11} strokeWidth={1.6} style={{ color: 'rgba(220,180,140,0.85)' }} />
        <span
          style={{
            fontSize: 8,
            fontWeight: 700,
            padding: '1px 5px',
            borderRadius: 3,
            letterSpacing: '0.06em',
            color: palette.fg,
            background: palette.bg,
            border: `1px solid ${palette.border}`,
            flexShrink: 0,
          }}
        >
          {data.method}
        </span>
        <span
          style={{
            fontSize: 10,
            fontFamily: 'ui-monospace, SFMono-Regular, monospace',
            color: 'rgba(255,255,255,0.92)',
            fontWeight: 600,
            flex: 1,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          {data.path}
        </span>
      </div>

      {depsLabel && (
        <div
          style={{
            fontSize: 9,
            fontFamily: 'ui-monospace, SFMono-Regular, monospace',
            color: 'rgba(255,255,255,0.5)',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          {depsLabel}
        </div>
      )}
    </NodeShell>
  )
}
