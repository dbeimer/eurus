import type React from 'react'
import type { FlowData, StageData } from './flowGraph'

export interface FlowOptions {
  runners: string[]
  sessions: string[]
  profiles: string[]
  providers: string[]
  tools: string[]
}

export const fieldStyle: React.CSSProperties = {
  width: '100%',
  boxSizing: 'border-box',
  background: 'rgba(255,255,255,0.05)',
  border: '1px solid rgba(255,255,255,0.12)',
  borderRadius: 6,
  color: 'inherit',
  font: 'inherit',
  fontSize: 12,
  padding: '5px 7px',
}
const errStyle: React.CSSProperties = { ...fieldStyle, borderColor: 'rgba(248,81,73,0.9)' }

const lines = (v: unknown) => (Array.isArray(v) ? v.join('\n') : typeof v === 'string' ? v : '')
const toLines = (s: string) => s.split('\n').map((l) => l.trim()).filter(Boolean)

function Field({ label, error, children }: { label: string; error?: string; children: React.ReactNode }) {
  return (
    <label style={{ display: 'flex', flexDirection: 'column', gap: 3, fontSize: 11, color: 'var(--color-fg-muted)' }}>
      {label}
      {children}
      {error && <span style={{ color: '#f85149' }}>{error}</span>}
    </label>
  )
}

type Choice = string | { value: string; label: string }

/** Free text with optional suggestions (a select would hide a value the file already has). */
function Pick({ value, options, onChange, error, id }: { value: unknown; options: Choice[]; onChange: (v: string) => void; error?: string; id: string }) {
  return (
    <>
      <input list={id} style={error ? errStyle : fieldStyle} value={String(value ?? '')} onChange={(e) => onChange(e.target.value)} />
      <datalist id={id}>
        {options.map((o) => (typeof o === 'string' ? <option key={o} value={o} /> : <option key={o.value} value={o.value}>{o.label}</option>))}
      </datalist>
    </>
  )
}

/** Models per ACP profile, as the agents of the open panels report them (the panel's selector
 *  reads the same `options.models`). `''` holds every model seen, for a stage with no profile. */
export type ProfileModels = Record<string, { value: string; label: string }[]>

export function StageInspector({ stage, errors, options, models, onChange, onRename }: {
  stage: StageData
  errors: Record<string, string>
  options: FlowOptions
  models: ProfileModels
  onChange: (key: string, value: unknown) => void
  onRename: (id: string) => void
}) {
  const e = (k: string) => errors[`stages.${stage.id}.${k}`]
  const text = (k: string, rows = 1) => {
    const props = { style: e(k) ? errStyle : fieldStyle, value: String(stage[k] ?? ''), onChange: (ev: { target: { value: string } }) => onChange(k, ev.target.value) }
    return rows > 1 ? <textarea rows={rows} {...props} /> : <input {...props} />
  }
  const list = (k: string) => (
    <textarea rows={3} style={e(k) ? errStyle : fieldStyle} value={lines(stage[k])} onChange={(ev) => onChange(k, toLines(ev.target.value))} />
  )
  const num = (k: string) => (
    <input type="number" min={1} style={e(k) ? errStyle : fieldStyle} value={typeof stage[k] === 'number' ? (stage[k] as number) : ''}
      onChange={(ev) => onChange(k, ev.target.value ? Number(ev.target.value) : undefined)} />
  )
  const tools = Array.isArray(stage.tools) ? (stage.tools as string[]) : []
  return (
    <>
      <Field label="Id" error={e('id')}>
        <input style={fieldStyle} defaultValue={stage.id} key={stage.id}
          onBlur={(ev) => { const v = ev.target.value.trim(); if (v && v !== stage.id) onRename(v) }} />
      </Field>
      <Field label="Ejecutor" error={e('run')}>
        <select style={fieldStyle} value={stage.run} onChange={(ev) => onChange('run', ev.target.value)}>
          {options.runners.map((r) => <option key={r} value={r}>{r}</option>)}
        </select>
      </Field>
      {stage.run === 'shell' ? (
        <Field label="Comando" error={e('command')}>{text('command', 3)}</Field>
      ) : stage.run === 'eurus' ? (
        <Field label="Instrucciones de Eurus: cuándo responde, cuándo decide y cuándo te pasa la duda" error={e('prompt')}>{text('prompt', 6)}</Field>
      ) : stage.run === 'judge' ? (
        <>
          <Field label="Entrada: qué evalúa (con {stages.<id>.output} elige la etapa; si no, la anterior)" error={e('input')}>{text('input', 2)}</Field>
          <Field label="Meta que lee el juez (vacío = la descripción del flujo)" error={e('prompt')}>{text('prompt', 2)}</Field>
          <Field label="Salida: lo que entrega el juez" error={e('output')}>{text('output', 2)}</Field>
        </>
      ) : (
        // A work block is three descriptive texts (eurus-agent/docs/flows.md).
        <>
          <Field label="Entrada: qué recibe" error={e('input')}>{text('input', 3)}</Field>
          <Field label="Instrucciones: qué debe hacer" error={e('prompt')}>{text('prompt', 6)}</Field>
          <Field label="Salida: qué debe entregar (la recibe la etapa siguiente)" error={e('output')}>{text('output', 3)}</Field>
        </>
      )}
      {stage.run === 'acp' && (
        <>
          <Field label="Perfil ACP" error={e('agent')}>
            <Pick id="fi-profiles" value={stage.agent} options={options.profiles} error={e('agent')} onChange={(v) => onChange('agent', v)} />
          </Field>
          <Field label="Modelo (vacío = el del perfil)" error={e('model')}>
            <Pick id="fi-acp-models" value={stage.model} options={models[String(stage.agent ?? '')] ?? models[''] ?? []} error={e('model')} onChange={(v) => onChange('model', v)} />
            {!Object.keys(models).length && (
              <span style={{ fontSize: 10 }}>Abre un panel de agente para ver sus modelos; también puedes escribir el id.</span>
            )}
          </Field>
          <Field label="Sesión" error={e('session')}>
            <select style={fieldStyle} value={String(stage.session ?? 'shared')} onChange={(ev) => onChange('session', ev.target.value)}>
              {options.sessions.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </Field>
        </>
      )}
      {stage.run === 'llm' && (
        <>
          <Field label="Proveedor" error={e('provider')}>
            <Pick id="fi-providers" value={stage.provider} options={options.providers} error={e('provider')} onChange={(v) => onChange('provider', v)} />
          </Field>
          <Field label="Modelo" error={e('model')}>{text('model')}</Field>
          <Field label={`Tools (${tools.length})`} error={e('tools')}>
            <div style={{ ...fieldStyle, maxHeight: 120, overflow: 'auto' }}>
              {options.tools.map((t) => (
                <label key={t} style={{ display: 'flex', gap: 5, alignItems: 'center' }}>
                  <input type="checkbox" checked={tools.includes(t)}
                    onChange={(ev) => onChange('tools', ev.target.checked ? [...tools, t] : tools.filter((x) => x !== t))} />
                  {t}
                </label>
              ))}
            </div>
          </Field>
          <Field label="Pasos de tools por turno" error={e('max_steps')}>{num('max_steps')}</Field>
        </>
      )}
      {stage.run !== 'shell' && stage.run !== 'eurus' && <Field label={stage.run === 'judge' ? 'Criterios que evalúa el juez (uno por línea)' : 'Lista que el agente cumple antes de «Estado: listo» (uno por línea)'} error={e('criteria')}>{list('criteria')}</Field>}
      <Field label="Comprobaciones: comandos que deben salir con 0 (uno por línea)" error={e('checks')}>{list('checks')}</Field>
      {stage.run === 'judge' && (
        <span style={{ fontSize: 10, color: 'var(--color-fg-muted)' }}>
          Evalúa la salida de la etapa que juzga contra sus instrucciones de salida y sus criterios.
          Cumplido todo: sigue por ✓. Falta algo: vuelve por ✗ con cada pendiente y su motivo. Si el
          agente necesita al usuario, pausa.
        </span>
      )}
      <Field label={stage.run === 'judge' ? 'Evaluaciones máximas' : 'Turnos máximos de la etapa'} error={e('max_turns')}>{num('max_turns')}</Field>
    </>
  )
}

// Inputs as lines: `objective *` (required), `criteria []` (list).
const inputsText = (v: unknown) =>
  Object.entries((v && typeof v === 'object' ? v : {}) as Record<string, { required?: boolean; list?: boolean } | null>)
    .map(([k, s]) => [k, s?.required ? '*' : '', s?.list ? '[]' : ''].filter(Boolean).join(' '))
    .join('\n')
function parseInputs(text: string) {
  const out: Record<string, { required?: boolean; list?: boolean }> = {}
  for (const line of toLines(text)) {
    const [name, ...flags] = line.split(/\s+/)
    out[name] = { ...(flags.includes('*') ? { required: true } : {}), ...(flags.includes('[]') ? { list: true } : {}) }
  }
  return out
}

export function StartInspector({ data, guide, errors, options, onChange, onGuide }: {
  data: FlowData
  guide: string
  errors: Record<string, string>
  options: FlowOptions
  onChange: (key: string, value: unknown) => void
  onGuide: (guide: string) => void
}) {
  const judge = (data.judge ?? {}) as { provider?: string; model?: string }
  const setJudge = (k: string, v: string) => {
    const next = { ...judge, [k]: v }
    onChange('judge', next.provider || next.model ? next : undefined)
  }
  const inputErr = Object.entries(errors).find(([k]) => k.startsWith('inputs'))?.[1]
  return (
    <>
      <Field label="Nombre"><input style={fieldStyle} value={data.name} readOnly /></Field>
      {errors.start && <span style={{ color: '#f85149', fontSize: 11 }}>Inicio: {errors.start}</span>}
      <Field label="Descripción" error={errors.description}>
        <input style={errors.description ? errStyle : fieldStyle} value={String(data.description ?? '')} onChange={(e) => onChange('description', e.target.value)} />
      </Field>
      <Field label="Entradas (una por línea; * obligatoria, [] lista)" error={inputErr}>
        <textarea rows={3} style={fieldStyle} defaultValue={inputsText(data.inputs)} key={data.name}
          onBlur={(e) => onChange('inputs', parseInputs(e.target.value))} />
      </Field>
      <Field label="Carpeta de trabajo (vacío = la del panel de código activo)" error={errors.cwd}>
        <input style={errors.cwd ? errStyle : fieldStyle} placeholder="~/Documents/projects/mi-repo" value={String(data.cwd ?? '')}
          onChange={(e) => onChange('cwd', e.target.value || undefined)} />
      </Field>
      <Field label="Turnos máximos del flujo" error={errors.max_turns}>
        <input type="number" min={1} style={fieldStyle} value={typeof data.max_turns === 'number' ? data.max_turns : ''}
          onChange={(e) => onChange('max_turns', e.target.value ? Number(e.target.value) : undefined)} />
      </Field>
      <Field label="Juez: proveedor (vacío = el modelo de voz)" error={errors.judge}>
        <Pick id="fi-judge" value={judge.provider} options={options.providers} onChange={(v) => setJudge('provider', v)} />
      </Field>
      <Field label="Juez: modelo"><input style={fieldStyle} value={judge.model ?? ''} onChange={(e) => setJudge('model', e.target.value)} /></Field>
      <Field label="Guía para planear (cuerpo del archivo)">
        <textarea rows={8} style={fieldStyle} value={guide} onChange={(e) => onGuide(e.target.value)} />
      </Field>
    </>
  )
}
