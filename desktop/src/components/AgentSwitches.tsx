import { useCallback, useEffect, useState } from 'react'
import { hintStyle, Section, Tab, Toggle } from './SettingsSection'

// Arriba de Ajustes → Eurus (add-tool-scripts D10b): los interruptores que Eurus también cambia por voz.
// Lee `settingsList`, cambia con `settingsSet` (efecto inmediato y guardado en Eurus) y relee
// cuando Eurus publica `eurus.settings`. ponytail: formulario generado del registro.

type Row = { key: string; description: string; kind: 'bool' | 'int' | 'choice'; choices: string[]; value: unknown; source: string }

export default function AgentSwitches({ inputStyle }: { inputStyle: React.CSSProperties }) {
  const [rows, setRows] = useState<Row[] | null | 'loading'>('loading')
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    const r = (await window.eurus?.agentRpc('settingsList', {})) as { settings?: Row[] } | null
    setRows(r?.settings ?? null)
  }, [])
  useEffect(() => {
    load()
    return window.eurus?.onSettingsState(() => { load() })
  }, [load])

  const change = async (key: string, value: unknown) => {
    const r = (await window.eurus?.agentRpc('settingsSet', { key, value })) as { ok?: boolean; accepts?: string } | null
    setError(r?.ok ? null : `${key}: valor no válido${r?.accepts ? ` (acepta ${r.accepts})` : ''}`)
    load()
  }

  if (rows === 'loading') return <Tab><p style={hintStyle}>Cargando…</p></Tab>
  if (!rows) return <Tab><p style={hintStyle}>Conecta a Eurus para ver sus ajustes.</p></Tab>
  return (
    <Tab>
      <Section title="Interruptores">
        <p style={hintStyle}>También se cambian por voz («activa el modo código»). Se aplican al momento y se guardan.</p>
        {rows.map((r) => (
          <label key={r.key} style={{ display: 'flex', alignItems: 'center', gap: 8, justifyContent: 'space-between', padding: '4px 0' }}>
            <span style={{ fontSize: 11 }}>{r.description}</span>
            {r.kind === 'bool' && <Toggle on={r.value === true} label={r.description} onChange={(on) => change(r.key, on)} />}
            {r.kind === 'int' && <input type="number" defaultValue={String(r.value ?? '')} style={{ ...inputStyle, width: 70 }} onBlur={(e) => change(r.key, e.target.value)} />}
            {r.kind === 'choice' && (
              <select value={String(r.value ?? '')} style={{ ...inputStyle, width: 'auto' }} onChange={(e) => change(r.key, e.target.value)}>
                {r.choices.map((c) => <option key={c} value={c}>{c}</option>)}
              </select>
            )}
          </label>
        ))}
        {error && <p style={{ ...hintStyle, color: 'var(--color-danger, #ef4444)' }}>{error}</p>}
      </Section>
    </Tab>
  )
}
