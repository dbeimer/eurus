import { useMemo } from 'react'
import type { ConfigGraph, ConfigGraphNode } from '../../../../types/configGraph'
import { Annotations, Field, Pill, ReadOnlyValue, StaticBadge } from '../primitives'

export function HookInfo({
  node,
  graph,
}: {
  node: Extract<ConfigGraphNode, { kind: 'hook' }>
  graph: ConfigGraph
}) {
  const data = node.data
  const usedBy = useMemo(
    () =>
      graph.nodes
        .filter(
          (n): n is Extract<ConfigGraphNode, { kind: 'window' }> =>
            n.kind === 'window' && n.data.hooks.includes(data.hookName),
        )
        .map((n) => n.data.windowName),
    [graph, data.hookName],
  )
  return (
    <>
      <StaticBadge />
      <Field label="Hook">
        <ReadOnlyValue mono>{data.hookName}</ReadOnlyValue>
      </Field>
      <Field label="Archivo">
        <ReadOnlyValue mono>{data.filePath}</ReadOnlyValue>
      </Field>
      <Field label={`Métodos eurus (${data.apiMethods.length})`}>
        {data.apiMethods.length === 0 ? (
          <div style={{ fontSize: 10, color: 'rgba(255,255,255,0.4)', fontStyle: 'italic' }}>
            Este hook no usa eurus directamente.
          </div>
        ) : (
          <div
            style={{
              display: 'flex',
              flexWrap: 'wrap',
              gap: 4,
              maxHeight: 160,
              overflow: 'auto',
              padding: 6,
              background: 'rgba(0,0,0,0.28)',
              border: '1px solid rgba(255,255,255,0.06)',
              borderRadius: 6,
            }}
          >
            {data.apiMethods.map((m) => (
              <Pill key={m} color="amber">{m}</Pill>
            ))}
          </div>
        )}
      </Field>
      {usedBy.length > 0 && (
        <Field label={`Usado por (${usedBy.length})`}>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {usedBy.map((w) => (
              <Pill key={w} color="blue">{w}</Pill>
            ))}
          </div>
        </Field>
      )}
      <Annotations ann={data.annotations} />
    </>
  )
}
