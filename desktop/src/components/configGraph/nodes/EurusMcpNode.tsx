import { type NodeProps } from '@xyflow/react'
import { Sparkles } from 'lucide-react'
import type { EurusMcpNodeData } from '../../../types/configGraph'
import { NodeShell } from './NodeShell'

export function EurusMcpNode({ data, selected }: NodeProps & { data: EurusMcpNodeData }) {
  const toolCount = data.tools?.length

  return (
    <NodeShell
      kind="eurus-mcp"
      data={data}
      selected={selected}
      width={200}
      padding="10px 12px"
      borderRadius={10}
      palette={{
        bg: 'rgba(15,12,8,0.55)',
        borderRgb: 'rgba(180,220,255',
        borderAlpha: 0.22,
        selectedBorderAlpha: 0.55,
        borderStyle: 'dashed',
      }}
      footer="always-on · static"
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <Sparkles size={12} strokeWidth={1.6} style={{ color: 'rgba(180,220,255,0.85)' }} />
        <span style={{ fontSize: 11, color: 'rgba(255,255,255,0.92)', fontWeight: 600, flex: 1 }}>
          Eurus MCP
        </span>
      </div>

      <div style={{ fontSize: 9, color: 'rgba(255,255,255,0.55)' }}>
        {toolCount != null ? `${toolCount} tools UI` : 'tools UI (built-in)'}
      </div>
    </NodeShell>
  )
}
