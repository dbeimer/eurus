import { useEffect, useLayoutEffect } from 'react'
import { useVoiceAssistant, useTrackVolume, useLocalParticipant, RoomAudioRenderer } from '@livekit/components-react'
import { voiceDataRef } from './CubeCanvas'
import type { LiveKitStatus } from '../hooks/useLiveKit'
import { isSpeaking, useThinkingLevel, useWaitingSound } from '../hooks/useSounds'
import { PhoneOff, Mic, MicOff } from 'lucide-react'

const AGENT_LABELS: Record<string, string> = {
  connecting: 'conectando...',
  'pre-connect-buffering': 'conectando...',
  initializing: 'iniciando...',
  idle: 'en espera',
  listening: 'escuchando',
  thinking: 'pensando...',
  speaking: 'hablando',
  disconnected: 'desconectado',
}

interface VoiceCubeProps {
  voiceStatus: LiveKitStatus
  onDisconnect: () => void
}

const btnStyle: React.CSSProperties = {
  position: 'absolute',
  background: 'none',
  border: 'none',
  cursor: 'pointer',
  padding: 4,
  display: 'flex',
  transition: 'color 0.2s',
}

function VoiceCubeInner({ onDisconnect }: { onDisconnect: () => void }) {
  const { state: agentState, audioTrack, agentAttributes } = useVoiceAssistant()
  const { localParticipant, isMicrophoneEnabled } = useLocalParticipant()
  const volume = useTrackVolume(audioTrack)
  // An answer is on its way: typing while a tool runs or the outside agent in the call works,
  // another sound while Eurus thinks.
  const working = !!agentAttributes?.['eurus.tool'] || agentAttributes?.['eurus.external.state'] === 'working'
  const quiet = isSpeaking(agentState, agentAttributes) || agentAttributes?.['eurus.floor'] === 'elsewhere'
  useWaitingSound(quiet ? null : working ? 'tools' : agentState === 'thinking' ? 'thinking' : null)

  // What the wave and the halo draw while Eurus thinks follows the thinking sound's peaks.
  useThinkingLevel(agentState === 'thinking' && !working && !quiet)

  // Write voice data to the shared ref so CubeCanvas picks it up without remounting
  useLayoutEffect(() => {
    voiceDataRef.state  = agentState ?? null
    voiceDataRef.volume = volume ?? 0
  })

  const toggleMic = () => {
    localParticipant.setMicrophoneEnabled(!isMicrophoneEnabled)
  }

  return (
    <>
      <RoomAudioRenderer />
      <span style={{
        position: 'absolute',
        bottom: 4,
        left: 0,
        right: 0,
        textAlign: 'center',
        fontSize: 9,
        color: 'var(--color-fg-ghost)',
        pointerEvents: 'none',
        letterSpacing: '0.03em',
      }}>
        {agentState === 'speaking' ? AGENT_LABELS.speaking
          : working ? 'trabajando...'
          : agentState === 'listening' && agentAttributes?.['eurus.failed'] ? 'no pude responder'
          : AGENT_LABELS[agentState] ?? agentState ?? '—'}
      </span>
      <button
        onClick={(e) => { e.stopPropagation(); toggleMic() }}
        onPointerDown={(e) => e.stopPropagation()}
        title={isMicrophoneEnabled ? 'Silenciar micrófono' : 'Activar micrófono'}
        className="orb-action"
        style={{ ...btnStyle, left: 6, bottom: 10, color: isMicrophoneEnabled ? 'var(--color-fg-faint)' : 'var(--color-accent)' }}
      >
        {isMicrophoneEnabled ? <Mic size={12} strokeWidth={1.5} /> : <MicOff size={12} strokeWidth={1.5} />}
      </button>
      <button
        onClick={(e) => { e.stopPropagation(); onDisconnect() }}
        onPointerDown={(e) => e.stopPropagation()}
        title="Terminar conversación"
        className="orb-action"
        style={{ ...btnStyle, right: 6, bottom: 10, color: 'var(--color-fg-faint)' }}
      >
        <PhoneOff size={12} strokeWidth={1.5} />
      </button>
    </>
  )
}

function ConnectingDisplay({ onDisconnect }: { onDisconnect: () => void }) {
  useLayoutEffect(() => {
    voiceDataRef.state  = 'connecting'
    voiceDataRef.volume = 0
  })

  return (
    <>
      <span style={{
        position: 'absolute',
        bottom: 4,
        left: 0,
        right: 0,
        textAlign: 'center',
        fontSize: 9,
        color: 'var(--color-fg-ghost)',
        pointerEvents: 'none',
        letterSpacing: '0.03em',
      }}>
        conectando...
      </span>
      <button
        onClick={(e) => { e.stopPropagation(); onDisconnect() }}
        onPointerDown={(e) => e.stopPropagation()}
        title="Cancelar"
        className="orb-action"
        style={{ ...btnStyle, left: 6, bottom: 10, color: 'var(--color-fg-faint)' }}
      >
        <PhoneOff size={12} strokeWidth={1.5} />
      </button>
    </>
  )
}

export default function VoiceCube({ voiceStatus, onDisconnect }: VoiceCubeProps) {
  // Clear voice data when this component unmounts (voice ends)
  useEffect(() => {
    return () => {
      voiceDataRef.state  = null
      voiceDataRef.volume = 0
    }
  }, [])

  if (voiceStatus !== 'connected') {
    return <ConnectingDisplay onDisconnect={onDisconnect} />
  }
  return <VoiceCubeInner onDisconnect={onDisconnect} />
}
