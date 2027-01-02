import React, { Suspense, lazy, useState, useRef, useEffect, useLayoutEffect, useMemo, useCallback } from 'react'
import { createPortal } from 'react-dom'
import { Mic, Plus, AudioLines, ArrowUp, Check, MicOff, Square, Power, Keyboard, Moon, Sun, PanelLeft, PanelRight, ArrowLeft, LayoutGrid, X, Maximize2, Minimize2 } from 'lucide-react'
import type { ClipboardData, LauncherStatus } from '../types/api'
import { RoomContext, type AgentState, useLocalParticipant, useTrackTranscription, useRoomContext, useTrackVolume, useVoiceAssistant } from '@livekit/components-react'
import { ConnectionState, createAudioAnalyser, type RemoteAudioTrack, Track, type LocalAudioTrack } from 'livekit-client'
import { fileToAttachment } from '../utils/files'
import type { Attachment } from '../types/acp'
import { useFileDrop } from '../hooks/useFileDrop'
import { useSlashMenu, useMentions, withMentions, type SlashCommand } from '../components/SlashMenu'
import { useOpenMenu } from '../components/OpenMenu'
import AttachmentTray from '../components/AttachmentTray'
import { useNativeDrag } from '../hooks/useNativeDrag'
import { useSharedState } from '../hooks/useSharedState'
import { useMessageComposer } from '../hooks/useMessageComposer'
import { EURUS_DRAFT, getDraft, setDraft, useDraft } from '../lib/drafts'
import { asFlowCommand } from '../components/flows/flowGraph'
import { useTheme } from '../hooks/useTheme'
import { openUpdates } from '../hooks/useUpdate'
import { closeMic, useLiveKit } from '../hooks/useLiveKit'
import { useRejoin } from '../hooks/useRejoin'
import { imageBlob, useClipMenu } from '../components/ClipMenu'
import ClipboardSuggestions from '../components/ClipboardSuggestions'
import { keyImpulseRef, voiceDataRef } from '../components/CubeCanvas'
import { contextFill } from '../lib/contextFill'
import VoiceCube from '../components/VoiceCube'
import VoiceWave from '../components/VoiceWave'
import { type UserSentMessage } from '../components/ConversationTranscript'
import EurusTranscript, { type SpokenHistory } from '../components/EurusTranscript'
import { OpenTask } from '../components/MessageBubble'
import { useEurusMessages, type SegmentLike } from '../hooks/useEurusMessages'
import type { SavedMessage, SavedTool } from '../types/api'
import type { BrainEvent } from '../hooks/useLiveKit'

// A saved tool call (transcript or conversation file) as the live tool event it was, so the chat
// draws the same card; negative ids never meet the live ones. `at` in ms.
// What was under way or waiting for approval is no longer.
const RESTORED: Record<string, string> = { running: 'failed', needs_approval: 'cancelled' }
const toolEvent = (tool: SavedTool, at: number, i: number): BrainEvent => ({
  id: -(i + 1), ts: at, kind: 'tool_call', toolCallId: tool.id, title: tool.name,
  status: RESTORED[tool.status] ?? tool.status, rawInput: tool.args, content: tool.output,
})
const TOOL_OUTPUT_KEPT = 20_000 // like Eurus' conversation file
import EurusConversationMap from '../components/EurusConversationMap'
import { isWork, STATE_LABEL, useAgents } from '../hooks/useAgents'
import { readConversation, useConversations, type Saved } from '../hooks/useConversations'
import EurusSidebar from '../components/EurusSidebar'
import { EurusInfo } from '../components/InfoBar'
import OpenQuestions from '../components/OpenQuestions'
import TasksBar, { TasksToggle } from '../components/TasksBar'
import TaskView from '../components/TaskView'
import CaptureBar from '../components/CaptureBar'
import { isSpeaking, useHeardSignal, useMediaHold, useMicOnSound } from '../hooks/useSounds'
import QuestionCard from '../components/QuestionCard'
import { lastInfoCard } from '../lib/eurusCard'
import { EuCard, EuHeader, EuSplit, Framed } from '../components/EuWindow'
import { isWorking, voiceOf } from '../lib/voiceState'

const AgentView = lazy(() => import('../components/AgentView')) // brings the editor for the diffs

// Mirrors the LiveKit agent state to main (voice:state) so the halo can show
// it without a second room connection. Sends only on change.
const VoiceStateRelay: React.FC<{ connected: boolean; onBusy: (busy: boolean) => void }> = ({ connected, onBusy }) => {
  const { state, agentAttributes } = useVoiceAssistant()
  // Context-window usage published by Eurus as a participant attribute; the cube fills with it.
  useLayoutEffect(() => {
    voiceDataRef.context = connected ? contextFill(agentAttributes?.['eurus.context.used']) : 0
    voiceDataRef.asleep = connected && agentAttributes?.['eurus.listening'] === 'asleep'
  })
  useEffect(() => {
    const voice = voiceOf(connected, state, agentAttributes)
    window.eurus?.voiceState(voice)
    document.documentElement.dataset.voice = voice // drives the rim-glow motion (index.css)
    onBusy(voice === 'thinking' || voice === 'working')
  }, [connected, state, agentAttributes, onBusy])
  return null
}

// Turning the mic on from the app (buttons, shortcut, Settings) means "I want to talk": an
// asleep Eurus wakes, once Eurus is in the room. The startup call and dictation don't set the
// intent, so Eurus stays asleep then; Eurus going back to sleep later is left alone.
// Slash commands that open an app window instead of being sent (D11).
const APP_COMMANDS: Record<string, () => void> = {
  '/flujos': () => window.eurus?.openFlowsWindow(),
  '/contexto': () => window.eurus?.openContextWindow(),
  '/diseño': () => window.eurus?.canvasShow(),
}
const COMMAND_HELP: Record<string, string> = {
  '/new': 'Empezar una conversación nueva',
  '/compact': 'Resumir la conversación para que Eurus siga desde el resumen',
  '/historial': 'Mostrar las conversaciones guardadas',
  '/mapa': 'Ver la conversación como mapa',
  '/flujos': 'Abrir los flujos',
  '/contexto': 'Ver el prompt y el registro del contexto',
  '/diseño': 'Abrir el lienzo de diseño',
  '/tarea': 'Anotar una tarea sin pasar por Eurus',
}

// `/skill args` → a request Eurus understands; flows are rewritten first, so they win a name clash.
function asSkillCommand(text: string, skills: string[]): string {
  const m = /^\/([A-Za-z0-9_-]+)(?:\s+([\s\S]*))?$/.exec(text.trim())
  if (!m || !skills.includes(m[1])) return text
  return m[2]?.trim() ? `Usa la skill ${m[1]}: ${m[2].trim()}` : `Usa la skill ${m[1]}`
}

const wakeIntent = { current: false }

// The agent publishes `eurus.reset` whenever the conversation restarts (voice, key, RPC); an
// initial value is not a reset (restore-desktop-state 3.3).
const ResetRelay: React.FC<{ onReset: () => void }> = ({ onReset }) => {
  // ponytail: no reset id to match; opening a saved conversation mutes resets for a moment instead.
  const { agentAttributes } = useVoiceAssistant()
  const value = agentAttributes?.['eurus.reset']
  const seen = useRef<string | undefined | null>(null)
  useEffect(() => {
    if (seen.current !== null && value !== undefined && value !== seen.current) onReset()
    seen.current = value
  }, [value]) // eslint-disable-line react-hooks/exhaustive-deps
  return null
}

const WakeOnMicRelay: React.FC<{ dictating: boolean; setAwake: (awake: boolean) => void }> = ({ dictating, setAwake }) => {
  const { isMicrophoneEnabled } = useLocalParticipant()
  const { agentAttributes } = useVoiceAssistant()
  const listening = agentAttributes?.['eurus.listening']
  useEffect(() => {
    if (!wakeIntent.current || !isMicrophoneEnabled || listening === undefined) return
    wakeIntent.current = false
    if (listening === 'asleep' && !dictating) setAwake(true)
  }, [isMicrophoneEnabled, listening, dictating, setAwake])
  return null
}

// The system (and the AirPods) follow the app's mic button, as on the iPhone. macOS hands the
// AirPods press only to an app that records the mic, and here WebKit records it: in a call with
// the mic on, the app holds its own capture too (app/airpods.rs). Muted, it closes, so the mic is
// really off (no indicator, no ducking); the AirPods can't unmute then, the app's button does.
const SystemMuteRelay: React.FC<{ micOn: boolean; connected: boolean }> = ({ micOn, connected }) => {
  const { isMicrophoneEnabled } = useLocalParticipant()
  const { state, agentAttributes } = useVoiceAssistant()
  useMicOnSound(isMicrophoneEnabled, isSpeaking(state, agentAttributes))
  useHeardSignal(agentAttributes?.['eurus.turn'], isSpeaking(state, agentAttributes))
  // Only with the mic on: in text mode a reply is `speaking` too, with no sound.
  const here = agentAttributes?.['eurus.floor'] !== 'elsewhere' // else another device says it
  useMediaHold(connected && micOn, here && isSpeaking(state, agentAttributes),
    here && (state === 'thinking' || !!agentAttributes?.['eurus.tool'] || agentAttributes?.['eurus.external.state'] === 'working'))
  useEffect(() => {
    window.eurus?.setInputMuted(!isMicrophoneEnabled)
  }, [isMicrophoneEnabled])
  useEffect(() => { window.eurus?.setCallCapture(micOn && isMicrophoneEnabled) }, [micOn, isMicrophoneEnabled])
  return null
}

// Keeps the whole spoken conversation (user mic + Eurus) for the transcripts, which mount
// and unmount with their views and would otherwise only see what arrives after mounting.
// Only what reached the model: Eurus tags each user turn `eurus.turn` = `<n>:heard|dropped`
// (asleep and not called, dictation). The final segments not yet tagged take that verdict;
// until then, those said while asleep, dictating, to an agent outside Eurus or to a bridged one stay hidden.
const SpokenHistoryRelay: React.FC<{ dictating: boolean; onChange: (h: SpokenHistory) => void }> = ({ dictating, onChange }) => {
  const { agentTranscriptions, agentAttributes } = useVoiceAssistant()
  const { localParticipant } = useLocalParticipant()
  const { segments } = useTrackTranscription({
    publication: localParticipant.getTrackPublication(Track.Source.Microphone),
    participant: localParticipant,
    source: Track.Source.Microphone,
  })
  const heard = useRef(new Map<string, boolean>())
  const turn = agentAttributes?.['eurus.turn']
  const segmentsRef = useRef(segments)
  segmentsRef.current = segments
  useEffect(() => {
    if (!turn) return
    const verdict = turn.endsWith(':heard')
    for (const s of segmentsRef.current) if (s.final && !heard.current.has(s.id)) heard.current.set(s.id, verdict)
  }, [turn])
  const pendingHidden = dictating || agentAttributes?.['eurus.listening'] === 'asleep' || !!agentAttributes?.['eurus.external'] || !!agentAttributes?.['eurus.bridge']
  useEffect(() => {
    const user = segments.filter((s) => heard.current.get(s.id) ?? !pendingHidden)
    onChange({ user, agent: agentTranscriptions })
  }, [segments, agentTranscriptions, onChange, turn, pendingHidden])
  return null
}

// Dictation: what the user says (transcribed by Eurus) is written into the input after
// whatever is already there; the not-yet-final guess goes to `onInterim` (shown in grey).
// Typing or sending re-anchors, so speech never clobbers edits. Once finished, `tail` (null = no
// more writing) lets in only what was dictated: the phrases Eurus names and those already begun.
const DictationRelay: React.FC<{
  active: boolean; tail: string[] | null; onSent: () => void; draftKey: string; onInterim: (t: string) => void
}> = ({ active, tail, onSent, draftKey, onInterim }) => {
  const [value, setValue] = useDraft(draftKey)
  const { localParticipant } = useLocalParticipant()
  const { segments } = useTrackTranscription({
    publication: localParticipant.getTrackPublication(Track.Source.Microphone),
    participant: localParticipant,
    source: Track.Source.Microphone,
  })
  const anchor = useRef({ base: '', seen: new Set<string>() })
  const written = useRef<string | null>(null)
  const dictated = useRef(new Set<string>()) // segments begun while dictating
  const writing = active || tail !== null
  useEffect(() => {
    if (active) dictated.current = new Set(segments.map((s) => s.id))
    if (!writing) { written.current = null; return }
    if (value === written.current) return
    if (!active && !value) { written.current = null; onSent(); return } // sent: nothing may reappear
    anchor.current = { base: value, seen: new Set(segments.map((s) => s.id)) }
    written.current = value
  }, [active, writing, value, segments, onSent])
  useEffect(() => {
    const mine = (s: (typeof segments)[number]) => active || dictated.current.has(s.id) || !!tail?.includes(s.text.trim())
    const fresh = writing && written.current !== null ? segments.filter((s) => !anchor.current.seen.has(s.id) && mine(s)) : []
    const join = (final: boolean) => fresh.filter((s) => s.final === final).map((s) => s.text.trim()).filter(Boolean).join(' ')
    onInterim(join(false))
    const spoken = join(true)
    if (!spoken) return
    const next = anchor.current.base ? `${anchor.current.base.trimEnd()} ${spoken}` : spoken
    if (next === written.current) return
    written.current = next
    setValue(next)
  }, [active, tail, writing, segments, setValue, onInterim])
  return null
}

// Scrolling level meter of the user's mic while dictating, newest sample on the right:
// dots in silence, bars while speaking.
const WAVE_BARS = 140 // enough to fill a wide row; the row clips the oldest on the left
const DictationWave: React.FC = () => {
  const { microphoneTrack } = useLocalParticipant()
  const volume = useTrackVolume(microphoneTrack?.track as LocalAudioTrack | undefined)
  const volumeRef = useRef(0)
  volumeRef.current = volume
  // useTrackVolume never reaches 0: room noise sits around 0.4. Normalise each sample
  // against the last ~5 s: the 20th percentile is silence, the peak is a full bar.
  const historyRef = useRef<number[]>([])
  const [levels, setLevels] = useState<number[]>(() => Array(WAVE_BARS).fill(0))
  useEffect(() => {
    const id = setInterval(() => {
      const v = volumeRef.current
      const history = historyRef.current
      history.push(v)
      if (history.length > 70) history.shift()
      const sorted = [...history].sort((a, b) => a - b)
      const floor = sorted[Math.floor(sorted.length * 0.2)]
      // ponytail: 0.15 minimum span and the 0.2 gate keep room noise as dots; raise them if it still draws bars.
      const span = Math.max(0.15, sorted[sorted.length - 1] - floor)
      const raw = Math.min(1, Math.max(0, (v - floor) / span))
      const level = raw < 0.2 ? 0 : raw
      setLevels((l) => [...l.slice(1), level])
    }, 70)
    return () => clearInterval(id)
  }, [])
  return (
    <div className="eu-wave" aria-hidden>
      {levels.map((v, i) => <span key={i} style={{ height: 3 + v * 21 }} />)}
    </div>
  )
}

// The sound of a LiveKit track as it is heard, for the voice wave.
function useAnalyser(track: LocalAudioTrack | RemoteAudioTrack | undefined): AnalyserNode | undefined {
  const [analyser, setAnalyser] = useState<AnalyserNode>()
  const media = track?.mediaStreamTrack // changes when the mic restarts
  useEffect(() => {
    if (!track || !media) return
    const made = createAudioAnalyser(track, { fftSize: 1024 })
    setAnalyser(made.analyser)
    return () => {
      setAnalyser(undefined)
      made.cleanup().catch(() => {})
    }
  }, [track, media])
  return analyser
}

// LiveKit's agent state while the room is up: "Escuchando" only once Eurus is in the room
// and actually listening; before that the label says what it is waiting for.
const AGENT_LABEL: Record<AgentState, string> = {
  disconnected: 'Esperando a Eurus…',
  connecting: 'Esperando a Eurus…',
  'pre-connect-buffering': 'Conectando con Eurus…',
  initializing: 'Eurus se está iniciando…',
  failed: 'Eurus no respondió',
  idle: 'En espera',
  listening: 'Escuchando',
  thinking: 'Pensando…',
  speaking: 'Hablando',
}

function useVoiceLabel(micOn: boolean, voiceStatus: string) {
  const { state, agentAttributes } = useVoiceAssistant()
  const { isMicrophoneEnabled } = useLocalParticipant()
  if (voiceStatus === 'connecting') return 'Conectando…'
  if (voiceStatus === 'error') return 'Sin conexión'
  if (voiceStatus === 'disconnected') return 'Llamada terminada'
  // `eurus.tool`: what Eurus is doing, in a few words. With an agent outside Eurus in the call,
  // its label goes first.
  const tool = agentAttributes?.['eurus.tool']
  if (tool && !agentAttributes?.['eurus.external']) return tool
  if (!micOn) return state === 'thinking' ? 'Pensando…' : 'En espera'
  // `eurus.external`: an agent outside Eurus has the ears and the voice of this call.
  const external = agentAttributes?.['eurus.external']
  if (state === 'listening' && !isMicrophoneEnabled) return external ? `Silenciado para ${external}` : 'Silenciado'
  // `eurus.floor`: with another device connected, only the last to open its mic is heard.
  if (agentAttributes?.['eurus.floor'] === 'elsewhere') return 'Escucha otro dispositivo'
  const doing = agentAttributes?.['eurus.external.state']
  // Eurus itself may speak while the agent works (a notice of its own).
  if (external && (doing === 'speaking' || state !== 'speaking')) {
    return `${external} ${doing === 'speaking' ? 'habla' : doing === 'listening' ? 'te escucha' : 'trabaja'}`
  }
  const asleep = agentAttributes?.['eurus.listening'] === 'asleep'
  if (asleep && (state === 'listening' || state === 'idle')) return 'Dormido'
  // `eurus.bridge`: the user talks straight to a session of the panel; Eurus only if named.
  if (agentAttributes?.['eurus.bridge']) {
    const who = `Agente ${agentAttributes['eurus.bridge.label'] || ''}`.trim()
    return `${who} ${state === 'speaking' ? 'habla' : state === 'thinking' ? 'piensa' : 'te escucha'}`
  }
  return tool || AGENT_LABEL[state]
}

const MuteButton: React.FC<{ micOn: boolean; className: string; size: number }> = ({ micOn, className, size }) => {
  const room = useRoomContext()
  const { localParticipant, isMicrophoneEnabled } = useLocalParticipant()
  const muted = micOn && !isMicrophoneEnabled
  return (
    <button className={className} data-active={muted} aria-pressed={muted} disabled={!micOn || room.state === ConnectionState.Disconnected}
      onClick={() => { wakeIntent.current = muted; void (isMicrophoneEnabled ? closeMic(room) : localParticipant.setMicrophoneEnabled(true)) }}
      title={muted ? 'Activar micrófono' : 'Silenciar micrófono'}>
      {muted ? <MicOff size={size} strokeWidth={1.5} /> : <Mic size={size} strokeWidth={1.5} />}
    </button>
  )
}

// Wakes Eurus or puts it to sleep, without words. Absent while the agent has no wake word
// model (`eurus.listening` off or unset).
const WakeButton: React.FC<{ onToggle: (awake: boolean) => void }> = ({ onToggle }) => {
  const { agentAttributes } = useVoiceAssistant()
  const listening = agentAttributes?.['eurus.listening']
  if (listening !== 'asleep' && listening !== 'awake') return null
  const asleep = listening === 'asleep'
  const Icon = asleep ? Sun : Moon
  return (
    <button className="eu-ghost" onClick={() => onToggle(asleep)} title={asleep ? 'Despertar a Eurus' : 'Dormir a Eurus'}>
      <Icon size={15} strokeWidth={1.5} />
    </button>
  )
}

// Starts the call. It needs the LiveKit server: while that is down, the button starts it (local)
// or opens Settings → LiveKit (remote). Until the first health check, calling is offered.
const CallButton: React.FC<{ launch: LauncherStatus | null; connecting: boolean; className: string; onCall: () => void }> = ({ launch, connecting, className, onCall }) => {
  const server = launch?.health?.server
  const down = !!server && !server.up
  if (launch?.running || (down && server.local)) {
    return (
      <button className={className} onClick={() => window.eurus?.launcherCommand('server', 'start')}
        disabled={launch?.running} title={launch?.running ? 'Arrancando servidor y agente…' : 'Servidor LiveKit apagado: iniciarlo'}>
        <Power size={15} strokeWidth={1.5} />
      </button>
    )
  }
  if (down) {
    return (
      <button className={className} onClick={() => window.eurus?.openSettingsWindow()} title="Servidor LiveKit sin conexión: abrir ajustes">
        <Power size={15} strokeWidth={1.5} />
      </button>
    )
  }
  return (
    <button className={className} onClick={onCall} disabled={connecting} title="Conversación por voz">
      <AudioLines size={15} strokeWidth={1.5} />
    </button>
  )
}

// States the voice wave already shows: there the label gives its place to the words.
const QUIET_LABELS = new Set(['Escuchando', 'Hablando', 'Pensando…'])

// The normal window's bottom while in a call: it takes the text box's place and nothing else moves.
const VoiceBar: React.FC<{ micOn: boolean; voiceStatus: string; onText: () => void; onEnd: () => void; onExpand?: () => void }> = ({ micOn, voiceStatus, onText, onEnd, onExpand }) => {
  const label = useVoiceLabel(micOn, voiceStatus)
  const { state, audioTrack, agentAttributes } = useVoiceAssistant()
  const { microphoneTrack, isMicrophoneEnabled } = useLocalParticipant()
  const mic = useAnalyser(microphoneTrack?.track as LocalAudioTrack | undefined)
  const agent = useAnalyser(audioTrack?.publication.track as RemoteAudioTrack | undefined)
  const listening = micOn && isMicrophoneEnabled
  return (
    <div className="eu-well eu-pill eu-voice-bar">
      {onExpand && (
        <button className="eu-btn" onClick={onExpand} title="Abrir la conversación">
          <Maximize2 size={15} strokeWidth={1.5} />
        </button>
      )}
      <button className="eu-btn" onClick={onText} title="Escribir">
        <Keyboard size={15} strokeWidth={1.5} />
      </button>
      {/* While Eurus speaks the mic may pick it up: only its own voice is drawn. */}
      <VoiceWave mic={listening && state !== 'speaking' ? mic : undefined} agent={agent}
        thinking={state === 'thinking' || isWorking(agentAttributes)} dim={!listening && state !== 'speaking'} />
      {!QUIET_LABELS.has(label) && <span className="eu-hint" role="status">{label}</span>}
      <MuteButton micOn={micOn} className="eu-btn" size={15} />
      <button className="eu-send" onClick={onEnd} title="Terminar llamada">
        <Square size={11} strokeWidth={0} fill="currentColor" />
      </button>
    </div>
  )
}

// The call with Eurus, or Eurus at work without one (no `onEnd`), goes on while an agent's session is in view. Its controls stay out of the
// session's header: at the sidebar's foot or, with it hidden, in a pill over the text box.
const CallControls: React.FC<{ micOn: boolean; voiceStatus: string; onOpen: () => void; onEnd?: () => void }> = ({ micOn, voiceStatus, onOpen, onEnd }) => {
  const label = useVoiceLabel(micOn, voiceStatus)
  return (
    <div className="eu-call" role="group" aria-label={onEnd ? 'Llamada con Eurus' : 'Eurus'}>
      <button className="eu-side-row" onClick={onOpen} title="Volver a Eurus">
        <i className="eu-dot" data-state={voiceStatus} />
        <span>Eurus <small role="status">{label}</small></span>
      </button>
      {onEnd && (
        <>
          <MuteButton micOn={micOn} className="eu-ghost" size={15} />
          <button className="eu-ghost" onClick={onEnd} title="Terminar la llamada con Eurus"><Square size={11} strokeWidth={0} fill="currentColor" /></button>
        </>
      )}
    </div>
  )
}

// Compact view: just the normal window's bottom pill. In a call the voice bar; otherwise the text
// box, to write or dictate to Eurus without opening the conversation (⤢ opens it). The window
// grows with it (more lines, dictation, attachments, the `/` menu). Eurus' latest `info` card sits
// in a box of its own over it: screen cards show in voice mode too.
const CompactView: React.FC<{
  micOn: boolean; inCall: boolean; voiceStatus: string
  dragHandlers: ReturnType<typeof useNativeDrag>
  onExpand: () => void; onText: () => void; onEnd: () => void
  /** The text box, as in the normal window (EurusComposer compact): out of a call, you can write. */
  composer: (menus: HTMLElement | null) => React.ReactNode
  capture: React.ReactNode
  card: React.ReactNode
}> = ({ micOn, inCall, voiceStatus, dragHandlers, onExpand, onText, onEnd, composer, capture, card }) => {
  const capturing = !!capture
  const carded = !!card
  const cardRef = useRef<HTMLDivElement>(null)
  const boxRef = useRef<HTMLDivElement>(null)
  const [menus, setMenus] = useState<HTMLDivElement | null>(null)
  useEffect(() => {
    const pill = boxRef.current?.firstElementChild
    if (!pill || !menus) return
    const gap = 9 // --eu-gap: twice above and below the pill, once over the menus' box
    const shown = cardRef.current
    const fit = new ResizeObserver(() => window.eurus?.inputFit(pill.clientHeight + 4 * gap + (menus.offsetHeight && menus.offsetHeight + gap) + (shown ? shown.offsetHeight + gap : 0)))
    fit.observe(pill)
    if (shown) fit.observe(shown)
    fit.observe(menus)
    return () => fit.disconnect()
  }, [inCall, capturing, carded, menus])
  return (
    <div className="eu-compact" {...dragHandlers}>
      <Framed />
      {card && <div ref={cardRef} className="eu-box eu-compact-card">{card}</div>}
      <div ref={setMenus} className="eu-box eu-compact-menus" />
      <div ref={boxRef} className="eu-box eu-dock">
        {capture || (inCall ? <VoiceBar micOn={micOn} voiceStatus={voiceStatus} onText={onText} onEnd={onEnd} onExpand={onExpand} /> : composer(menus))}
      </div>
    </div>
  )
}

const DictationTimer: React.FC<{ start: number }> = ({ start }) => {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 500)
    return () => clearInterval(id)
  }, [])
  const secs = Math.max(0, Math.floor((now - start) / 1000))
  return <>{String(Math.floor(secs / 60)).padStart(2, '0')}:{String(secs % 60).padStart(2, '0')}</>
}

/** An attached image as the file sent to Eurus: at most `IMAGE_SIDE` px on its longer side (her
 *  own limit, `files.max_image_side`), re-encoded as JPEG when it had to shrink. */
const IMAGE_SIDE = 1568
const IMAGE_UPLOAD_MS = 20_000
async function shrinkImage(a: Attachment): Promise<File> {
  const bytes = Uint8Array.from(atob(a.data!), (c) => c.charCodeAt(0))
  const original = new File([bytes], a.name, { type: a.mimeType })
  if (a.mimeType === 'image/gif') return original
  try {
    const bmp = await createImageBitmap(original)
    const scale = IMAGE_SIDE / Math.max(bmp.width, bmp.height)
    if (scale >= 1) return original
    const canvas = new OffscreenCanvas(Math.round(bmp.width * scale), Math.round(bmp.height * scale))
    canvas.getContext('2d')!.drawImage(bmp, 0, 0, canvas.width, canvas.height)
    const blob = await canvas.convertToBlob({ type: 'image/jpeg', quality: 0.88 })
    return new File([blob], a.name, { type: 'image/jpeg' }) // same name: the text mentions it
  } catch {
    return original
  }
}

// Eurus' text box. It owns the draft's subscription (`lib/drafts`), so a keystroke re-renders
// this box only, not the window with the transcript, sidebar and details.
const EurusComposer: React.FC<{
  inputRef: React.RefObject<HTMLTextAreaElement | null>
  clipboardHistory: ClipboardData[]
  beforeSend: (text: string) => string
  dictating: boolean; interim: string; micOn: boolean; isConnected: boolean; voiceAvailable: boolean
  launch: LauncherStatus | null; voiceStatus: string
  attachments: Attachment[]; setAttachments: React.Dispatch<React.SetStateAction<Attachment[]>>
  attachPaths: (paths?: string[]) => void; pasteFiles: (files: FileList | File[]) => void; dictationControls: React.ReactNode
  startDictation: () => void; startCall: () => void; cancelDictation: () => void
  commands: Record<string, () => void>; slashItems: SlashCommand[]; pickSlash: (name: string) => void; onSlash: () => void
  /** In the compact view: a button to open the normal window, and typing keeps it compact. */
  compact?: boolean
  /** The compact view's box for the menus, over the text box's own. */
  menuBox?: HTMLElement | null
  called?: boolean; connect?: () => Promise<boolean>; onSent?: () => void
}> = ({ inputRef, clipboardHistory, beforeSend, dictating, interim, micOn, isConnected, voiceAvailable, launch, voiceStatus,
  attachments, setAttachments, attachPaths, pasteFiles, dictationControls, startDictation, startCall, cancelDictation,
  commands, slashItems, pickSlash, onSlash, compact, menuBox, called, connect, onSent }) => {
  const textBoxRef = useRef<HTMLDivElement>(null)
  // The compact view writes from the right. While dictating the mirror draws the text: the textarea
  // has no grey guess, so right-aligned its words would sit on top of it.
  const mirrored = compact && dictating
  const { value, setValue, handleSend, handleKeyDown, waiting } =
    useMessageComposer({
      inputRef, canSend: voiceAvailable, beforeSend, connect, onSent,
      onEscape: () => called ? window.eurus?.barDone('back') : window.eurus?.inputCollapse(),
    })
  const canSend = voiceAvailable || !!connect
  const connection = waiting ? 'Conectando…' : called && voiceStatus === 'error' ? 'Sin conexión' : null
  const slash = useSlashMenu(value, slashItems, (c) => pickSlash(c.name))
  const mention = useMentions(value, setValue, {
    attached: attachments, attach: attachPaths, detach: (path) => setAttachments((p) => p.filter((a) => a.path !== path)),
  })
  const takeClip = (clip: ClipboardData) => {
    if (clip.type === 'image') pasteFiles([new File([imageBlob(clip.content)], 'Imagen copiada.png', { type: 'image/png' })])
    setValue(clip.type === 'image' ? '' : clip.content)
    inputRef.current?.focus()
  }
  const clips = useClipMenu(value, !!compact && !dictating, clipboardHistory, () => { setValue(''); window.eurus?.barDone('back') }, takeClip)
  const open = useOpenMenu(value, !!compact && !dictating && !attachments.length && !clips.open, handleSend, () => setValue(''))
  useEffect(() => {
    if (!called) return
    inputRef.current?.focus()
    inputRef.current?.select()
  }, [called, inputRef])
  useEffect(() => { if (value === '/') onSlash() }, [value === '/']) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const box = textBoxRef.current
    // Follow the end of the text while typing at the end, and always while dictating.
    const atEnd = document.activeElement === inputRef.current && inputRef.current?.selectionEnd === value.length
    if (box && (atEnd || micOn)) box.scrollTop = box.scrollHeight
  }, [value, interim, micOn]) // eslint-disable-line react-hooks/exhaustive-deps

  const handleInputKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    // While dictating, Esc cancels the dictation instead of collapsing the input.
    if (dictating && e.key === 'Escape') {
      e.preventDefault()
      cancelDictation()
      return
    }
    // Fixed slash commands: app windows and `/new` run here instead of being sent.
    const fixed = commands[value.trim().toLowerCase()]
    if (e.key === 'Enter' && fixed) {
      e.preventDefault()
      setValue('')
      fixed()
      return
    }
    if (called && e.key === 'Escape' && clips.menu) window.eurus?.barDone('back')
    if (clips.onKeyDown(e)) return
    if (e.key === 'Enter' && e.metaKey) {
      e.preventDefault()
      handleSend()
      return
    }
    if (called && e.key === 'Enter' && !value.trim()) {
      e.preventDefault()
      startCall()
      return
    }
    if (called && e.key === 'Escape' && open.menu) window.eurus?.barDone('back')
    if (slash.onKeyDown(e) || mention.onKeyDown(e) || open.onKeyDown(e)) return
    // Fire orb impulse on printable keys & backspace
    if (e.key.length === 1 || e.key === 'Backspace') {
      const code = e.key === 'Backspace' ? 8 : e.key.charCodeAt(0)
      keyImpulseRef.energy = Math.min(keyImpulseRef.energy + 0.15, 1.5)
      keyImpulseRef.spike = 0.7 + Math.random() * 0.3
      keyImpulseRef.angle = (code * 2.39996) % (Math.PI * 2)
    }

    handleKeyDown(e)
  }

  const menus = <>{slash.menu}{mention.menu}{clips.menu}{open.menu}</>
  return (
    <div className="eu-well eu-pill">
      <AttachmentTray items={attachments} onRemove={(i) => setAttachments((p) => p.filter((_, j) => j !== i))} onClear={() => setAttachments([])} />

      {menuBox ? createPortal(menus, menuBox) : menus}
      <div className="eu-pill-row" data-dictating={dictating}>
        {compact && !dictating && (
          <button className="eu-ghost" onClick={() => window.eurus?.inputExpand()} title="Abrir la conversación">
            <Maximize2 size={15} strokeWidth={1.5} />
          </button>
        )}
        {!dictating && (
          <button className="eu-ghost" onClick={() => attachPaths()} title="Adjuntar archivos (o arrástralos aquí)">
            <Plus size={18} strokeWidth={1.5} />
          </button>
        )}
        {/* Textarea over a mirror of its text: the mirror sizes the box and draws the
            grey dictation guess right after the confirmed text. */}
        {/* Up to 5 lines; beyond that it scrolls, with a top fade once scrolled. */}
        <div ref={textBoxRef} className="eu-text"
          onScroll={(e) => { e.currentTarget.dataset.scrolled = String(e.currentTarget.scrollTop > 0) }}
          style={{
            minHeight: 30, maxHeight: 8 + 22 * 5, overflowY: 'auto', scrollbarWidth: 'none',
            display: 'grid', fontSize: '14px', lineHeight: '22px', padding: '4px 4px',
            textAlign: compact ? 'right' : undefined,
          }}>
          <div aria-hidden style={{
            gridArea: '1 / 1', whiteSpace: 'pre-wrap', overflowWrap: 'anywhere',
            color: mirrored ? 'rgb(var(--ink) / 0.92)' : 'transparent', pointerEvents: 'none',
          }}>
            {withMentions(value, attachments.map((a) => a.name), true)}
            {interim && <span style={{ color: 'var(--color-fg-faint)' }}>{value && !/\s$/.test(value) ? ' ' : ''}{interim}</span>}
            {'​'}
          </div>
          <textarea ref={inputRef} rows={1} value={value} onChange={(e) => setValue(e.target.value)}
            onKeyDown={handleInputKeyDown}
            // Pasted screenshots attach like dropped ones; plain text pastes as usual.
            onPaste={(e) => { if (e.clipboardData.files.length) { e.preventDefault(); pasteFiles(e.clipboardData.files) } }}
            // Clicking the orb doesn't activate Eurus: without the keyboard, ask for it.
            onPointerDown={() => { if (!document.hasFocus()) { if (compact) window.eurus?.inputFocus(); else window.eurus?.inputExpand() } }}
            placeholder={interim ? '' : called ? 'Abre algo o pregúntame…' : 'Pregúntame lo que quieras…'}
            className="eu-input"
            style={{
              gridArea: '1 / 1', height: '100%', overflow: 'hidden', overflowWrap: 'anywhere',
              background: 'transparent', color: mirrored ? 'transparent' : 'rgb(var(--ink) / 0.92)',
              textAlign: 'inherit', fontSize: 'inherit', lineHeight: 'inherit', fontFamily: 'inherit',
              outline: 'none', border: 'none', cursor: 'text', resize: 'none', padding: 0,
            }} />
        </div>
        {dictating ? (
          dictationControls
        ) : (
          <>
            {/* Latest clipboard item only, and only while there is nothing written. */}
            {!value && <ClipboardSuggestions items={clipboardHistory.slice(0, 1)} onAttach={takeClip} maxTruncate={14} size="sm" />}
            <button className="eu-ghost" disabled={!isConnected} onClick={startDictation} title="Dictar">
              <Mic size={16} strokeWidth={1.5} />
            </button>
            {connection && <span className="eu-hint" role="status">{connection}</span>}
            {/* One round button: send what is written, or talk. */}
            {value.trim() ? (
              <button className="eu-send" onClick={handleSend} disabled={!canSend || waiting} title={canSend ? 'Enviar' : 'Eurus no está conectado'}>
                <ArrowUp size={16} strokeWidth={2} />
              </button>
            ) : (
              <CallButton className="eu-send" launch={launch} connecting={voiceStatus === 'connecting'} onCall={() => startCall()} />
            )}
          </>
        )}
      </div>
    </div>
  )
}

const InputWindow: React.FC = () => {
  useTheme()
  const { assistantState, clipboardHistory } = useSharedState()
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const dragHandlers = useNativeDrag()
  const expanded = assistantState === 'listening' // the normal window; otherwise, the compact view
  const [attachments, setAttachments] = useState<Attachment[]>([])
  // Startup of the local LiveKit server and the voice agent (launcher.rs). Shown over the card
  // while it runs, kept on failure until clicked; the room is joined only after it.
  const [launch, setLaunch] = useState<LauncherStatus | null>(null)
  const [showLaunch, setShowLaunch] = useState(false)
  useEffect(() => {
    window.eurus?.launcherStatus().then(setLaunch)
    return window.eurus?.onLauncherLog(setLaunch)
  }, [])
  // Keyed on the steps, not the health that also comes on `launcher:log`.
  const launchLines = launch?.lines.length ?? 0
  useEffect(() => {
    if (!launchLines) return setShowLaunch(false)
    setShowLaunch(true)
    if (launch?.running || launch?.failed) return
    const t = setTimeout(() => setShowLaunch(false), 2500)
    return () => clearTimeout(t)
  }, [launchLines, launch?.running, launch?.failed]) // eslint-disable-line react-hooks/exhaustive-deps
  const link = useLiveKit()
  const { room, error: voiceError, setMicEnabled, setOutputMode, setDictation, setAwake, brainEvents, resetVoiceContext, clearBrainEvents } = link
  // The mic. LiveKit connection is separate — Eurus stays connected even when mic is off.
  const [micOn, setMicOn] = useState(false)
  const { status: voiceStatus, connect: voiceConnect, disconnect: voiceDisconnect, reconnect: voiceReconnect } = useRejoin(link, {
    launch, micOn,
    openMic: () => openMic(),
    onGiveUp: () => { setNotice('No se pudo volver a conectar con Eurus'); void stopMic() },
    onServerBack: () => { if (callWanted.current) void startCall(false) },
  })
  const isConnected = voiceStatus === 'connected'
  // In a call (from the moment it is asked for): the voice bar takes the text box's place.
  const [inCall, setInCall] = useState(false)
  const [busy, setBusy] = useState(false) // Eurus is thinking or at work
  // Sidebar (conversations and agents), as the user left it.
  const [sideOpen, setSideOpen] = useState(() => localStorage.getItem('eurus.sidebar') !== '0')
  useEffect(() => localStorage.setItem('eurus.sidebar', sideOpen ? '1' : '0'), [sideOpen])
  useEffect(() => window.eurus?.onSidebarOpen(() => setSideOpen(true)), [])
  // Right bar (details of whoever is in view), as the user left it.
  const [infoOpen, setInfoOpen] = useState(() => localStorage.getItem('eurus.infobar') === '1')
  const [infoSlot, setInfoSlot] = useState<HTMLDivElement | null>(null) // where an agent's details go
  useEffect(() => localStorage.setItem('eurus.infobar', infoOpen ? '1' : '0'), [infoOpen])
  // Tasks share that side: one of the two bars at a time, and which one is remembered.
  const [asideTab, setAsideTab] = useState<'info' | 'tasks'>(() => localStorage.getItem('eurus.aside') === 'tasks' ? 'tasks' : 'info')
  useEffect(() => localStorage.setItem('eurus.aside', asideTab), [asideTab])
  const tasksOpen = infoOpen && asideTab === 'tasks'
  const detailsOpen = infoOpen && asideTab === 'info'
  const showDetails = () => { setInfoOpen(!detailsOpen); setAsideTab('info') }
  const showTasks = () => { setInfoOpen(!tasksOpen); setAsideTab('tasks'); setListing(true) }
  const listTasks = () => { setInfoOpen(true); setAsideTab('tasks'); setListing(true) }
  const [capturing, setCapturing] = useState(false)
  const capture = capturing && <CaptureBar onClose={() => setCapturing(false)} />
  // The task whose details take the right side: the one picked in the list, or that of the session in
  // view. The pane never changes for it. `listing`: the tasks' side shows the list, not the details.
  const [taskRef, setTaskRef] = useState<string | null>(null)
  const [listing, setListing] = useState(true)
  // Where question cards go: here while the chat is in view, else the confirmation window.
  const [shown, setShown] = useState(!document.hidden)
  useEffect(() => {
    const seen = () => setShown(!document.hidden)
    document.addEventListener('visibilitychange', seen)
    return () => document.removeEventListener('visibilitychange', seen)
  }, [])
  // A short note in the header (compacting, a conversation that did not open).
  const [notice, setNotice] = useState<string | null>(null)
  useEffect(() => {
    if (!notice || notice.endsWith('…')) return
    const t = setTimeout(() => setNotice(null), 4000)
    return () => clearTimeout(t)
  }, [notice])
  // A code agent's session in the conversation's place (picked in the sidebar); null = Eurus.
  // One that ends, or that the ACP host no longer has, gives the place back to Eurus.
  const everyAgent = useAgents(true)
  const agents = useMemo(() => everyAgent.filter(isWork), [everyAgent])
  const [agentId, setAgentId] = useState<string | null>(null)
  const picked = everyAgent.find((a) => a.session === agentId) ?? null
  const agent = picked?.mosaic ? null : picked
  const watching = !!agent && !isWork(agent) // a routine that runs: nothing to change there yet
  const inMosaic = picked?.mosaic ? picked.session : null
  useEffect(() => { if (inMosaic) { window.eurus?.panelShow(inMosaic); setAgentId(null) } }, [inMosaic])
  useEffect(() => { if (!agent) window.eurus?.agentViewEnd() }, [!agent]) // eslint-disable-line react-hooks/exhaustive-deps
  const openSession = (session: string | null) => {
    const task = agents.find((a) => a.session === session)?.task ?? null
    setTaskRef((now) => task ?? (tasksOpen && !listing ? now : null)) // details being read stay
    setAgentId(session)
    // With the bar hidden, only entering another task's session brings it back.
    if (!infoOpen && task && task !== agent?.task) showTask(task)
  }
  // Stable: the chat's bubbles get it by context.
  const showTask = useCallback((ref: string) => { setTaskRef(ref); setInfoOpen(true); setAsideTab('tasks'); setListing(false) }, [])
  // Eurus or a notice takes the user to a task: its session too, if it has one.
  const openTask = (ref: string, focus?: string) => {
    // What is missing in a code session is answered there.
    const code = focus ? agents.find((a) => a.task === ref && a.kind === 'code' && a.state === 'waiting_answer') : undefined
    const session = code ?? agents.find((a) => a.task === ref && a.kind === 'task')
    showTask(ref)
    if (session) setAgentId(session.session)
  }
  const openTaskRef = useRef(openTask)
  openTaskRef.current = openTask
  useEffect(() => window.eurus?.onTasksOpen(({ ref, focus }) => openTaskRef.current(ref, focus)), [])
  const newAgent = () => window.eurus?.chatNew()
  const openSessionRef = useRef(openSession)
  openSessionRef.current = openSession
  useEffect(() => window.eurus?.onAgentViewOpen(({ session, error }) => {
    openSessionRef.current(session)
    if (error) setNotice(`No se pudo abrir la sesión: ${error}`)
  }), [])
  // The text box in view: Eurus' or the session's (each keeps its draft while another is shown).
  const draftKey = agent && expanded ? agent.session : EURUS_DRAFT // the compact view's is always Eurus'
  const agentAttach = useRef<((paths?: string[]) => void) | null>(null)
  // Dictation guess not yet confirmed by the STT, drawn in grey after the text.
  const [interim, setInterim] = useState('')
  const [showMap, setShowMap] = useState(false)
  // Local log of typed messages routed to the voice agent — merged with
  // agent transcriptions in ConversationTranscript for the visible thread.
  const [voiceUserMessages, setVoiceUserMessages] = useState<UserSentMessage[]>([])
  const [spoken, setSpoken] = useState<SpokenHistory>({ user: [], agent: [] })
  // restore-desktop-state: Eurus' lines from the saved transcript, shown before the live ones;
  // `clearedAt` hides what LiveKit still holds after «limpiar»; nothing is saved before hydrating.
  const [restoredAgent, setRestoredAgent] = useState<SegmentLike[]>([])
  const [restoredTools, setRestoredTools] = useState<BrainEvent[]>([])
  const [clearedAt, setClearedAt] = useState(0)
  const [hydrated, setHydrated] = useState(false)
  useEffect(() => {
    window.eurus?.transcriptGet().then((saved) => {
      const list = Array.isArray(saved) ? saved : []
      setVoiceUserMessages((prev) => [
        ...list.flatMap((m, i) => (m.role === 'user' ? [{ id: `restored-${i}`, text: m.text, timestamp: m.at }] : [])),
        ...prev.filter((m) => !m.id.startsWith('restored-')), // StrictMode runs this twice in dev
      ])
      setRestoredAgent(list.flatMap((m, i) => (m.role === 'agent' ? [{ id: `restored-${i}`, text: m.text, final: true, firstReceivedTime: m.at }] : [])))
      setRestoredTools(list.flatMap((m, i) => (m.role === 'tool' && m.tool ? [toolEvent(m.tool, m.at, i)] : [])))
    }).catch(() => {}).finally(() => setHydrated(true))
  }, [])
  const spokenAll = useMemo<SpokenHistory>(() => {
    const after = (seg: SegmentLike) => (seg.firstReceivedTime ?? seg.lastReceivedTime ?? 0) >= clearedAt
    return { user: spoken.user.filter(after), agent: [...restoredAgent, ...spoken.agent.filter(after)] }
  }, [spoken, restoredAgent, clearedAt])
  const allBrainEvents = useMemo(() => [...restoredTools, ...brainEvents], [restoredTools, brainEvents])
  const eurusMessages = useEurusMessages(voiceUserMessages, spokenAll.user, spokenAll.agent, allBrainEvents)
  // Voice mode (compact view): the last `info` card of Eurus' latest reply, until it is closed or
  // a reply without one comes. Only replies begun after mounting, not a restored conversation's.
  // ponytail: told apart by the reply's start time; a live card added to a restored reply (no user
  // turn in between) is not shown. Mark live parts if that ever matters.
  const mountedAt = useRef(Date.now())
  const [closedCard, setClosedCard] = useState<string | null>(null)
  const voiceCard = useMemo(() => {
    const last = [...eurusMessages].reverse().find((m) => m.role === 'agent')
    if (!last || (last.ts ?? 0) < mountedAt.current) return null
    for (const p of [...last.parts].reverse()) {
      const card = p.type === 'text' ? lastInfoCard(p.text) : null
      if (card) return { id: `${last.id}:${card.title}`, card }
    }
    return null
  }, [eurusMessages])
  useEffect(() => {
    if (!hydrated) return
    const t = setTimeout(() => {
      const saved: SavedMessage[] = eurusMessages.flatMap((m) => {
        if (m.role === 'system') return []
        const text = m.parts.flatMap((p) => (p.type === 'text' ? [p.text] : [])).join('\n').trim()
        // Its tool calls too, with their details, so a restart shows the same cards.
        const tools: SavedMessage[] = m.parts.flatMap((p) => p.type === 'tool_call' ? [{
          role: 'tool' as const, text: p.title, at: (p._raw as BrainEvent | undefined)?.ts ?? m.ts ?? 0,
          tool: {
            id: p.toolCallId, name: p.title, args: p.rawInput, status: p.status,
            output: typeof p.rawOutput === 'string' ? p.rawOutput.slice(0, TOOL_OUTPUT_KEPT) : undefined,
          },
        }] : [])
        return [...(text ? [{ role: m.role, text, at: m.ts ?? 0 }] : []), ...tools]
      })
      window.eurus?.transcriptSet(saved) // Rust keeps the last MAX_MESSAGES
    }, 500)
    return () => clearTimeout(t)
  }, [eurusMessages, hydrated])
  // Typed text only ever goes to Eurus; agents get theirs in their panel's own box.
  const [voiceAvailable, setVoiceAvailable] = useState(false)
  const addAttachments = (items: Attachment[]) =>
    setAttachments((prev) => [...prev, ...items.filter((a) => !a.path || !prev.some((p) => p.path === a.path))])
  // Finder drops and the picker give paths; pasted screenshots come as files.
  const attachPaths = (paths?: string[]) => { window.eurus?.filesAttach(paths).then((a) => { if (a.length) addAttachments(a) }).catch(() => {}) }
  // On send: images into Eurus' context (topic `eurus.image`, before the text so the agent waits
  // for them), only the names in the text; `acp.send` with `attachments` forwards them to an agent.
  const justSent = useRef<Attachment[]>([])
  // Images go one after another, already at the size Eurus uses (big photos sent together got
  // lost); the text waits for them, so they are in her context when it arrives.
  const imagesSent = useRef<Promise<unknown>>(Promise.resolve())
  const sendAttachments = (text: string) => {
    if (!attachments.length) return text
    imagesSent.current = attachments.filter((a) => a.data && a.mimeType).reduce((prev, a) => prev
      .then(() => shrinkImage(a))
      .then((file) => Promise.race([ // a stuck upload must not hold the text back for good
        room.localParticipant.sendFile(file, { topic: 'eurus.image' }),
        new Promise((_, fail) => setTimeout(() => fail(new Error('timeout')), IMAGE_UPLOAD_MS)),
      ]))
      .catch((err) => console.warn('[LiveKit] sendFile failed:', a.name, err)), imagesSent.current)
    justSent.current = attachments // they ride with the text as metadata, never in it
    setAttachments([])
    return text
  }
  // Flows as written commands (D11): names from Eurus' `flowList`, read when a `/` starts.
  const [flowNames, setFlowNames] = useState<string[]>([])
  const flowNamesRef = useRef<string[]>([])
  // Eurus' skills as written commands: `/skill args` becomes a request to use it (`skillList`).
  const [skills, setSkills] = useState<{ name: string; description: string }[]>([])
  const skillNamesRef = useRef<string[]>([])
  const loadSkills = () => {
    window.eurus?.agentRpc('skillList', {}).then((r) => {
      const list = (r as { skills?: { name: string; description: string }[] } | null)?.skills
      if (!Array.isArray(list)) return
      skillNamesRef.current = list.map((s) => s.name)
      setSkills(list)
    }).catch(() => {})
  }
  const commands: Record<string, () => void> = {
    ...APP_COMMANDS,
    '/new': () => { openSession(null); resetVoiceContext().finally(() => clearConversationLocal()) },
    '/compact': () => compact(),
    '/historial': () => setSideOpen(true),
    '/mapa': () => setShowMap((v) => !v),
    '/tarea': () => setCapturing(true),
  }
  const loadFlows = () => {
    window.eurus?.agentRpc('flowList', {}).then((r) => {
      const flows = (r as { flows?: { name: string; errors?: object }[] } | null)?.flows
      if (!Array.isArray(flows)) return
      const names = flows.filter((f) => !Object.keys(f.errors ?? {}).length).map((f) => f.name)
      flowNamesRef.current = names
      setFlowNames(names)
    }).catch(() => {})
  }
  const beforeSend = (text: string) => sendAttachments(asSkillCommand(asFlowCommand(text, flowNamesRef.current), skillNamesRef.current))
  const slashItems: SlashCommand[] = [
    ...Object.keys(commands).map((c) => ({ name: c.slice(1), description: COMMAND_HELP[c] })),
    ...flowNames.map((name) => ({ name, description: 'Lanzar este flujo' })),
    ...skills,
  ].filter((c, i, all) => all.findIndex((x) => x.name === c.name) === i) // a command wins over a flow, a flow over a skill
  const pickSlash = (name: string) => {
    const app = commands[`/${name}`]
    if (app) { setDraft(EURUS_DRAFT, ''); app() }
    else { setDraft(EURUS_DRAFT, `/${name} `); inputRef.current?.focus() }
  }

  useEffect(() => {
    if (expanded && !inCall && !capturing) inputRef.current?.focus()
  }, [expanded, inCall, capturing])

  // Receive typed messages that main has redirected to the voice agent.
  // We publish them via LiveKit text stream on the standard `lk.chat` topic
  // so AgentSession picks them up the same way as transcribed speech, and
  // append them to the local conversation log so they show up in the thread.
  useEffect(() => {
    const off = window.eurus?.onInputSendToVoice(async (text: string) => {
      if (!text) return
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
      // Attachments: chips in the thread; for Eurus the other files' names go as a text-stream
      // attribute (the images reach it on `eurus.image`). Taken now, before waiting: a message
      // sent meanwhile has its own.
      const sent = justSent.current
      justSent.current = []
      const uploads = imagesSent.current
      const images = sent.flatMap((a) => (a.data && a.mimeType ? [{ data: a.data, mimeType: a.mimeType, name: a.name }] : []))
      const files = sent.filter((a) => !a.data).map((a) => a.name)
      setVoiceUserMessages((prev) => [...prev, { id, text, timestamp: Date.now(), images: images.length ? images : undefined, files: files.length ? files : undefined }])
      await uploads // in the thread already; the text reaches Eurus after its images
      room.localParticipant
        .sendText(text, { topic: 'lk.chat', ...(sent.length && { attributes: { 'eurus.attachments': JSON.stringify(sent.map((a) => ({ name: a.name, ...(a.path && { path: a.path }) }))) } }) })
        .catch((err) => console.warn('[LiveKit] sendText failed:', err))
    })
    return () => { off?.() }
  }, [room])

  useEffect(() => {
    window.eurus?.routingGet().then((info) => { if (info) setVoiceAvailable(info.voiceAvailable) })
    const off = window.eurus?.onRoutingChanged((info) => setVoiceAvailable(info.voiceAvailable))
    return () => { off?.() }
  }, [])

  // Re-focus input when the OS returns focus to this window
  useEffect(() => {
    const onFocus = () => {
      inputRef.current?.focus()
    }
    window.addEventListener('focus', onFocus)
    return () => window.removeEventListener('focus', onFocus)
  }, [])

  const hasConversation = eurusMessages.length > 0
  const cardRef = useRef<HTMLDivElement>(null)
  const dragging = useFileDrop(cardRef, (paths) => (agentAttach.current ?? attachPaths)(paths))

  // The app opens already in the call (in the view it was left in: windows::create_input).
  useEffect(() => { startCall(false) }, []) // eslint-disable-line react-hooks/exhaustive-deps

  // Connection state for Settings → LiveKit, which also drives it from there.
  useEffect(() => {
    window.eurus?.livekitStatus({ status: voiceStatus, error: voiceError })
  }, [voiceStatus, voiceError])
  const livekitControl = useRef<(action: 'connect' | 'disconnect' | 'reconnect') => void>(() => {})
  livekitControl.current = (action) => {
    if (action === 'connect') { startCall(); return }
    if (action === 'disconnect') { endCall(); return }
    // Fresh room, same mic: Eurus loads its settings per session (main resumes the conversation).
    void voiceReconnect()
  }
  useEffect(() => window.eurus?.onLivekitCommand((action) => livekitControl.current(action)), [])

  // Mirror micOn into the voice data ref so CubeCanvas can render a persistent
  // listening look while the user has the mic on, even if the agent is silent.
  useEffect(() => {
    voiceDataRef.userMicOn = micOn
    document.documentElement.dataset.mic = String(micOn)
    return () => { voiceDataRef.userMicOn = false }
  }, [micOn])

  // After finishing a dictation its last phrase is still on its way: `[]` until Eurus says which
  // ones are left, then those; null = nothing else gets written.
  const [dictationTail, setDictationTail] = useState<string[] | null>(null)
  const cutTail = useCallback(() => setDictationTail(null), [])
  useEffect(() => {
    if (!dictationTail) return
    const timer = setTimeout(cutTail, dictationTail.length ? 1000 : 4500)
    return () => clearTimeout(timer)
  }, [dictationTail, cutTail])

  // Eurus answers in text only while the user chats with it by keyboard (mic off).
  useEffect(() => {
    if (voiceStatus !== 'connected') return
    setOutputMode(micOn || dictationTail ? 'voice' : 'text') // text mode drops the phrase being transcribed
  }, [micOn, !dictationTail, voiceStatus, setOutputMode]) // eslint-disable-line react-hooks/exhaustive-deps

  // Mic on outside a call = dictation: Eurus transcribes into the text box, never answers.
  const dictating = micOn && !inCall
  useEffect(() => {
    if (voiceStatus !== 'connected') return
    let current = true
    setDictation(dictating).then((phrases) => {
      if (current && !dictating && phrases) setDictationTail((t) => t && (phrases.length ? phrases.map((p) => p.trim()) : null))
    })
    return () => { current = false }
  }, [dictating, voiceStatus, setDictation])

  // Dictation session: when it started (timer) and the text before it (Cancelar restores it).
  const [dictationStart, setDictationStart] = useState<number | null>(null)
  const dictationBase = useRef('')
  useEffect(() => {
    if (dictating) {
      dictationBase.current = getDraft(draftKey) // snapshot only on start, hence left out of deps
      setDictationStart(Date.now())
      cutTail()
    } else {
      setDictationStart(null)
    }
  }, [dictating]) // eslint-disable-line react-hooks/exhaustive-deps

  // A dictation to an agent started during a call goes back to it, with the mic as it was.
  const callAfterDictation = useRef<{ mic: boolean } | null>(null)
  const endDictation = async (keepTail: boolean) => {
    setDictationTail(keepTail ? [] : null)
    const call = callAfterDictation.current
    callAfterDictation.current = null
    if (call) {
      setInCall(true)
      callWanted.current = true
      await setMicEnabled(call.mic)
    } else await stopMic()
    cardRef.current?.querySelector('textarea')?.focus()
  }
  const finishDictation = () => endDictation(true)
  const dictatingRef = useRef(dictating), endRef = useRef(endDictation)
  useEffect(() => { dictatingRef.current = dictating; endRef.current = endDictation })
  // Each view and each session has its own text box: a dictation ends with the one it started in.
  useEffect(() => () => { cutTail(); if (dictatingRef.current) endRef.current(false) }, [expanded, agent?.session, cutTail])

  const cancelDictation = async () => {
    await endDictation(false)
    setDraft(draftKey, dictationBase.current)
  }

  // Mic and text mode from outside the orb (shortcuts, the menu, entering immersive mode).
  const micControl = useRef({ on: () => {}, talk: () => {}, toggle: () => {}, text: () => {}, mute: () => {}, unmute: () => {} })
  micControl.current = {
    on: () => { if (!micOn) startCall() },
    talk: () => { setCapturing(false); void talk() },
    toggle: () => { micOn ? stopMic() : startCall() },
    // Cmd+Shift+T: into the text box of the view in use (ending a call); from the normal
    // window's, to the compact view.
    text: () => { expanded && !inCall ? window.eurus?.inputCollapse() : openText() },
    // AirPods stem press (app/airpods.rs), in a call, like the iPhone app: mute turns the mic
    // off; unmute turns it on and wakes Eurus. A press repeating the mic's state is ignored.
    mute: () => { if (micOn && room.localParticipant.isMicrophoneEnabled) setMicEnabled(false) },
    unmute: () => {
      if (!micOn || room.localParticipant.isMicrophoneEnabled) return
      setMicEnabled(true).then(() => setAwake(true))
    },
  }
  useEffect(() => {
    const off = window.eurus?.onInputMic((action) => micControl.current[action]())
    return () => { off?.() }
  }, [])

  // Mic off, still in the room with Eurus: ends the call or the dictation.
  const callWanted = useRef(false)
  const stopMic = async () => {
    callWanted.current = false
    setInCall(false)
    setMicOn(false)
    await setMicEnabled(false)
  }

  const openMic = async () => {
    if (await setMicEnabled(true)) return setMicOn(true)
    setNotice('No se pudo abrir el micrófono')
    await stopMic()
  }

  // To the text box, in the view in use; a call ends first (its box mounts then, and is focused).
  const focusText = useRef(false)
  useEffect(() => {
    if (inCall || !focusText.current) return
    focusText.current = false
    inputRef.current?.focus()
  }, [inCall])
  const openText = () => {
    if (expanded) window.eurus?.inputExpand()
    else window.eurus?.inputFocus()
    focusText.current = inCall
    if (!inCall) inputRef.current?.focus()
    return stopMic()
  }

  // Mic button of the text box = dictation into it.
  const startDictation = () => openMic()

  const dictateToAgent = async () => {
    callAfterDictation.current = inCall ? { mic: room.localParticipant.isMicrophoneEnabled } : null
    setInCall(false)
    await startDictation()
  }

  // The call, in whichever view is open: the room and the mic. Hanging up, or going back to the
  // text box, while it connects cancels it.
  const startCall = async (wake = true) => {
    callWanted.current = true
    setInCall(true)
    wakeIntent.current = wake
    if (!isConnected && !(await voiceConnect())) return setInCall(false)
    if (!callWanted.current) return
    await openMic()
  }

  const [called, setCalled] = useState(false)
  useEffect(() => window.eurus?.onBarCalled(setCalled), [])
  useEffect(() => { if (called) setCapturing(false) }, [called])
  // The bar the voice shortcut brought goes back when the call ends; if it could not connect,
  // after leaving time to read why.
  useEffect(() => {
    if (inCall) return
    const timer = setTimeout(() => window.eurus?.barDone('hungup'), callWanted.current ? 4000 : 0)
    return () => clearTimeout(timer)
  }, [inCall])
  const talk = async () => {
    await startCall()
    if (inCall) void setAwake(true)
  }
  const sentFromBar = () => window.eurus?.barDone(inCall ? 'back' : 'answer')

  // Hang up: mic off and out of the room (Eurus ends its session).
  const endCall = async () => {
    await stopMic()
    await voiceDisconnect()
  }

  // The whole history; a click goes back to one conversation as it was (Eurus loads it too).
  const { items: conversations, load: loadConversations } = useConversations()
  const [opening, setOpening] = useState<string | null>(null)
  const muteResets = useRef(0)
  const showSaved = (saved: Saved[]) => {
    const at = (m: Saved) => m.at * 1000
    setVoiceUserMessages(saved.flatMap((m, i) => (m.role === 'user' ? [{ id: `restored-${i}`, text: m.text, timestamp: at(m) }] : [])))
    setRestoredAgent(saved.flatMap((m, i) => (m.role === 'assistant' ? [{ id: `restored-${i}`, text: m.text, final: true, firstReceivedTime: at(m) }] : [])))
    setRestoredTools(saved.flatMap((m, i) => (m.role === 'tool' && m.tool ? [toolEvent(m.tool, at(m), i)] : [])))
  }
  const openConversation = async (id: string) => {
    setOpening(id)
    setAgentId(null)
    setTaskRef(null)
    muteResets.current = Infinity
    const r = (await window.eurus?.agentRpc('conversationResume', { id }).catch(() => null)) as { ok?: boolean } | null
    const saved = r?.ok ? await readConversation(id) : null
    if (r?.ok) {
      clearConversationLocal()
      if (saved) showSaved(saved)
    } else setNotice('No se pudo abrir esa conversación')
    muteResets.current = Date.now() + 2000
    setOpening(null)
    loadConversations()
  }
  useEffect(() => { if (hasConversation) loadConversations() }, [eurusMessages.length === 0]) // eslint-disable-line react-hooks/exhaustive-deps
  // `/compact`: Eurus goes on from a summary; the conversation stays whole on disk and here.
  const compact = async () => {
    setNotice('Compactando…')
    const r = (await window.eurus?.agentRpc('conversationCompact', {}).catch(() => null)) as { code?: string } | null
    setNotice({ compacted: 'Compactada: Eurus sigue desde el resumen', empty: 'Aún no hay nada que compactar', busy: 'Eurus está ocupado: prueba en un momento', unsupported: 'Con un modelo realtime aún no se puede compactar' }[r?.code ?? ''] ?? 'No se pudo compactar')
  }

  // The menu bar (src-tauri/src/app/menu.rs): the items that act on this window's state. A ref
  // keeps the latest handlers, so the listener is registered once.
  const menuRef = useRef<(id: string) => void>(() => {})
  menuRef.current = (id) => ({
    new: commands['/new'],
    'new-agent': newAgent,
    compact: () => { void compact() },
    history: () => setSideOpen(true),
    map: () => setShowMap((v) => !v),
    call: () => { void (inCall ? endCall() : startCall()) },
    sidebar: () => setSideOpen((v) => !v),
    details: showDetails,
    updates: openUpdates,
    task: commands['/tarea'],
  } as Record<string, () => void>)[id]?.()
  useEffect(() => window.eurus?.onMenuCommand((id) => menuRef.current(id)), [])
  // Finder's «Enviar a Eurus»: same as attaching them with the clip button.
  const attachRef = useRef(attachPaths)
  attachRef.current = attachPaths
  useEffect(() => window.eurus?.onFilesSend((paths, text) => {
    if (paths.length) attachRef.current(paths)
    if (text) setDraft(EURUS_DRAFT, [getDraft(EURUS_DRAFT).trimEnd(), text].filter(Boolean).join('\n'))
  }), [])

  const clearConversationLocal = () => {
    setVoiceUserMessages([])
    setRestoredAgent([])
    setRestoredTools([])
    setClearedAt(Date.now())
    clearBrainEvents()
    window.eurus?.transcriptSet([])
  }

  const pasteFiles = async (files: FileList | File[]) => {
    const items = (await Promise.all(Array.from(files).map(fileToAttachment))).filter((a): a is Attachment => a !== null)
    if (items.length) addAttachments(items)
  }

  // Under whichever text box is being dictated into (Eurus' or an agent's).
  const dictationControls = (
    <>
      <DictationWave />
      <span className="eu-timer">{dictationStart !== null && <DictationTimer start={dictationStart} />}</span>
      <button className="eu-ghost" onClick={cancelDictation} title="Cancelar el dictado (Esc)"><X size={16} strokeWidth={1.5} /></button>
      <button className="eu-send" onClick={finishDictation} title="Terminar el dictado"><Check size={16} strokeWidth={2} /></button>
    </>
  )

  const statusLabel = voiceStatus === 'connected' ? 'Listo'
    : voiceStatus === 'connecting' ? 'Conectando…'
    : voiceStatus === 'error' ? 'Sin conexión'
    : 'Desconectado'

  // Same place in both states: right after the native lights.
  const chatInView = expanded && shown && !showMap
  useEffect(() => window.eurus?.confirmationSurface(chatInView), [chatInView])

  const sideToggle = (
    <button className="eu-ghost" aria-pressed={sideOpen} onClick={() => setSideOpen((v) => !v)}
      title={sideOpen ? 'Ocultar conversaciones y agentes' : 'Mostrar conversaciones y agentes'}>
      <PanelLeft size={15} strokeWidth={1.5} />
    </button>
  )
  const infoToggle = (
    <>
      <TasksToggle open={tasksOpen} onToggle={showTasks} />
      <button className="eu-ghost" aria-pressed={detailsOpen} onClick={showDetails}
        title={detailsOpen ? 'Ocultar detalles' : agent ? 'Detalles de la sesión' : 'Detalles de Eurus: contexto, tools'}>
        <PanelRight size={15} strokeWidth={1.5} />
      </button>
    </>
  )
  const callControls = agent && (inCall || busy)
    ? <CallControls micOn={micOn} voiceStatus={voiceStatus} onOpen={() => openSession(null)} onEnd={inCall ? endCall : undefined} /> : null
  const taskView = taskRef ? <TaskView key={taskRef} taskRef={taskRef} agents={agents} onSession={openSession} onBack={listTasks} onDone={() => setTaskRef(null)} /> : null

  return (
    <RoomContext.Provider value={room}>
    <VoiceStateRelay connected={isConnected} onBusy={setBusy} />
    <SpokenHistoryRelay dictating={dictating} onChange={setSpoken} />
    <WakeOnMicRelay dictating={dictating} setAwake={setAwake} />
    <SystemMuteRelay micOn={micOn} connected={isConnected} />
    <ResetRelay onReset={() => { if (Date.now() > muteResets.current) clearConversationLocal() }} />
    <DictationRelay active={dictating && isConnected} tail={dictationTail} onSent={cutTail} draftKey={draftKey} onInterim={setInterim} />
    <EuCard ref={cardRef}>
        {/* Eurus' audio and the cube's voice data; nothing visible. */}
      {micOn && (
        <div style={{ display: 'none' }}>
          <VoiceCube voiceStatus={voiceStatus} onDisconnect={stopMic} />
        </div>
      )}
      {!expanded && (
        <CompactView capture={capture}
          card={voiceCard && voiceCard.id !== closedCard ? (
            <>
              <button className="eu-ghost" aria-label="Cerrar la tarjeta" title="Cerrar la tarjeta" onClick={() => setClosedCard(voiceCard.id)}><X size={13} strokeWidth={1.5} /></button>
              <div><QuestionCard title={voiceCard.card.title} detail={voiceCard.card.detail} options={[]} parts={voiceCard.card.parts} info /></div>
            </>
          ) : null}
          micOn={micOn} inCall={inCall && !called} voiceStatus={voiceStatus} dragHandlers={dragHandlers}
          onExpand={() => window.eurus?.inputExpand()} onText={openText} onEnd={endCall}
          composer={(menus) => (
            <EurusComposer compact menuBox={menus} called={called} connect={called ? voiceConnect : undefined} onSent={sentFromBar}
              inputRef={inputRef} clipboardHistory={clipboardHistory} beforeSend={beforeSend}
              dictating={dictating} interim={interim} micOn={micOn} isConnected={isConnected && !inCall} voiceAvailable={voiceAvailable}
              launch={launch} voiceStatus={voiceStatus} attachments={attachments} setAttachments={setAttachments}
              attachPaths={attachPaths} pasteFiles={pasteFiles} dictationControls={dictationControls}
              startDictation={startDictation} startCall={() => { if (called) window.eurus?.barTalk(); else void startCall() }} cancelDictation={cancelDictation}
              commands={commands} slashItems={slashItems} pickSlash={pickSlash} onSlash={() => { loadFlows(); loadSkills() }} />
          )} />
      )}

      {/* Normal window: the conversation always in view; only the bottom changes between the
          text box and the voice bar. */}
      {expanded && (
        <OpenTask.Provider value={showTask}>
        <EuSplit
          sideLabel="Conversaciones y agentes"
          side={sideOpen ? <EurusSidebar agents={everyAgent} open={agent?.session ?? null} onOpen={openSession} onNew={commands['/new']}
            conversations={conversations} opening={opening} onConversation={openConversation} onNewAgent={newAgent} onDeleted={loadConversations} call={callControls} /> : null}
          sideBar={sideToggle}
          // A task's details go here, beside whatever is in the pane; a session's come with «Detalles».
          aside={tasksOpen ? (!listing && taskView) || <TasksBar current={agent?.task ?? null} onOpen={(t) => showTask(t.ref)} />
            : detailsOpen && !watching ? (agent ? <div ref={setInfoSlot} className="eu-info-slot" /> : <EurusInfo />)
              : null}
          asideBar={infoToggle}
          onAsideDismiss={() => setInfoOpen(false)}
          header={
            <EuHeader
              lights={!sideOpen}
              mark={
                <span style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                  {!sideOpen && sideToggle}
                  {agent ? (
                    <button className="eu-ghost" onClick={() => openSession(null)} title="Volver a Eurus"><ArrowLeft size={16} strokeWidth={1.5} /></button>
                  ) : (
                  <button className="eu-ghost" onClick={() => window.eurus?.inputCollapse()} title="Vista compacta">
                    <Minimize2 size={15} strokeWidth={1.5} />
                  </button>
                  )}
                </span>
              }
              title={agent ? agent.title || agent.profileName || 'Sesión' : 'Eurus'}
              // Only what is worth telling: connected and idle says nothing.
              subtitle={agent ? [watching ? 'Rutina' : agent.profileName, !watching && agent.cwd?.split('/').pop(), agent.state !== 'idle' && STATE_LABEL[agent.state]].filter(Boolean).join(' · ')
                : notice ?? (opening ? 'Abriendo la conversación…' : voiceStatus !== 'connected' && (
                <>
                  <span className="eu-dot" data-state={voiceStatus} />
                  {statusLabel}
                </>
              ))}
            >
              {watching ? null : agent ? (
                <>
                <button className="eu-ghost" onClick={() => window.eurus?.panelShow(agent.session, true)} title="Abrir en el mosaico">
                  <LayoutGrid size={15} strokeWidth={1.5} />
                </button>
                </>
              ) : (
                isConnected && <WakeButton onToggle={setAwake} />
              )}
              {!infoOpen && !watching && infoToggle}
            </EuHeader>
          }
        >
          {agent ? (
            <Suspense fallback={<div className="eu-talk" />}>
              <AgentView key={agent.session} agent={agent} call={sideOpen ? null : callControls} attachRef={agentAttach} onBack={() => openSession(null)} infoSlot={detailsOpen ? infoSlot : null}
                dictation={{ on: dictating, available: isConnected, interim, controls: dictationControls, start: dictateToAgent, finish: () => endDictation(false), cancel: cancelDictation }} />
            </Suspense>
          ) : (
          <div className="eu-body">
          <div className="eu-col">
          <div className="eu-talk">
            {hasConversation && showMap ? (
              <EurusConversationMap spoken={spokenAll} userMessages={voiceUserMessages} brainEvents={brainEvents} onClose={() => setShowMap(false)} />
            ) : hasConversation ? (
              <EurusTranscript userMessages={voiceUserMessages} brainEvents={allBrainEvents} spoken={spokenAll} />
            ) : (
              <p className="eu-pane-empty">Habla o escribe para empezar.</p>
            )}
            {!hasConversation && <OpenQuestions bubble />}
            {/* Starting the local server and Eurus: one system line at the end of the chat, like
                the thinking dots; on failure its steps stay under it until closed. */}
            {showLaunch && launch && (
              <div className="eu-launch" role="status" data-failed={launch.failed || undefined}>
                {launch.running && (
                  <span className="eu-thinking"><span className="thinking-dot" /><span className="thinking-dot" /><span className="thinking-dot" /></span>
                )}
                {launch.failed ? (
                  <details>
                    <summary>{launch.lines[launch.lines.length - 1]}</summary>
                    <pre>{launch.lines.join('\n')}</pre>
                  </details>
                ) : <span>{launch.lines[launch.lines.length - 1]}</span>}
                {!launch.running && (
                  <button className="eu-ghost" onClick={() => setShowLaunch(false)} title="Cerrar"><X size={13} strokeWidth={1.5} /></button>
                )}
              </div>
            )}
          </div>

          <OpenQuestions questionsOnly />
          <div className="eu-dock">
          {capture || (inCall ? (
            <VoiceBar micOn={micOn} voiceStatus={voiceStatus} onText={openText} onEnd={endCall} />
          ) : (
          <EurusComposer inputRef={inputRef} clipboardHistory={clipboardHistory} beforeSend={beforeSend}
            dictating={dictating} interim={interim} micOn={micOn} isConnected={isConnected} voiceAvailable={voiceAvailable}
            launch={launch} voiceStatus={voiceStatus} attachments={attachments} setAttachments={setAttachments}
            attachPaths={attachPaths} pasteFiles={pasteFiles} dictationControls={dictationControls}
            startDictation={startDictation} startCall={() => startCall()} cancelDictation={cancelDictation}
            commands={commands} slashItems={slashItems} pickSlash={pickSlash} onSlash={() => { loadFlows(); loadSkills() }} />
          ))}
          </div>
          </div>
          </div>
          )}
          {capture && agent && <div className="eu-dock">{capture}</div>}
        </EuSplit>
        </OpenTask.Provider>
      )}

      {/* Brain permission requests now route through main → ConfirmationWindow. */}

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
          <span style={{ fontSize: '12px', fontWeight: 600, color: 'var(--color-accent)' }}>
            Soltar archivos
          </span>
        </div>
      )}
    </EuCard>
    </RoomContext.Provider>
  )
}

export default InputWindow
