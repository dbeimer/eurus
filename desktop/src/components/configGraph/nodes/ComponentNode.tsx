import { type NodeProps } from '@xyflow/react'
import { Box } from 'lucide-react'
import type { ComponentNodeData } from '../../../types/configGraph'
import { NodeShell } from './NodeShell'

export function ComponentNode({ data, selected }: NodeProps & { data: ComponentNodeData }) {
  const hookCount = data.hooks.length
  const childCount = data.components.length
  const subPath = data.subPath || ''
  const group = data.annotations?.group

  return (
    <NodeShell
      kind="component"
      data={data}
      selected={selected}
      width={180}
      padding="8px 10px"
      borderRadius={8}
      palette={{
        bg: 'rgba(18,22,18,0.55)',
        borderRgb: 'rgba(160,220,160',
        borderAlpha: 0.22,
        selectedBorderAlpha: 0.55,
        borderStyle: 'dashed',
        blur: 18,
      }}
      footer={`Component${subPath ? ` · ${subPath}` : ''}${group ? ` · ${group}` : ''}`}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
        <Box size={11} strokeWidth={1.6} style={{ color: 'rgba(160,220,160,0.85)' }} />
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
          {data.componentName}
        </span>
      </div>

      <div style={{ fontSize: 9, color: 'rgba(255,255,255,0.55)', display: 'flex', gap: 8 }}>
        {hookCount > 0 && <span>{hookCount} hook{hookCount === 1 ? '' : 's'}</span>}
        {childCount > 0 && <span>{childCount} sub-comp</span>}
        {hookCount === 0 && childCount === 0 && <span style={{ fontStyle: 'italic' }}>presentacional</span>}
      </div>
    </NodeShell>
  )
}
