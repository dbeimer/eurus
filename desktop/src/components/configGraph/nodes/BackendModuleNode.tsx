import { type NodeProps } from '@xyflow/react'
import { Server } from 'lucide-react'
import type { BackendModuleNodeData } from '../../../types/configGraph'
import { NodeShell } from './NodeShell'

export function BackendModuleNode({ data, selected }: NodeProps & { data: BackendModuleNodeData }) {
  return (
    <NodeShell
      kind="backend-module"
      data={data}
      selected={selected}
      width={200}
      padding="10px 12px"
      borderRadius={10}
      palette={{
        bg: 'rgba(20,15,12,0.62)',
        borderRgb: 'rgba(255,170,120',
        borderAlpha: 0.22,
        selectedBorderAlpha: 0.55,
      }}
      footer="Backend module"
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <Server size={12} strokeWidth={1.6} style={{ color: 'rgba(255,170,120,0.9)' }} />
        <span
          style={{ fontSize: 11, color: 'rgba(255,255,255,0.95)', fontWeight: 700, flex: 1 }}
          title={data.filePath}
        >
          {data.filePath.split('/').pop()}
        </span>
      </div>

      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, fontSize: 9 }}>
        {data.handlersCount > 0 && (
          <Badge fg="#ffd76e" bg="rgba(255,215,110,0.08)" border="rgba(255,215,110,0.25)">
            {data.handlersCount} handlers
          </Badge>
        )}
        {data.emitsCount > 0 && (
          <Badge fg="#7ee787" bg="rgba(126,231,135,0.08)" border="rgba(126,231,135,0.25)">
            {data.emitsCount} emits
          </Badge>
        )}
        {data.internalEvents.length > 0 && (
          <Badge
            fg="rgba(220,200,160,0.95)"
            bg="rgba(220,200,160,0.08)"
            border="rgba(220,200,160,0.25)"
            title={data.internalEvents.join('\n')}
          >
            {data.internalEvents.length} eventos
          </Badge>
        )}
      </div>
    </NodeShell>
  )
}

function Badge({
  children,
  fg,
  bg,
  border,
  title,
}: {
  children: React.ReactNode
  fg: string
  bg: string
  border: string
  title?: string
}) {
  return (
    <span
      title={title}
      style={{
        padding: '1px 5px',
        borderRadius: 3,
        color: fg,
        background: bg,
        border: `1px solid ${border}`,
        fontFamily: 'ui-monospace, SFMono-Regular, monospace',
      }}
    >
      {children}
    </span>
  )
}
