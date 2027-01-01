import { memo, useMemo, useRef } from 'react'
import {
  useVoiceAssistant,
  useLocalParticipant,
  useTrackTranscription,
} from '@livekit/components-react'
import { Track } from 'livekit-client'
import MessageBubble, { MediaOwners, mediaOwners } from './MessageBubble'
import OpenQuestions from './OpenQuestions'
import { visibleSlice } from '../lib/turnWindow'
import { useTurnWindow } from '../hooks/useTurnWindow'
import { useStickToBottom } from '../hooks/useStickToBottom'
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
// Memo: the window's draft changes on every keystroke; the transcript only when its props do.
export default memo(EurusTranscript)

function EurusTranscript({ userMessages, brainEvents, agentName = 'Eurus', spoken }: Props) {
  const { agentTranscriptions, state: agentState, agentAttributes } = useVoiceAssistant()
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
  const { shown, showMore, hasMore } = useTurnWindow(messages.length, scrollRef)
  const visible = useMemo(() => visibleSlice(messages, shown), [messages, shown])
  const owners = useMemo(() => mediaOwners(visible), [visible])
  const lastMsg = messages[messages.length - 1]
  // What Eurus is doing with its tools, which may go on under a reply already being written.
  const doing = agentAttributes?.['eurus.tool']
  // Speaking, the dots only wait for the first words: under a reply being written they push it around.
  const showAgentStatus =
    !!doing ||
    (agentState === 'thinking' && !(lastMsg?.role === 'agent' && !lastMsg.stopReason)) ||
    (agentState === 'speaking' && lastMsg?.role !== 'agent')

  const onScroll = useStickToBottom(scrollRef, messages, showAgentStatus)

  if (messages.length === 0 && !showAgentStatus) return null

  return (
    <div
      ref={scrollRef}
      onScroll={onScroll}
      className="eu-thread"
    >
      {hasMore && <button onClick={showMore} style={{ alignSelf: 'center', background: 'transparent', border: '1px solid var(--color-edge-secondary)', color: 'var(--color-fg-muted)', fontSize: '11px', padding: '2px 10px', borderRadius: '4px', cursor: 'pointer' }}>
          Mostrar anteriores
        </button>}
      <MediaOwners.Provider value={owners}>
{visible.map((msg) => (
        <MessageBubble key={msg.id} message={msg} agentName={agentName} quiet />
      ))}
</MediaOwners.Provider>
      {showAgentStatus && (
        <span className="eu-thinking" role="status" aria-label={doing || (agentState === 'thinking' ? 'Pensando' : 'Hablando')}>
          <span className="thinking-dot" />
          <span className="thinking-dot" />
          <span className="thinking-dot" />
          {doing && <span className="eu-hint">{doing}</span>}
        </span>
      )}
      <OpenQuestions bubble />
    </div>
  )
}
