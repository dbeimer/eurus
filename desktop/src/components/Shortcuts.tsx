import { useState } from 'react'
import { recorded, shortcutLabel } from '../lib/shortcut'
import { Action, hintStyle, Section, Tab } from './SettingsSection'

const SPOTLIGHT_SHORTCUT = 'CommandOrControl+Space'
type Key = 'barShortcut' | 'voiceShortcut'
const ERRORS = {
  taken: 'No se pudo registrar: esa combinación ya la usa Eurus u otra app. Se queda la anterior.',
  denied: 'macOS no dejó quitárselo a Spotlight. Hazlo en Ajustes del Sistema → Teclado → Funciones rápidas de teclado → Spotlight y vuelve a elegirlo.',
  invalid: 'Esa tecla no sirve para un atajo. Prueba con otra.',
}

/** Ajustes → Eurus: the shortcuts that work from any app. */
export default function Shortcuts({ bar, voice, onChange }: { bar: string; voice: string; onChange: (key: Key, accel: string) => void }) {
  return (
    <Tab>
      <Shortcut title="Barra rápida" name="barShortcut" value={bar} offered={['Alt+Space', SPOTLIGHT_SHORTCUT, '']} onChange={onChange}
        hint="Llama a la barra desde cualquier app para abrir aplicaciones y archivos, o para escribirle a Eurus. Vacía, ↩ le habla." />
      <Shortcut title="Hablar con Eurus" name="voiceShortcut" value={voice} offered={['Alt+Shift+Space', SPOTLIGHT_SHORTCUT, '']} onChange={onChange}
        hint="Empieza a hablar desde cualquier app, sin salir de ella. Si Eurus está dormido o el micrófono silenciado, lo despierta y lo activa. Si ya te escucha, no cambia nada." />
    </Tab>
  )
}

function Shortcut({ title, name, value, offered, hint, onChange }: {
  title: string; name: Key; value: string; offered: string[]; hint: string; onChange: (key: Key, accel: string) => void
}) {
  const [recording, setRecording] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  /** Spotlight's combination, waiting for the user's yes to take it. */
  const [asked, setAsked] = useState<string | null>(null)

  const set = async (accel: string, free = false) => {
    setBusy(true)
    setError(null)
    setAsked(null)
    const reply = await window.eurus?.setShortcut(name, accel, free).catch(() => null)
    setBusy(false)
    if (!reply) return setError('No se pudo guardar el atajo.')
    if (reply.error === 'spotlight') return setAsked(accel)
    if (reply.error) return setError(ERRORS[reply.error])
    onChange(name, accel)
  }
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (!recording) return
    e.preventDefault()
    e.stopPropagation()
    if (e.code === 'Escape') return setRecording(false)
    const pressed = recorded(e.nativeEvent)
    if (!pressed) return
    if ('refused' in pressed) return setError(pressed.refused)
    setRecording(false)
    void set(pressed.accel)
  }
  return (
    <Section title={title} actions={
      <>
        <select className="eu-select" value={value} disabled={busy} aria-label={`Atajo: ${title}`} onChange={(e) => set(e.target.value)}>
          {[...offered, ...(offered.includes(value) ? [] : [value])].map((key) => <option key={key} value={key}>{shortcutLabel(key) || 'Ninguno'}</option>)}
        </select>
        <button className="eu-outline-btn" disabled={busy} aria-pressed={recording} onKeyDown={onKeyDown} onBlur={() => setRecording(false)}
          onClick={(e) => { e.currentTarget.focus() /* WebKit does not on a click */; setError(null); setAsked(null); setRecording(true) }}>
          {recording ? 'Pulsa las teclas…' : 'Grabar atajo'}
        </button>
      </>
    }>
      <p style={hintStyle}>{hint}</p>
      {recording && <p role="status" style={hintStyle}>Esc cancela. ⌘ Espacio no se puede grabar mientras sea de Spotlight: elígelo en la lista.</p>}
      {asked && (
        <div role="alert" style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <p style={{ ...hintStyle, flex: 1 }}>{shortcutLabel(asked)} es de Spotlight. Eurus puede desactivárselo en los ajustes de macOS; se lo devuelve si luego eliges otro atajo aquí. Spotlight sigue funcionando desde la barra de menús.</p>
          <Action onClick={() => setAsked(null)}>Cancelar</Action>
          <button className="eu-outline-btn" onClick={() => set(asked, true)}>Usarlo aquí</button>
        </div>
      )}
      {error && <p role="alert" style={{ ...hintStyle, color: 'var(--color-danger)' }}>{error}</p>}
    </Section>
  )
}
