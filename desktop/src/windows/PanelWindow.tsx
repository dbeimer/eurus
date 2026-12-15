import React, { useState, useRef, useEffect } from 'react'
import { X, Square, History, Paperclip, GitBranch, Eraser, SquareTerminal, MoreHorizontal, LayoutGrid, MessageSquare, SendHorizontal, Minus } from 'lucide-react'
import CodeReviewPanel from '../components/CodeReviewPanel'
import AgentEditCard from '../components/AgentEditCard'
import { useAgentEditQueue } from '../hooks/useAgentEditQueue'
import type { AcpCommand, PanelData } from '../types/api'
import type { Attachment, PlanEntry } from '../types/acp'
import { fileToAttachment } from '../utils/files'
import { useFileDrop } from '../hooks/useFileDrop'
import AttachmentTray from '../components/AttachmentTray'
import { useNativeDrag } from '../hooks/useNativeDrag'
import { useAcp } from '../hooks/useAcp'
import { usePanelApi, usePanelBoxed } from '../hooks/usePanelApi'
import { useTheme } from '../hooks/useTheme'
import { visibleSlice } from '../lib/turnWindow'
import { useTurnWindow } from '../hooks/useTurnWindow'
import MessageBubble from '../components/MessageBubble'
import PinButton from '../components/PinButton'
import { useAgentColor } from '../lib/agentColor'
import { EuCard, EuHeader } from '../components/EuWindow'

function formatSessionDate(iso: string): string {
  try {
    const d = new Date(iso)
    const now = new Date()
    const diffMs = now.getTime() - d.getTime()
    const diffMin = Math.floor(diffMs / 60000)
    if (diffMin < 1) return 'ahora'
    if (diffMin < 60) return `hace ${diffMin}m`
    const diffH = Math.floor(diffMin / 60)
    if (diffH < 24) return `hace ${diffH}h`
    const diffD = Math.floor(diffH / 24)
    if (diffD < 7) return `hace ${diffD}d`
    return d.toLocaleDateString()
  } catch {
    return iso
  }
}

const menuRowStyle: React.CSSProperties = {
  display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '8px',
  padding: '4px 8px', fontSize: '11px', color: 'var(--color-fg-secondary)',
}
const menuSelectStyle: React.CSSProperties = {
  fontSize: '10px', color: 'var(--color-fg-muted)', background: 'var(--color-surface-alt)',
  border: '1px solid var(--color-edge-soft)', borderRadius: '4px', padding: '2px 6px',
  outline: 'none', cursor: 'pointer', maxWidth: '110px',
}
const menuItemStyle = (active: boolean, disabled = false): React.CSSProperties => ({
  display: 'flex', alignItems: 'center', gap: '8px', padding: '5px 8px', borderRadius: '6px',
  fontSize: '11px', textAlign: 'left', background: 'transparent', border: 'none',
  color: active ? 'var(--color-accent)' : 'var(--color-fg-secondary)',
  cursor: disabled ? 'not-allowed' : 'pointer', opacity: disabled ? 0.4 : 1,
})

interface PanelWindowProps {
  panelId: string
}

const PanelWindow: React.FC<PanelWindowProps> = ({ panelId }) => {
  useTheme()
  const [panel, setPanel] = useState<PanelData | null>(null)

  // Fetch panel data to get initial message
  useEffect(() => {
    window.eurus?.getPanelData(panelId).then((data) => {
      if (data) setPanel(data)
    })
  }, [panelId])

  if (!panel) return null

  return <PanelContent panel={panel} panelId={panelId} />
}

// `onWorking`: the multi-agent window's box reports when the agent starts and stops a turn.
// `hideTitle`: the box sits under its project's tab, which already names it.
// `onMinimize`: the box goes to its tab's dock (it stays mounted and keeps working).
// `onGrab`: in a box the title bar moves the box (swap places), not the window.
// `onTitle`: the conversation's title as the agent names it (the box's dock shows it).
export const PanelContent: React.FC<{ panel: PanelData; panelId: string; onWorking?: (working: boolean) => void; hideTitle?: boolean; onMinimize?: () => void; onGrab?: (e: React.PointerEvent) => void; onTitle?: (title: string | null) => void }> = ({ panel, panelId, onWorking, hideTitle, onMinimize, onGrab, onTitle }) => {
  const eurus = usePanelApi()
  const boxed = usePanelBoxed()
  const [historyOpen, setHistoryOpen] = useState(false)
  const [reviewOpen, setReviewOpen] = useState(false)
  const agentEdits = useAgentEditQueue()
  const cardRef = useRef<HTMLDivElement>(null)
  const bottomRef = useRef<HTMLDivElement>(null)
  const [composerOpen, setComposerOpen] = useState(false)
  const [draft, setDraft] = useState('')
  const menuRef = useRef<HTMLDetailsElement>(null)
  const closeMenu = () => menuRef.current?.removeAttribute('open')
  const messagesScrollRef = useRef<HTMLDivElement>(null)
  const dragHandlers = useNativeDrag()

  const isChat = panel.isChat ?? false
  const acp = useAcp(
    isChat ? panel.initialMessage : undefined,
    panel.turnId,
    panel.cwd,
    panel.editorContext,
    panel.attachments,
  )

  // Finder drops and the picker give paths; pasted screenshots come as files.
  const attachPaths = (paths?: string[]) => { eurus.filesAttach(paths).then((a) => { if (a.length) acp.addAttachments(a) }).catch(() => {}) }
  const dragging = useFileDrop(cardRef, attachPaths)
  const pasteFiles = async (files: FileList) => {
    const items = (await Promise.all(Array.from(files).map(fileToAttachment))).filter((a): a is Attachment => a !== null)
    if (items.length) acp.addAttachments(items)
  }

  useEffect(() => { onWorking?.(acp.sending) }, [acp.sending])
  useEffect(() => { onTitle?.(acp.title) }, [acp.title])
  const color = useAgentColor()(acp.agentName)

  const { shown, showMore, hasMore } = useTurnWindow(acp.messages.length, messagesScrollRef)

  // Auto-scroll on new messages
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [acp.messages])

  // Non-ACP panel (legacy static content)
  if (!isChat) {
    return (
      <EuCard>
        <EuHeader title={panel.title ?? ''} />
        <div className="eu-well eu-fill">
          <div ref={messagesScrollRef} style={{ padding: '8px 12px', color: 'var(--color-fg-2)', fontSize: '14px', lineHeight: 1.6, whiteSpace: 'pre-wrap', overflow: 'auto' }}>
            {panel.content}
          </div>
        </div>
      </EuCard>
    )
  }

  // ACP Chat panel
  return (
    <EuCard ref={cardRef}>
      {/* Title bar: status dot · agent / project · model · mode · usage … ••• | pin · close */}
      <div className={`eu-header ${boxed ? '' : 'eu-lights'}`}>
        {/* The agent's color names it (claude orange, codex blue…); its name only on hover then. */}
        <span
          className="eu-dot"
          data-state={acp.connected ? 'idle' : 'disconnected'}
          title={`${acp.agentName}${acp.connected ? '' : ' · desconectado'}`}
          style={{ marginLeft: boxed ? 12 : 0, flexShrink: 0, ...(color ? { background: color, opacity: acp.connected ? 1 : 0.35 } : {}) }}
        />
        {/* Left: the project (its path on hover). Right, apart: the agent and its model. */}
        {!hideTitle && (
          <span className="eu-title" title={acp.cwd ?? undefined} style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0 }}>
            {acp.cwd ? (acp.cwd.split('/').filter(Boolean).pop() ?? acp.cwd) : ''}
          </span>
        )}
        {/* The conversation's title (the agent names it after the first prompt), inside the grab
            area so it moves the box or window like the empty space around it. */}
        <div
          {...(onGrab ? { onPointerDown: onGrab } : dragHandlers)}
          title={[acp.title, onGrab && 'Arrastra sobre otro panel para cambiarlos de sitio'].filter(Boolean).join(' · ') || undefined}
          style={{ flex: 1, alignSelf: 'stretch', cursor: 'grab', minWidth: 16, display: 'flex', alignItems: 'center', overflow: 'hidden' }}
        >
          {acp.title && (
            <span className={hideTitle ? 'eu-title' : 'eu-subtitle'} style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0, pointerEvents: 'none' }}>
              {acp.title}
            </span>
          )}
        </div>
        {!color && <span className="eu-subtitle" style={{ flexShrink: 0 }}>{acp.agentName}</span>}
        {acp.availableModels.length > 0 && (
          <select className="eu-select" value={acp.currentModelId ?? ''} onChange={(e) => acp.setModel(e.target.value)}>
            {acp.availableModels.map((m) => (
              <option key={m.modelId} value={m.modelId}>{m.name}</option>
            ))}
          </select>
        )}

        <div className="eu-menu">
          {/* Secondary controls: voice covers them and they don't report state,
              so they live behind one menu instead of crowding the header. */}
          <details ref={menuRef} style={{ position: 'relative' }}>
            <summary className="eu-ghost" title="Más opciones" style={{ listStyle: 'none', cursor: 'pointer' }}>
              <MoreHorizontal size={15} strokeWidth={1.5} />
            </summary>
            <div className="eu-pop">
              {acp.agentOption && acp.agentOption.available.length > 1 && (
                <label style={menuRowStyle}>
                  Agente
                  <select
                    value={acp.agentOption.current ?? ''}
                    onChange={(e) => acp.setAgentOption(e.target.value)}
                    style={menuSelectStyle}
                  >
                    {acp.agentOption.available.map((o) => (
                      <option key={o.id} value={o.id}>{o.name}</option>
                    ))}
                  </select>
                </label>
              )}
              {acp.mode && acp.mode.available.length > 0 && (
                <label style={menuRowStyle}>
                  Modo
                  <select
                    value={acp.mode.current ?? ''}
                    onChange={(e) => acp.setMode(e.target.value)}
                    style={menuSelectStyle}
                  >
                    {acp.mode.available.map((o) => (
                      <option key={o.id} value={o.id}>{o.name}</option>
                    ))}
                  </select>
                </label>
              )}
              {acp.effort && acp.effort.available.length > 0 && (
                <label style={menuRowStyle}>
                  Esfuerzo
                  <select
                    value={acp.effort.current ?? ''}
                    onChange={(e) => acp.setEffort(e.target.value)}
                    style={menuSelectStyle}
                  >
                    {acp.effort.available.map((o) => (
                      <option key={o.id} value={o.id}>{o.name}</option>
                    ))}
                  </select>
                </label>
              )}
              {acp.capabilities?.listSessions && (
                <button
                  onClick={() => {
                    const opening = !historyOpen
                    setHistoryOpen(opening)
                    if (opening) acp.listAgentSessions()
                    closeMenu()
                  }}
                  style={menuItemStyle(historyOpen)}
                >
                  <History size={13} strokeWidth={1.5} /> Historial de sesiones
                </button>
              )}
              <button
                onClick={() => { setReviewOpen((v) => !v); closeMenu() }}
                disabled={!acp.cwd}
                style={menuItemStyle(reviewOpen, !acp.cwd)}
              >
                <GitBranch size={13} strokeWidth={1.5} /> {reviewOpen ? 'Cerrar Code Review' : 'Code Review'}
              </button>
              <button
                onClick={() => { window.eurus?.terminalShow(`session:${panelId}`); closeMenu() }}
                style={menuItemStyle(false)}
              >
                <SquareTerminal size={13} strokeWidth={1.5} /> Terminal de la sesión
              </button>
              <button
                onClick={async () => {
                  closeMenu()
                  if (acp.messages.length === 0) return
                  if (!(await confirm('¿Limpiar la conversación de este panel?'))) return
                  await acp.resetSession()
                }}
                disabled={acp.messages.length === 0}
                style={menuItemStyle(false, acp.messages.length === 0)}
              >
                <Eraser size={13} strokeWidth={1.5} /> Limpiar conversación
              </button>
            </div>
          </details>
        </div>
        <div className="eu-sep" />
        {!boxed && panel.isChat && !panel.isDefaultAssistant && (
          <button className="eu-ghost" onClick={() => void eurus.sessionsViewSet('agents')} title="Juntar en Agentes">
            <LayoutGrid size={15} strokeWidth={1.5} />
          </button>
        )}
        {!boxed && <PinButton className="eu-ghost" size={15} />}
        {onMinimize && (
          <button className="eu-ghost" onClick={onMinimize} title="Minimizar">
            <Minus size={15} strokeWidth={1.5} />
          </button>
        )}
        {boxed && ( // a box inside `agents` has no native lights of its own
          <button className="eu-ghost eu-winctl" onClick={() => eurus.windowClose()} title="Cerrar">
            <X size={15} strokeWidth={1.5} />
          </button>
        )}
      </div>

      {/* Content row (the well): chat on the left, optional Code Review side panel on the right. */}
      <div className="eu-well eu-bare eu-fill" style={{ flexDirection: 'row' }}>
      <div style={{ flex: 1, position: 'relative', overflow: 'hidden', minWidth: 0 }}>
        {/* Session history overlay */}
        {historyOpen && (
          <div style={{
            position: 'absolute',
            top: 0,
            left: 0,
            right: 0,
            zIndex: 10,
            padding: '8px 12px',
            maxHeight: '260px',
            overflowY: 'auto',
            scrollbarWidth: 'thin',
            background: 'var(--eu-glass), var(--color-surface)',
            borderBottom: '1px solid var(--color-edge-faint)',
            boxShadow: '0 4px 12px rgba(0,0,0,0.15)',
          }}>
            <div style={{ fontSize: '10px', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.05em', color: 'var(--color-fg-muted)', marginBottom: '6px' }}>
              Sesiones anteriores
            </div>
            {acp.agentSessions.length === 0 && (
              <div style={{ fontSize: '11px', color: 'var(--color-fg-faint)', padding: '8px 0' }}>
                No hay sesiones guardadas
              </div>
            )}
            <div style={{ display: 'flex', flexDirection: 'column', gap: '2px' }}>
              {acp.agentSessions.map((s) => (
                <div
                  key={s.sessionId}
                  onClick={() => {
                    if (acp.capabilities?.loadSession) {
                      acp.loadSession(s.sessionId)
                      setHistoryOpen(false)
                    }
                  }}
                  style={{
                    display: 'flex',
                    flexDirection: 'column',
                    gap: '2px',
                    padding: '6px 8px',
                    borderRadius: '6px',
                    cursor: acp.capabilities?.loadSession ? 'pointer' : 'default',
                    opacity: acp.capabilities?.loadSession ? 1 : 0.5,
                    background: 'transparent',
                    transition: 'background 0.1s',
                  }}
                  onMouseEnter={(e) => { if (acp.capabilities?.loadSession) (e.currentTarget as HTMLElement).style.background = 'var(--color-surface-hover)' }}
                  onMouseLeave={(e) => { (e.currentTarget as HTMLElement).style.background = 'transparent' }}
                >
                  <span style={{ fontSize: '12px', color: 'var(--color-fg-secondary)', fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {s.title || s.sessionId}
                  </span>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                    <span style={{ fontSize: '10px', color: 'var(--color-fg-muted)' }}>
                      {s.cwd?.split('/').pop() || s.cwd}
                    </span>
                    {s.updatedAt && (
                      <span style={{ fontSize: '10px', color: 'var(--color-fg-faint)' }}>
                        {formatSessionDate(s.updatedAt)}
                      </span>
                    )}
                  </div>
                </div>
              ))}
            </div>
            {!acp.capabilities?.loadSession && acp.agentSessions.length > 0 && (
              <div style={{ fontSize: '10px', color: 'var(--color-fg-faint)', padding: '4px 0', fontStyle: 'italic' }}>
                El agente no soporta cargar sesiones
              </div>
            )}
          </div>
        )}

        {/* Agent edit card — floats above the chat at the bottom while the
            agent's writeTextFile awaits Accept/Reject. Mirrors Warp's
            inline CodeDiffView in the conversation. */}
        {agentEdits.current && (
          <AgentEditOverlay
            current={agentEdits.current}
            pending={agentEdits.pending}
            onAccept={() => agentEdits.respond(agentEdits.current!.requestId, true)}
            onReject={() => agentEdits.respond(agentEdits.current!.requestId, false)}
          />
        )}

        {/* Messages area */}
        <div
          ref={messagesScrollRef}
          style={{
            height: '100%',
            overflowY: 'auto',
            padding: '16px',
            display: 'flex',
            flexDirection: 'column',
            gap: '16px',
            scrollbarWidth: 'thin',
            userSelect: 'text',
          }}
        >
        {acp.plan && acp.plan.length > 0 && <PlanBlock entries={acp.plan} />}

        {acp.messages.length === 0 && !acp.connecting && (
          <div style={{ textAlign: 'center', color: 'var(--color-fg-faint)', marginTop: '60px', fontSize: '12px' }}>
            {acp.released ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8, alignItems: 'center' }}>
                <span>Sesión desconectada · el historial se recupera al reconectar</span>
                <span style={{ display: 'flex', gap: 8 }}>
                  <button className="eu-ghost" onClick={() => acp.reconnect()}>Reconectar</button>
                  <button className="eu-ghost" onClick={() => eurus.windowClose()}>Cerrar</button>
                </span>
              </div>
            ) : acp.connected ? 'Envia un mensaje para comenzar.' : 'Conectando...'}
          </div>
        )}

        {acp.connecting && acp.messages.length === 0 && (
          <div style={{ textAlign: 'center', color: 'var(--color-fg-muted)', marginTop: '60px', fontSize: '12px' }}>
            Conectando al agente...
          </div>
        )}

        {acp.loadingSession && (
          <div style={{ textAlign: 'center', color: 'var(--color-fg-muted)', marginTop: '60px', fontSize: '12px' }}>
            Cargando sesión...
          </div>
        )}

        {hasMore && (
          <button onClick={showMore} style={{ alignSelf: 'center', background: 'transparent', border: '1px solid var(--color-edge-secondary)', color: 'var(--color-fg-muted)', fontSize: '11px', padding: '2px 10px', borderRadius: '4px', cursor: 'pointer' }}>
            Mostrar anteriores
          </button>
        )}

        {visibleSlice(acp.messages, shown).map((msg) => (
          <MessageBubble key={msg.id} message={msg} agentName={acp.agentName} panelId={panelId} />
        ))}

        {acp.isAgentTyping && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
            <div style={{ fontSize: '10px', fontWeight: 700, letterSpacing: '0.06em', textTransform: 'uppercase', color: 'var(--color-green)' }}>
              {acp.agentName}
            </div>
            <span style={{ display: 'inline-flex', gap: '4px', alignItems: 'center', padding: '4px 0' }}>
              <span className="thinking-dot" />
              <span className="thinking-dot" />
              <span className="thinking-dot" />
            </span>
          </div>
        )}

        <div ref={bottomRef} />
        </div>
      </div>
      {/* Right column: Code Review side panel. Renders only when
          opened; sits next to the chat instead of covering it. */}
      {reviewOpen && (
        <div style={{
          flex: '0 0 55%',
          minWidth: 0,
          borderLeft: '1px solid var(--color-edge-faint)',
          overflow: 'hidden',
          display: 'flex',
          flexDirection: 'column',
        }}>
          <CodeReviewPanel
            cwd={acp.cwd ?? null}
            onSendChunkToAgent={(text) => {
              // Send as a regular user message so the chunk lands in
              // the chat history as context. The user types the
              // follow-up instruction in the next turn. Auto-close
              // the Code Review so they can see the chat update.
              acp.sendMessage(text).catch(() => {})
              setReviewOpen(false)
            }}
          />
        </div>
      )}
      </div>

      {/* The only way to write straight to the agent: Eurus is not involved, the reply stays here. */}
      {composerOpen && (
        <PanelComposer
          value={draft}
          onChange={setDraft}
          commands={acp.availableCommands}
          disabled={!acp.connected || acp.sending}
          onClose={() => setComposerOpen(false)}
          onPasteFiles={pasteFiles}
          onSend={(text) => {
            const { images, blocks } = acp.takeAttachments()
            acp.sendMessage(text, images.length ? images : undefined, blocks.length ? blocks : undefined).catch(() => {})
          }}
        />
      )}

      <AttachmentTray items={acp.attachments} onRemove={acp.removeAttachment} onClear={acp.clearAttachments} />

      {/* Bottom bar, one row: composer toggle and attach on the left; context used
          and, while the agent works, Detener on the right. */}
      <div style={{ flexShrink: 0, display: 'flex', alignItems: 'center', gap: 6, padding: '6px 12px', minHeight: 40, overflowX: 'auto', scrollbarWidth: 'thin' }}>
        <button
          onClick={() => setComposerOpen((o) => !o)}
          title={composerOpen ? 'Ocultar la caja de texto' : 'Escribir directamente al agente'}
          aria-expanded={composerOpen}
          style={{
            background: 'transparent',
            border: 'none',
            color: composerOpen ? 'var(--color-accent)' : 'var(--color-fg-muted)',
            cursor: 'pointer',
            padding: '4px',
            display: 'flex',
            flexShrink: 0,
          }}
        >
          <MessageSquare size={16} strokeWidth={1.5} />
        </button>
        {!acp.sending && (
          <button
            onClick={() => attachPaths()}
            title="Adjuntar archivos (o arrástralos aquí)"
            style={{
              background: 'transparent',
              border: 'none',
              color: acp.attachments.length ? 'var(--color-accent)' : 'var(--color-fg-muted)',
              cursor: 'pointer',
              padding: '4px',
              display: 'flex',
              flexShrink: 0,
            }}
          >
            <Paperclip size={16} strokeWidth={1.5} />
          </button>
        )}
        <div style={{ flex: 1 }} />
        {acp.usage && acp.usage.size > 0 && (
          <span
            title={`${acp.usage.used.toLocaleString()} / ${acp.usage.size.toLocaleString()} tokens${
              acp.usage.cost ? ` · ${acp.usage.cost.amount.toFixed(2)} ${acp.usage.cost.currency}` : ''
            }`}
            style={{ fontSize: 11, color: 'var(--color-fg-tertiary)' }}
          >
            {Math.round((acp.usage.used / acp.usage.size) * 100)} %
          </span>
        )}
        {acp.sending && (
          <button
            onClick={acp.cancel}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '6px',
              padding: '6px 16px',
              background: 'var(--color-danger-bg)',
              border: '1px solid var(--color-danger-border)',
              borderRadius: '6px',
              color: 'var(--color-danger-text)',
              fontSize: '11px',
              fontWeight: 600,
              cursor: 'pointer',
            }}
          >
            <Square size={10} strokeWidth={0} fill="currentColor" />
            Detener
          </button>
        )}
      </div>

      {/* Drag overlay */}
      {dragging && (
        <div style={{
          position: 'absolute',
          inset: 0,
          zIndex: 50,
          background: 'var(--color-accent-bg)',
          border: '2px dashed var(--color-accent-border-strong)',
          borderRadius: 12,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          pointerEvents: 'none',
        }}>
          <span style={{ fontSize: '13px', fontWeight: 600, color: 'var(--color-accent)' }}>
            Soltar archivos aquí
          </span>
        </div>
      )}

      {/* Permission prompts now render in the dedicated ConfirmationWindow. */}

    </EuCard>
  )
}

// Collapsible box under the chat: Enter sends, Shift+Enter breaks the line, Esc hides it.
// The text stays while the agent works; sending waits for its turn to end.
// A "/" at the start lists the agent's commands above the box: arrows move, Tab/Enter/click
// complete, Esc hides the list (a second Esc hides the box).
const PanelComposer: React.FC<{
  value: string
  onChange: (value: string) => void
  disabled: boolean
  commands: AcpCommand[]
  onSend: (text: string) => void
  onPasteFiles: (files: FileList) => void
  onClose: () => void
}> = ({ value, onChange: setValue, disabled, commands, onSend, onPasteFiles, onClose }) => {
  const ref = useRef<HTMLTextAreaElement>(null)
  const listRef = useRef<HTMLDivElement>(null)
  const [sel, setSel] = useState(0)
  const [dismissed, setDismissed] = useState<string | null>(null)
  useEffect(() => {
    const el = ref.current
    el?.focus()
    el?.setSelectionRange(el.value.length, el.value.length)
  }, [])
  const query = /^\/(\S*)$/.exec(value)?.[1].toLowerCase()
  const matches = query === undefined || value === dismissed ? [] : commands
    .filter((c) => c.name.toLowerCase().includes(query))
    .sort((a, b) => Number(b.name.toLowerCase().startsWith(query)) - Number(a.name.toLowerCase().startsWith(query)))
  const active = Math.min(sel, matches.length - 1)
  useEffect(() => { setSel(0) }, [query])
  useEffect(() => {
    (listRef.current?.children[active] as HTMLElement | undefined)?.scrollIntoView({ block: 'nearest' })
  }, [active])
  const complete = (cmd: AcpCommand) => {
    setValue(`/${cmd.name} `)
    ref.current?.focus()
  }
  const send = () => {
    if (disabled || !value.trim()) return
    onSend(value.trim())
    setValue('')
  }
  return (
    <div style={{ flexShrink: 0, position: 'relative', display: 'flex', alignItems: 'flex-end', gap: 6, padding: '6px 12px 0' }}>
      {matches.length > 0 && (
        <div
          ref={listRef}
          role="listbox"
          aria-label="Comandos del agente"
          style={{
            position: 'absolute',
            bottom: '100%',
            left: 12,
            right: 12,
            zIndex: 20,
            maxHeight: 220,
            overflowY: 'auto',
            scrollbarWidth: 'thin',
            padding: 4,
            borderRadius: 8,
            background: 'var(--eu-glass), var(--color-surface)',
            border: '1px solid var(--color-edge-faint)',
            boxShadow: '0 -4px 12px rgba(0,0,0,0.15)',
          }}
        >
          {matches.map((cmd, i) => (
            <div
              key={cmd.name}
              role="option"
              aria-selected={i === active}
              onMouseEnter={() => setSel(i)}
              onMouseDown={(e) => { e.preventDefault(); complete(cmd) }}
              style={{
                padding: '5px 8px',
                borderRadius: 6,
                cursor: 'pointer',
                background: i === active ? 'var(--color-surface-hover)' : 'transparent',
              }}
            >
              <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--color-accent)', fontFamily: 'monospace' }}>
                /{cmd.name}
              </span>
              {cmd.hint && (
                <span style={{ marginLeft: 6, fontSize: 11, color: 'var(--color-fg-muted)', fontFamily: 'monospace' }}>{cmd.hint}</span>
              )}
              {cmd.description && (
                <div style={{ fontSize: 11, color: 'var(--color-fg-secondary)', lineHeight: 1.35, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {cmd.description}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
      <textarea
        ref={ref}
        value={value}
        rows={2}
        placeholder={commands.length ? 'Escribe al agente… (/ para comandos)' : 'Escribe al agente…'}
        aria-label="Mensaje directo al agente"
        onChange={(e) => setValue(e.target.value)}
        onPaste={(e) => { if (e.clipboardData.files.length) { e.preventDefault(); onPasteFiles(e.clipboardData.files) } }}
        onKeyDown={(e) => {
          if (matches.length > 0 && !e.nativeEvent.isComposing) {
            const n = matches.length
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
              e.preventDefault()
              setSel((active + (e.key === 'ArrowDown' ? 1 : n - 1)) % n)
              return
            }
            if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey)) {
              e.preventDefault()
              complete(matches[active])
              return
            }
            if (e.key === 'Escape') {
              e.preventDefault()
              setDismissed(value)
              return
            }
          }
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault()
            send()
          } else if (e.key === 'Escape') {
            e.preventDefault()
            onClose()
          }
        }}
        style={{
          flex: 1,
          resize: 'none',
          maxHeight: 160,
          fontSize: 13,
          lineHeight: 1.4,
          padding: '6px 8px',
          borderRadius: 6,
          border: '1px solid var(--color-edge-soft)',
          background: 'transparent',
          color: 'var(--color-fg)',
          outline: 'none',
          fontFamily: 'inherit',
        }}
      />
      <button
        onClick={send}
        disabled={disabled || !value.trim()}
        title={disabled ? 'El agente está ocupado o desconectado' : 'Enviar (Enter)'}
        style={{
          background: 'transparent',
          border: 'none',
          color: disabled || !value.trim() ? 'var(--color-fg-tertiary)' : 'var(--color-accent)',
          cursor: disabled || !value.trim() ? 'default' : 'pointer',
          padding: '6px 4px',
          display: 'flex',
          flexShrink: 0,
        }}
      >
        <SendHorizontal size={16} strokeWidth={1.5} />
      </button>
    </div>
  )
}

// Floats the AgentEditCard at the bottom of the chat area and binds
// Enter/Esc shortcuts while a card is visible. Keyboard scope lives in a
// dedicated component so the listener mounts/unmounts with the card.
const AgentEditOverlay: React.FC<{
  current: import('../types/api').AgentEditRequest
  pending: number
  onAccept: () => void
  onReject: () => void
}> = ({ current, pending, onAccept, onReject }) => {
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null
      // Don't hijack typing in inputs / Monaco / contenteditable.
      const tag = target?.tagName?.toLowerCase()
      if (tag === 'input' || tag === 'textarea' || target?.isContentEditable) return
      if (e.key === 'Enter') { e.preventDefault(); onAccept() }
      else if (e.key === 'Escape') { e.preventDefault(); onReject() }
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [onAccept, onReject])

  return (
    <div style={{
      position: 'absolute',
      left: 0,
      right: 0,
      bottom: 0,
      zIndex: 7,
      pointerEvents: 'auto',
    }}>
      <AgentEditCard
        request={current}
        pending={pending}
        onAccept={onAccept}
        onReject={onReject}
      />
    </div>
  )
}

export default PanelWindow

// Latest agent plan, pinned (sticky) at the top of the transcript. Collapsed by default.
function PlanBlock({ entries }: { entries: PlanEntry[] }) {
  const done = entries.filter((e) => e.status === 'completed').length
  const current = entries.find((e) => e.status === 'in_progress')
  const icon = { completed: '✓', in_progress: '●', pending: '○' } as const
  return (
    <details
      style={{
        position: 'sticky',
        top: '-16px',
        zIndex: 2,
        margin: '-16px -16px 0',
        padding: '6px 16px',
        background: 'var(--color-surface-alt)',
        borderBottom: '1px solid var(--color-edge-soft)',
        fontSize: '11px',
        color: 'var(--color-fg-secondary)',
      }}
    >
      <summary style={{ cursor: 'pointer', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
        Plan {done}/{entries.length}
        {current && <span style={{ color: 'var(--color-fg-muted)' }}> · {current.content}</span>}
      </summary>
      <ul style={{ listStyle: 'none', margin: '6px 0 0', padding: 0, display: 'flex', flexDirection: 'column', gap: '3px' }}>
        {entries.map((e, i) => (
          <li
            key={i}
            style={{
              color: e.status === 'completed' ? 'var(--color-fg-faint)' : 'var(--color-fg-secondary)',
              fontWeight: e.status === 'in_progress' ? 600 : 400,
            }}
          >
            {icon[e.status] ?? '○'} {e.content}
          </li>
        ))}
      </ul>
    </details>
  )
}
