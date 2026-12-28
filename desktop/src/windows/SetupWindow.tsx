import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, AudioLines, AudioWaveform, Check, FolderOpen, Loader2, Mic, Play, Radio, RotateCw, Sparkles, Type, Volume2, VolumeX, X as Cross } from 'lucide-react'
import { EuCard, EuHeader } from '../components/EuWindow'
import { Toggle } from '../components/SettingsSection'
import VoiceWave from '../components/VoiceWave'
import BrainAccount, { BRAINS, BrainLogo, type Brain } from '../components/BrainAccount'
import type { SetupCheck, SetupConfig } from '../types/api'

// First-run setup: a canvas with the voice pipeline (mic → LiveKit → turns → STT → LLM → TTS →
// speaker). Each stage moves the camera to the block it configures; below it, that block's form.
// Requirements first (livekit-server, uv, the agent and its packages), then the voice: any engine,
// tried with a click, and from there each stage is spoken in it. All saved at the end (`setup.rs`,
// the agent's `python -m eurus.config.setup`).

type NodeId = 'mic' | 'livekit' | 'turn' | 'stt' | 'llm' | 'tts' | 'speaker'
type Stage = 'welcome' | 'requirements' | 'voice' | 'livekit' | 'turn' | 'stt' | 'llm' | 'done'
const STAGES: Stage[] = ['welcome', 'requirements', 'voice', 'livekit', 'turn', 'stt', 'llm', 'done']
// The block each stage configures, and back.
const NODE_OF: Partial<Record<Stage, NodeId>> = { voice: 'tts', livekit: 'livekit', turn: 'turn', stt: 'stt', llm: 'llm' }
const STAGE_OF = Object.fromEntries(Object.entries(NODE_OF).map(([s, n]) => [n, s])) as Partial<Record<NodeId, Stage>>
// Each stage's heading, also what the chosen voice says on arrival.
const LEADS: Partial<Record<Stage, { title: string; text: string }>> = {
  requirements: { title: 'Lo que necesito en este Mac', text: 'Lo compruebo y, si falta algo, lo instalas con un clic.' },
  voice: { title: 'Elige mi voz', text: 'Toca una para oírla. Con ella te acompaño el resto del camino.' },
  livekit: { title: 'La sala de voz', text: 'Por donde viaja el audio entre la app y yo.' },
  turn: { title: 'Cuándo terminaste de hablar', text: 'Decide en qué momento respondo.' },
  stt: { title: 'Cómo te escucho', text: 'Convierte tu voz en texto.' },
  llm: { title: 'Con qué pienso', text: 'El modelo que entiende y responde.' },
  done: { title: 'Listo para escucharte.', text: 'Guardo tu configuración, arranco lo necesario y abro la ventana principal. Todo se cambia después en Ajustes.' },
}
// What the chosen voice says on arriving at each stage: what the block is, why it matters and
// what each option means, for someone who has never heard of any of it. The screen stays short.
// ponytail: fixed text, not the LLM: no model is configured yet while this runs.
const SPOKEN: Partial<Record<Stage, string>> = {
  livekit: 'Primero, la sala de voz. Es por donde viaja el audio entre tú y yo, como en una llamada. '
    + 'Si solo vas a hablarme desde este Mac, elige el servidor local: lo arranco yo, es gratis y no necesitas cuenta. '
    + 'Si quieres hablarme desde el iPhone fuera de casa, o desde otro equipo, usa un servidor en internet como LiveKit Cloud, que tiene un plan gratuito; ahí copias su dirección y sus claves.',
  turn: 'Ahora, cuándo terminaste de hablar. Para no interrumpirte, tengo que adivinar si acabaste la frase o solo estás pensando. '
    + 'Smart Turn es un modelo pequeño que escucha tu entonación en este Mac; es el que te recomiendo. '
    + 'También puedo decidirlo leyendo el texto, o esperar sin más una pausa fija, que es lo más simple pero a veces corta. '
    + 'Debajo puedes hacer que espere a oír mi nombre antes de atenderte: así no reacciono a todo lo que se dice cerca.',
  stt: 'Ahora, cómo te escucho. Es la pieza que convierte tu voz en texto para que pueda entenderte. '
    + 'Whisper corre en tu Mac: es gratis, muy preciso en español y tu audio no sale del equipo; la primera vez descarga el modelo. '
    + 'El dictado de macOS es más ligero, pero necesita macOS 26. '
    + 'ElevenLabs lo hace en sus servidores, rápido y preciso, pero es de pago y tu audio viaja a internet.',
  llm: 'Ahora, con qué pienso. Es el modelo de lenguaje: entiende lo que me pides, decide qué hacer y redacta la respuesta. '
    + 'Anthropic, OpenAI y OpenRouter funcionan en la nube con una clave de pago; se paga por uso. Te recomiendo Anthropic con Haiku, que es rápido para conversar. '
    + 'Ollama corre gratis en tu Mac, aunque más lento y menos capaz. '
    + 'Y si ya usas Claude Code u OpenCode, puedo pensar con tu suscripción, sin clave, aunque respondo más despacio. '
    + 'Las claves se guardan solo en este Mac.',
  done: 'Listo. Cuando pulses Empezar guardo tu configuración, arranco lo necesario y abro la ventana principal. Cualquier pieza la puedes cambiar después en Ajustes.',
}
const PREVIEW = 'Hola, soy Eurus. Así sonaría mi voz.'

const W = 150, H = 86, GAP = 64
const ORDER: NodeId[] = ['mic', 'livekit', 'turn', 'stt', 'llm', 'tts', 'speaker']
const X = Object.fromEntries(ORDER.map((id, i) => [id, i * (W + GAP)])) as Record<NodeId, number>
const NODES: Record<NodeId, { title: string; icon: typeof Mic }> = {
  mic: { title: 'Micrófono', icon: Mic },
  livekit: { title: 'LiveKit', icon: Radio },
  turn: { title: 'Turnos', icon: AudioWaveform },
  stt: { title: 'Voz a texto', icon: Type },
  llm: { title: 'Modelo', icon: Sparkles },
  tts: { title: 'Texto a voz', icon: AudioLines },
  speaker: { title: 'Altavoz', icon: Volume2 },
}
// The agent's frame: the four blocks that run in Eurus.
const GROUP = { x: X.turn - 22, y: -44, w: X.tts + W - X.turn + 44, h: H + 66 }
const WORLD = { x: -30, y: GROUP.y - 20, w: X.speaker + W + 60, h: GROUP.h + 60 }

type Option = { id: string; title: string; note: string; tags?: string[]; key?: string; optional?: boolean }
const OPTIONS: Record<'turn' | 'stt' | 'llm' | 'tts', { path: string; options: Option[] }> = {
  turn: { path: 'pipeline.turn_detection', options: [
    { id: 'smart_turn', title: 'Smart Turn', note: 'Escucha tu entonación para saber si terminaste.', tags: ['En tu Mac', 'Recomendado'] },
    { id: 'model', title: 'Por el texto', note: 'Decide leyendo lo que transcribí.', tags: ['En tu Mac'] },
    { id: 'vad', title: 'Solo silencio', note: 'Una pausa fija. Lo más simple.', tags: ['Sin modelo'] },
  ] },
  stt: { path: 'pipeline.stt_provider', options: [
    { id: 'mlx_whisper', title: 'Whisper', note: 'Preciso en español. Tu audio no sale del Mac.', tags: ['En tu Mac', 'Gratis', 'Recomendado'] },
    { id: 'macos_stt', title: 'Dictado de macOS', note: 'El del sistema. Necesita macOS 26.', tags: ['En tu Mac', 'Gratis'] },
    { id: 'elevenlabs', title: 'ElevenLabs', note: 'Rápido y preciso, en sus servidores.', tags: ['Nube', 'De pago'], key: 'EURUS_ELEVENLABS_API_KEY' },
  ] },
  llm: { path: 'pipeline.llm_provider', options: [
    { id: 'anthropic', title: 'Anthropic', note: 'Claude. Haiku es rápido para conversar.', tags: ['Nube', 'De pago', 'Recomendado'], key: 'EURUS_ANTHROPIC_API_KEY' },
    { id: 'openai', title: 'OpenAI', note: 'Los modelos GPT.', tags: ['Nube', 'De pago'], key: 'EURUS_OPENAI_API_KEY' },
    { id: 'openrouter', title: 'OpenRouter', note: 'Muchos modelos, una clave.', tags: ['Nube', 'De pago'], key: 'EURUS_OPENROUTER_API_KEY' },
    { id: 'ollama', title: 'Ollama', note: 'Modelos abiertos. Necesita Ollama.', tags: ['En tu Mac', 'Gratis'] },
    { id: 'claude', title: 'Claude', note: 'Con tu cuenta de Claude, sin clave.', tags: ['Tu suscripción'] },
    { id: 'chatgpt', title: 'ChatGPT', note: 'Con tu cuenta de ChatGPT, sin clave.', tags: ['Tu suscripción'] },
  ] },
  tts: { path: 'pipeline.tts_provider', options: [
    { id: 'phonon', title: 'Phonon', note: 'Natural; admite voces propias.', tags: ['En tu Mac', 'Gratis', 'Recomendado'], key: 'HF_TOKEN', optional: true },
    { id: 'macos_tts', title: 'Voz de macOS', note: 'Las del sistema, instantáneas.', tags: ['En tu Mac', 'Gratis'] },
    { id: 'elevenlabs', title: 'ElevenLabs', note: 'La más natural y expresiva.', tags: ['Nube', 'De pago'], key: 'EURUS_ELEVENLABS_API_KEY' },
    { id: 'openai', title: 'OpenAI', note: 'Natural, pocas voces.', tags: ['Nube', 'De pago'], key: 'EURUS_OPENAI_API_KEY' },
  ] },
}
const MODELS: Record<string, string> = { anthropic: 'claude-haiku-5-5', openrouter: 'anthropic/claude-haiku-5.5', ollama: 'qwen3:4b', claude: BRAINS.claude.model, chatgpt: BRAINS.chatgpt.model, openai: '' }
const KEY_NAMES: Record<string, string> = {
  EURUS_ANTHROPIC_API_KEY: 'Clave de Anthropic', EURUS_OPENAI_API_KEY: 'Clave de OpenAI', EURUS_OPENROUTER_API_KEY: 'Clave de OpenRouter',
  EURUS_ELEVENLABS_API_KEY: 'Clave de ElevenLabs', HF_TOKEN: 'Token de Hugging Face',
}
// Where to get each key; the key itself stays in the agent's .env on this Mac.
const KEY_URLS: Record<string, string> = {
  EURUS_ANTHROPIC_API_KEY: 'https://console.anthropic.com/settings/keys', EURUS_OPENAI_API_KEY: 'https://platform.openai.com/api-keys',
  EURUS_OPENROUTER_API_KEY: 'https://openrouter.ai/keys', EURUS_ELEVENLABS_API_KEY: 'https://elevenlabs.io/app/settings/api-keys',
  HF_TOKEN: 'https://huggingface.co/settings/tokens',
}
const REQS: Record<string, { title: string; why: string; node: NodeId | 'group' }> = {
  livekit: { title: 'Servidor LiveKit', why: 'Lleva el audio en tiempo real entre esta app y yo.', node: 'livekit' },
  uv: { title: 'uv', why: 'Instala Python y mis librerías sin tocar el resto de tu sistema.', node: 'group' },
  agent: { title: 'Mi carpeta', why: 'Donde está mi programa: el que escucha, piensa y habla.', node: 'group' },
  deps: { title: 'Librerías de voz e IA', why: 'Lo que uso para entender audio y hablar. Instalarlas puede tardar varios minutos.', node: 'group' },
}

type Lk = { local: boolean; url: string; apiKey: string; apiSecret: string }

export default function SetupWindow() {
  const api = window.eurus!
  const [stage, setStage] = useState<Stage>('welcome')
  const [check, setCheck] = useState<SetupCheck | null>(null)
  const [checking, setChecking] = useState(false)
  const [installing, setInstalling] = useState<string | null>(null)
  const [line, setLine] = useState('')
  const [installError, setInstallError] = useState<Record<string, string>>({})
  const [dir, setDir] = useState<string | null>(null)
  const [config, setConfig] = useState<SetupConfig | null>(null)
  const [values, setValues] = useState<Record<string, string | boolean | null>>({})
  const [keys, setKeys] = useState<Record<string, string>>({})
  const [lk, setLk] = useState<Lk>({ local: true, url: '', apiKey: '', apiSecret: '' })
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [visited, setVisited] = useState<Set<Stage>>(new Set(['welcome']))
  const [voices, setVoices] = useState<Record<string, { id: string; name: string; note: string }[] | 'loading' | { error: string }>>({})
  const [speaking, setSpeaking] = useState<string | null>(null)
  const [muted, setMuted] = useState(() => localStorage.getItem('eu.setupMuted') === '1')

  const runCheck = useCallback(async (d = dir) => {
    setChecking(true)
    try {
      const c = await api.setupCheck(d)
      setCheck(c)
      setDir(c.agentDir)
      if (!c.items.find((i) => i.id === 'livekit')?.ok) setLk((v) => ({ ...v, local: false }))
    } finally {
      setChecking(false)
    }
  }, [api, dir])

  useEffect(() => api.onSetupLine((_id, l) => l.trim() && setLine(l.trim())), [api])
  useEffect(() => { if (stage === 'requirements' && !check) runCheck() }, [stage, check, runCheck])

  const install = async (id: string) => {
    setInstalling(id)
    setLine('')
    setInstallError((e) => ({ ...e, [id]: '' }))
    try {
      const r = await api.setupInstall(id, dir)
      if (!r.ok) setInstallError((e) => ({ ...e, [id]: r.error || 'falló la instalación' }))
    } catch (e) {
      setInstallError((x) => ({ ...x, [id]: String(e) }))
    } finally {
      setInstalling(null)
      await runCheck()
    }
  }

  const pick = async () => {
    const d = await api.setupPickFolder()
    if (d) await runCheck(d)
  }

  const ok = (id: string) => !!check?.items.find((i) => i.id === id)?.ok
  const agentReady = ok('uv') && ok('agent') && ok('deps')

  // The agent's current choices, once its packages are there.
  useEffect(() => {
    if (!agentReady || !dir || config) return
    api.setupConfig(dir).then((c) => { if (c?.values) { setConfig(c); setValues(c.values) } }).catch((e) => setError(String(e)))
  }, [agentReady, dir, config, api])

  const go = (s: Stage) => {
    setError(null)
    setStage(s)
    setVisited((v) => new Set(v).add(s))
  }
  const index = STAGES.indexOf(stage)
  const next = () => go(STAGES[Math.min(index + 1, STAGES.length - 1)])
  const back = () => go(STAGES[Math.max(index - 1, 0)])

  const [brainModels, setBrainModels] = useState<{ id: string; name: string }[]>([])
  const pickOption = (block: keyof typeof OPTIONS, id: string) => {
    setValues((v) => {
      const brain = block === 'llm' && id in BRAINS ? BRAINS[id as Brain] : null
      const out: typeof v = { ...v, [OPTIONS[block].path]: brain ? 'acp' : id, ...(brain && { 'pipeline.acp.profile': brain.profile }) }
      // A new provider gets its usual model unless the user typed one of their own.
      if (block === 'llm' && (!v['pipeline.llm_model'] || Object.values(MODELS).includes(String(v['pipeline.llm_model'])))) out['pipeline.llm_model'] = MODELS[id] ?? ''
      return out
    })
  }
  const picked = (block: keyof typeof OPTIONS) => {
    const v = String(values[OPTIONS[block].path] ?? '')
    if (block !== 'llm' || v !== 'acp') return v
    return values['pipeline.acp.profile'] === BRAINS.chatgpt.profile ? 'chatgpt' : 'claude'
  }
  const optionOf = (block: keyof typeof OPTIONS) => OPTIONS[block].options.find((o) => o.id === picked(block))
  const keyMissing = (block: keyof typeof OPTIONS) => {
    const o = optionOf(block)
    return !!o?.key && !o.optional && !config?.keys[o.key] && !keys[o.key]?.trim()
  }

  const provider = String(values['pipeline.tts_provider'] ?? '')
  const voicePath = config?.voicePaths[provider] ?? ''
  const voice = voicePath ? (values[voicePath] as string | null) : null
  const listed = voices[provider]
  const voiceName = (Array.isArray(listed) && listed.find((v) => v.id === voice)?.name) || voice
  const filledKeys = () => Object.fromEntries(Object.entries(keys).filter(([, v]) => v.trim()))

  // The engine's voices, once per engine (ElevenLabs again after its key changes).
  useEffect(() => {
    if (stage !== 'voice' || !dir || !provider || voices[provider]) return
    setVoices((v) => ({ ...v, [provider]: 'loading' }))
    api.setupVoices(dir, provider, filledKeys()).then((r) => {
      if (!r.ok) return setVoices((v) => ({ ...v, [provider]: { error: r.error ?? 'sin voces' } }))
      setVoices((v) => ({ ...v, [provider]: r.voices ?? [] }))
      // The configured voice, or the first whose name it starts ("Paulina" → "Paulina (Enhanced)").
      const list = r.voices ?? []
      const current = String(values[config!.voicePaths[provider]] ?? '')
      const match = list.find((x) => x.id === current) ?? list.find((x) => current && x.id.startsWith(current)) ?? list[0]
      if (match) setValues((v) => ({ ...v, [config!.voicePaths[provider]]: match.id }))
    }).catch((e) => setVoices((v) => ({ ...v, [provider]: { error: String(e) } })))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stage, dir, provider, voices])

  const player = usePlayer()
  const speak = async (text: string, as: string | null = voice) => {
    if (!dir || !provider) return { ok: false }
    player.wake()
    const id = await api.setupSay(dir, { provider, voice: as, text, keys: filledKeys() }).catch((e) => String(e))
    return typeof id === 'number' ? player.follow(id) : { ok: false, error: id }
  }
  // A new stage, mute or leaving cuts what is being said, here and in the helper.
  const hush = () => {
    player.stop()
    if (dir) api.setupHush(dir)
  }
  const tryVoice = async (id: string) => {
    player.wake() // inside the click: the audio context may start
    if (voicePath) setValues((v) => ({ ...v, [voicePath]: id }))
    setSpeaking(id)
    const r = await speak(PREVIEW, id)
    setSpeaking(null)
    setError(r.ok ? null : `No pude probar esa voz: ${'error' in r ? r.error : ''}`)
  }

  // After the voice is chosen, each stage is said in it on arrival (once).
  const said = useRef<Set<Stage>>(new Set())
  useEffect(() => {
    hush()
    const script = SPOKEN[stage]
    if (muted || !script || index <= STAGES.indexOf('voice') || said.current.has(stage)) return
    if (stage !== 'done') {
      said.current.add(stage)
      return void speak(script)
    }
    // The closing line waits for the wave to be born, so it is drawn as it is said. Marked
    // inside the timer: a cleanup (leaving, StrictMode's second run) must not lose it.
    const t = setTimeout(() => {
      said.current.add(stage)
      speak(script).finally(() => setClosed(true))
    }, 1800)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stage, muted])
  const toggleMute = () => {
    const next = !muted
    setMuted(next)
    localStorage.setItem('eu.setupMuted', next ? '1' : '0')
    if (next) hush()
  }

  // The provider's key: where to get it, and that it stays on this Mac. `changed`: after a new one.
  const keyField = (block: keyof typeof OPTIONS, changed?: () => void) => {
    const o = optionOf(block)
    if (!o?.key) return null
    const k = o.key
    return (
      <div className="su-key">
        <input className="eu-field" type="password" value={keys[k] ?? ''} aria-invalid={keyMissing(block)}
          onChange={(e) => setKeys({ ...keys, [k]: e.target.value })} onBlur={() => { if (keys[k]?.trim()) changed?.() }}
          placeholder={config?.keys[k] ? `${KEY_NAMES[k]}: ya guardada (escribe para cambiarla)` : `${KEY_NAMES[k]}${o.optional ? ' (opcional)' : ''}`} />
        <small>
          Se guarda solo en este Mac. <a href={KEY_URLS[k]}>Dónde la consigo</a>
        </small>
      </div>
    )
  }

  const canNext = (() => {
    if (stage === 'requirements') return agentReady && !!config
    if (stage === 'livekit') return lk.local ? ok('livekit') : !!(lk.url.trim() && lk.apiKey.trim() && lk.apiSecret.trim())
    if (stage === 'llm') return !keyMissing('llm') && !!String(values['pipeline.llm_model'] ?? '').trim()
    if (stage === 'stt') return !keyMissing('stt')
    if (stage === 'voice') return !keyMissing('tts') && !!voice && !speaking
    return true
  })()

  const finish = async () => {
    if (!dir) return
    setSaving(true)
    setError(null)
    try {
      const changed = Object.fromEntries(Object.entries(values).filter(([k, v]) => config?.values[k] !== v))
      const r = await api.setupConfig(dir, { values: { ...changed, 'voice.mode': 'pipeline' }, keys: filledKeys() })
      if (r.ok === false) throw new Error(r.error)
      await api.setupFinish(dir, lk)
      api.windowClose()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
      setSaving(false)
    }
  }

  // What each block shows under its title, and how it looks.
  const sub: Record<NodeId, string> = {
    mic: 'tu voz',
    livekit: !check ? 'sala de voz' : stage === 'requirements' && !ok('livekit') ? 'sin instalar' : lk.local ? (ok('livekit') ? 'en este Mac' : 'sin instalar') : lk.url.replace(/^\w+:\/\//, '').split('/')[0] || 'remoto',
    turn: OPTIONS.turn.options.find((o) => o.id === values['pipeline.turn_detection'])?.title ?? 'por elegir',
    stt: optionOf('stt')?.title ?? 'por elegir',
    llm: values['pipeline.llm_model'] ? String(values['pipeline.llm_model']) : optionOf('llm')?.title ?? 'por elegir',
    tts: voice ? `${optionOf('tts')?.title ?? ''} · ${voiceName}` : optionOf('tts')?.title ?? 'por elegir',
    speaker: 'su voz',
  }
  // The end: a light runs through the chain (1), the blocks gather into one point (2) and the
  // voice wave is born there (3), drawing the closing line as it is said.
  const [finale, setFinale] = useState(0)
  const [closed, setClosed] = useState(false) // the closing line was said (or failed)
  useEffect(() => {
    if (stage !== 'done') return setFinale(0)
    setFinale(1)
    const timers = [setTimeout(() => setFinale(2), 1300), setTimeout(() => setFinale(3), 2200)]
    return () => timers.forEach(clearTimeout)
  }, [stage])

  const reqFocus = check?.items.find((i) => !i.ok)
  const focus: NodeId | 'group' | 'all' = stage === 'welcome' || stage === 'done' ? 'all'
    : stage === 'requirements' ? (installing ? REQS[installing].node : reqFocus ? REQS[reqFocus.id].node : 'group')
    : NODE_OF[stage]!
  const nodeState = (id: NodeId): 'idle' | 'focus' | 'done' | 'error' => {
    if (focus === id || (focus === 'group' && ['turn', 'stt', 'llm', 'tts'].includes(id))) return 'focus'
    if (stage === 'done') return 'done'
    if (id === 'mic') return visited.has('livekit') ? 'done' : 'idle'
    if (id === 'speaker') return index > STAGES.indexOf('voice') ? 'done' : 'idle'
    if (id === 'livekit' && check && lk.local && !ok('livekit') && stage === 'requirements') return 'error'
    const s = STAGE_OF[id]
    return s && visited.has(s) && STAGES.indexOf(s) < index ? 'done' : 'idle'
  }

  return (
    <EuCard>
      <EuHeader title="Configurar Eurus" subtitle={stage === 'welcome' ? 'Primera vez' : `Paso ${index} de ${STAGES.length - 1} · ${TITLES[stage]}`}>
        {index > STAGES.indexOf('voice') && (
          <button className="eu-ghost" onClick={toggleMute} title={muted ? 'Que me oigas en cada paso' : 'Silenciarme'}>{muted ? <VolumeX size={15} /> : <Volume2 size={15} />}</button>
        )}
      </EuHeader>
      <div className="su-body">
        <Canvas focus={focus} state={nodeState} sub={sub} finale={finale} wave={player.analyser} waiting={!muted && !closed && !player.playing}
          onPick={(id) => { const s = STAGE_OF[id]; if (config && s && stage !== 'requirements') go(s) }} />
        <div className="su-panel" key={stage}>
          {stage === 'welcome' && (
            <div className="su-hero">
              <h1>Hola, soy Eurus.</h1>
              <p>Un asistente al que le hablas y que te contesta con voz: puedo mirar tu pantalla, ayudarte con tus archivos y trabajar con agentes de código. Para hablar hacen falta varias piezas, de tu micrófono a mi voz; arriba las ves, y aquí las preparamos una a una.</p>
              <p className="su-sub">Primero reviso que este Mac tenga lo necesario. Luego eliges cómo funciona cada pieza: en tu Mac, gratis y privado, o en la nube, con una cuenta. Todo se puede cambiar después en Ajustes.</p>
            </div>
          )}

          {stage === 'requirements' && (
            <>
              <Lead {...LEADS.requirements!} action={<button className="eu-text-btn" onClick={() => runCheck()} disabled={checking}><RotateCw size={12} /> Comprobar</button>} />
              <div className="su-reqs">
                {(check?.items ?? Object.keys(REQS).map((id) => ({ id, ok: false, detail: '', fix: null }))).map((it) => (
                  <div key={it.id} className="su-req" data-ok={it.ok}>
                    <span className="su-req-mark">
                      {checking || installing === it.id ? <Loader2 size={14} className="su-spin" /> : it.ok ? <Check size={14} /> : check ? <Cross size={14} /> : <Loader2 size={14} className="su-spin" />}
                    </span>
                    <span className="su-req-text">
                      <b>{REQS[it.id].title} <em>{installing === it.id ? 'instalando…' : check ? it.detail : 'comprobando…'}</em></b>
                      <small data-error={!!installError[it.id]}>
                        {installing === it.id ? line || it.fix : installError[it.id] || REQS[it.id].why}
                      </small>
                    </span>
                    {!it.ok && check && it.id === 'agent' && <button className="su-act" onClick={pick}><FolderOpen size={12} /> Elegir carpeta</button>}
                    {!it.ok && check && it.fix && (
                      <button className="su-act" disabled={!!installing} onClick={() => install(it.id)} title={it.fix}>Instalar</button>
                    )}
                    {!it.ok && check && it.id === 'livekit' && !it.fix && <small className="su-req-aside">sin Homebrew: instálalo de livekit.io o usa un servidor remoto</small>}
                  </div>
                ))}
              </div>
              {check && agentReady && !ok('livekit') && <p className="su-note">Sin LiveKit local puedes seguir con un servidor remoto.</p>}
            </>
          )}

          {stage === 'livekit' && (
            <>
              <Lead {...LEADS.livekit!} />
              <Choices value={lk.local ? 'local' : 'remote'} onPick={(id) => setLk({ ...lk, local: id === 'local' })} options={[
                { id: 'local', title: 'En este Mac', note: ok('livekit') ? 'Lo arranco yo. Este Mac y tu red local.' : 'Necesita livekit-server instalado.', tags: ['Gratis', 'Sin cuenta', 'Recomendado'], disabled: !ok('livekit') },
                { id: 'remote', title: 'En internet', note: 'LiveKit Cloud u otro: desde cualquier lugar.', tags: ['Cuenta'] },
              ]} />
              {!lk.local && (
                <div className="su-fields">
                  <input className="eu-field" placeholder="wss://tu-proyecto.livekit.cloud" value={lk.url} onChange={(e) => setLk({ ...lk, url: e.target.value })} />
                  <input className="eu-field" placeholder="API key" value={lk.apiKey} onChange={(e) => setLk({ ...lk, apiKey: e.target.value })} />
                  <input className="eu-field" type="password" placeholder="API secret" value={lk.apiSecret} onChange={(e) => setLk({ ...lk, apiSecret: e.target.value })} />
                </div>
              )}
            </>
          )}

          {stage === 'turn' && (
            <>
              <Lead {...LEADS.turn!} />
              <Choices value={String(values['pipeline.turn_detection'] ?? '')} onPick={(id) => pickOption('turn', id)} options={OPTIONS.turn.options} />
              <label className="su-switch">
                <Toggle on={values['pipeline.wake_word.enabled'] === true} onChange={(on) => setValues({ ...values, 'pipeline.wake_word.enabled': on })} label="Palabra de activación" />
                <span>Esperar a que digas «Eurus»</span>
              </label>
            </>
          )}

          {stage === 'voice' && (
            <>
              <Lead {...LEADS.voice!} />
              <Choices value={provider} onPick={(id) => pickOption('tts', id)} options={OPTIONS.tts.options} />
              {keyField('tts', () => { if (provider === 'elevenlabs') setVoices(({ elevenlabs: _, ...rest }) => rest) })}
              <div className="su-voices">
                {(() => {
                  const list = voices[provider]
                  if (!list || list === 'loading') return <small className="su-note"><Loader2 size={12} className="su-spin" /> Buscando voces…</small>
                  if ('error' in list) return <small className="su-error">{list.error}</small>
                  if (!list.length) return <small className="su-note">Este motor no tiene voces aquí.</small>
                  return list.map((v) => (
                    <button key={v.id} role="radio" aria-checked={voice === v.id} className="su-voice" onClick={() => tryVoice(v.id)} disabled={!!speaking && speaking !== v.id}>
                      <span className="su-voice-play">{speaking === v.id ? <Loader2 size={12} className="su-spin" /> : <Play size={11} />}</span>
                      <b>{v.name}</b>
                      <small>{v.note}</small>
                    </button>
                  ))
                })()}
              </div>
              {speaking && provider === 'phonon' && <p className="su-note">La primera vez el modelo tarda unos segundos en cargar.</p>}
            </>
          )}

          {(stage === 'stt' || stage === 'llm') && (
            <>
              <Lead {...LEADS[stage]!} />
              <Choices value={picked(stage)} onPick={(id) => pickOption(stage, id)} options={OPTIONS[stage].options} />
              <div className="su-fields">
                {stage === 'llm' && (values['pipeline.llm_provider'] === 'acp' && brainModels.length ? (
                  <select className="eu-field" aria-label="Modelo" value={String(values['pipeline.llm_model'] ?? '')} onChange={(e) => setValues({ ...values, 'pipeline.llm_model': e.target.value })}>
                    {!brainModels.some((m) => m.id === values['pipeline.llm_model']) && <option value={String(values['pipeline.llm_model'] ?? '')}>{String(values['pipeline.llm_model'] || 'Elige un modelo')}</option>}
                    {brainModels.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
                  </select>
                ) : (
                  <input className="eu-field" placeholder="nombre del modelo" value={String(values['pipeline.llm_model'] ?? '')} onChange={(e) => setValues({ ...values, 'pipeline.llm_model': e.target.value })} />
                ))}
                {stage === 'llm' && values['pipeline.llm_provider'] === 'acp' && <BrainAccount profile={BRAINS[picked('llm') as Brain].profile} onModels={setBrainModels} />}
                {keyField(stage)}
              </div>
            </>
          )}

          {stage === 'done' && (
            <div className="su-hero">
              <h1>{LEADS.done!.title}</h1>
              <p>{LEADS.done!.text}{values['pipeline.wake_word.enabled'] === true ? ' Cuando quieras hablarme, di «Eurus».' : ''}</p>
            </div>
          )}

          {error && <p className="su-error">{error}</p>}
        </div>

        <div className="su-nav">
          {index > 0 ? <button className="eu-text-btn" onClick={back} disabled={saving}><ArrowLeft size={13} /> Atrás</button> : <span />}
          <div className="su-dots">{STAGES.slice(1).map((s) => <i key={s} data-on={s === stage} data-seen={visited.has(s)} />)}</div>
          {stage === 'done'
            ? <button className="eu-primary" onClick={finish} disabled={saving}>{saving ? <Loader2 size={14} className="su-spin" /> : <Check size={14} />} Empezar</button>
            : <button className="eu-primary" onClick={next} disabled={!canNext}>{stage === 'welcome' ? 'Empezar' : 'Siguiente'} <ArrowRight size={14} /></button>}
        </div>
      </div>
    </EuCard>
  )
}

const TITLES: Record<Stage, string> = { welcome: '', requirements: 'Requisitos', voice: 'Voz', livekit: 'LiveKit', turn: 'Turnos', stt: 'Voz a texto', llm: 'Modelo', done: 'Listo' }

function Lead({ title, text, action }: { title: string; text: string; action?: React.ReactNode }) {
  return (
    <div className="su-lead">
      <div><h2>{title}</h2><p>{text}</p></div>
      {action}
    </div>
  )
}

function Choices({ value, onPick, options }: { value: string; onPick: (id: string) => void; options: (Option & { disabled?: boolean })[] }) {
  return (
    <div className="su-choices" role="radiogroup">
      {options.map((o) => (
        <button key={o.id} role="radio" aria-checked={value === o.id} className="su-choice" disabled={o.disabled} onClick={() => onPick(o.id)}>
          <b style={{ display: 'flex', alignItems: 'center', gap: 6 }}>{o.id in BRAINS && <BrainLogo brain={o.id as Brain} />}{o.title}</b>
          <small>{o.note}</small>
          {o.tags && <span className="su-tags">{o.tags.map((t) => <i key={t} data-strong={t === 'Recomendado'}>{t}</i>)}</span>}
        </button>
      ))}
    </div>
  )
}

// The pipeline drawn in world units; the camera (one transform) frames the block in focus.
function Canvas({ focus, state, sub, finale, wave, waiting, onPick }: {
  focus: NodeId | 'group' | 'all'
  state: (id: NodeId) => 'idle' | 'focus' | 'done' | 'error'
  sub: Record<NodeId, string>
  /** 0 none; 1 the light runs; 2 the blocks gather; 3 the wave. */
  finale: number
  wave?: AnalyserNode
  /** The closing line is on its way: light runs along the flat wave meanwhile. */
  waiting: boolean
  onPick: (id: NodeId) => void
}) {
  const flowing = finale === 1
  const center = WORLD.x + WORLD.w / 2
  const ref = useRef<HTMLDivElement>(null)
  const [size, setSize] = useState({ w: 800, h: 320 })
  // Resizing the window and the form below growing both change it; measure after each render.
  const measure = () => {
    const el = ref.current
    if (el && (el.clientWidth !== size.w || el.clientHeight !== size.h)) setSize({ w: el.clientWidth, h: el.clientHeight })
  }
  useLayoutEffect(measure)
  useEffect(() => {
    window.addEventListener('resize', measure)
    return () => window.removeEventListener('resize', measure)
  })

  const cam = useMemo(() => {
    const box = focus === 'all' ? WORLD : focus === 'group' ? { x: GROUP.x - 40, y: GROUP.y - 30, w: GROUP.w + 80, h: GROUP.h + 60 } : { x: X[focus] - 120, y: -30, w: W + 240, h: H + 60 }
    const s = Math.min(size.w / box.w, size.h / box.h, focus === 'all' ? 1.2 : 1.6)
    return { s, x: size.w / 2 - (box.x + box.w / 2) * s, y: size.h / 2 - (box.y + box.h / 2) * s }
  }, [focus, size])

  const edges = ORDER.slice(0, -1).map((a, i) => [a, ORDER[i + 1]] as const)
  return (
    <div ref={ref} className="su-canvas" data-finale={finale} style={{ backgroundPosition: `${cam.x}px ${cam.y}px`, backgroundSize: `${24 * cam.s}px ${24 * cam.s}px` }}>
      <div className="su-world" style={{ transform: `translate(${cam.x}px, ${cam.y}px) scale(${cam.s})` }}>
        <div className="su-group" data-focus={focus === 'group'} style={{ left: GROUP.x, top: GROUP.y, width: GROUP.w, height: GROUP.h }}>
          <span>Agente Eurus</span>
        </div>
        <svg className="su-edges" style={{ left: 0, top: 0 }} width={WORLD.w} height={H} overflow="visible">
          {edges.map(([a, b], i) => {
            const x1 = X[a] + W, x2 = X[b], y = H / 2
            const d = `M ${x1} ${y} L ${x2} ${y}`
            const live = finale < 2 && (flowing || (state(a) !== 'idle' && state(b) !== 'idle'))
            return (
              <g key={a} data-live={live} style={{ ['--i' as string]: i }}>
                <path d={d} className="su-edge" />
                {live && (
                  <circle r="2.5" className="su-pulse">
                    <animateMotion dur={flowing ? '0.7s' : '1.6s'} begin={flowing ? `${i * 0.35}s` : '0s'} repeatCount="indefinite" path={d} />
                  </circle>
                )}
              </g>
            )
          })}
        </svg>
        {ORDER.map((id, i) => {
          const Icon = NODES[id].icon
          const st = state(id)
          return (
            <button key={id} className="su-node" data-state={st} data-flow={flowing} onClick={() => onPick(id)}
              style={{ left: X[id], top: 0, width: W, height: H, ['--i' as string]: i,
                // Gathering: each block slides to the centre and shrinks to a point, the outer ones first.
                ['--to' as string]: `${center - X[id] - W / 2}px`, ['--far' as string]: Math.abs(i - 3) }}>
              <span className="su-node-icon"><Icon size={16} /></span>
              <b>{NODES[id].title}</b>
              <small>{sub[id]}</small>
              {st === 'done' && <span className="su-node-check"><Check size={9} strokeWidth={3} /></span>}
            </button>
          )
        })}
      </div>
      <div className="su-wave" data-on={finale >= 3}>
        <VoiceWave agent={finale >= 3 ? wave : undefined} thinking={finale >= 3 && waiting} />
      </div>
    </div>
  )
}

// Plays the voice as it is synthesized: each PCM chunk is queued right after the previous one,
// through an analyser the wave reads. `follow(id)` takes that line's chunks (others are dropped)
// and resolves once it has been heard; `stop` cuts it.
type Said = { ok: boolean; error?: string }
function usePlayer() {
  const ref = useRef<{ ctx: AudioContext; analyser: AnalyserNode } | null>(null)
  const line = useRef<{ id: number; at: number; sources: Set<AudioBufferSourceNode>; ended: Said | null; done: (r: Said) => void } | null>(null)
  const [analyser, setAnalyser] = useState<AnalyserNode>()
  const [playing, setPlaying] = useState(false)
  const wake = () => {
    if (!ref.current) {
      const ctx = new AudioContext()
      const a = ctx.createAnalyser()
      a.fftSize = 1024
      a.connect(ctx.destination)
      ref.current = { ctx, analyser: a }
      setAnalyser(a)
    }
    ref.current.ctx.resume().catch(() => {})
    return ref.current
  }
  const finish = (r: Said) => {
    const l = line.current
    if (!l) return
    line.current = null
    l.sources.forEach((src) => { try { src.stop() } catch { /* not started */ } })
    setPlaying(false)
    l.done(r)
  }
  useEffect(() => window.eurus!.onSetupAudio((msg) => {
    const l = line.current
    if (!l || msg.id !== l.id) return
    if (msg.pcm) {
      const p = wake()
      const pcm = new Int16Array(Uint8Array.from(atob(msg.pcm), (c) => c.charCodeAt(0)).buffer)
      const channels = msg.channels || 1
      const buffer = p.ctx.createBuffer(channels, pcm.length / channels, msg.rate || 24000)
      for (let c = 0; c < channels; c++) {
        const data = buffer.getChannelData(c)
        for (let i = 0; i < data.length; i++) data[i] = pcm[i * channels + c] / 32768
      }
      const src = p.ctx.createBufferSource()
      src.buffer = buffer
      src.connect(p.analyser)
      l.at = Math.max(l.at, p.ctx.currentTime + 0.05)
      src.start(l.at)
      l.at += buffer.duration
      l.sources.add(src)
      src.onended = () => {
        l.sources.delete(src)
        if (line.current === l && l.ended && !l.sources.size) finish(l.ended)
      }
      setPlaying(true)
    } else if (msg.done || msg.error) {
      l.ended = { ok: !msg.error, error: msg.error }
      if (!l.sources.size) finish(l.ended)
    }
  }), [])
  useEffect(() => () => { ref.current?.ctx.close() }, [])
  const follow = (id: number) => new Promise<Said>((done) => {
    finish({ ok: true }) // a line still playing gives way
    line.current = { id, at: 0, sources: new Set(), ended: null, done }
  })
  return { analyser, playing, wake, follow, stop: () => finish({ ok: true }) }
}
