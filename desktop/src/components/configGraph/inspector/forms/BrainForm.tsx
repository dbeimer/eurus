import { useEffect, useMemo, useState } from 'react'
import type { ConfigGraph, ConfigGraphNode } from '../../../../types/configGraph'
import { Field, TextField, inputStyle, type NodeInspectorProps } from '../primitives'

export function BrainForm({
  node,
  graph,
  onUpdate,
}: {
  node: Extract<ConfigGraphNode, { kind: 'brain' }>
  graph: ConfigGraph
  onUpdate: NodeInspectorProps['onUpdate']
}) {
  const data = node.data
  const apply = (patch: Record<string, unknown>) => onUpdate(node.id, 'brain', patch)

  // The exact model ids the agent accepts, from the voice session (or the default one when the
  // voice brain is not open).
  const [models, setModels] = useState<{ modelId: string; name: string }[]>([])
  useEffect(() => {
    let alive = true
    ;(async () => {
      for (const id of ['eurus-llm', undefined]) {
        const live = await window.eurus?.acpGetSessionOptions(id).catch(() => null)
        const list = live?.options?.models?.availableModels ?? []
        if (list.length) {
          if (alive) setModels(list)
          return
        }
      }
    })()
    return () => { alive = false }
  }, [])

  const profiles = useMemo(
    () =>
      graph.nodes
        .filter((n): n is Extract<ConfigGraphNode, { kind: 'acp-profile' }> => n.kind === 'acp-profile')
        .map((n) => n.data),
    [graph],
  )
  const mcpServers = useMemo(
    () =>
      graph.nodes
        .filter((n): n is Extract<ConfigGraphNode, { kind: 'mcp-server' }> => n.kind === 'mcp-server')
        .map((n) => n.data),
    [graph],
  )

  const toggleMcp = (serverId: string) => {
    const current = data.mcpServerIds || []
    const next = current.includes(serverId)
      ? current.filter((s) => s !== serverId)
      : [...current, serverId]
    apply({ mcpServerIds: next })
  }

  return (
    <>
      <Field label="ACP profile">
        <select
          value={data.acpProfileId || ''}
          onChange={(e) => apply({ acpProfileId: e.target.value || null })}
          style={{ ...inputStyle, cursor: 'pointer' }}
        >
          <option value="">— ninguno —</option>
          {profiles.map((p) => (
            <option key={p.profileId} value={p.profileId}>
              {p.name || p.profileId}
            </option>
          ))}
        </select>
      </Field>

      <Field label="Modelo">
        {models.length ? (
          <select
            value={data.modelId || ''}
            onChange={(e) => apply({ modelId: e.target.value || null })}
            style={{ ...inputStyle, cursor: 'pointer' }}
          >
            <option value="">— el del perfil —</option>
            {models.map((m) => (
              <option key={m.modelId} value={m.modelId}>
                {m.name} ({m.modelId})
              </option>
            ))}
            {data.modelId && !models.some((m) => m.modelId === data.modelId) && (
              <option value={data.modelId}>{data.modelId}</option>
            )}
          </select>
        ) : (
          <div style={{ ...inputStyle, opacity: 0.65 }}>
            Modelos disponibles al conectar una sesión ACP.
          </div>
        )}
      </Field>

      <Field label="cwd">
        <TextField
          value={data.cwd || ''}
          onCommit={(v) => apply({ cwd: v || null })}
          placeholder="/ruta/al/proyecto"
          mono
        />
      </Field>

      <Field label="MCP servers asignados">
        {mcpServers.length === 0 ? (
          <div style={{ fontSize: 10, color: 'rgba(255,255,255,0.4)', fontStyle: 'italic' }}>
            No hay MCP servers configurados.
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            {mcpServers.map((m) => (
              <label
                key={m.serverId}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                  fontSize: 11,
                  color: 'rgba(255,255,255,0.85)',
                  opacity: m.disabled ? 0.55 : 1,
                }}
              >
                <input
                  type="checkbox"
                  checked={data.mcpServerIds.includes(m.serverId)}
                  onChange={() => toggleMcp(m.serverId)}
                />
                <span style={{ fontFamily: 'ui-monospace, SFMono-Regular, monospace' }}>
                  {m.serverId}
                </span>
                {m.disabled && (
                  <span style={{ fontSize: 8, color: 'rgba(255,255,255,0.4)', fontStyle: 'italic' }}>
                    (deshabilitado)
                  </span>
                )}
              </label>
            ))}
          </div>
        )}
      </Field>
    </>
  )
}
