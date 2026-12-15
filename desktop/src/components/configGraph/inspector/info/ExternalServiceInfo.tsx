import type { ConfigGraphNode } from '../../../../types/configGraph'
import { Annotations, Field, Pill, ReadOnlyValue, StaticBadge } from '../primitives'

export function ExternalServiceInfo({
  node,
}: {
  node: Extract<ConfigGraphNode, { kind: 'external-service' }>
}) {
  const data = node.data
  return (
    <>
      <StaticBadge />
      <Field label="Servicio">
        <ReadOnlyValue>{data.serviceName}</ReadOnlyValue>
      </Field>
      <Field label="Tipo">
        <ReadOnlyValue mono>{data.serviceKind}</ReadOnlyValue>
      </Field>
      {data.description && (
        <Field label="Descripción">
          <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.85)', lineHeight: 1.4 }}>
            {data.description}
          </div>
        </Field>
      )}
      {data.pathHint && (
        <Field label="Ubicación">
          <ReadOnlyValue mono>{data.pathHint}</ReadOnlyValue>
        </Field>
      )}
      {data.files && data.files.length > 0 && (
        <Field label={`Archivos (${data.files.length})`}>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {data.files.map((f) => (
              <Pill key={f} color="amber">{f}</Pill>
            ))}
          </div>
        </Field>
      )}
      <Annotations ann={data.annotations} />
    </>
  )
}
