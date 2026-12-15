import { type NodeProps } from '@xyflow/react'
import { Cable } from 'lucide-react'
import type { HookNodeData } from '../../../types/configGraph'
import { NodeShell } from './NodeShell'

export function HookNode({ data, selected }: NodeProps & { data: HookNodeData }) {
  const apiCount = data.apiMethods.length
  const group = data.annotations?.group

  return (
    <NodeShell
      kind="hook"
      data={data}
      selected={selected}
      width={180}
      padding="8px 10px"
      borderRadius={8}
      palette={{
        bg: 'rgba(20,18,15,0.55)',
        borderRgb: 'rgba(220,200,160',
        borderAlpha: 0.22,
        selectedBorderAlpha: 0.55,
        borderStyle: 'dashed',
        blur: 18,
      }}
      footer={`Hook${group ? ` · ${group}` : ''}`}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
        <Cable size={11} strokeWidth={1.6} style={{ color: 'rgba(220,200,160,0.85)' }} />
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
          {data.hookName}
        </span>
      </div>

      <div style={{ fontSize: 9, color: 'rgba(255,255,255,0.55)' }}>
        {apiCount > 0 ? `${apiCount} canal${apiCount === 1 ? '' : 'es'} IPC` : 'sin IPC'}
      </div>
    </NodeShell>
  )
}
