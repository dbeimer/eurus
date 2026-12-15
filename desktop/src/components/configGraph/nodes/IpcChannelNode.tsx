import { type NodeProps } from '@xyflow/react'
import { Radio, AlertCircle } from 'lucide-react'
import type { IpcChannelNodeData } from '../../../types/configGraph'
import { NodeShell } from './NodeShell'

const DIR_PALETTE: Record<string, { fg: string; bg: string; border: string }> = {
  invoke: { fg: '#ffd76e', bg: 'rgba(255,215,110,0.1)', border: 'rgba(255,215,110,0.25)' },
  send: { fg: '#a771f7', bg: 'rgba(167,113,247,0.1)', border: 'rgba(167,113,247,0.25)' },
  listen: { fg: '#7ee787', bg: 'rgba(126,231,135,0.1)', border: 'rgba(126,231,135,0.25)' },
}

export function IpcChannelNode({ data, selected }: NodeProps & { data: IpcChannelNodeData }) {
  const directions = Array.from(new Set(data.exposures.map((e) => e.direction)))
  const orphan = !data.hasMainHandler

  return (
    <NodeShell
      kind="ipc-channel"
      data={data}
      selected={selected}
      width={180}
      padding="8px 10px"
      borderRadius={8}
      palette={{
        bg: 'rgba(10,14,20,0.55)',
        borderRgb: 'rgba(140,180,220',
        borderAlpha: 0.22,
        selectedBorderAlpha: 0.55,
        borderStyle: 'dashed',
        blur: 18,
      }}
      footer="IPC channel · static"
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
        <Radio size={11} strokeWidth={1.6} style={{ color: 'rgba(140,180,220,0.85)' }} />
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
          {data.channel}
        </span>
        {orphan && (
          <AlertCircle
            size={10}
            strokeWidth={2}
            style={{ color: 'rgba(255,180,100,0.85)' }}
            aria-label="Sin handler en main"
          />
        )}
      </div>

      <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
        {directions.map((dir) => {
          const p = DIR_PALETTE[dir]
          return (
            <span
              key={dir}
              style={{
                fontSize: 8,
                fontWeight: 700,
                padding: '1px 4px',
                borderRadius: 3,
                letterSpacing: '0.06em',
                textTransform: 'uppercase',
                color: p.fg,
                background: p.bg,
                border: `1px solid ${p.border}`,
              }}
            >
              {dir}
            </span>
          )
        })}
      </div>
    </NodeShell>
  )
}
