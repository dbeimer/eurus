import { type NodeProps } from '@xyflow/react'
import { AppWindow } from 'lucide-react'
import type { WindowNodeData } from '../../../types/configGraph'
import { NodeShell } from './NodeShell'

export function WindowNode({ data, selected }: NodeProps & { data: WindowNodeData }) {
  const hookCount = data.hooks.length
  const group = data.annotations?.group

  return (
    <NodeShell
      kind="window"
      data={data}
      selected={selected}
      width={200}
      padding="10px 12px"
      borderRadius={10}
      palette={{
        bg: 'rgba(15,18,22,0.6)',
        borderRgb: 'rgba(180,200,220',
        borderAlpha: 0.22,
        selectedBorderAlpha: 0.5,
      }}
      footer={`Window${group ? ` · ${group}` : ''}`}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <AppWindow size={12} strokeWidth={1.6} style={{ color: 'rgba(180,200,220,0.9)' }} />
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
          {data.windowName}
        </span>
      </div>

      <div style={{ fontSize: 9, color: 'rgba(255,255,255,0.55)' }}>
        {hookCount > 0 ? `usa ${hookCount} hook${hookCount === 1 ? '' : 's'}` : 'sin hooks'}
      </div>
    </NodeShell>
  )
}
