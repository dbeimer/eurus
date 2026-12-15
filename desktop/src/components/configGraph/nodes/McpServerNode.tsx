import { type NodeProps } from '@xyflow/react'
import { Plug, Globe, Terminal, EyeOff } from 'lucide-react'
import type { McpServerNodeData } from '../../../types/configGraph'
import { NodeShell } from './NodeShell'

export function McpServerNode({ data, selected }: NodeProps & { data: McpServerNodeData }) {
  const isHttp = data.type === 'http'
  const TypeIcon = isHttp ? Globe : Terminal
  const subline = isHttp
    ? data.url || ''
    : [data.command, ...(data.args || []).slice(0, 1)].filter(Boolean).join(' ')

  return (
    <NodeShell
      kind="mcp-server"
      data={data}
      selected={selected}
      width={200}
      padding="10px 12px"
      borderRadius={10}
      palette={{
        bg: 'rgba(15,12,8,0.55)',
        borderRgb: 'rgba(167,113,247',
        borderAlpha: 0.22,
        selectedBorderAlpha: 0.55,
      }}
      footer={`MCP server · ${data.type}`}
    >
      <div style={{ opacity: data.disabled ? 0.55 : 1, display: 'flex', flexDirection: 'column', gap: 6 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <Plug size={12} strokeWidth={1.6} style={{ color: 'rgba(167,113,247,0.85)' }} />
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
            {data.serverId}
          </span>
          {data.disabled && (
            <span
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 2,
                fontSize: 8,
                fontWeight: 700,
                color: 'rgba(255,255,255,0.55)',
                background: 'rgba(255,255,255,0.06)',
                border: '1px solid rgba(255,255,255,0.12)',
                padding: '1px 5px',
                borderRadius: 4,
                letterSpacing: '0.06em',
                textTransform: 'uppercase',
              }}
            >
              <EyeOff size={8} strokeWidth={2.2} />
              off
            </span>
          )}
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          <TypeIcon size={9} strokeWidth={1.6} style={{ color: 'rgba(255,255,255,0.45)', flexShrink: 0 }} />
          <span
            style={{
              fontSize: 9,
              fontFamily: 'ui-monospace, SFMono-Regular, monospace',
              color: 'rgba(255,255,255,0.55)',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
          >
            {subline || <span style={{ fontStyle: 'italic', color: 'rgba(255,255,255,0.3)' }}>sin destino</span>}
          </span>
        </div>
      </div>
    </NodeShell>
  )
}
