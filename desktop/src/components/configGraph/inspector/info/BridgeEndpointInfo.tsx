import { useMemo } from 'react'
import type { ConfigGraph, ConfigGraphNode } from '../../../../types/configGraph'
import { Annotations, Field, ReadOnlyValue, StaticBadge } from '../primitives'

export function BridgeEndpointInfo({
  node,
  graph,
}: {
  node: Extract<ConfigGraphNode, { kind: 'bridge-endpoint' }>
  graph: ConfigGraph
}) {
  const data = node.data
  const callers = useMemo(
    () =>
      graph.nodes
        .filter(
          (n): n is Extract<ConfigGraphNode, { kind: 'tool' }> =>
            n.kind === 'tool' &&
            n.data.bridgeMethod === data.method &&
            n.data.bridgePath === data.path,
        )
        .map((n) => n.data.toolName),
    [graph, data.method, data.path],
  )

  return (
    <>
      <StaticBadge />
      <Field label="Método">
        <ReadOnlyValue mono>{data.method}</ReadOnlyValue>
      </Field>
      <Field label="Ruta">
        <ReadOnlyValue mono>{data.path}</ReadOnlyValue>
      </Field>
      <Field label={`Invoca en main (${data.depsCalls.length})`}>
        {data.depsCalls.length === 0 ? (
          <div style={{ fontSize: 10, color: 'rgba(255,255,255,0.4)', fontStyle: 'italic' }}>
            (ninguno detectado)
          </div>
        ) : (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {data.depsCalls.map((d) => (
              <span
                key={d}
                style={{
                  fontSize: 10,
                  padding: '2px 6px',
                  background: 'rgba(220,180,140,0.08)',
                  border: '1px solid rgba(220,180,140,0.25)',
                  borderRadius: 4,
                  color: 'rgba(255,255,255,0.85)',
                  fontFamily: 'ui-monospace, SFMono-Regular, monospace',
                }}
              >
                deps.{d}
              </span>
            ))}
          </div>
        )}
      </Field>
      <Field label={`Tools que lo llaman (${callers.length})`}>
        {callers.length === 0 ? (
          <div style={{ fontSize: 10, color: 'rgba(255,255,255,0.4)', fontStyle: 'italic' }}>
            Ninguna tool de Eurus apunta a este endpoint.
          </div>
        ) : (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {callers.map((c) => (
              <span
                key={c}
                style={{
                  fontSize: 10,
                  padding: '2px 6px',
                  background: 'rgba(180,220,200,0.08)',
                  border: '1px solid rgba(180,220,200,0.22)',
                  borderRadius: 4,
                  color: 'rgba(255,255,255,0.85)',
                  fontFamily: 'ui-monospace, SFMono-Regular, monospace',
                }}
              >
                {c}
              </span>
            ))}
          </div>
        )}
      </Field>
      <Annotations ann={data.annotations} />
    </>
  )
}
