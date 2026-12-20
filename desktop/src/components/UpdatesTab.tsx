import { useEffect, useState } from 'react'
import { getVersion } from '@tauri-apps/api/app'
import { useUpdate } from '../hooks/useUpdate'
import { Action, hintStyle, Section, Tab } from './SettingsSection'

// Ajustes → Actualizaciones: always the installed version; with a newer release, its notes and
// «Actualizar» (download, signature check, install, restart).
export default function UpdatesTab() {
  const [update, setUpdate] = useUpdate()
  const [version, setVersion] = useState('')
  const [busy, setBusy] = useState<'' | 'checking' | 'installing'>('')
  const [checked, setChecked] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => { getVersion().then(setVersion, () => {}) }, [])

  const run = (what: 'checking' | 'installing') => {
    setBusy(what)
    setError('')
    const call = what === 'checking' ? window.eurus!.checkUpdate().then(setUpdate) : window.eurus!.installUpdate()
    call.then(() => setChecked(true), (e) => setError(e.message)).finally(() => setBusy(''))
  }

  const state = busy === 'checking' ? 'Buscando…' : busy === 'installing' ? 'Descargando e instalando…'
    : update ? `Eurus ${update.version} disponible` : checked ? 'Al día' : ''
  return (
    <Tab>
      <Section key="installed" title="Versión instalada" dot={error ? 'error' : update ? 'connecting' : checked ? 'connected' : null} state={state}
        actions={update
          ? <button className="eu-primary eu-soft" style={{ height: 28, fontSize: '12px' }} disabled={!!busy} onClick={() => run('installing')}>Actualizar</button>
          : <Action disabled={!!busy} onClick={() => run('checking')}>Buscar actualizaciones</Action>}>
        <span style={{ fontSize: 22, fontWeight: 600, color: 'var(--color-fg)', letterSpacing: '-0.01em' }}>Eurus {version}</span>
        <span style={hintStyle}>
          {error || (update
            ? 'Al actualizar, Eurus se reinicia y vuelve con tus ventanas y conversaciones.'
            : 'Eurus busca versiones nuevas al abrirse; si hay una, verás la etiqueta «Actualizar» junto a Ajustes.')}
        </span>
      </Section>
      {update && (
        <Section key="notes" title={`Novedades de la ${update.version}`}>
          {update.notes.length ? (
            <ul style={{ margin: 0, paddingLeft: 16, listStyle: 'disc', display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12, color: 'var(--color-fg-2)', lineHeight: 1.45 }}>
              {update.notes.map((n) => <li key={n}>{n}</li>)}
            </ul>
          ) : <span style={hintStyle}>Esta versión no trae notas.</span>}
        </Section>
      )}
    </Tab>
  )
}
