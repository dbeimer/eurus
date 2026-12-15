import { type NodeProps } from '@xyflow/react'
import { Database } from 'lucide-react'
import type { StorageFileNodeData } from '../../../types/configGraph'
import { NodeShell } from './NodeShell'

export function StorageFileNode({ data, selected }: NodeProps & { data: StorageFileNodeData }) {
  return (
    <NodeShell
      kind="storage-file"
      data={data}
      selected={selected}
      width={180}
      padding="8px 10px"
      borderRadius={8}
      palette={{
        bg: 'rgba(15,18,22,0.55)',
        borderRgb: 'rgba(140,200,220',
        borderAlpha: 0.25,
        selectedBorderAlpha: 0.6,
        borderStyle: 'dashed',
        blur: 18,
      }}
      footer="Storage file"
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
        <Database size={11} strokeWidth={1.6} style={{ color: 'rgba(140,200,220,0.9)' }} />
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
          {data.label}
        </span>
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
    </NodeShell>
  )
}
