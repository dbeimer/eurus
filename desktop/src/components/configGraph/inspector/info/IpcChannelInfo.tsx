import type { ConfigGraphNode } from '../../../../types/configGraph'
import { Annotations, Field, ReadOnlyValue, StaticBadge } from '../primitives'

export function IpcChannelInfo({
  node,
}: {
  node: Extract<ConfigGraphNode, { kind: 'ipc-channel' }>
}) {
  const data = node.data
  return (
    <>
      <StaticBadge />
      <Field label="Canal">
        <ReadOnlyValue mono>{data.channel}</ReadOnlyValue>
      </Field>
      <Field label="Exposiciones en eurus">
        <div
          style={{
            display: 'flex',
            flexDirection: 'column',
            gap: 4,
            padding: 8,
            background: 'rgba(0,0,0,0.28)',
            border: '1px solid rgba(255,255,255,0.06)',
            borderRadius: 6,
          }}
        >
          {data.exposures.map((e) => (
            <div
              key={e.exposedAs + e.direction}
              style={{ fontSize: 10, display: 'flex', gap: 6, alignItems: 'center' }}
            >
              <span
                style={{
                  fontSize: 8,
                  fontWeight: 700,
                  padding: '1px 4px',
                  borderRadius: 3,
                  letterSpacing: '0.06em',
                  textTransform: 'uppercase',
                  color: '#c8a8ff',
                  background: 'rgba(167,113,247,0.1)',
                  border: '1px solid rgba(167,113,247,0.25)',
                  flexShrink: 0,
                }}
              >
                {e.direction}
              </span>
              <span
                style={{
                  fontFamily: 'ui-monospace, SFMono-Regular, monospace',
                  color: 'rgba(255,255,255,0.85)',
                }}
              >
                {e.exposedAs}
              </span>
            </div>
          ))}
        </div>
      </Field>
      <Field label="Handler en main">
        {data.hasMainHandler ? (
          <ReadOnlyValue mono>
            {data.handlerKind} · línea {data.handlerLine}
          </ReadOnlyValue>
        ) : (
          <div
            style={{
              fontSize: 10,
              color: 'rgba(255,180,100,0.85)',
              fontStyle: 'italic',
              padding: '6px 8px',
              background: 'rgba(255,180,100,0.06)',
              border: '1px solid rgba(255,180,100,0.2)',
              borderRadius: 6,
            }}
          >
            Sin handler detectado en el backend (src-tauri/src/app/ipc.rs)
          </div>
        )}
      </Field>
      <Annotations ann={data.annotations} />
    </>
  )
}
