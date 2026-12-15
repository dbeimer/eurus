import type { ConfigGraphNode } from '../../../../types/configGraph'
import { Annotations, Field, Pill, ReadOnlyValue, StaticBadge } from '../primitives'

export function WindowInfo({
  node,
}: {
  node: Extract<ConfigGraphNode, { kind: 'window' }>
}) {
  const data = node.data
  return (
    <>
      <StaticBadge />
      <Field label="Ventana">
        <ReadOnlyValue mono>{data.windowName}</ReadOnlyValue>
      </Field>
      <Field label="Archivo">
        <ReadOnlyValue mono>{data.filePath}</ReadOnlyValue>
      </Field>
      <Field label={`Hooks utilizados (${data.hooks.length})`}>
        {data.hooks.length === 0 ? (
          <div style={{ fontSize: 10, color: 'rgba(255,255,255,0.4)', fontStyle: 'italic' }}>
            Esta ventana no importa hooks.
          </div>
        ) : (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {data.hooks.map((h) => (
              <Pill key={h} color="amber">{h}</Pill>
            ))}
          </div>
        )}
      </Field>
      {data.components.length > 0 && (
        <Field label={`Componentes (${data.components.length})`}>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {data.components.map((c) => (
              <Pill key={c} color="green">{c}</Pill>
            ))}
          </div>
        </Field>
      )}
      <Annotations ann={data.annotations} />
    </>
  )
}
