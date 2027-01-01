import { useEffect, useRef, useState } from 'react'
import { Play } from 'lucide-react'
import { playSound } from '../hooks/useSounds'
import { readSounds, saveSounds, soundsFor, type SoundCase, type SoundPrefs } from '../lib/soundPrefs'
import { hintStyle, Section, Tab, Toggle } from './SettingsSection'

const CASES: [SoundCase, string, string][] = [
  ['thinking', 'Pensar', 'Eurus prepara una respuesta y tarda más de un segundo.'],
  ['mic', 'Micrófono', 'El micrófono se activa.'],
  ['heard', 'Te escuché', 'Eurus da por oído lo que acabas de decir, antes de responder.'],
  ['tools', 'Herramientas', 'Eurus usa una herramienta que tarda en responder, o trabaja un agente externo en la llamada.'],
]

/** Ajustes → Sonidos: applied and kept at once, no Guardar. */
export default function SoundsTab({ inputStyle }: { inputStyle: React.CSSProperties }) {
  const [prefs, setPrefs] = useState(readSounds)
  const [error, setError] = useState<string | null>(null)
  const change = (next: SoundPrefs) => { setPrefs(next); saveSounds(next) }

  // One at a time: a new one, or leaving the tab, stops the one playing.
  const turn = useRef(0)
  const stop = useRef(() => {})
  const silence = () => { turn.current++; stop.current(); stop.current = () => {} }
  const listen = async (sound: string) => {
    silence()
    const mine = turn.current
    setError(null)
    try {
      const end = await playSound(sound)
      if (mine === turn.current) stop.current = end
      else end()
    } catch {
      setError(`No se pudo reproducir ${sound}.`)
    }
  }
  useEffect(() => silence, [])

  return (
    <Tab>
      <Section title="Sonidos" actions={<Toggle on={prefs.on} label="Todos los sonidos" onChange={(on) => { silence(); change({ ...prefs, on }) }} />}>
        <p style={hintStyle}>Avisan de lo que hace Eurus en una llamada. Nunca suenan mientras se lee una respuesta en voz alta.</p>
      </Section>
      {CASES.map(([key, title, hint]) => {
        const { on, sound } = prefs[key]
        const set = (patch: Partial<SoundPrefs[SoundCase]>) => change({ ...prefs, [key]: { ...prefs[key], ...patch } })
        return (
          <Section key={key} title={title} actions={<Toggle on={on} disabled={!prefs.on} label={`Sonido: ${title}`} onChange={(v) => set({ on: v })} />}>
            <p style={hintStyle}>{hint}</p>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <select value={sound} aria-label={`Sonido para ${title}`} style={{ ...inputStyle, flex: 1 }}
                onChange={(e) => { set({ sound: e.target.value }); listen(e.target.value) }}>
                {soundsFor(key).map((name) => <option key={name} value={name}>{name}</option>)}
              </select>
              <button className="eu-ghost" onClick={() => listen(sound)} aria-label={`Escuchar ${sound}`} title={`Escuchar ${sound}`}>
                <Play size={13} strokeWidth={1.5} />
              </button>
            </div>
          </Section>
        )
      })}
      <Section title="Pausar lo que suena" actions={<Toggle on={prefs.pauseMedia} label="Pausar lo que suena mientras Eurus habla" onChange={(pauseMedia) => change({ ...prefs, pauseMedia })} />}>
        <p style={hintStyle}>La música o el vídeo del Mac se pausa mientras Eurus habla en una llamada y sigue unos segundos después.</p>
      </Section>
      {error && <p role="alert" style={{ ...hintStyle, color: 'var(--color-danger, #ef4444)' }}>{error}</p>}
    </Tab>
  )
}
