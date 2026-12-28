import { useEurusConversationGraph } from '../hooks/useEurusConversationGraph'
import type { BrainEvent } from '../hooks/useLiveKit'
import type { UserSentMessage } from './ConversationTranscript'
import type { SpokenHistory } from './EurusTranscript'
import ConversationMap from './ConversationMap'

interface Props {
  userMessages: UserSentMessage[]
  brainEvents: BrainEvent[]
  spoken: SpokenHistory
  onClose?: () => void
}

/**
 * Connects the Eurus voice/typed event streams to the ConversationMap.
 * Lives outside ConversationMap so the map component stays generic and
 * could later render an ACP-derived graph just as easily.
 */
export default function EurusConversationMap({ userMessages, brainEvents, spoken, onClose }: Props) {
  const graph = useEurusConversationGraph(
    'eurus-master',
    userMessages,
    spoken.user,
    spoken.agent,
    brainEvents,
  )

  return <ConversationMap graph={graph} onClose={onClose} />
}
