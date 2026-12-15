import { useMemo } from 'react'
import type { ConfigGraph, ConfigGraphNode } from '../../../../types/configGraph'
import { Annotations, Field, ReadOnlyValue, StaticBadge } from '../primitives'

export function ToolInfo({
  node,
  graph,
}: {
  node: Extract<ConfigGraphNode, { kind: 'tool' }>
  graph: ConfigGraph
}) {
  const data = node.data
  const params = data.params || []
  const endpoint = useMemo(() => {
    if (!data.bridgeMethod || !data.bridgePath) return null
    return graph.nodes.find(
      (n): n is Extract<ConfigGraphNode, { kind: 'bridge-endpoint' }> =>
        n.kind === 'bridge-endpoint' &&
        n.data.method === data.bridgeMethod &&
        n.data.path === data.bridgePath,
    )
  }, [graph, data.bridgeMethod, data.bridgePath])

  return (
    <>
      <StaticBadge />
      <Field label="Tool">
        <ReadOnlyValue mono>{data.toolName}</ReadOnlyValue>
      </Field>
      <Field label="Servidor">
        <ReadOnlyValue mono>{data.serverId}</ReadOnlyValue>
      </Field>
      {data.description && (
        <Field label="Descripción">
          <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.85)', lineHeight: 1.4 }}>
            {data.description}
          </div>
        </Field>
      )}

      <Field label={`Parámetros (${params.length})`}>
        {params.length === 0 ? (
          <div style={{ fontSize: 10, color: 'rgba(255,255,255,0.4)', fontStyle: 'italic' }}>
            Sin parámetros declarados.
          </div>
        ) : (
          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              gap: 6,
              padding: 8,
              background: 'rgba(0,0,0,0.28)',
              border: '1px solid rgba(255,255,255,0.06)',
              borderRadius: 6,
            }}
          >
            {params.map((p) => (
              <div key={p.name} style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <span
                    style={{
                      fontSize: 10,
                      fontFamily: 'ui-monospace, SFMono-Regular, monospace',
                      color: 'rgba(255,255,255,0.95)',
                      fontWeight: 700,
                    }}
                  >
                    {p.name}
                  </span>
                  <span
                    style={{
                      fontSize: 8,
                      padding: '1px 5px',
                      borderRadius: 3,
                      letterSpacing: '0.04em',
                      textTransform: 'uppercase',
                      color: 'rgba(180,220,200,0.95)',
                      background: 'rgba(180,220,200,0.1)',
                      border: '1px solid rgba(180,220,200,0.25)',
                      fontFamily: 'ui-monospace, SFMono-Regular, monospace',
                    }}
                  >
                    {p.type}
                  </span>
                  {p.required && (
                    <span
                      style={{
                        fontSize: 8,
                        padding: '1px 5px',
                        borderRadius: 3,
                        letterSpacing: '0.06em',
                        textTransform: 'uppercase',
                        fontWeight: 700,
                        color: '#ff7b7b',
                        background: 'rgba(255,123,123,0.08)',
                        border: '1px solid rgba(255,123,123,0.3)',
                      }}
                    >
                      req
                    </span>
                  )}
                </div>
                {p.description && (
                  <div
                    style={{
                      fontSize: 10,
                      color: 'rgba(255,255,255,0.6)',
                      lineHeight: 1.35,
                      paddingLeft: 2,
                    }}
                  >
                    {p.description}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </Field>

      {endpoint && (
        <Field label="Endpoint del bridge">
          <div
            style={{
              padding: 8,
              background: 'rgba(220,180,140,0.06)',
              border: '1px solid rgba(220,180,140,0.25)',
              borderRadius: 6,
              display: 'flex',
              flexDirection: 'column',
              gap: 4,
            }}
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 6,
                fontSize: 10,
                fontFamily: 'ui-monospace, SFMono-Regular, monospace',
              }}
            >
              <span style={{ fontWeight: 700, color: 'rgba(255,215,110,0.95)' }}>
                {endpoint.data.method}
              </span>
              <span style={{ color: 'rgba(255,255,255,0.92)' }}>{endpoint.data.path}</span>
            </div>
            {endpoint.data.depsCalls.length > 0 && (
              <div style={{ fontSize: 9, color: 'rgba(255,255,255,0.55)' }}>
                Invoca en main:{' '}
                {endpoint.data.depsCalls.map((d, i) => (
                  <span key={d}>
                    <code style={{ color: 'rgba(220,180,140,0.95)' }}>deps.{d}</code>
                    {i < endpoint.data.depsCalls.length - 1 && ', '}
                  </span>
                ))}
              </div>
            )}
          </div>
        </Field>
      )}

      <Annotations ann={data.annotations} />
    </>
  )
}
