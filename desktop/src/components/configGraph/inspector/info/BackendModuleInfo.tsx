import { useMemo } from 'react'
import type { ConfigGraph, ConfigGraphNode } from '../../../../types/configGraph'
import { Annotations, Field, Pill, ReadOnlyValue, StaticBadge } from '../primitives'

export function BackendModuleInfo({
  node,
  graph,
}: {
  node: Extract<ConfigGraphNode, { kind: 'backend-module' }>
  graph: ConfigGraph
}) {
  const data = node.data
  const requiredBy = useMemo(
    () =>
      graph.nodes
        .filter(
          (n): n is Extract<ConfigGraphNode, { kind: 'backend-module' }> =>
            n.kind === 'backend-module' &&
            (n.data.requires || []).some((r) => r.replace(/\.js$/, '') === data.moduleName),
        )
        .map((n) => n.data.moduleName),
    [graph, data.moduleName],
  )

  return (
    <>
      <StaticBadge />
      <Field label="Módulo">
        <ReadOnlyValue mono>{data.filePath.split('/').pop()}</ReadOnlyValue>
      </Field>
      <Field label="Archivo">
        <ReadOnlyValue mono>{data.filePath}</ReadOnlyValue>
      </Field>
      <Field label="Resumen">
        <div
          style={{
            display: 'flex',
            flexDirection: 'column',
            gap: 4,
            padding: 8,
            background: 'rgba(0,0,0,0.28)',
            border: '1px solid rgba(255,255,255,0.06)',
            borderRadius: 6,
            fontSize: 11,
            color: 'rgba(255,255,255,0.85)',
          }}
        >
          <div>{data.handlersCount} handlers IPC registrados</div>
          <div>{data.emitsCount} canales emitidos</div>
          <div>{data.exports.length} símbolos exportados</div>
          {data.internalEvents.length > 0 && (
            <div>{data.internalEvents.length} EventEmitter internos</div>
          )}
        </div>
      </Field>
      {data.internalEvents.length > 0 && (
        <Field label="Eventos internos">
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {data.internalEvents.map((e) => (
              <Pill key={e} color="amber">{e}</Pill>
            ))}
          </div>
        </Field>
      )}
      {data.requires.length > 0 && (
        <Field label={`Requiere (${data.requires.length})`}>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {data.requires.map((r) => (
              <Pill key={r} color="orange">{r}</Pill>
            ))}
          </div>
        </Field>
      )}
      {requiredBy.length > 0 && (
        <Field label={`Requerido por (${requiredBy.length})`}>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {requiredBy.map((r) => (
              <Pill key={r} color="orange">{r}</Pill>
            ))}
          </div>
        </Field>
      )}
      {data.exports.length > 0 && (
        <Field label={`Exporta (${data.exports.length})`}>
          <div
            style={{
              maxHeight: 140,
              overflow: 'auto',
              display: 'flex',
              flexWrap: 'wrap',
              gap: 4,
              padding: 6,
              background: 'rgba(0,0,0,0.22)',
              border: '1px solid rgba(255,255,255,0.06)',
              borderRadius: 6,
            }}
          >
            {data.exports.map((e) => (
              <Pill key={e} color="purple">{e}</Pill>
            ))}
          </div>
        </Field>
      )}
      <Annotations ann={data.annotations} />
    </>
  )
}
