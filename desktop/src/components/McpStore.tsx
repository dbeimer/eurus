import { useEffect, useState } from 'react'
import {
  FEATURED, featuredServers, iconsOf, installedId, installOptions, localId, MIN_QUERY, publisherOf, searchServers,
  type Field as RegistryField, type InstallOption, type RegistryServer, type Values,
} from '../lib/mcpRegistry'
import { installServer, isHttpServer, targetOf } from '../lib/mcpManage'
import { wordsOf } from '../lib/tasks'
import type { McpServerEntry } from '../types/api'
import Field from './Field'
import { RowText } from './SettingsRow'
import { Action, hintStyle, Section, Tab } from './SettingsSection'

const TYPING_PAUSE_MS = 400

const mono: React.CSSProperties = { fontFamily: 'ui-monospace, monospace', fontSize: 11, color: 'var(--color-fg-2)', overflowWrap: 'anywhere' }

const isWeb = (url?: string): url is string => !!url && /^https:\/\//i.test(url)

function FieldInput({ field, value, onChange }: { field: RegistryField; value: string; onChange: (v: string) => void }) {
  return (
    <Field label={field.required ? field.label : `${field.label} (opcional)`}>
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
    </Field>
  )
}

function InstallForm({ server, options, taken, onInstalled }: {
  server: RegistryServer
  options: InstallOption[]
  taken: string[]
  onInstalled: (id: string) => void
}) {
  const [optionId, setOptionId] = useState(options[0].id)
  const option = options.find((o) => o.id === optionId) ?? options[0]
  const [typed, setTyped] = useState<Values>({})
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)

  const values = Object.fromEntries(option.fields.map((f) => [f.key, typed[f.key] ?? f.initial]))
  const missing = option.fields.some((f) => f.required && !values[f.key].trim())
  const shown = option.build(Object.fromEntries(option.fields.map((f) => [f.key, values[f.key] || (f.required ? `{${f.label}}` : '')])))
  const input = (f: RegistryField) => <FieldInput key={f.key} field={f} value={values[f.key]} onChange={(v) => setTyped({ ...typed, [f.key]: v })} />
  const optional = option.fields.filter((f) => !f.required)

  const install = async () => {
    setBusy(true)
    setFailed(false)
    const id = localId(server.name, taken)
    const reply = await installServer(id, option.build(values)).catch(() => null)
    if (reply?.ok) return onInstalled(id)
    setBusy(false)
    setFailed(true)
  }

  return (
    <>
      {options.length > 1 && (
        <Field label="Dónde se ejecuta">
          <select className="eu-field" value={option.id} onChange={(e) => setOptionId(e.target.value)}>
            {options.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
          </select>
        </Field>
      )}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
        <span style={hintStyle}>
          {isHttpServer(shown)
            ? 'Se conecta por internet a esta dirección, que recibe lo que Eurus le pida:'
            : `Al activarlo se ejecuta este programa en tu Mac, con tus permisos. Necesita ${option.runtime}:`}
        </span>
        <code style={mono}>{targetOf(shown)}</code>
      </div>
      {option.fields.filter((f) => f.required).map(input)}
      {optional.length > 0 && (
        <details>
          <summary style={{ ...hintStyle, cursor: 'pointer', width: 'fit-content' }}>Datos opcionales ({optional.length})</summary>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--eu-gap)', marginTop: 'var(--eu-gap)' }}>{optional.map(input)}</div>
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

const iconBox: React.CSSProperties = { width: 28, height: 28, flexShrink: 0, borderRadius: 6, background: 'rgb(var(--ink) / 0.08)' }

function ServerIcon({ server, title }: { server: RegistryServer; title: string }) {
  const [failed, setFailed] = useState(0)
  const src = iconsOf(server)[failed]
  return src ? (
    <img src={src} alt="" loading="lazy" referrerPolicy="no-referrer" onError={() => setFailed(failed + 1)}
      style={{ ...iconBox, padding: 4, boxSizing: 'border-box', objectFit: 'contain' }} />
  ) : (
    <span aria-hidden style={{ ...iconBox, display: 'grid', placeItems: 'center', fontSize: 12, fontWeight: 600, color: 'var(--color-fg-muted)' }}>
      {title.charAt(0).toUpperCase()}
    </span>
  )
}

/** The open server: the whole row, tinted, so its details read as its own. */
const openBox: React.CSSProperties = { gridColumn: '1 / -1', padding: '0 8px', margin: '4px 0', borderRadius: 8, background: 'rgb(var(--ink) / 0.06)' }

const mark: React.CSSProperties = { fontSize: 10, color: 'var(--color-fg-muted)', flexShrink: 0 }

function StoreItem({ server, servers, onOpen }: {
  server: RegistryServer
  servers: Record<string, McpServerEntry>
  onOpen: (id: string) => void
}) {
  const [expanded, setExpanded] = useState(false)
  const options = installOptions(server)
  const installed = installedId(server, servers)
  const publisher = publisherOf(server.name)
  const title = server.title ?? localId(server.name, [])
  // The registry has no "official" flag, and a look-alike domain is anyone's to buy: only the list checked here.
  const official = FEATURED.includes(server.name)
  const status = installed ? 'Instalado' : server.deprecated ? 'Obsoleto' : null
  const links = [['Web', server.websiteUrl], ['Código', server.repository?.url]].filter((l): l is [string, string] => isWeb(l[1]))

  return (
    <div style={{ minWidth: 0, ...(expanded && openBox) }}>
      <button type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}
        style={{ display: 'flex', alignItems: 'flex-start', gap: 8, width: '100%', padding: '6px 2px', border: 0, background: 'none', cursor: 'pointer' }}>
        <ServerIcon server={server} title={title} />
        <RowText title={title} byline={publisher} description={server.description} lines={expanded ? undefined : 1}
          note={<>
            {status && <span style={mark}>{status}</span>}
            {official && <span style={{ ...mark, marginLeft: 'auto', color: 'color-mix(in srgb, var(--color-diff-add) 55%, var(--color-fg-muted))' }}>Oficial</span>}
          </>} />
      </button>
      {expanded && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--eu-gap)', padding: '2px 2px 14px' }}>
          <span style={hintStyle}>
            {publisher.startsWith('github.com/')
              ? `Publicado desde la cuenta ${publisher}, comprobada por el registro.`
              : `Publicado por quien controla el dominio ${publisher}, comprobado por el registro.`}
            {' '}Versión {server.version}. El registro no revisa su código ni su descripción.
          </span>
          {links.length > 0 && (
            <span style={{ display: 'flex', gap: 'var(--eu-gap)' }}>
              {links.map(([label, url]) => <a key={label} href={url} title={url} className="eu-info-link eu-origin">{label}</a>)}
            </span>
          )}
          {server.deprecated && <span style={hintStyle}>Quien lo publica lo ha marcado como obsoleto.</span>}
          {installed ? (
            <button type="button" className="eu-outline-btn" style={{ alignSelf: 'flex-start' }} onClick={() => onOpen(installed)}>Abrir en MCP</button>
          ) : options.length ? (
            <InstallForm server={server} options={options} taken={Object.keys(servers)} onInstalled={onOpen} />
          ) : (
            <span style={hintStyle}>No se puede instalar desde aquí: no publica una forma de conectarlo que Eurus admita.</span>
          )}
        </div>
      )}
    </div>
  )
}

export default function McpStore({ query, servers, onOpen }: {
  query: string
  servers: Record<string, McpServerEntry>
  onOpen: (id: string) => void
}) {
  const text = query.trim()
  const tooShort = !!text && !wordsOf(text).some((w) => w.length >= MIN_QUERY)
  const search = tooShort ? '' : text
  const [attempt, setAttempt] = useState(0)
  const [result, setResult] = useState<{ search: string; servers: RegistryServer[]; more: boolean } | 'loading' | 'error'>('loading')

  useEffect(() => {
    let current = true
    const show = (next: typeof result) => { if (current) setResult(next) }
    const load = () => {
      show('loading')
      const found = search ? searchServers(search) : featuredServers().then((list) => ({ servers: list, more: false }))
      found.then((r) => show({ search, ...r }), () => show('error'))
    }
    const timer = setTimeout(load, search ? TYPING_PAUSE_MS : 0)
    return () => { current = false; clearTimeout(timer) }
  }, [search, attempt])

  const list = typeof result === 'string' ? null : result
  return (
    <Tab>
      <Section title={list?.search ? `Resultados de «${list.search}»` : search ? 'Resultados' : 'Para empezar'} state={list?.search ? `${list.servers.length}` : null}>
        <span style={hintStyle}>
          {tooShort ? `Escribe al menos ${MIN_QUERY} letras para buscar.`
            : `${search ? '' : 'De la empresa de cada servicio. '}El registro oficial comprueba quién publica, no si es seguro.`}
        </span>
        <div aria-live="polite">
          {result === 'loading' && <span style={hintStyle}>Buscando…</span>}
          {result === 'error' && (
            <span style={hintStyle}>El registro de MCP no responde. <Action onClick={() => setAttempt(attempt + 1)}>Reintentar</Action></span>
          )}
          {list?.servers.length === 0 && <span style={hintStyle}>Nada con ese nombre. El registro solo busca por el nombre del servidor, casi siempre en inglés.</span>}
          {!!list?.servers.length && (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gridAutoFlow: 'row dense', columnGap: 18 }}>
              {list.servers.map((s) => <StoreItem key={s.name} server={s} servers={servers} onOpen={onOpen} />)}
            </div>
          )}
          {list?.more && <span style={hintStyle}>Hay más de los que se muestran: escribe un nombre más concreto.</span>}
        </div>
      </Section>
    </Tab>
  )
}
