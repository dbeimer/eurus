import { useState } from 'react'
import { Loader2, Wrench } from 'lucide-react'
import type { ConfigGraphNode } from '../../../../types/configGraph'
import {
  Field,
  MultilineField,
  TextField,
  linesToRecord,
  recordToLines,
  type NodeInspectorProps,
} from '../primitives'

export function McpServerForm({
  node,
  onUpdate,
}: {
  node: Extract<ConfigGraphNode, { kind: 'mcp-server' }>
  onUpdate: NodeInspectorProps['onUpdate']
}) {
  const data = node.data
  const apply = (patch: Record<string, unknown>) => onUpdate(node.id, 'mcp-server', patch)
  const isHttp = data.type === 'http'

  const [tools, setTools] = useState<Array<{ name: string; description?: string }> | null>(null)
  const [probing, setProbing] = useState(false)
  const [probeError, setProbeError] = useState<string | null>(null)

  const probe = async () => {
    setProbing(true)
    setProbeError(null)
    try {
      const config = isHttp
        ? { type: 'http', url: data.url, headers: data.headers }
        : { command: data.command, args: data.args, env: data.env }
      const result = await window.eurus!.mcpProbe(config as never)
      if (result.error) {
        setProbeError(result.error)
      } else {
        setTools(result.tools || [])
      }
    } catch (e) {
      setProbeError(e instanceof Error ? e.message : String(e))
    } finally {
      setProbing(false)
    }
  }

  return (
    <>
      <Field label="ID del servidor">
        <TextField
          value={data.serverId}
          onCommit={(v) => {
            if (v && v !== data.serverId) apply({ newServerId: v })
          }}
          mono
        />
      </Field>

      <Field label="Tipo">
        <div style={{ display: 'flex', gap: 6 }}>
          {(['stdio', 'http'] as const).map((t) => (
            <button
              key={t}
              onClick={() => apply({ type: t })}
              style={{
                flex: 1,
                padding: '6px 8px',
                background: data.type === t ? 'rgba(167,113,247,0.18)' : 'rgba(255,255,255,0.04)',
                border: `1px solid ${data.type === t ? 'rgba(167,113,247,0.5)' : 'rgba(255,255,255,0.1)'}`,
                borderRadius: 6,
                color: data.type === t ? '#c8a8ff' : 'rgba(255,255,255,0.7)',
                fontSize: 10,
                fontWeight: 600,
                letterSpacing: '0.06em',
                textTransform: 'uppercase',
                cursor: 'pointer',
              }}
            >
              {t}
            </button>
          ))}
        </div>
      </Field>

      {isHttp ? (
        <>
          <Field label="URL">
            <TextField value={data.url || ''} onCommit={(v) => apply({ url: v })} mono />
          </Field>
          <Field label="Headers (KEY=valor)">
            <MultilineField
              value={recordToLines(data.headers)}
              onCommit={(v) => apply({ headers: linesToRecord(v) })}
            />
          </Field>
        </>
      ) : (
        <>
          <Field label="Comando">
            <TextField value={data.command || ''} onCommit={(v) => apply({ command: v })} mono />
          </Field>
          <Field label="Args (uno por línea)">
            <MultilineField
              value={(data.args || []).join('\n')}
              onCommit={(v) =>
                apply({ args: v.split('\n').map((s) => s.trim()).filter(Boolean) })
              }
            />
          </Field>
          <Field label="Env (KEY=valor por línea)">
            <MultilineField
              value={recordToLines(data.env)}
              onCommit={(v) => apply({ env: linesToRecord(v) })}
            />
          </Field>
        </>
      )}

      <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 11 }}>
        <input
          type="checkbox"
          checked={!data.disabled}
          onChange={(e) => apply({ disabled: !e.target.checked })}
        />
        <span style={{ color: 'rgba(255,255,255,0.85)' }}>Habilitado</span>
      </label>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        <button
          onClick={probe}
          disabled={probing}
          style={{
            padding: '6px 10px',
            background: 'rgba(167,113,247,0.1)',
            border: '1px solid rgba(167,113,247,0.35)',
            borderRadius: 6,
            color: '#c8a8ff',
            fontSize: 11,
            fontWeight: 600,
            cursor: probing ? 'wait' : 'pointer',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            gap: 6,
          }}
        >
          {probing ? <Loader2 size={12} className="cg-spin" /> : <Wrench size={12} strokeWidth={1.6} />}
          Probar y listar tools
        </button>
        {probeError && (
          <div style={{ fontSize: 10, color: '#ff7b7b' }}>Error: {probeError}</div>
        )}
        {tools && tools.length > 0 && (
          <div
            style={{
              maxHeight: 160,
              overflow: 'auto',
              padding: 8,
              background: 'rgba(0,0,0,0.28)',
              border: '1px solid rgba(255,255,255,0.06)',
              borderRadius: 6,
              display: 'flex',
              flexDirection: 'column',
              gap: 4,
            }}
          >
            {tools.map((t) => (
              <div key={t.name} style={{ fontSize: 10, color: 'rgba(255,255,255,0.85)' }}>
                <span style={{ fontWeight: 700, color: '#c8a8ff' }}>{t.name}</span>
                {t.description && (
                  <span style={{ color: 'rgba(255,255,255,0.55)' }}> · {t.description}</span>
                )}
              </div>
            ))}
          </div>
        )}
        {tools && tools.length === 0 && !probeError && (
          <div style={{ fontSize: 10, color: 'rgba(255,255,255,0.5)' }}>
            El servidor respondió pero no expone tools.
          </div>
        )}
      </div>
    </>
  )
}
