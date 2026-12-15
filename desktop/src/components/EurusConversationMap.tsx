import {
  useVoiceAssistant,
  useLocalParticipant,
  useTrackTranscription,
} from '@livekit/components-react'
import { Track } from 'livekit-client'
import { useEurusConversationGraph } from '../hooks/useEurusConversationGraph'
import type { BrainEvent } from '../hooks/useLiveKit'
import type { UserSentMessage } from './ConversationTranscript'
import ConversationMap from './ConversationMap'

interface Props {
  userMessages: UserSentMessage[]
  brainEvents: BrainEvent[]
  onClose?: () => void
}

/**
 * Connects the Eurus voice/typed event streams to the ConversationMap.
 * Lives outside ConversationMap so the map component stays generic and
 * could later render an ACP-derived graph just as easily.
 */
export default function EurusConversationMap({ userMessages, brainEvents, onClose }: Props) {
  const { agentTranscriptions } = useVoiceAssistant()
  const { localParticipant } = useLocalParticipant()
  const { segments: userSpoken } = useTrackTranscription({
    publication: localParticipant?.getTrackPublication(Track.Source.Microphone),
    participant: localParticipant,
    source: Track.Source.Microphone,
  })

  const graph = useEurusConversationGraph(
    'eurus-master',
    userMessages,
    userSpoken ?? [],
    agentTranscriptions ?? [],
    brainEvents,
  )

  return <ConversationMap graph={graph} onClose={onClose} />
}
