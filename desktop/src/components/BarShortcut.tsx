import { hintStyle, Section, Tab } from './SettingsSection'

const SPOTLIGHT_SHORTCUT = 'CommandOrControl+Space'
const SHORTCUTS = [['Alt+Space', '⌥ Espacio'], [SPOTLIGHT_SHORTCUT, '⌘ Espacio'], ['', 'Ninguno']] as const

export default function BarShortcut({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <Tab>
      <Section title="Barra rápida" actions={
        <select className="eu-select" value={value} aria-label="Atajo de la barra" onChange={(e) => onChange(e.target.value)}>
          {SHORTCUTS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      }>
        <p style={hintStyle}>Llama a la barra desde cualquier app para abrir aplicaciones y archivos, o para escribirle a Eurus. Vacía, ↩ le habla.</p>
        {value === SPOTLIGHT_SHORTCUT && (
          <p style={hintStyle}>⌘ Espacio es de Spotlight. Antes de elegirlo, desactívalo en Ajustes del Sistema → Teclado → Funciones rápidas de teclado → Spotlight (System Settings → Keyboard → Keyboard Shortcuts → Spotlight).</p>
        )}
      </Section>
    </Tab>
  )
}
