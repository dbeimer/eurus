import { type NodeProps } from '@xyflow/react'
import { Cloud, Cpu, Globe } from 'lucide-react'
import type { ExternalServiceNodeData } from '../../../types/configGraph'
import { NodeShell } from './NodeShell'

const KIND_META: Record<
  ExternalServiceNodeData['serviceKind'],
  { Icon: typeof Cloud; color: string; label: string }
> = {
  'voice-agent': { Icon: Cpu, color: 'rgba(255,180,180,0.85)', label: 'Voice agent' },
  'livekit-cloud': { Icon: Cloud, color: 'rgba(180,180,255,0.85)', label: 'LiveKit Cloud' },
  'mcp-server-remote': { Icon: Globe, color: 'rgba(167,113,247,0.85)', label: 'MCP remoto' },
}

export function ExternalServiceNode({ data, selected }: NodeProps & { data: ExternalServiceNodeData }) {
  const meta = KIND_META[data.serviceKind] || KIND_META['mcp-server-remote']
  const { Icon } = meta

  return (
    <NodeShell
      kind="external-service"
      data={data}
      selected={selected}
      width={200}
      padding="10px 12px"
      borderRadius={12}
      palette={{
        bg: 'rgba(18,18,24,0.62)',
        borderRgb: 'rgba(255,255,255',
        borderAlpha: 0.18,
        selectedBorderAlpha: 0.5,
        borderStyle: 'dashed',
        blur: 22,
      }}
      footer={`External · ${meta.label}`}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <Icon size={13} strokeWidth={1.6} style={{ color: meta.color }} />
        <span
          style={{ fontSize: 11, color: 'rgba(255,255,255,0.95)', fontWeight: 700, flex: 1 }}
        >
          {data.serviceName}
        </span>
      </div>

      {data.description && (
        <div
          style={{
            fontSize: 9,
            color: 'rgba(255,255,255,0.55)',
            lineHeight: 1.35,
            display: '-webkit-box',
            WebkitLineClamp: 3,
            WebkitBoxOrient: 'vertical',
            overflow: 'hidden',
          }}
        >
          {data.description}
        </div>
      )}

      {data.pathHint && (
        <div
          style={{
            fontSize: 8,
            fontFamily: 'ui-monospace, SFMono-Regular, monospace',
            color: 'rgba(255,255,255,0.4)',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          {data.pathHint}
        </div>
      )}
    </NodeShell>
  )
}
