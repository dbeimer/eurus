import { useEffect, useState } from 'react'
import type { SessionsView } from '../types/api'
import { hintStyle, Section } from './SettingsSection'

const OPTIONS: [SessionsView, string][] = [['agents', 'Vista multiagente'], ['floating', 'Paneles flotantes']]

// How code-agent sessions are shown. Applies at once: open sessions move to the other view.
export default function SessionsViewSetting() {
  const [mode, setMode] = useState<SessionsView>('agents')
  useEffect(() => { window.eurus?.sessionsViewGet().then(setMode) }, [])

  const choose = (next: SessionsView) => {
    setMode(next)
    window.eurus?.sessionsViewSet(next)
  }

  return (
    <Section title="Sesiones" actions={
      <div style={{ display: 'flex', gap: '2px' }}>
        {OPTIONS.map(([key, label]) => (
          <button key={key} className="eu-tab" style={{ height: 24, fontSize: 11 }} data-active={mode === key} onClick={() => choose(key)}>{label}</button>
        ))}
      </div>
    }>
      <span style={hintStyle}>Cómo se muestran las sesiones de agentes de código. Se aplica al instante.</span>
    </Section>
  )
}
