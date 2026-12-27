import { useEffect, useRef, useMemo } from 'react'
import {
  useVoiceAssistant,
  useLocalParticipant,
  useTrackTranscription,
} from '@livekit/components-react'
import { Track } from 'livekit-client'
import { Wrench, FileText, FilePen, Loader, CheckCircle, AlertCircle, Brain } from 'lucide-react'
import MarkdownRenderer from './MarkdownRenderer'
import { visibleSlice } from '../lib/turnWindow'
import { useTurnWindow } from '../hooks/useTurnWindow'
import type { BrainEvent } from '../hooks/useLiveKit'

export interface UserSentMessage {
  id: string
  text: string
  timestamp: number
  images?: import('../types/acp').ImageAttachment[]
  files?: string[]
}

interface ConversationTranscriptProps {
  userMessages: UserSentMessage[]
  brainEvents?: BrainEvent[]
}

type Role = 'user' | 'agent' | 'tool'

interface TextItem {
  kind: 'text'
  key: string
  role: Role
  text: string
  order: number
  streaming?: boolean
}

interface ToolItem {
  kind: 'tool'
  key: string
  order: number
  event: BrainEvent
}

type Item = TextItem | ToolItem

function ToolStatusIcon({ status }: { status?: string }) {
  if (status === 'in_progress' || status === 'pending') {
    return <Loader size={11} strokeWidth={1.5} style={{ color: 'var(--color-orange)', animation: 'spin 2s linear infinite' }} />
  }
  if (status === 'completed') return <CheckCircle size={11} strokeWidth={1.5} style={{ color: 'var(--color-status-done)' }} />
  if (status === 'failed' || status === 'error') return <AlertCircle size={11} strokeWidth={1.5} style={{ color: 'var(--color-danger)' }} />
  return <Wrench size={11} strokeWidth={1.5} style={{ color: 'var(--color-fg-muted)' }} />
}

function BrainEventCard({ event }: { event: BrainEvent }) {
  if (event.kind === 'thought') {
    return (
      <details className="ct-thought">
        <summary>
          <Brain size={11} strokeWidth={1.5} />
          <span>Pensamiento</span>
        </summary>
        <p>{event.text}</p>
      </details>
    )
  }

  if (event.kind === 'fs_read') {
    return (
      <div className="ct-tool-card">
        <FileText size={11} strokeWidth={1.5} style={{ color: 'var(--color-fg-icon)' }} />
        <span className="ct-tool-name">Read</span>
        <code className="ct-tool-path">{event.path}</code>
      </div>
    )
  }

  if (event.kind === 'fs_write') {
    return (
      <div className="ct-tool-card">
        <FilePen size={11} strokeWidth={1.5} style={{ color: 'var(--color-fg-icon)' }} />
        <span className="ct-tool-name">Write</span>
        <code className="ct-tool-path">{event.path}</code>
        {event.bytes != null && <span className="ct-tool-meta">{event.bytes}b</span>}
      </div>
    )
  }

  // tool_call
  const statusColor =
    event.status === 'in_progress' || event.status === 'pending' ? 'var(--color-status-running)'
      : event.status === 'completed' ? 'var(--color-status-done)'
        : event.status === 'failed' || event.status === 'error' ? 'var(--color-status-error)'
          : 'var(--color-fg-ghost)'
  return (
    <div className="ct-tool-card" style={{ borderColor: statusColor }}>
      <ToolStatusIcon status={event.status} />
      <span className="ct-tool-name">{event.title || event.toolKind || 'tool'}</span>
      {event.locations && event.locations.length > 0 && (
        <code className="ct-tool-path">{event.locations[0]}</code>
      )}
      {event.status && <span className="ct-tool-meta">{event.status}</span>}
    </div>
  )
}

/**
 * Voice + typed conversation thread shown below the input bar.
 *
 * Items in the thread are ordered by a monotonic counter that's assigned
 * the first time we see a stable id (LiveKit segment id, local typed id,
 * or brain event id). Subsequent updates to the same id keep their slot.
 */
export default function ConversationTranscript({ userMessages, brainEvents = [] }: ConversationTranscriptProps) {
  const { agentTranscriptions, state: agentState } = useVoiceAssistant()
  const { localParticipant } = useLocalParticipant()
  const { segments: userSpoken } = useTrackTranscription({
    publication: localParticipant?.getTrackPublication(Track.Source.Microphone),
    participant: localParticipant,
    source: Track.Source.Microphone,
  })

  const scrollRef = useRef<HTMLDivElement>(null)
  const orderRef = useRef<Map<string, number>>(new Map())
  const orderCounterRef = useRef(0)

  const orderFor = (id: string): number => {
    const existing = orderRef.current.get(id)
    if (existing !== undefined) return existing
    const n = orderCounterRef.current++
    orderRef.current.set(id, n)
    return n
  }

  const items: Item[] = useMemo(() => {
    const out: Item[] = []

    for (const m of userMessages) {
      const key = `user-typed-${m.id}`
      out.push({ kind: 'text', key, role: 'user', text: m.text, order: orderFor(key) })
    }

    for (const seg of userSpoken ?? []) {
      if (!seg.text) continue
      const key = `user-spoken-${seg.id}`
      out.push({ kind: 'text', key, role: 'user', text: seg.text, order: orderFor(key), streaming: !seg.final })
    }

    const byId = new Map<string, { text: string; final: boolean }>()
    for (const seg of agentTranscriptions) {
      byId.set(seg.id, { text: seg.text, final: seg.final })
    }
    for (const [id, { text, final }] of byId) {
      if (!text) continue
      const key = `agent-${id}`
      out.push({ kind: 'text', key, role: 'agent', text, order: orderFor(key), streaming: !final })
    }

    for (const e of brainEvents) {
      const key = `brain-${e.id}`
      out.push({ kind: 'tool', key, order: orderFor(key), event: e })
    }

    out.sort((a, b) => a.order - b.order)
    return out
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [userMessages, userSpoken, agentTranscriptions, brainEvents])

  useEffect(() => {
    const el = scrollRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [items])

  const { shown, showMore, hasMore } = useTurnWindow(items.length, scrollRef)
  const lastTextItem = [...items].reverse().find((i) => i.kind === 'text' && i.role === 'agent') as TextItem | undefined
  const showAgentStatus =
    (agentState === 'thinking' || agentState === 'speaking') && !lastTextItem?.streaming

  if (items.length === 0 && !showAgentStatus) return null

  return (
    <>
      <style>{`
        @keyframes ct-bubble-in {
          from { opacity: 0; transform: translateY(6px); }
          to { opacity: 1; transform: translateY(0); }
        }
        @keyframes ct-typing {
          0%, 80%, 100% { opacity: 0.25; transform: translateY(0); }
          40% { opacity: 1; transform: translateY(-2px); }
        }
        .ct-bubble {
          content-visibility: auto;
          contain-intrinsic-size: auto 120px;
          animation: ct-bubble-in 180ms ease-out;
          max-width: 78%;
          padding: 8px 12px;
          border-radius: 14px;
          font-size: 13px;
          line-height: 1.45;
          word-wrap: break-word;
        }
        .ct-bubble-user {
          align-self: flex-end;
          background: linear-gradient(135deg, rgba(99,179,237,0.18), rgba(99,179,237,0.10));
          border: 1px solid rgba(99,179,237,0.25);
          backdrop-filter: blur(12px);
          -webkit-backdrop-filter: blur(12px);
          color: var(--color-fg);
          border-bottom-right-radius: 4px;
          white-space: pre-wrap;
          font-style: italic;
        }
        .ct-bubble-agent {
          align-self: stretch;
          max-width: 100%;
          background: rgb(var(--ink) / 0.05);
          color: var(--color-fg);
          border: 1px solid var(--color-edge-soft);
          backdrop-filter: blur(12px);
          -webkit-backdrop-filter: blur(12px);
          border-bottom-left-radius: 4px;
        }
        .ct-bubble-agent > * { font-size: 13px; }
        .ct-streaming-cursor {
          display: inline-block;
          width: 2px;
          height: 0.95em;
          margin-left: 2px;
          vertical-align: text-bottom;
          background: currentColor;
          opacity: 0.7;
          animation: ct-typing 1s ease-in-out infinite;
        }
        .ct-typing-dots {
          display: inline-flex;
          gap: 3px;
          align-items: center;
          padding: 8px 12px;
          background: rgb(var(--ink) / 0.05);
          border: 1px solid var(--color-edge-soft);
          backdrop-filter: blur(12px);
          -webkit-backdrop-filter: blur(12px);
          border-radius: 14px;
          border-bottom-left-radius: 4px;
          align-self: flex-start;
          animation: ct-bubble-in 180ms ease-out;
        }
        .ct-typing-dots > span {
          width: 4px;
          height: 4px;
          border-radius: 50%;
          background: var(--color-fg-muted);
          animation: ct-typing 1.2s ease-in-out infinite;
        }
        .ct-typing-dots > span:nth-child(2) { animation-delay: 0.15s; }
        .ct-typing-dots > span:nth-child(3) { animation-delay: 0.3s; }
        .ct-status-label {
          font-size: 10px;
          color: var(--color-fg-faint);
          align-self: flex-start;
          padding: 0 4px;
          letter-spacing: 0.02em;
        }
        .ct-tool-card {
          align-self: flex-start;
          display: inline-flex;
          align-items: center;
          gap: 6px;
          padding: 4px 10px;
          border-radius: 8px;
          border: 1px solid var(--color-edge-soft);
          background: var(--eu-glass), rgb(var(--ink) / 0.04);
          backdrop-filter: blur(10px);
          -webkit-backdrop-filter: blur(10px);
          font-size: 11px;
          color: var(--color-fg-2, var(--color-fg));
          max-width: 78%;
          animation: ct-bubble-in 180ms ease-out;
        }
        .ct-tool-name { font-weight: 600; color: var(--color-fg-secondary, var(--color-fg)); }
        .ct-tool-path {
          font-size: 10px;
          color: var(--color-fg-icon, var(--color-fg-muted));
          font-family: ui-monospace, monospace;
          overflow: hidden;
          text-overflow: ellipsis;
          white-space: nowrap;
          max-width: 320px;
        }
        .ct-tool-meta { font-size: 10px; color: var(--color-fg-placeholder, var(--color-fg-muted)); margin-left: 2px; }
        .ct-thought {
          align-self: flex-start;
          max-width: 78%;
          padding: 4px 10px;
          border-left: 2px solid var(--color-edge-soft);
          font-size: 12px;
          color: var(--color-fg-tertiary, var(--color-fg-muted));
          animation: ct-bubble-in 180ms ease-out;
        }
        .ct-thought summary {
          cursor: pointer;
          list-style: none;
          display: inline-flex;
          align-items: center;
          gap: 4px;
          font-size: 11px;
          font-style: italic;
          color: var(--color-fg-placeholder, var(--color-fg-muted));
          user-select: none;
        }
        .ct-thought summary::-webkit-details-marker { display: none; }
        .ct-thought p { margin: 6px 0 0; white-space: pre-wrap; line-height: 1.5; font-style: italic; }
      `}</style>
      <div
        ref={scrollRef}
        style={{
          flex: 1,
          minHeight: 0,
          overflowY: 'auto',
          padding: '12px 14px 14px',
          display: 'flex',
          flexDirection: 'column',
          gap: 8,
          borderTop: '1px solid transparent', borderImage: 'var(--eu-line)',
        }}
      >
        {hasMore && <button onClick={showMore} style={{ alignSelf: 'center', background: 'transparent', border: '1px solid var(--color-edge-secondary)', color: 'var(--color-fg-muted)', fontSize: '11px', padding: '2px 10px', borderRadius: '4px', cursor: 'pointer' }}>
          Mostrar anteriores
        </button>}
        {visibleSlice(items, shown).map((item) => {
          if (item.kind === 'tool') {
            return <BrainEventCard key={item.key} event={item.event} />
          }
          const isUser = item.role === 'user'
          return (
            <div
              key={item.key}
              className={`ct-bubble ${isUser ? 'ct-bubble-user' : 'ct-bubble-agent'}`}
            >
              {isUser ? (
                <>
                  {item.text}
                  {item.streaming && <span className="ct-streaming-cursor" />}
                </>
              ) : (
                <>
                  <MarkdownRenderer content={item.text} />
                  {item.streaming && <span className="ct-streaming-cursor" />}
                </>
              )}
            </div>
          )
        })}
        {showAgentStatus && (
          <>
            <div className="ct-typing-dots" aria-label={agentState === 'thinking' ? 'Eurus está pensando' : 'Eurus está hablando'}>
              <span />
              <span />
              <span />
            </div>
            <span className="ct-status-label">
              {agentState === 'thinking' ? 'Eurus está pensando…' : 'Eurus está hablando…'}
            </span>
          </>
        )}
      </div>
    </>
  )
}
