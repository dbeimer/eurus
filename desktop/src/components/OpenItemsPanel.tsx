import { useCallback, useEffect, useState } from 'react'
import { X, Square, Folder, FileText, ChevronRight } from 'lucide-react'
import type { PanelInfo, PanelState } from '../types/api'
import type { ContentWindowType, ContentWindowState, ContentSource } from '../types/content'

interface ContentWindowSummary {
  id: string
  type: ContentWindowType
  title: string
  state: ContentWindowState
  source: ContentSource
  path?: string
  sourceLabel?: string
  createdAt: number
}

// Attention order for the drawer and how each state is shown.
const STATE_ORDER: PanelState[] = ['needs_permission', 'error', 'working', 'starting', 'idle']
const STATE_LABEL: Record<PanelState, { text: string; color: string } | null> = {
  needs_permission: { text: 'espera permiso', color: 'var(--color-accent)' },
  error: { text: 'error', color: 'var(--color-danger)' },
  working: { text: 'trabajando', color: 'var(--color-orange)' },
  starting: { text: 'arrancando', color: 'var(--color-fg-muted)' },
  idle: { text: 'detenida', color: 'var(--color-fg-muted)' },
}

/**
 * Drawer that lists active ACP panels and content windows so the user can
 * close them individually (or stop a running ACP task) without invoking the
 * voice assistant. Mirrors the surface exposed by the voice-side tools
 * (`stop_agent`, `close_panel`, `close_content`, `close_panel_content`).
 */
export default function OpenItemsPanel({ onClose }: { onClose?: () => void }) {
  const [panels, setPanels] = useState<PanelInfo[]>([])
  const [contents, setContents] = useState<ContentWindowSummary[]>([])

  const refresh = useCallback(async () => {
    const [p, c] = await Promise.all([
      window.eurus?.listPanels?.(true) ?? Promise.resolve([]),
      window.eurus?.listContentWindows?.() ?? Promise.resolve({ windows: [], activeContentWindowId: null }),
    ])
    // Stable sort keeps the main-process order within each state.
    setPanels([...(p ?? [])].sort((a, b) => STATE_ORDER.indexOf(a.state) - STATE_ORDER.indexOf(b.state)))
    setContents(((c as any)?.windows ?? []) as ContentWindowSummary[])
  }, [])

  useEffect(() => {
    refresh()
    const off1 = window.eurus?.onActivePanelChanged?.(() => refresh())
    const off2 = window.eurus?.onContentOpened?.(() => refresh())
    const off3 = window.eurus?.onContentClosed?.(() => refresh())
    const off4 = window.eurus?.onPanelsChanged?.(() => refresh())
    return () => { off1?.(); off2?.(); off3?.(); off4?.() }
  }, [refresh])

  const empty = panels.length === 0 && contents.length === 0

  return (
    <>
      <style>{`
        @keyframes oi-in { from { opacity: 0; transform: translateY(-4px); } to { opacity: 1; transform: translateY(0); } }
        .oi-section-title {
          font-size: 10px;
          letter-spacing: 0.08em;
          text-transform: uppercase;
          color: var(--color-fg-faint);
          padding: 0 2px 4px;
          font-weight: 600;
        }
        .oi-row {
          display: flex; align-items: center; gap: 8px;
          padding: 6px 8px;
          border-radius: 8px;
          font-size: 12px;
          color: var(--color-fg);
          background: rgba(255,255,255,0.03);
          border: 1px solid var(--color-edge-soft);
        }
        .oi-row:hover { background: rgba(255,255,255,0.06); }
        .oi-row .oi-label {
          flex: 1; min-width: 0;
          overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
        }
        .oi-meta { font-size: 10px; color: var(--color-fg-placeholder); font-family: ui-monospace, monospace; }
        .oi-btn {
          background: transparent; border: 1px solid transparent; cursor: pointer;
          padding: 3px; border-radius: 6px; color: var(--color-fg-muted);
          display: inline-flex; align-items: center;
        }
        .oi-btn:hover { background: rgba(255,255,255,0.08); color: var(--color-fg); }
        .oi-btn-danger:hover { color: var(--color-danger); }
        .oi-empty {
          font-size: 11px; color: var(--color-fg-faint);
          padding: 8px; text-align: center;
        }
        .oi-busy-dot {
          width: 6px; height: 6px; border-radius: 50%;
          background: var(--color-orange);
          box-shadow: 0 0 6px var(--color-orange);
        }
      `}</style>
      <div
        style={{
          padding: '10px 14px 12px',
          borderTop: '1px solid var(--color-edge-soft)',
          display: 'flex', flexDirection: 'column', gap: 10,
          animation: 'oi-in 160ms ease-out',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <span style={{ fontSize: 11, color: 'var(--color-fg-secondary, var(--color-fg))', fontWeight: 600 }}>
            Elementos abiertos
          </span>
          {onClose && (
            <button className="oi-btn" onClick={onClose} title="Cerrar">
              <ChevronRight size={12} strokeWidth={1.5} />
            </button>
          )}
        </div>

        {empty && <div className="oi-empty">Nada abierto.</div>}

        {panels.length > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <div className="oi-section-title">Sesiones ({panels.length})</div>
            {panels.map((p) => (
              <div key={p.session} className="oi-row">
                <Folder size={12} strokeWidth={1.5} style={{ color: p.isActive ? 'var(--color-accent)' : 'var(--color-fg-icon)' }} />
                <div className="oi-label">
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <span>{p.title || p.profileName || 'sesión'}</span>
                    {p.state === 'working' && <span className="oi-busy-dot" title="Tarea en curso" />}
                    {STATE_LABEL[p.state] && (
                      <span className="oi-meta" style={{ color: STATE_LABEL[p.state]!.color }}>{STATE_LABEL[p.state]!.text}</span>
                    )}
                    {p.plan && <span className="oi-meta" title="Avance del plan">plan {p.plan.done}/{p.plan.total}</span>}
                  </div>
                  {p.cwd && <div className="oi-meta" title={p.cwd}>{p.cwd}</div>}
                </div>
                <button
                  className="oi-btn"
                  title="Mostrar panel"
                  onClick={() => window.eurus?.panelShow?.(p.session)}
                >
                  <ChevronRight size={11} strokeWidth={1.5} />
                </button>
                {p.busy && (
                  <button
                    className="oi-btn"
                    title="Detener tarea"
                    onClick={() => window.eurus?.acpCancelSession?.(p.session)}
                  >
                    <Square size={11} strokeWidth={1.5} />
                  </button>
                )}
                <button
                  className="oi-btn oi-btn-danger"
                  title="Cerrar contenidos del panel"
                  onClick={async () => {
                    await window.eurus?.closeContentBySource?.(p.session)
                    refresh()
                  }}
                >
                  <FileText size={11} strokeWidth={1.5} />
                </button>
                <button
                  className="oi-btn oi-btn-danger"
                  title="Cerrar sesión"
                  onClick={() => {
                    window.eurus?.closePanel?.(p.session)
                    setTimeout(refresh, 100)
                  }}
                >
                  <X size={12} strokeWidth={1.5} />
                </button>
              </div>
            ))}
          </div>
        )}

        {contents.length > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <div className="oi-section-title">Contenido ({contents.length})</div>
            {contents.map((c) => (
              <div key={c.id} className="oi-row">
                <FileText size={12} strokeWidth={1.5} style={{ color: 'var(--color-fg-icon)' }} />
                <div className="oi-label">
                  <div>{c.title || c.type}</div>
                  {c.path && <div className="oi-meta" title={c.path}>{c.path}</div>}
                </div>
                <span className="oi-meta">{c.type}</span>
                <button
                  className="oi-btn"
                  title="Mostrar"
                  onClick={() => window.eurus?.contentResume?.(c.id)}
                >
                  <ChevronRight size={11} strokeWidth={1.5} />
                </button>
                <button
                  className="oi-btn oi-btn-danger"
                  title="Cerrar"
                  onClick={() => {
                    window.eurus?.contentClose?.(c.id)
                    setTimeout(refresh, 100)
                  }}
                >
                  <X size={12} strokeWidth={1.5} />
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </>
  )
}
