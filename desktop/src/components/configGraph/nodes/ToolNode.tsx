import { type NodeProps } from '@xyflow/react'
import { Wrench } from 'lucide-react'
import type { ToolNodeData } from '../../../types/configGraph'
import { NodeShell } from './NodeShell'

export function ToolNode({ data, selected }: NodeProps & { data: ToolNodeData }) {
  const params = data.params || []
  const requiredCount = params.filter((p) => p.required).length

  return (
    <NodeShell
      kind="tool"
      data={data}
      selected={selected}
      width={200}
      padding="8px 10px"
      borderRadius={8}
      palette={{
        bg: 'rgba(15,20,18,0.55)',
        borderRgb: 'rgba(180,220,200',
        borderAlpha: 0.22,
        selectedBorderAlpha: 0.55,
        borderStyle: 'dashed',
        blur: 18,
      }}
      footer={`MCP tool · ${data.serverId}`}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
        <Wrench size={11} strokeWidth={1.6} style={{ color: 'rgba(180,220,200,0.85)' }} />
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
          {data.toolName}
        </span>
        {params.length > 0 && (
          <span
            style={{
              fontSize: 8,
              fontWeight: 700,
              padding: '1px 5px',
              borderRadius: 3,
              letterSpacing: '0.06em',
              color: 'rgba(180,220,200,0.95)',
              background: 'rgba(180,220,200,0.1)',
              border: '1px solid rgba(180,220,200,0.25)',
              flexShrink: 0,
            }}
            title={`${params.length} parámetros (${requiredCount} obligatorios)`}
          >
            {requiredCount}/{params.length}
          </span>
        )}
      </div>

      {data.description && (
        <div
          style={{
            fontSize: 9,
            color: 'rgba(255,255,255,0.5)',
            lineHeight: 1.3,
            display: '-webkit-box',
            WebkitLineClamp: 2,
            WebkitBoxOrient: 'vertical',
            overflow: 'hidden',
          }}
        >
          {data.description}
        </div>
      )}

      {data.bridgeMethod && data.bridgePath && (
        <div
          style={{
            fontSize: 9,
            fontFamily: 'ui-monospace, SFMono-Regular, monospace',
            color: 'rgba(220,180,140,0.7)',
            display: 'flex',
            alignItems: 'center',
            gap: 4,
          }}
        >
          <span style={{ fontWeight: 700 }}>{data.bridgeMethod}</span>
          <span
            style={{
              flex: 1,
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
          >
            {data.bridgePath}
          </span>
        </div>
      )}
    </NodeShell>
  )
}
