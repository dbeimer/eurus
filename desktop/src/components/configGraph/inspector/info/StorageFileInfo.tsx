import type { ConfigGraphNode } from '../../../../types/configGraph'
import { Annotations, Field, ReadOnlyValue, StaticBadge } from '../primitives'

export function StorageFileInfo({
  node,
}: {
  node: Extract<ConfigGraphNode, { kind: 'storage-file' }>
}) {
  const data = node.data
  return (
    <>
      <StaticBadge />
      <Field label="Archivo">
        <ReadOnlyValue mono>{data.label}</ReadOnlyValue>
      </Field>
      {data.pathHint && (
        <Field label="Ruta">
          <ReadOnlyValue mono>{data.pathHint}</ReadOnlyValue>
        </Field>
      )}
      {data.description && (
        <Field label="Propósito">
          <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.85)', lineHeight: 1.4 }}>
            {data.description}
          </div>
        </Field>
      )}
      <Annotations ann={data.annotations} />
    </>
  )
}
