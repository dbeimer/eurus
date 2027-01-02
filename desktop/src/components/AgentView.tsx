import { useEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from 'react'
import { createPortal } from 'react-dom'
import { Mic, Plus, X } from 'lucide-react'
import { createApi } from '../api'
import { useAcp } from '../hooks/useAcp'
import { isWork } from '../hooks/useAgents'
import { useAgentEditQueue } from '../hooks/useAgentEditQueue'
import { PanelApiProvider, usePanelApi } from '../hooks/usePanelApi'
import { useTurnWindow } from '../hooks/useTurnWindow'
import { useStickToBottom } from '../hooks/useStickToBottom'
import { visibleSlice } from '../lib/turnWindow'
import type { Attachment } from '../types/acp'
import type { PanelInfo } from '../types/api'
import { fileToAttachment } from '../utils/files'
import { AgentEditOverlay, DraftComposer, PlanBlock } from '../windows/PanelWindow'
import { getDraft, setDraft } from '../lib/drafts'
import AttachmentTray from './AttachmentTray'
import CodeReviewPanel from './CodeReviewPanel'
import { AgentInfo } from './InfoBar'
import MessageBubble, { CardAnswers, cardAnswers, MediaOwners, mediaOwners } from './MessageBubble'
import OpenQuestions from './OpenQuestions'

interface AgentViewProps {
  agent: PanelInfo
  /** Writing by voice: Eurus transcribes into the draft, the agent only gets it when sent. */
  dictation: { on: boolean; available: boolean; interim: string; controls: ReactNode; start: () => void; finish: () => void; cancel: () => void }
  /** Files dropped on the window go to whoever is in view. */
  attachRef: RefObject<((paths?: string[]) => void) | null>
  onBack: () => void
  /** The right bar, when open: this session's details go there. */
  infoSlot: HTMLElement | null
  /** The call with Eurus, floating over the text box (the sidebar is hidden). */
  call: ReactNode
}

/** A code agent's session in the main window, looking like Eurus' conversation. It is one more
 *  viewer of the session (its own API, `view-<id>`): its panel, if open, stays as it is. */
export default function AgentView(props: AgentViewProps) {
  const [{ api, connect }] = useState(() => createApi(`view-${props.agent.session}`))
  const [ready, setReady] = useState(false)
  useEffect(() => { connect(); setReady(true) }, [connect])
  return <PanelApiProvider value={{ api, boxed: true }}>{ready && <Conversation {...props} />}</PanelApiProvider>
}

function Conversation({ agent, dictation, attachRef, onBack, infoSlot, call }: AgentViewProps) {
  const info = !!infoSlot
  const api = usePanelApi()
  const acp = useAcp()
  const edits = useAgentEditQueue()
  const [reviewing, setReviewing] = useState(false)
  const scrollRef = useRef<HTMLDivElement>(null)
  const { shown, showMore, hasMore } = useTurnWindow(acp.messages.length, scrollRef)
  const visible = useMemo(() => visibleSlice(acp.messages, shown), [acp.messages, shown])
  const owners = useMemo(() => mediaOwners(visible), [visible])
  const answers = useMemo(() => cardAnswers(visible), [visible])
  // A turn started elsewhere (Eurus, the iPhone) only shows in the session's own state.
  const busy = agent.busy || acp.sending
  // A routine's that runs: once it ends it is one more.
  const watching = !isWork(agent)

  const onScroll = useStickToBottom(scrollRef, acp.messages, busy)
  // The pill's room comes at the end of the thread: who was reading the end stays there.
  const floating = !!call
  useEffect(() => {
    const el = scrollRef.current
    if (el && floating && el.scrollHeight - el.scrollTop - el.clientHeight < 80) el.scrollTop = el.scrollHeight
  }, [floating])

  const attach = (paths?: string[]) => { if (!watching) api.filesAttach(paths).then((a) => { if (a.length) acp.addAttachments(a) }).catch(() => {}) }
  useEffect(() => {
    attachRef.current = attach
    return () => { attachRef.current = null }
  })
  const pasteFiles = async (files: FileList) => {
    if (watching) return
    const items = (await Promise.all(Array.from(files).map(fileToAttachment))).filter((a): a is Attachment => a !== null)
    if (items.length) acp.addAttachments(items)
  }

  return (
    <div className="eu-body">
    <div className="eu-col">
      <div className="eu-talk" data-call={floating || undefined}>
        {!info && !!acp.plan?.length && <div className="eu-agent-plan"><PlanBlock entries={acp.plan} /></div>}
        {acp.messages.length === 0 && !busy ? (
          <p className="eu-pane-empty">{acp.loadingSession ? 'Cargando la sesión…' : acp.connected ? 'Esta sesión aún no tiene mensajes.' : 'Abriendo la sesión…'}</p>
        ) : (
          <div ref={scrollRef} onScroll={onScroll} className="eu-thread">
            {hasMore && <button className="eu-side-resume" style={{ alignSelf: 'center', margin: 0, flexShrink: 0 }} onClick={showMore}>Mostrar anteriores</button>}
            <CardAnswers.Provider value={answers}>
            <MediaOwners.Provider value={owners}>
{visible.map((msg) => (
              <MessageBubble key={msg.id} message={msg} agentName={acp.agentName} panelId={agent.session} quiet raw />
            ))}
</MediaOwners.Provider>
            </CardAnswers.Provider>
            {busy && (
              <span className="eu-thinking" role="status" aria-label="Trabajando" style={{ alignItems: 'center', flexShrink: 0 }}>
                <span className="thinking-dot" />
                <span className="thinking-dot" />
                <span className="thinking-dot" />
              </span>
            )}
          </div>
        )}
        {reviewing && (
          <div className="eu-talk-review">
            <button className="eu-ghost" onClick={() => setReviewing(false)} title="Volver a la conversación"><X size={15} strokeWidth={1.5} /></button>
            <CodeReviewPanel cwd={acp.cwd ?? null}
              onSendChunkToAgent={busy ? undefined : (text) => { acp.sendMessage(text).catch(() => {}); setReviewing(false) }} />
          </div>
        )}
        {edits.current && (
          <div className="eu-talk-edit">
            <AgentEditOverlay current={edits.current} pending={edits.pending}
              onAccept={() => edits.respond(edits.current!.requestId, true)}
              onReject={() => edits.respond(edits.current!.requestId, false)} />
          </div>
        )}
        {call}
      </div>
      <OpenQuestions session={agent.session} />
      <div className="eu-dock">
          {/* Clicking the window doesn't activate Eurus: without the keyboard, ask for it. */}
          <div className="eu-well eu-pill eu-agent-box" onPointerDown={() => { if (!document.hasFocus()) window.eurus?.inputExpand() }}>
            <AttachmentTray items={acp.attachments} onRemove={acp.removeAttachment} onClear={acp.clearAttachments} />
            <div className="eu-pill-row" data-dictating={dictation.on}>
              {!dictation.on && !watching && <button className="eu-ghost" onClick={() => attach()} title="Adjuntar archivos (o arrástralos aquí)"><Plus size={18} strokeWidth={1.5} /></button>}
              <div className="eu-text">
                <DraftComposer draftKey={agent.session} commands={acp.availableCommands} disabled={!acp.connected || busy}
                  placeholder={`Escribe a ${agent.profileName || 'la sesión'}…`} rows={1} onStop={busy && !dictation.on ? acp.cancel : undefined}
                  onClose={() => { if (dictation.on) dictation.cancel(); else if (!getDraft(agent.session)) onBack() }} onPasteFiles={pasteFiles} onAttachPaths={attach} attached={acp.attachments} cwd={agent.cwd} self={agent.session}
                  onDetachPath={(path) => { const i = acp.attachments.findIndex((a) => a.path === path); if (i >= 0) acp.removeAttachment(i) }}
                  onSend={(text) => {
                    if (dictation.on) dictation.finish()
                    const { images, blocks } = acp.takeAttachments()
                    acp.sendMessage(text, images.length ? images : undefined, blocks.length ? blocks : undefined).catch(() => {})
                  }}>
                  {!dictation.on && (
                    <button className="eu-ghost" disabled={!dictation.available} onClick={dictation.start}
                      title={dictation.available ? `Dictar a ${agent.profileName || 'la sesión'}` : 'Para dictar hace falta Eurus conectado'}>
                      <Mic size={16} strokeWidth={1.5} />
                    </button>
                  )}
                </DraftComposer>
                {dictation.on && dictation.interim && <span className="eu-agent-interim">{dictation.interim}</span>}
              </div>
              {dictation.on && dictation.controls}
            </div>
          </div>
      </div>
    </div>
    {infoSlot && createPortal(<AgentInfo acp={acp} agent={agent} busy={busy} onCommand={(name) => setDraft(agent.session, `/${name} `)}
      reviewing={reviewing} onReview={() => setReviewing((v) => !v)} />, infoSlot)}
    </div>
  )
}
