import { useEffect, useRef, useState } from 'react'
import { Search } from 'lucide-react'
import {
  featuredServers, installedId, installOptions, localId, MIN_QUERY, publisherOf, searchServers, wordsOf,
  type Field, type InstallOption, type RegistryServer, type Values,
} from '../lib/mcpRegistry'
import type { McpServerEntry, McpServerHttp } from '../types/api'
import { hintStyle, Section, Tab } from './SettingsSection'

const mono: React.CSSProperties = { fontFamily: 'ui-monospace, monospace', fontSize: 11, color: 'var(--color-fg-2)', overflowWrap: 'anywhere' }

const isWeb = (url?: string): url is string => !!url && /^https:\/\//i.test(url)
const quoted = (arg: string) => (/^[\w@%+=:,./{}-]+$/.test(arg) ? arg : `'${arg.replace(/'/g, `'\\''`)}'`)

function FieldInput({ field, value, onChange }: { field: Field; value: string; onChange: (v: string) => void }) {
  return (
    <label className="eu-field-label">
      <span>{field.label}{field.required ? '' : ' (opcional)'}</span>
      {field.choices ? (
        <select className="eu-field" value={value} onChange={(e) => onChange(e.target.value)}>
          <option value="">Sin elegir</option>
          {field.choices.map((c) => <option key={c}>{c}</option>)}
        </select>
      ) : (
        <input className="eu-field" type={field.secret ? 'password' : 'text'} value={value} placeholder={field.placeholder}
          autoComplete="off" spellCheck={false} onChange={(e) => onChange(e.target.value)} />
      )}
      {field.hint && <span style={hintStyle}>{field.hint}</span>}
    </label>
  )
}

/** A server that asks to sign in is saved with OAuth, so «Conectar» is there once installed. */
async function withSignIn(id: string, entry: McpServerEntry): Promise<McpServerEntry> {
  if (!('url' in entry) || Object.keys(entry.headers ?? {}).some((h) => h.toLowerCase() === 'authorization')) return entry
  const probe = await window.eurus?.mcpProbe({ ...entry, id })
  return probe?.needsAuth ? ({ ...entry, auth: 'oauth' } satisfies McpServerHttp) : entry
}

function InstallForm({ server, options, taken, onInstall }: {
  server: RegistryServer
  options: InstallOption[]
  taken: string[]
  onInstall: (id: string, entry: McpServerEntry) => Promise<boolean>
}) {
  const [optionId, setOptionId] = useState(options[0].id)
  const option = options.find((o) => o.id === optionId) ?? options[0]
  const [typed, setTyped] = useState<Values>({})
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)

  const values = Object.fromEntries(option.fields.map((f) => [f.key, typed[f.key] ?? f.initial]))
  const missing = option.fields.some((f) => f.required && !values[f.key].trim())
  const shown = option.build(Object.fromEntries(option.fields.map((f) => [f.key, values[f.key] || (f.required ? `{${f.label}}` : '')])))
  const input = (f: Field) => <FieldInput key={f.key} field={f} value={values[f.key]} onChange={(v) => setTyped({ ...typed, [f.key]: v })} />
  const optional = option.fields.filter((f) => !f.required)

  const install = async () => {
    setBusy(true)
    setFailed(false)
    const id = localId(server.name, taken)
    const ok = await withSignIn(id, option.build(values)).then((entry) => onInstall(id, { ...entry, disabled: true }), () => false)
    if (ok) return
    setBusy(false)
    setFailed(true)
  }

  return (
    <>
      {options.length > 1 && (
        <label className="eu-field-label">
          Dónde se ejecuta
          <select className="eu-field" value={option.id} onChange={(e) => setOptionId(e.target.value)}>
            {options.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
          </select>
        </label>
      )}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
        <span style={hintStyle}>
          {'url' in shown
            ? 'Se conecta por internet a esta dirección, que recibe lo que Eurus le pida:'
            : `Al activarlo se ejecuta este programa en tu Mac, con tus permisos. Necesita ${option.runtime}:`}
        </span>
        <code style={mono}>{'url' in shown ? shown.url : [shown.command, ...(shown.args ?? [])].map(quoted).join(' ')}</code>
      </div>
      {option.fields.filter((f) => f.required).map(input)}
      {optional.length > 0 && (
        <details>
          <summary style={{ ...hintStyle, cursor: 'pointer', width: 'fit-content' }}>Datos opcionales ({optional.length})</summary>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginTop: 8 }}>{optional.map(input)}</div>
        </details>
      )}
      {option.fields.some((f) => f.secret) && <span style={hintStyle}>Lo que escribas se guarda en los ajustes de la app, como al añadirlo a mano.</span>}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <button type="button" className="eu-outline-btn" disabled={busy || missing} onClick={install}>{busy ? 'Instalando…' : 'Instalar'}</button>
        <span style={{ ...hintStyle, color: failed ? 'var(--color-danger)' : hintStyle.color }} role={failed ? 'alert' : undefined}>
          {failed ? 'No se pudo guardar en los ajustes.' : 'Queda apagado hasta que lo actives en MCP.'}
        </span>
      </div>
    </>
  )
}

function StoreItem({ server, servers, onInstall, onOpen }: {
  server: RegistryServer
  servers: Record<string, McpServerEntry>
  onInstall: (id: string, entry: McpServerEntry) => Promise<boolean>
  onOpen: (id: string) => void
}) {
  const [expanded, setExpanded] = useState(false)
  const options = installOptions(server)
  const installed = installedId(server, servers)
  const publisher = publisherOf(server.name)
  const status = installed ? 'Instalado' : server.deprecated ? 'Obsoleto' : null
  const links = [['Web', server.websiteUrl], ['Código', server.repository?.url]].filter((l): l is [string, string] => isWeb(l[1]))

  return (
    <div style={{ borderTop: '1px solid transparent', borderImage: 'var(--eu-line)' }}>
      <button type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}
        style={{ display: 'flex', alignItems: 'baseline', gap: 10, width: '100%', padding: '9px 2px', border: 0, background: 'none', textAlign: 'left', cursor: 'pointer' }}>
        <span style={{ flex: 1, minWidth: 0 }}>
          <span style={{ display: 'flex', alignItems: 'baseline', gap: 6 }}>
            <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--color-fg-2)' }}>{server.title ?? localId(server.name, [])}</span>
            <span style={{ fontSize: 11, color: 'var(--color-fg-secondary)', overflowWrap: 'anywhere' }}>de {publisher}</span>
          </span>
          <span style={{ display: 'block', marginTop: 1, fontSize: 11, lineHeight: 1.45, color: 'var(--color-fg-muted)' }}>{server.description}</span>
        </span>
        {status && <span style={{ fontSize: 10.5, color: 'var(--color-fg-muted)', flexShrink: 0 }}>{status}</span>}
      </button>
      {expanded && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12, padding: '2px 2px 14px' }}>
          <span style={hintStyle}>
            {publisher.startsWith('github.com/')
              ? `Publicado desde la cuenta ${publisher}, comprobada por el registro.`
              : `Publicado por quien controla el dominio ${publisher}, comprobado por el registro.`}
            {' '}Versión {server.version}. El registro no revisa su código ni su descripción.
          </span>
          {links.length > 0 && (
            <span style={{ display: 'flex', gap: 12, fontSize: 11 }}>
              {links.map(([label, url]) => <a key={label} href={url} title={url} className="eu-origin">{label}</a>)}
            </span>
          )}
          {server.deprecated && <span style={{ ...hintStyle, color: 'var(--color-danger)' }}>Quien lo publica lo ha marcado como obsoleto.</span>}
          {installed ? (
            <button type="button" className="eu-outline-btn" style={{ alignSelf: 'flex-start' }} onClick={() => onOpen(installed)}>Abrir en MCP</button>
          ) : options.length ? (
            <InstallForm server={server} options={options} taken={Object.keys(servers)} onInstall={onInstall} />
          ) : (
            <span style={hintStyle}>No se puede instalar desde aquí: no publica una forma de conectarlo que Eurus admita.</span>
          )}
        </div>
      )}
    </div>
  )
}

// Ajustes → Tienda MCP: looks for servers in the official MCP Registry (lib/mcpRegistry.ts) and
// adds them, off, to the ones in Ajustes → MCP.
export default function McpStore({ servers, onInstall, onOpen }: {
  servers: Record<string, McpServerEntry>
  onInstall: (id: string, entry: McpServerEntry) => Promise<boolean>
  onOpen: (id: string) => void
}) {
  const [query, setQuery] = useState('')
  const [searched, setSearched] = useState('')
  const [result, setResult] = useState<{ servers: RegistryServer[]; more: boolean } | 'loading' | 'error'>('loading')
  const last = useRef(0)

  const load = (text: string) => {
    const turn = ++last.current
    setSearched(text)
    setResult('loading')
    const found = text ? searchServers(text) : featuredServers().then((list) => ({ servers: list, more: false }))
    found.then((r) => { if (turn === last.current) setResult(r) }, () => { if (turn === last.current) setResult('error') })
  }
  useEffect(() => load(''), [])

  const text = query.trim()
  const tooShort = !!text && !wordsOf(text).some((w) => w.length >= MIN_QUERY)
  const list = typeof result === 'string' ? null : result
  return (
    <Tab>
      <Section key="search" title="Buscar servidores MCP">
        <form style={{ display: 'flex', gap: 6 }} onSubmit={(e) => { e.preventDefault(); if (!tooShort) load(text) }}>
          <input className="eu-field" type="search" value={query} placeholder="Nombre del servicio: notion, calendar, postgres…" aria-label="Buscar servidores MCP" spellCheck={false}
            onChange={(e) => { setQuery(e.target.value); if (!e.target.value && searched) load('') }} />
          <button type="submit" className="eu-outline-btn" style={{ height: 'auto' }} title="Buscar" aria-label="Buscar" disabled={tooShort}><Search size={12} strokeWidth={1.5} /></button>
        </form>
        <span style={hintStyle}>
          {tooShort ? `Escribe al menos ${MIN_QUERY} letras.`
            : 'Los datos vienen del registro oficial de MCP. El registro comprueba quién publica cada servidor, no si es seguro: instala solo los de quien confíes.'}
        </span>
      </Section>
      <Section key="list" title={searched ? `Resultados de «${searched}»` : 'Para empezar'} state={list && searched ? `${list.servers.length}` : null}>
        {!searched && <span style={hintStyle}>Publicados por la propia empresa de cada servicio.</span>}
        <div aria-live="polite">
          {result === 'loading' && <span style={hintStyle}>Buscando…</span>}
          {result === 'error' && (
            <span style={hintStyle}>
              El registro de MCP no responde. <button type="button" className="eu-text-btn" style={{ fontSize: 11 }} onClick={() => load(searched)}>Reintentar</button>
            </span>
          )}
          {list?.servers.length === 0 && <span style={hintStyle}>Nada con ese nombre. El registro solo busca por el nombre del servidor, casi siempre en inglés.</span>}
          {list?.servers.map((s) => <StoreItem key={s.name} server={s} servers={servers} onInstall={onInstall} onOpen={onOpen} />)}
          {list?.more && <span style={hintStyle}>Hay más de los que se muestran: escribe un nombre más concreto.</span>}
        </div>
      </Section>
    </Tab>
  )
}
