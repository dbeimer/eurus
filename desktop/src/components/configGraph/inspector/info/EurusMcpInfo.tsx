import type { ConfigGraphNode } from '../../../../types/configGraph'

export function EurusMcpInfo({
  node,
}: {
  node: Extract<ConfigGraphNode, { kind: 'eurus-mcp' }>
}) {
  const tools = node.data.tools || []
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.85)' }}>
        Servidor MCP integrado. Siempre se carga junto al agente del cerebro y
        expone tools de UI (mostrar imágenes, diffs, ventanas, sesiones).
      </div>
      <div style={{ fontSize: 9, color: 'rgba(180,220,255,0.7)' }}>
        {tools.length} tool{tools.length === 1 ? '' : 's'} expuestas
      </div>
      {tools.length > 0 && (
        <div
          style={{
            maxHeight: 240,
            overflow: 'auto',
            display: 'flex',
            flexDirection: 'column',
            gap: 4,
            padding: 8,
            background: 'rgba(0,0,0,0.28)',
            border: '1px solid rgba(255,255,255,0.06)',
            borderRadius: 6,
          }}
        >
          {tools.map((t) => (
            <div key={t.name} style={{ fontSize: 10, color: 'rgba(255,255,255,0.85)' }}>
              <div
                style={{
                  fontFamily: 'ui-monospace, SFMono-Regular, monospace',
                  fontWeight: 700,
                  color: 'rgba(180,220,255,0.95)',
                }}
              >
                {t.name}
              </div>
              {t.description && (
                <div style={{ color: 'rgba(255,255,255,0.55)', marginTop: 2 }}>{t.description}</div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
