import React, { useState, useRef, useEffect, useLayoutEffect, useMemo } from 'react'
import { CornerDownLeft, Settings, MessageSquare, Mic, Plus, LayoutPanelLeft, ListChecks, Network, Eraser, Scan, MonitorUp, Paperclip, AudioLines, ArrowRight, Ellipsis, Check, MicOff, Square, Phone, Power } from 'lucide-react'
import type { AssistantState, LauncherStatus } from '../types/api'
import { RoomContext, type AgentState, useLocalParticipant, useMultibandTrackVolume, useTrackTranscription, useTrackVolume, useVoiceAssistant } from '@livekit/components-react'
import { Track, type LocalAudioTrack } from 'livekit-client'
import { fileToAttachment } from '../utils/files'
import type { Attachment } from '../types/acp'
import { useFileDrop } from '../hooks/useFileDrop'
import AttachmentTray from '../components/AttachmentTray'
import { useNativeDrag } from '../hooks/useNativeDrag'
import { useSharedState } from '../hooks/useSharedState'
import { useMessageComposer } from '../hooks/useMessageComposer'
import { asFlowCommand } from '../components/flows/flowGraph'
import { useTheme } from '../hooks/useTheme'
import { useLiveKit } from '../hooks/useLiveKit'
import { useMorph } from '../lib/morph'
import ContextBadges from '../components/ContextBadges'
import ClipboardSuggestions from '../components/ClipboardSuggestions'
import CubeCanvas, { keyImpulseRef, voiceDataRef } from '../components/CubeCanvas'
import { contextFill } from '../lib/contextFill'
import VoiceCube from '../components/VoiceCube'
import { type UserSentMessage } from '../components/ConversationTranscript'
import EurusTranscript, { type SpokenHistory } from '../components/EurusTranscript'
import { useEurusMessages, type SegmentLike } from '../hooks/useEurusMessages'
import type { SavedMessage } from '../types/api'
import EurusConversationMap from '../components/EurusConversationMap'
import OpenItemsPanel from '../components/OpenItemsPanel'
import PinButton from '../components/PinButton'

// Mirrors the LiveKit agent state to main (voice:state) so the halo can show
// it without a second room connection. Sends only on change.
const VoiceStateRelay: React.FC<{ connected: boolean }> = ({ connected }) => {
  const { state, agentAttributes } = useVoiceAssistant()
  // Context-window usage published by Eurus as a participant attribute; the cube fills with it.
  useLayoutEffect(() => {
    voiceDataRef.context = connected ? contextFill(agentAttributes?.['eurus.context.used']) : 0
    voiceDataRef.asleep = connected && agentAttributes?.['eurus.listening'] === 'asleep'
  })
  useEffect(() => {
    const voice = !connected ? 'disconnected'
      : state === 'listening' || state === 'thinking' || state === 'speaking' ? state
      : 'idle'
    window.eurus?.voiceState(voice)
    document.documentElement.dataset.voice = voice // drives the rim-glow motion (index.css)
  }, [connected, state])
  return null
}

// Turning the mic on from the app (buttons, shortcut, Settings) means "I want to talk": an
// asleep Eurus wakes, once Eurus is in the room. The startup call and dictation don't set the
// intent, so Eurus stays asleep then; Eurus going back to sleep later is left alone.
// Slash commands that open an app window instead of being sent (D11).
const APP_COMMANDS: Record<string, () => void> = {
  '/specs': () => window.eurus?.openSpecsWindow(),
  '/flujos': () => window.eurus?.openFlowsWindow(),
  '/terminal': () => window.eurus?.terminalShow('eurus'),
  '/contexto': () => window.eurus?.openContextWindow(),
  '/sesiones': () => window.eurus?.openConversationsWindow(),
  '/diseño': () => window.eurus?.canvasShow(),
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

// The system (and the AirPods) follow the app's mic button, as on the iPhone.
const SystemMuteRelay: React.FC = () => {
  const { isMicrophoneEnabled } = useLocalParticipant()
  useEffect(() => {
    window.eurus?.setInputMuted(!isMicrophoneEnabled)
  }, [isMicrophoneEnabled])
  return null
}

// Keeps the whole spoken conversation (user mic + Eurus) for the transcripts, which mount
// and unmount with their views and would otherwise only see what arrives after mounting.
// Only what reached the model: Eurus tags each user turn `eurus.turn` = `<n>:heard|dropped`
// (asleep and not called, dictation). The final segments not yet tagged take that verdict;
// until then, those said while asleep or dictating stay hidden.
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
  const pendingHidden = dictating || agentAttributes?.['eurus.listening'] === 'asleep'
  useEffect(() => {
    const user = segments.filter((s) => heard.current.get(s.id) ?? !pendingHidden)
    onChange({ user, agent: agentTranscriptions })
  }, [segments, agentTranscriptions, onChange, turn, pendingHidden])
  return null
}

// Dictation: what the user says (transcribed by Eurus) is written into the input after
// whatever is already there; the not-yet-final guess goes to `onInterim` (shown in grey).
// Typing or sending re-anchors, so speech never clobbers edits.
const DictationRelay: React.FC<{
  active: boolean; value: string; setValue: (v: string) => void; onInterim: (t: string) => void
}> = ({ active, value, setValue, onInterim }) => {
  const { localParticipant } = useLocalParticipant()
  const { segments } = useTrackTranscription({
    publication: localParticipant.getTrackPublication(Track.Source.Microphone),
    participant: localParticipant,
    source: Track.Source.Microphone,
  })
  const anchor = useRef({ base: '', seen: new Set<string>() })
  const written = useRef<string | null>(null)
  useEffect(() => {
    if (!active) { written.current = null; return }
    if (value === written.current) return
    anchor.current = { base: value, seen: new Set(segments.map((s) => s.id)) }
    written.current = value
  }, [active, value, segments])
  useEffect(() => {
    const fresh = active && written.current !== null ? segments.filter((s) => !anchor.current.seen.has(s.id)) : []
    const join = (final: boolean) => fresh.filter((s) => s.final === final).map((s) => s.text.trim()).filter(Boolean).join(' ')
    onInterim(join(false))
    const spoken = join(true)
    if (!spoken) return
    const next = anchor.current.base ? `${anchor.current.base.trimEnd()} ${spoken}` : spoken
    if (next === written.current) return
    written.current = next
    setValue(next)
  }, [active, segments, setValue, onInterim])
  return null
}

// Scrolling level meter of the user's mic while dictating, newest sample on the right:
// dots in silence, bars while speaking.
const WAVE_BARS = 40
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

// Voice wave levels: Eurus' voice while it speaks, the user's mic otherwise (gated above room
// noise), flat while off or muted. `bands` per half, mirrored with the low band in the centre.
function useVoiceLevels(bands: number, active: boolean) {
  const { state, audioTrack } = useVoiceAssistant()
  const { microphoneTrack, isMicrophoneEnabled } = useLocalParticipant()
  const agent = useMultibandTrackVolume(audioTrack, { bands })
  const mic = useMultibandTrackVolume(microphoneTrack?.track as LocalAudioTrack | undefined, { bands })
  // ponytail: mic bands sit ≈ 0.55 in room noise; 0.6 gate / 0.3 span tuned by eye.
  const half = !active ? Array<number>(bands).fill(0)
    : state === 'speaking' ? agent
    : mic.map((b) => (isMicrophoneEnabled ? Math.min(1, Math.max(0, (b - 0.6) / 0.3)) : 0))
  return [...half].reverse().concat(half.slice(1))
}


const VoiceWave: React.FC<{ bands: number; active: boolean; max: number; className?: string }> = ({ bands, active, max, className = '' }) => {
  const { state } = useVoiceAssistant()
  const levels = useVoiceLevels(bands, active)
  return (
    <div className={`eu-voice-wave ${className}`} data-state={active ? state : 'off'} aria-hidden>
      {levels.map((v, i) => <span key={i} style={{ height: 3 + v * max }} />)}
    </div>
  )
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
  if (!micOn) return 'En espera'
  if (state === 'listening' && !isMicrophoneEnabled) return 'Silenciado'
  // `eurus.floor`: with another device connected, only the last to open its mic is heard.
  if (agentAttributes?.['eurus.floor'] === 'elsewhere') return 'Escucha otro dispositivo'
  const asleep = agentAttributes?.['eurus.listening'] === 'asleep'
  if (asleep && (state === 'listening' || state === 'idle')) return 'Dormido'
  // `eurus.tool`: the running tools' names (comma-separated), while one runs longer than ~0.5 s.
  const tools = agentAttributes?.['eurus.tool']
  if (tools && state !== 'speaking') return tools.split(',')[0]
  return AGENT_LABEL[state]
}

const MuteButton: React.FC<{ micOn: boolean; className: string; size: number }> = ({ micOn, className, size }) => {
  const { localParticipant, isMicrophoneEnabled } = useLocalParticipant()
  const muted = micOn && !isMicrophoneEnabled
  return (
    <button className={className} data-active={muted} aria-pressed={muted} disabled={!micOn}
      onClick={() => { wakeIntent.current = muted; localParticipant.setMicrophoneEnabled(!isMicrophoneEnabled) }}
      title={muted ? 'Activar micrófono' : 'Silenciar micrófono'}>
      {muted ? <MicOff size={size} strokeWidth={1.5} /> : <Mic size={size} strokeWidth={1.5} />}
    </button>
  )
}

interface VoiceViewProps {
  micOn: boolean
  voiceStatus: string
  screenSharing: boolean
  dragHandlers: ReturnType<typeof useNativeDrag>
}

// Click on the cube's centre wakes Eurus or puts it to sleep (no words either way). A button,
// because the native window drag swallows clicks; the cube's edges still drag the window.
// Absent while the agent has no wake word model (`eurus.listening` off or unset).
const WakeToggle: React.FC<{ onToggle: (awake: boolean) => void }> = ({ onToggle }) => {
  const { agentAttributes } = useVoiceAssistant()
  const listening = agentAttributes?.['eurus.listening']
  if (listening !== 'asleep' && listening !== 'awake') return null
  const asleep = listening === 'asleep'
  return (
    <button className="eu-sq-wake" onClick={() => onToggle(asleep)}
      title={asleep ? 'Despertar a Eurus' : 'Dormir a Eurus'} aria-label={asleep ? 'Despertar a Eurus' : 'Dormir a Eurus'} />
  )
}

// Compact view (the orb): settings, voice on/off, text; the cube; status and the long view.
const VoiceSquare: React.FC<VoiceViewProps & {
  onToggleVoice: () => void; onChat: () => void; onLong: () => void
  assistantState: AssistantState; onToggleAwake?: (awake: boolean) => void
}> = ({ micOn, voiceStatus, screenSharing, dragHandlers, onToggleVoice, onChat, onLong, assistantState, onToggleAwake }) => {
  const label = useVoiceLabel(micOn, voiceStatus)
  return (
    <div className="eu-square">
      <button className="eu-ghost eu-sq-tl" onClick={() => window.eurus?.openSettingsWindow()} title="Ajustes">
        <Settings size={15} strokeWidth={1.5} />
      </button>
      <button className="eu-ghost eu-sq-bl" data-active={micOn} onClick={onToggleVoice}
        title={micOn ? 'Terminar conversación' : 'Hablar con Eurus'}>
        <Mic size={15} strokeWidth={1.5} />
      </button>
      <button className="eu-ghost eu-sq-tr" onClick={onChat} title="Escribir">
        <MessageSquare size={15} strokeWidth={1.5} />
      </button>
      <div {...dragHandlers} className="eu-sq-orb">
        <CubeCanvas assistantState={assistantState} zoom={1.4} />
        {onToggleAwake && <WakeToggle onToggle={onToggleAwake} />}
      </div>
      <span className="eu-chip">
        {screenSharing && <MonitorUp size={12} strokeWidth={1.5} aria-label="Pantalla compartida" />}
        {label}
      </span>
      <button className="eu-ghost eu-sq-br" onClick={onLong} title="Vista ampliada con transcripción">
        <Scan size={15} strokeWidth={1.5} />
      </button>
    </div>
  )
}

// Long view: the text view's header (cube mark, title, status on the right) with the user's
// voice in the middle and mic, stop, ••• — with two fixed zones underneath: what Beimer said
// last (top) and what Eurus answered last (bottom). Each new turn replaces its zone.
type SpokenLine = { seg: SegmentLike; reply: boolean }

// The latest run of consecutive segments from one speaker (= their current turn).
function lastTurn(lines: SpokenLine[], reply: boolean): SegmentLike[] {
  let end = lines.length - 1
  while (end >= 0 && lines[end].reply !== reply) end--
  let start = end
  while (start > 0 && lines[start - 1].reply === reply) start--
  return end < 0 ? [] : lines.slice(start, end + 1).map((l) => l.seg)
}

// Sizes the two turns (.eu-live) inside the pair: one shared text size, the largest from
// LIVE_FONT_MAX down to LIVE_FONT_MIN at which both fit together. If they still don't, a turn
// shorter than half the room keeps all its lines and the other gets the rest (half each when
// both are long); a turn that then grows glides up (FLIP): new words push the old lines up and
// under the fade instead of making them jump.
const LIVE_FONT_MAX = 14
const LIVE_FONT_MIN = 11
const useLiveFit = (ref: React.RefObject<HTMLElement | null>) => {
  const heights = useRef<number[]>([])
  useLayoutEffect(() => {
    const pair = ref.current
    if (!pair) return
    const halves = [...pair.querySelectorAll<HTMLElement>('.eu-live')]
    const track = (box: HTMLElement) => box.firstElementChild as HTMLElement | null
    const pad = (el: HTMLElement) => { const cs = getComputedStyle(el); return parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom) }
    const room = pair.clientHeight - pad(pair)
    const needs = () => halves.map((box) => (track(box)?.offsetHeight ?? 0) + pad(box))
    for (const box of halves) box.style.height = ''
    let size = LIVE_FONT_MAX
    const apply = () => { for (const box of halves) box.style.fontSize = `${size}px` }
    apply()
    let need = needs()
    while (need[0] + need[1] > room && size > LIVE_FONT_MIN) { size -= 0.5; apply(); need = needs() }
    if (need[0] + need[1] > room) {
      const half = room / 2
      const short = need.findIndex((n) => n < half)
      halves.forEach((box, i) => {
        box.style.height = `${short < 0 ? half : i === short ? need[i] : room - need[short]}px`
      })
    }
    const still = matchMedia('(prefers-reduced-motion: reduce)').matches
    halves.forEach((box, i) => {
      const el = track(box)
      const h = el?.offsetHeight ?? 0
      const grew = h - (heights.current[i] ?? 0)
      heights.current[i] = h
      if (!el || grew <= 0 || still) return
      el.style.transition = 'none'
      el.style.transform = `translateY(${grew}px)`
      void el.offsetHeight // commit the start position before animating back
      el.style.transition = 'transform 280ms cubic-bezier(0.2, 0, 0, 1)'
      el.style.transform = ''
    })
  })
}

const VoiceLong: React.FC<VoiceViewProps & {
  onEnd: () => void; onCall: () => void; onCompact: () => void; onChat: () => void
  spoken: SpokenHistory; launch: LauncherStatus | null
}> = ({ micOn, voiceStatus, screenSharing, dragHandlers, onEnd, onCall, onCompact, onChat, spoken, launch }) => {
  // Calling needs the LiveKit server: while it is down, the button starts it (local) or opens
  // Settings → LiveKit (remote). Until the first health check, calling is offered as before.
  const server = launch?.health?.server
  const serverDown = !!server && !server.up
  const label = useVoiceLabel(micOn, voiceStatus)
  const [menuOpen, setMenuOpen] = useState(false)
  const pairRef = useRef<HTMLDivElement>(null)
  useLiveFit(pairRef)
  const lines: SpokenLine[] = [
    ...spoken.user.map((seg) => ({ seg, reply: false })),
    ...spoken.agent.map((seg) => ({ seg, reply: true })),
  ].filter((l) => l.seg.text.trim())
    .sort((a, b) => (a.seg.firstReceivedTime ?? 0) - (b.seg.firstReceivedTime ?? 0))
  const zones = [lastTurn(lines, false), lastTurn(lines, true)]
  return (
    <div className="eu-long">
      {/* The cube is the voice view's protagonist: a full-height column on the left. */}
      <button className="eu-orb" onClick={onCompact} title="Vista compacta" />
      <div className="eu-long-main">
      <div className="eu-header">
        <span className="eu-title" data-flip="title">Eurus</span>
        {menuOpen ? (
          <>
            <div {...dragHandlers} style={{ flex: 1, alignSelf: 'stretch', cursor: 'grab' }} />
            <div className="eu-menu">
              <button className="eu-ghost" onClick={onChat} title="Escribir"><MessageSquare size={15} strokeWidth={1.5} /></button>
              <button className="eu-ghost" onClick={() => window.eurus?.openSettingsWindow()} title="Ajustes"><Settings size={15} strokeWidth={1.5} /></button>
            </div>
          </>
        ) : (
          <div {...dragHandlers} style={{ flex: 1, alignSelf: 'stretch', cursor: 'grab', display: 'flex', alignItems: 'center', padding: '0 12px' }}>
            <VoiceWave bands={16} active={micOn} max={21} className="eu-voice-wave-long" />
          </div>
        )}
        {/* Same place as the text view's status, so switching views keeps the header still. */}
        <span className="eu-status" data-flip="status">
          {screenSharing && <MonitorUp size={14} strokeWidth={1.5} aria-label="Pantalla compartida" />}
          <span className="eu-dot" data-state={voiceStatus} />
          {label}
        </span>
        <div className="eu-sep" />
        <MuteButton micOn={micOn} className="eu-ghost eu-plain" size={15} />
        {micOn ? (
          <button className="eu-ghost eu-plain" onClick={onEnd} title="Terminar llamada">
            <Square size={11} strokeWidth={0} fill="currentColor" />
          </button>
        ) : launch?.running || (serverDown && server.local) ? (
          <button className="eu-ghost eu-plain" onClick={() => window.eurus?.launcherCommand('server', 'start')}
            disabled={launch?.running} title={launch?.running ? 'Arrancando servidor y agente…' : 'Servidor LiveKit apagado: iniciarlo'}>
            <Power size={15} strokeWidth={1.5} />
          </button>
        ) : serverDown ? (
          <button className="eu-ghost eu-plain" onClick={() => window.eurus?.openSettingsWindow()} title="Servidor LiveKit sin conexión: abrir ajustes">
            <Power size={15} strokeWidth={1.5} />
          </button>
        ) : (
          <button className="eu-ghost eu-plain" onClick={onCall} disabled={voiceStatus === 'connecting'} title="Llamar a Eurus">
            <Phone size={15} strokeWidth={1.5} />
          </button>
        )}
        <button className="eu-ghost" data-flip="more" data-active={menuOpen} onClick={() => setMenuOpen((v) => !v)} title={menuOpen ? 'Cerrar acciones' : 'Más acciones'}>
          <Ellipsis size={18} strokeWidth={1.75} />
        </button>
      </div>
      <div ref={pairRef} className="eu-live-pair">
      {zones.map((turn, i) => (
        // Eurus' answer dims once Beimer starts a new turn (the last line is his), until Eurus speaks again.
        <div key={i} className={i ? 'eu-live eu-live-reply' : 'eu-live'}
          data-stale={i === 1 && lines[lines.length - 1]?.reply === false}>
          {turn.length > 0 && (
            <div className="eu-live-track">
              <p key={turn[0].id}>
                {turn.map((seg) => (
                  <span key={seg.id} data-final={seg.final !== false}>{seg.text} </span>
                ))}
              </p>
            </div>
          )}
        </div>
      ))}
      </div>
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

const InputWindow: React.FC = () => {
  useTheme()
  const { assistantState, clipboardHistory } = useSharedState()
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const textBoxRef = useRef<HTMLDivElement>(null)
  const dragHandlers = useNativeDrag()
  const expanded = assistantState !== 'idle' && assistantState !== 'hearing'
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
  const voiceConnect = async () => {
    while ((await window.eurus?.launcherStatus())?.running) await new Promise((r) => setTimeout(r, 300))
    return connectRoom()
  }
  const { room, status: voiceStatus, error: voiceError, connect: connectRoom, disconnect: voiceDisconnect, setMicEnabled, setOutputMode, setDictation, setAwake, screenSharing, setScreenShare, brainEvents, resetVoiceContext, clearBrainEvents } = useLiveKit()
  const isConnected = voiceStatus === 'connected'
  // Tracks whether the user is in hearing (mic-on) mode. LiveKit connection is
  // separate — Eurus stays connected even when mic is off.
  const [micOn, setMicOn] = useState(false)
  // Dictation guess not yet confirmed by the STT, drawn in grey after the text.
  const [interim, setInterim] = useState('')
  const [showOpenItems, setShowOpenItems] = useState(false)
  const [showMap, setShowMap] = useState(false)
  // `•••` swaps the header status for the secondary actions.
  const [menuOpen, setMenuOpen] = useState(false)
  // Local log of typed messages routed to the voice agent — merged with
  // agent transcriptions in ConversationTranscript for the visible thread.
  const [voiceUserMessages, setVoiceUserMessages] = useState<UserSentMessage[]>([])
  const [spoken, setSpoken] = useState<SpokenHistory>({ user: [], agent: [] })
  // restore-desktop-state: Eurus' lines from the saved transcript, shown before the live ones;
  // `clearedAt` hides what LiveKit still holds after «limpiar»; nothing is saved before hydrating.
  const [restoredAgent, setRestoredAgent] = useState<SegmentLike[]>([])
  const [clearedAt, setClearedAt] = useState(0)
  const [hydrated, setHydrated] = useState(false)
  useEffect(() => {
    window.eurus?.transcriptGet().then((saved) => {
      const list = Array.isArray(saved) ? saved : []
      setVoiceUserMessages((prev) => [
        ...list.flatMap((m, i) => (m.role === 'user' ? [{ id: `restored-${i}`, text: m.text, timestamp: m.at }] : [])),
        ...prev,
      ])
      setRestoredAgent(list.flatMap((m, i) => (m.role === 'agent' ? [{ id: `restored-${i}`, text: m.text, final: true, firstReceivedTime: m.at }] : [])))
    }).catch(() => {}).finally(() => setHydrated(true))
  }, [])
  const spokenAll = useMemo<SpokenHistory>(() => {
    const after = (seg: SegmentLike) => (seg.firstReceivedTime ?? seg.lastReceivedTime ?? 0) >= clearedAt
    return { user: spoken.user.filter(after), agent: [...restoredAgent, ...spoken.agent.filter(after)] }
  }, [spoken, restoredAgent, clearedAt])
  const eurusMessages = useEurusMessages(voiceUserMessages, spokenAll.user, spokenAll.agent, brainEvents)
  useEffect(() => {
    if (!hydrated) return
    const t = setTimeout(() => {
      const saved: SavedMessage[] = eurusMessages.flatMap((m) => {
        if (m.role === 'system') return []
        const text = m.parts.flatMap((p) => (p.type === 'text' ? [p.text] : [])).join('\n').trim()
        return text ? [{ role: m.role, text, at: m.ts ?? 0 }] : []
      })
      window.eurus?.transcriptSet(saved.slice(-50))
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
  const sendAttachments = (text: string) => {
    if (!attachments.length) return text
    for (const a of attachments) {
      if (!a.data || !a.mimeType) continue
      const bytes = Uint8Array.from(atob(a.data), (c) => c.charCodeAt(0))
      room.localParticipant.sendFile(new File([bytes], a.name, { type: a.mimeType }), { topic: 'eurus.image' })
        .catch((err) => console.warn('[LiveKit] sendFile failed:', err))
    }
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
  // `/new` starts a new conversation, the same reset as the clear button (without the confirm).
  const commands: Record<string, () => void> = {
    ...APP_COMMANDS,
    '/new': () => { resetVoiceContext().finally(() => clearConversationLocal()) },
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
  const { value, setValue, attachedContext, handleSend, handleKeyDown, toggleContext, availableItems, hasContext } =
    useMessageComposer(clipboardHistory, {
      inputRef, canSend: voiceAvailable, onEscape: () => window.eurus?.inputCollapse(),
      beforeSend: (text) => sendAttachments(asSkillCommand(asFlowCommand(text, flowNamesRef.current), skillNamesRef.current)),
    })
  const slashQuery = /^\/\S*$/.test(value) ? value.slice(1).toLowerCase() : null
  const slashAll = slashQuery === null ? [] : [...new Set([...Object.keys(commands).map((c) => c.slice(1)), ...flowNames, ...skills.map((s) => s.name)])]
    .filter((n) => n.toLowerCase().startsWith(slashQuery))
  // Menu state: Esc hides it for the text as typed; any keystroke brings it back.
  const [slashDismissed, setSlashDismissed] = useState<string | null>(null)
  const [slashSel, setSlashSel] = useState(0)
  useEffect(() => setSlashSel(0), [slashQuery])
  const slashMatches = value === slashDismissed ? [] : slashAll
  const slashIdx = Math.min(slashSel, Math.max(slashMatches.length - 1, 0))
  const slashStart = Math.max(0, Math.min(slashIdx - 5, slashMatches.length - 6)) // 6 visible, selection kept in view
  const pickSlash = (name: string) => {
    const app = commands[`/${name}`]
    if (app) { setValue(''); app() }
    else { setValue(`/${name} `); inputRef.current?.focus() }
  }
  useEffect(() => { if (value === '/') { loadFlows(); loadSkills() } }, [value === '/']) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (expanded) inputRef.current?.focus()
  }, [expanded])


  // Receive typed messages that main has redirected to the voice agent.
  // We publish them via LiveKit text stream on the standard `lk.chat` topic
  // so AgentSession picks them up the same way as transcribed speech, and
  // append them to the local conversation log so they show up in the thread.
  useEffect(() => {
    const off = window.eurus?.onInputSendToVoice((text: string) => {
      if (!text) return
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
      // Attachments: chips in the thread; for Eurus the other files' names go as a text-stream
      // attribute (the images already reached it on `eurus.image`).
      const sent = justSent.current
      justSent.current = []
      const images = sent.flatMap((a) => (a.data && a.mimeType ? [{ data: a.data, mimeType: a.mimeType }] : []))
      const files = sent.filter((a) => !a.data).map((a) => a.name)
      setVoiceUserMessages((prev) => [...prev, { id, text, timestamp: Date.now(), images: images.length ? images : undefined, files: files.length ? files : undefined }])
      room.localParticipant
        .sendText(text, { topic: 'lk.chat', ...(sent.length && { attributes: { 'eurus.attachments': JSON.stringify(sent.map((a) => a.name)) } }) })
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
      if (expanded) inputRef.current?.focus()
    }
    window.addEventListener('focus', onFocus)
    return () => window.removeEventListener('focus', onFocus)
  }, [expanded])

  // Resize window when expanded/collapsed. Expanded, the window fits the header + text box
  // (which grows with the text up to 5 lines), plus room for the transcript once the voice
  // conversation has started.
  const hasConversation = voiceUserMessages.length > 0
  const headerRef = useRef<HTMLDivElement>(null)
  const bottomRef = useRef<HTMLDivElement>(null)
  // Voice conversation (main's "hearing" state) shows the compact square or, via ⛶, the long view.
  const voiceMode = assistantState === 'hearing'
  const [voiceLong, setVoiceLong] = useState(false)
  // The voice view last used (long or compact): the call comes back to it from the text box.
  const lastVoiceLong = useRef(true)
  useEffect(() => {
    if (voiceMode) lastVoiceLong.current = voiceLong
  }, [voiceMode, voiceLong])
  // Only on leaving voice mode: startCall sets voiceLong just before main reports "hearing".
  useEffect(() => {
    if (!voiceMode) setVoiceLong(false)
  }, [voiceMode])
  // Text ↔ long voice morph (lib/morph): the cube, title, status and ••• slide with a spring,
  // the rest cross-fades. The compact square switches without motion.
  const view = expanded ? 'text' : voiceLong ? 'voice' : 'square'
  const cardRef = useRef<HTMLDivElement>(null)
  const dragging = useFileDrop(cardRef, (paths) => attachPaths(paths))
  const prevView = useRef(view)
  const morph = view !== 'square' && prevView.current !== 'square'
  useMorph(cardRef, view, morph, view === 'voice') // into the call: calm (lib/morph)
  useEffect(() => { prevView.current = view }, [view])

  useEffect(() => {
    if (!expanded) {
      // Compact square 168×168 (matches main); long voice view 640×138 always: the thread of
      // the text view stays there, so coming back from it never leaves the bar tall.
      if (voiceLong) window.eurus?.inputResize(640, 138)
      else window.eurus?.inputResize(168, 168)
      return
    }
    const header = headerRef.current
    const bottom = bottomRef.current
    if (!header || !bottom) return
    // Also on window resize: main's inputExpand sets a fixed height that the observer can't see.
    const fit = () => {
      const h = Math.ceil(header.offsetHeight + bottom.offsetHeight) + (hasConversation ? 360 : 0)
      if (Math.abs(window.innerHeight - h) > 1) window.eurus?.inputResize(640, h)
    }
    const ro = new ResizeObserver(fit)
    ro.observe(header)
    ro.observe(bottom)
    window.addEventListener('resize', fit)
    return () => { ro.disconnect(); window.removeEventListener('resize', fit) }
  }, [expanded, hasConversation, voiceLong])

  // The app opens in the long voice view, already in the call. After the first state:get, so
  // its 'idle' reply can't land after main's 'hearing' and drop the long view.
  useEffect(() => {
    window.eurus?.getState().then(() => startCall(false))
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  // Connection state for Settings → LiveKit, which also drives it from there.
  useEffect(() => {
    window.eurus?.livekitStatus({ status: voiceStatus, error: voiceError })
  }, [voiceStatus, voiceError])
  const reconnecting = useRef(false)
  const livekitControl = useRef<(action: 'connect' | 'disconnect' | 'reconnect') => void>(() => {})
  livekitControl.current = async (action) => {
    if (action === 'connect') { startCall(); return }
    if (action === 'disconnect') { endCall(); return }
    // Fresh room, same mic: Eurus loads its settings per session (main resumes the conversation).
    reconnecting.current = true
    try {
      await voiceDisconnect()
      if ((await voiceConnect()) && micOn) await setMicEnabled(true)
    } finally {
      reconnecting.current = false
    }
  }
  useEffect(() => window.eurus?.onLivekitCommand((action) => livekitControl.current(action)), [])
  // The room dropped (server gone, Desconectar): the mic can't stay on with nothing to hear it.
  // The long view stays, showing the call as ended with its call button.
  useEffect(() => {
    if (voiceStatus !== 'disconnected' || !micOn || reconnecting.current) return
    if (voiceLong) { setMicEnabled(false); setMicOn(false) } else handleVoiceDisconnect()
  }, [voiceStatus]) // eslint-disable-line react-hooks/exhaustive-deps

  // Mirror micOn into the voice data ref so CubeCanvas can render a persistent
  // listening look while the user has the mic on, even if the agent is silent.
  useEffect(() => {
    voiceDataRef.userMicOn = micOn
    document.documentElement.dataset.mic = String(micOn)
    return () => { voiceDataRef.userMicOn = false }
  }, [micOn])

  // Eurus answers in text only while the user chats with it by keyboard (mic off).
  useEffect(() => {
    if (voiceStatus !== 'connected') return
    setOutputMode(micOn ? 'voice' : 'text')
  }, [micOn, voiceStatus, setOutputMode])

  useEffect(() => {
    const box = textBoxRef.current
    // Follow the end of the text while typing at the end, and always while dictating.
    const atEnd = document.activeElement === inputRef.current && inputRef.current?.selectionEnd === value.length
    if (box && (atEnd || micOn)) box.scrollTop = box.scrollHeight
  }, [value, interim, micOn])

  // Mic on with the input open = dictation: Eurus transcribes into the input, never answers.
  const dictating = expanded && micOn
  useEffect(() => {
    if (voiceStatus === 'connected') setDictation(dictating)
  }, [dictating, voiceStatus, setDictation])

  // Dictation session: when it started (timer) and the text before it (Cancelar restores it).
  const [dictationStart, setDictationStart] = useState<number | null>(null)
  const dictationBase = useRef('')
  useEffect(() => {
    if (dictating) {
      dictationBase.current = value // snapshot only on start, hence `value` left out of deps
      setDictationStart(Date.now())
    } else {
      setDictationStart(null)
    }
  }, [dictating]) // eslint-disable-line react-hooks/exhaustive-deps

  const finishDictation = async () => {
    await setMicEnabled(false)
    setMicOn(false)
    inputRef.current?.focus()
  }

  const cancelDictation = async () => {
    await finishDictation()
    setValue(dictationBase.current)
  }

  // Collapse to idle if connection fails while user is in hearing mode
  useEffect(() => {
    if (voiceStatus === 'error' && assistantState === 'hearing' && !voiceLong) {
      window.eurus?.inputCollapse()
    }
  }, [voiceStatus, assistantState, voiceLong])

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
    // `/` menu: arrows move, Tab or Enter take the highlighted one, Esc closes it.
    if (slashMatches.length && !e.nativeEvent.isComposing) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault()
        const n = slashMatches.length
        setSlashSel((slashIdx + (e.key === 'ArrowDown' ? 1 : n - 1)) % n)
        return
      }
      if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey)) {
        e.preventDefault()
        pickSlash(slashMatches[slashIdx])
        return
      }
      if (e.key === 'Escape') {
        e.preventDefault()
        setSlashDismissed(value)
        return
      }
    }
    // Fire orb impulse on printable keys & backspace
    if (e.key.length === 1 || e.key === 'Backspace') {
      const code = e.key === 'Backspace' ? 8 : e.key.charCodeAt(0)
      keyImpulseRef.energy = Math.min(keyImpulseRef.energy + 0.15, 1.5)
      keyImpulseRef.spike = 0.7 + Math.random() * 0.3
      keyImpulseRef.angle = (code * 2.39996) % (Math.PI * 2)
    }

    handleKeyDown(e)
  }

  const handleOrbClick = () => {
    if (assistantState === 'hearing') {
      if (micOn) {
        setMicEnabled(false)
        setMicOn(false)
      }
      window.eurus?.inputCollapse()
    } else if (expanded) {
      window.eurus?.inputCollapse()
    }
  }

  const handleActionMic = async () => {
    // Only switch to the orb-only "hearing" mode when the input is collapsed.
    // If the user already has the input expanded (or a conversation open),
    // turning on the mic should NOT shrink the window — voice and text
    // coexist in the same expanded UI.
    if (!expanded) window.eurus?.inputHearing()
    wakeIntent.current = true
    if (!isConnected && !(await voiceConnect())) return
    await setMicEnabled(true)
    setMicOn(true)
  }

  // Mic and text mode from outside the orb (global shortcuts, entering immersive mode).
  const micControl = useRef({ on: () => {}, toggle: () => {}, text: () => {}, mute: () => {}, unmute: () => {} })
  micControl.current = {
    on: () => { if (!micOn) handleActionMic() },
    toggle: () => { micOn ? handleVoiceDisconnect() : handleActionMic() },
    // Cmd+Shift+T: into the text box (ending a call), or out of it back to the orb.
    text: () => {
      if (!expanded) return void handleOpenChat()
      if (micOn) { setMicEnabled(false); setMicOn(false) } // stop dictation
      window.eurus?.inputCollapse()
    },
    // AirPods stem press (app/airpods.rs), in a call, like the iPhone app: mute turns the mic
    // off; unmute turns it on and wakes Eurus. A press repeating the mic's state is ignored.
    mute: () => { if (micOn && room.localParticipant.isMicrophoneEnabled) setMicEnabled(false) },
    unmute: () => {
      if (!micOn || room.localParticipant.isMicrophoneEnabled) return
      setMicEnabled(true).then(() => setAwake(true))
    },
  }
  // macOS hands the AirPods press only to an app that records the mic, and here WebKit records
  // it: during a call the app holds its own capture too (app/airpods.rs).
  useEffect(() => { window.eurus?.setCallCapture(micOn) }, [micOn])
  useEffect(() => {
    const off = window.eurus?.onInputMic((action) => micControl.current[action]())
    return () => { off?.() }
  }, [])

  const handleVoiceDisconnect = () => {
    // Only stops the mic — keep LK connection alive. Hanging up from the long view
    // returns to the text box it came from; from the orb, back to the collapsed orb.
    setMicEnabled(false)
    setMicOn(false)
    if (voiceLong) window.eurus?.inputExpand(true) // same size: no shrink-and-grow
    else window.eurus?.inputCollapse()
  }

  // To the text input; the voice conversation ends first (mic on there would mean dictation).
  const handleOpenChat = async () => {
    // Switch first so the morph starts at once; micOn false keeps dictation off meanwhile.
    const wasOn = micOn
    setMicOn(false)
    window.eurus?.inputExpand(voiceLong) // from the call: same size, no shrink-and-grow
    if (wasOn) await setMicEnabled(false)
  }

  const handleOpenLong = () => {
    setVoiceLong(true)
    if (!micOn) handleActionMic()
  }

  // Mic toggle inside the expanded input = dictation into the text box.
  const handleToggleMic = async () => {
    await setMicEnabled(!micOn)
    setMicOn(!micOn)
  }

  // The call: the voice view used last, long or compact (in the place it had), the
  // room and the mic. Also the waveform button that leaves the text box for the conversation.
  const startCall = async (wake = true) => {
    const long = lastVoiceLong.current // the voice view used last, long or compact
    setVoiceLong(long)
    wakeIntent.current = wake
    window.eurus?.inputHearing(long) // straight to that view, no other frame first
    if (!isConnected && !(await voiceConnect())) return
    await setMicEnabled(true)
    setMicOn(true)
  }

  // Hang up: mic off and out of the room (Eurus ends its session); the long view stays.
  const endCall = async () => {
    await setMicEnabled(false)
    setMicOn(false)
    await voiceDisconnect()
  }

  const clearConversationLocal = () => {
    setVoiceUserMessages([])
    setRestoredAgent([])
    setClearedAt(Date.now())
    clearBrainEvents()
    window.eurus?.transcriptSet([])
  }

  const handleClearConversation = async () => {
    if (!hasConversation) return
    if (!(await confirm('¿Limpiar la conversación con Eurus?'))) return
    const ok = await resetVoiceContext()
    clearConversationLocal()
    if (!ok) {
      console.warn('[Eurus] resetVoiceContext devolvió false; UI limpiada de todos modos')
    }
  }

  const pasteFiles = async (files: FileList) => {
    const items = (await Promise.all(Array.from(files).map(fileToAttachment))).filter((a): a is Attachment => a !== null)
    if (items.length) addAttachments(items)
  }

  const statusLabel = dictating ? 'Transcribiendo…'
    : voiceStatus === 'connected' ? 'Listo'
    : voiceStatus === 'connecting' ? 'Conectando…'
    : voiceStatus === 'error' ? 'Sin conexión'
    : 'Desconectado'

  return (
    <RoomContext.Provider value={room}>
    <VoiceStateRelay connected={isConnected} />
    <SpokenHistoryRelay dictating={dictating} onChange={setSpoken} />
    <WakeOnMicRelay dictating={dictating} setAwake={setAwake} />
    <SystemMuteRelay />
    <ResetRelay onReset={clearConversationLocal} />
    <DictationRelay active={dictating && isConnected} value={value} setValue={setValue} onInterim={setInterim} />
    <div
      onPointerMove={(e) => {
        // Viewport coordinates on the root, like EuCard.
        document.documentElement.style.setProperty('--mx', `${e.clientX}px`)
        document.documentElement.style.setProperty('--my', `${e.clientY}px`)
      }}
      ref={cardRef}
      className="eu-card"
      style={{ width: '100%', height: '100%', display: 'flex', flexDirection: 'column', overflow: 'hidden', position: 'relative' }}
    >
        {/* Eurus' audio and the cube's voice data; nothing visible. */}
      {micOn && (
        <div style={{ display: 'none' }}>
          <VoiceCube voiceStatus={voiceStatus} onDisconnect={handleVoiceDisconnect} />
        </div>
      )}
      {showLaunch && launch && (
        <div
          onClick={() => !launch.running && setShowLaunch(false)}
          title={launch.running ? undefined : 'Cerrar'}
          style={{
            position: 'absolute', inset: 8, zIndex: 20, overflowY: 'auto', padding: '8px 10px',
            borderRadius: 10, background: 'var(--color-surface)', border: '1px solid var(--color-edge-soft)',
            fontFamily: 'ui-monospace, monospace', fontSize: 11, lineHeight: 1.45, whiteSpace: 'pre-wrap',
            color: 'var(--color-fg-faint)', cursor: launch.running ? 'default' : 'pointer',
          }}
        >
          {launch.lines.map((line, i) => (
            <div key={i} style={launch.failed && i === launch.lines.length - 1 ? { color: 'var(--color-danger)' } : undefined}>{line}</div>
          ))}
        </div>
      )}
      {view === 'square' && (
        <VoiceSquare micOn={micOn} voiceStatus={voiceStatus} screenSharing={screenSharing} dragHandlers={dragHandlers}
          onToggleVoice={micOn ? handleVoiceDisconnect : handleActionMic} onChat={handleOpenChat} onLong={handleOpenLong}
          assistantState={assistantState} onToggleAwake={isConnected ? setAwake : undefined} />
      )}
      {view === 'voice' && (
        <VoiceLong micOn={micOn} voiceStatus={voiceStatus} screenSharing={screenSharing} dragHandlers={dragHandlers}
          onEnd={endCall} onCall={() => startCall()} onCompact={() => setVoiceLong(false)}
          onChat={handleOpenChat} spoken={spokenAll} launch={launch} />
      )}
      {/* One cube for the text and long voice views: switching modes moves and scales it
          (CSS) instead of mounting a new canvas, so its motion never restarts. */}
      {(expanded || voiceLong) && (
        <div className="eu-orb-cube" data-mode={expanded ? 'text' : 'voice'} data-flip="orb" data-flip-transform aria-hidden>
          <CubeCanvas assistantState={assistantState} zoom={1} />
        </div>
      )}

      {/* Chat layout: header on top, the conversation in the middle, the text box at the
          bottom. main keeps the window's bottom edge put, so it grows upward. */}
      {view === 'text' && (
          <div ref={headerRef} className="eu-header">
            <button className="eu-mark" onClick={handleOrbClick} title="Minimizar" />
            <div className="eu-sep" />
            <span
              className="eu-title"
              data-flip="title"
              title={voiceAvailable ? undefined : 'Eurus no está conectado: lo que escribas no se enviará'}
            >
              Eurus
            </span>
            <div {...dragHandlers} style={{ flex: 1, alignSelf: 'stretch', cursor: 'grab' }} />
            {menuOpen ? (
              <div className="eu-menu">
                {isConnected && (
                  <button className="eu-ghost" data-active={screenSharing} onClick={() => setScreenShare(!screenSharing)}
                    title={screenSharing ? 'Dejar de compartir pantalla' : 'Compartir pantalla con Eurus'}>
                    <MonitorUp size={15} strokeWidth={1.5} />
                  </button>
                )}
                <button className="eu-ghost" data-active={showOpenItems} onClick={() => setShowOpenItems((v) => !v)} title="Elementos abiertos">
                  <LayoutPanelLeft size={15} strokeWidth={1.5} />
                </button>
                <button className="eu-ghost" onClick={() => window.eurus?.openSpecsWindow()} title="Specs (también /specs)">
                  <ListChecks size={15} strokeWidth={1.5} />
                </button>
                <button className="eu-ghost" data-active={showMap} disabled={!hasConversation} onClick={() => setShowMap((v) => !v)}
                  title={showMap ? 'Cerrar mapa' : 'Abrir mapa de conversación'}>
                  <Network size={15} strokeWidth={1.5} />
                </button>
                <button className="eu-ghost" disabled={!hasConversation} onClick={handleClearConversation} title="Limpiar conversación">
                  <Eraser size={15} strokeWidth={1.5} />
                </button>
                <PinButton size={15} style={{ width: 32, height: 32, padding: 0, justifyContent: 'center', alignItems: 'center' }} />
                <button className="eu-ghost" onClick={() => window.eurus?.chatNew()} title="Nueva sesión">
                  <Plus size={15} strokeWidth={1.5} />
                </button>
                <button className="eu-ghost" onClick={() => window.eurus?.openSettingsWindow()} title="Ajustes">
                  <Settings size={15} strokeWidth={1.5} />
                </button>
              </div>
            ) : (
              <span className="eu-status" data-flip="status">
                {screenSharing && <MonitorUp size={14} strokeWidth={1.5} aria-label="Pantalla compartida" />}
                {dictating ? <AudioLines size={15} strokeWidth={1.5} /> : <span className="eu-dot" data-state={voiceStatus} />}
                {statusLabel}
              </span>
            )}
            <div className="eu-sep" />
            <button className="eu-ghost" data-flip="more" data-active={menuOpen} onClick={() => setMenuOpen((v) => !v)} title={menuOpen ? 'Cerrar acciones' : 'Más acciones'}>
              <Ellipsis size={18} strokeWidth={1.75} />
            </button>
          </div>
      )}

      {/* Voice conversation thread. Renders only once a typed message has been routed to
          the agent or the agent has spoken — combines local sent messages and agent
          transcriptions. */}
      {view === 'text' && hasConversation && !showMap && (
        <EurusTranscript userMessages={voiceUserMessages} brainEvents={brainEvents} spoken={spokenAll} />
      )}
      {view === 'text' && hasConversation && showMap && (
        <div
          style={{
            flex: 1,
            minHeight: 320,
            borderTop: '1px solid var(--color-edge-soft)',
            position: 'relative',
          }}
        >
          <EurusConversationMap
            userMessages={voiceUserMessages}
            brainEvents={brainEvents}
            onClose={() => setShowMap(false)}
          />
        </div>
      )}

      {/* Open items drawer (sessions + content windows), above the text box so it doesn't
          shove the input around. */}
      {view === 'text' && showOpenItems && (
        <OpenItemsPanel onClose={() => setShowOpenItems(false)} />
      )}

      {view === 'text' && (
        <div ref={bottomRef} style={{ flexShrink: 0, paddingTop: hasConversation || showOpenItems ? 8 : 0 }}>
          <div className="eu-well">
            {hasContext && <ContextBadges items={attachedContext} onRemove={toggleContext} />}
            <AttachmentTray items={attachments} onRemove={(i) => setAttachments((p) => p.filter((_, j) => j !== i))} onClear={() => setAttachments([])} />

            {/* Textarea over a mirror of its text: the mirror sizes the box and draws the
                grey dictation guess right after the confirmed text. */}
            {/* Up to 5 lines; beyond that it scrolls, with a top fade once scrolled. */}
            <div ref={textBoxRef} className="eu-text"
              onScroll={(e) => { e.currentTarget.dataset.scrolled = String(e.currentTarget.scrollTop > 0) }}
              style={{
                minHeight: 26, maxHeight: 4 + 22 * 5, overflowY: 'auto', scrollbarWidth: 'none',
                display: 'grid', fontSize: '15px', lineHeight: '22px', padding: '4px 6px 0',
              }}>
              <div aria-hidden style={{
                gridArea: '1 / 1', whiteSpace: 'pre-wrap', overflowWrap: 'anywhere',
                color: 'transparent', pointerEvents: 'none',
              }}>
                {value}
                {interim && <span style={{ color: 'var(--color-fg-faint)' }}>{value && !/\s$/.test(value) ? ' ' : ''}{interim}</span>}
                {'​'}
              </div>
              <textarea ref={inputRef} rows={1} value={value} onChange={(e) => setValue(e.target.value)}
                onKeyDown={handleInputKeyDown}
                // Pasted screenshots attach like dropped ones; plain text pastes as usual.
                onPaste={(e) => { if (e.clipboardData.files.length) { e.preventDefault(); pasteFiles(e.clipboardData.files) } }}
                // Clicking the orb doesn't activate Eurus: without the keyboard, ask for it.
                onPointerDown={() => { if (!document.hasFocus()) window.eurus?.inputExpand() }}
                placeholder={interim ? '' : 'Pregúntame lo que quieras…'}
                className="eu-input"
                style={{
                  gridArea: '1 / 1', height: '100%', overflow: 'hidden', overflowWrap: 'anywhere',
                  background: 'transparent', color: 'rgba(255,255,255,0.92)',
                  fontSize: 'inherit', lineHeight: 'inherit', fontFamily: 'inherit',
                  outline: 'none', border: 'none', cursor: 'text', resize: 'none', padding: 0,
                }} />
            </div>

            <div className="eu-actions">
              {dictating ? (
                <>
                  <DictationWave />
                  <span className="eu-kbd eu-timer">{dictationStart !== null && <DictationTimer start={dictationStart} />}</span>
                  <div style={{ flex: 1 }} />
                  <kbd className="eu-kbd eu-kbd-text">Esc</kbd>
                  <button className="eu-text-btn" onClick={cancelDictation}>Cancelar</button>
                  <button className="eu-primary" onClick={finishDictation}>
                    <Check size={15} strokeWidth={2.25} />
                    Terminar
                  </button>
                </>
              ) : (
                <>
              <button className="eu-btn" data-active={attachments.length > 0} onClick={() => attachPaths()} title="Adjuntar archivos (o arrástralos aquí)">
                <Paperclip size={15} strokeWidth={1.5} />
              </button>
              <button className="eu-btn" data-active={micOn} disabled={!isConnected} onClick={handleToggleMic}
                title={micOn ? 'Detener dictado' : 'Dictar'}>
                <Mic size={15} strokeWidth={1.5} />
              </button>
              <button className="eu-btn" onClick={() => startCall()} title="Conversación por voz">
                <AudioLines size={15} strokeWidth={1.5} />
              </button>
              <div style={{ flex: 1, minWidth: 0, padding: '0 4px' }}>
                {slashMatches.length ? (
                  // `/` commands in the action row, below the text, so they never cover it.
                  <div role="listbox" aria-label="Comandos" style={{ display: 'flex', gap: 4, overflow: 'hidden' }}>
                    {slashMatches.slice(slashStart, slashStart + 6).map((n, i) => (
                      <button key={n} className="eu-tab" onClick={() => pickSlash(n)} tabIndex={-1}
                        role="option" aria-selected={slashStart + i === slashIdx} data-active={slashStart + i === slashIdx}
                        onMouseEnter={() => setSlashSel(slashStart + i)}
                        style={{ fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace', fontSize: 11 }}
                        title={n === 'new' ? 'Nueva conversación' : APP_COMMANDS[`/${n}`] ? 'Abrir ventana'
                          : flowNames.includes(n) ? `Lanzar el flujo ${n}` : skills.find((s) => s.name === n)?.description}>
                        /{n}
                      </button>
                    ))}
                  </div>
                ) : (
                  // Latest clipboard item only: the action row stays quiet.
                  <ClipboardSuggestions items={availableItems.slice(0, 1)} onAttach={toggleContext} size="sm" />
                )}
              </div>
              <kbd className="eu-kbd"><CornerDownLeft size={12} strokeWidth={1.75} /></kbd>
              <span className="eu-hint">para enviar</span>
              <button className="eu-send" onClick={handleSend} disabled={!value.trim() || !voiceAvailable} title={voiceAvailable ? 'Enviar' : 'Eurus no está conectado'}>
                <ArrowRight size={16} strokeWidth={2} />
              </button>
                </>
              )}
            </div>
          </div>
        </div>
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
    </div>
    </RoomContext.Provider>
  )
}

export default InputWindow
