import { useMemo } from 'react'
import type { ConfigGraph, ConfigGraphNode } from '../../../../types/configGraph'
import { Annotations, Field, Pill, ReadOnlyValue, StaticBadge } from '../primitives'

export function ComponentInfo({
  node,
  graph,
}: {
  node: Extract<ConfigGraphNode, { kind: 'component' }>
  graph: ConfigGraph
}) {
  const data = node.data
  const usedBy = useMemo(() => {
    const wins = graph.nodes
      .filter(
        (n): n is Extract<ConfigGraphNode, { kind: 'window' }> =>
          n.kind === 'window' && n.data.components.includes(data.componentName),
      )
      .map((n) => `window:${n.data.windowName}`)
    const comps = graph.nodes
      .filter(
        (n): n is Extract<ConfigGraphNode, { kind: 'component' }> =>
          n.kind === 'component' && n.data.components.includes(data.componentName),
      )
      .map((n) => `component:${n.data.componentName}`)
    return [...wins, ...comps]
  }, [graph, data.componentName])

  return (
    <>
      <StaticBadge />
      <Field label="Componente">
        <ReadOnlyValue mono>{data.componentName}</ReadOnlyValue>
      </Field>
      <Field label="Archivo">
        <ReadOnlyValue mono>{data.filePath}</ReadOnlyValue>
      </Field>
      {data.subPath && (
        <Field label="Subdirectorio">
          <ReadOnlyValue mono>{data.subPath}</ReadOnlyValue>
        </Field>
      )}
      <Field label={`Hooks (${data.hooks.length})`}>
        {data.hooks.length === 0 ? (
          <div style={{ fontSize: 10, color: 'rgba(255,255,255,0.4)', fontStyle: 'italic' }}>
            No usa hooks personalizados.
          </div>
        ) : (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {data.hooks.map((h) => (
              <Pill key={h} color="amber">{h}</Pill>
            ))}
          </div>
        )}
      </Field>
      <Field label={`Sub-componentes (${data.components.length})`}>
        {data.components.length === 0 ? (
          <div style={{ fontSize: 10, color: 'rgba(255,255,255,0.4)', fontStyle: 'italic' }}>
            Componente hoja.
          </div>
        ) : (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {data.components.map((c) => (
              <Pill key={c} color="green">{c}</Pill>
            ))}
          </div>
        )}
      </Field>
      {usedBy.length > 0 && (
        <Field label={`Usado por (${usedBy.length})`}>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {usedBy.map((u) => {
              const [kind, name] = u.split(':')
              return (
                <Pill key={u} color={kind === 'window' ? 'blue' : 'green'}>
                  {kind}:{name}
                </Pill>
              )
            })}
          </div>
        </Field>
      )}
      <Annotations ann={data.annotations} />
    </>
  )
}
