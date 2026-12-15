import { useEffect, useRef } from 'react'
import {
  useVoiceAssistant,
  useLocalParticipant,
  useTrackTranscription,
} from '@livekit/components-react'
import { Track } from 'livekit-client'
import MessageBubble from './MessageBubble'
import { visibleSlice } from '../lib/turnWindow'
import { useTurnWindow } from '../hooks/useTurnWindow'
import type { BrainEvent } from '../hooks/useLiveKit'
import type { UserSentMessage } from './ConversationTranscript'
import { useEurusMessages, type SegmentLike } from '../hooks/useEurusMessages'

// Spoken segments collected by an always-mounted owner (see SpokenHistoryRelay in
// InputWindow): the LiveKit hooks only keep what arrives while they are mounted.
export interface SpokenHistory {
  user: SegmentLike[]
  agent: SegmentLike[]
}

interface Props {
  userMessages: UserSentMessage[]
  brainEvents: BrainEvent[]
  agentName?: string
  spoken?: SpokenHistory
}

/**
 * Eurus transcript rendered with the same MessageBubble used by ACP panels,
 * so voice + typed conversation surfaces full detail (tool calls with
 * status, thoughts collapsible, fs_read/fs_write with file open + diff,
 * raw debug, etc.).
 */
export default function EurusTranscript({ userMessages, brainEvents, agentName = 'Eurus', spoken }: Props) {
  const { agentTranscriptions, state: agentState } = useVoiceAssistant()
  const { localParticipant } = useLocalParticipant()
  const { segments: userSpoken } = useTrackTranscription({
    publication: localParticipant?.getTrackPublication(Track.Source.Microphone),
    participant: localParticipant,
    source: Track.Source.Microphone,
  })

  const messages = useEurusMessages(
    userMessages,
    spoken?.user ?? userSpoken ?? [],
    spoken?.agent ?? agentTranscriptions ?? [],
    brainEvents,
  )

  const scrollRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const el = scrollRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [messages])

  const { shown, showMore, hasMore } = useTurnWindow(messages.length, scrollRef)
  const lastMsg = messages[messages.length - 1]
  const showAgentStatus =
    (agentState === 'thinking' || agentState === 'speaking') &&
    !(lastMsg?.role === 'agent' && !lastMsg.stopReason)

  if (messages.length === 0 && !showAgentStatus) return null

  return (
    <div
      ref={scrollRef}
      style={{
        flex: 1,
        minHeight: 0,
        overflowY: 'auto',
        padding: '14px 16px 16px',
        display: 'flex',
        flexDirection: 'column',
        gap: '14px',
        borderTop: '1px solid var(--color-edge-soft)',
        scrollbarWidth: 'thin',
      }}
    >
      {hasMore && <button onClick={showMore} style={{ alignSelf: 'center', background: 'transparent', border: '1px solid var(--color-edge-secondary)', color: 'var(--color-fg-muted)', fontSize: '11px', padding: '2px 10px', borderRadius: '4px', cursor: 'pointer' }}>
          Mostrar anteriores
        </button>}
      {visibleSlice(messages, shown).map((msg) => (
        <MessageBubble key={msg.id} message={msg} agentName={agentName} />
      ))}
      {showAgentStatus && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
          <div
            style={{
              fontSize: '10px',
              fontWeight: 700,
              letterSpacing: '0.06em',
              textTransform: 'uppercase',
              color: 'var(--color-green)',
            }}
          >
            {agentName}
          </div>
          <span style={{ display: 'inline-flex', gap: '4px', alignItems: 'center', padding: '4px 0' }}>
            <span className="thinking-dot" />
            <span className="thinking-dot" />
            <span className="thinking-dot" />
          </span>
          <span style={{ fontSize: 10, color: 'var(--color-fg-faint)', letterSpacing: '0.02em' }}>
            {agentState === 'thinking' ? 'Pensando…' : 'Hablando…'}
          </span>
        </div>
      )}
    </div>
  )
}
