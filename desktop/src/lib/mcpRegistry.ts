import type { McpServerEntry } from '../types/api'
import { freeId } from './freeId.ts'
import { isHttpServer, sameServerId } from './mcpManage.ts'
import { hasWords, plain, wordsOf } from './tasks.ts'

const REGISTRY = 'https://registry.modelcontextprotocol.io/v0.1/servers'
const META = 'io.modelcontextprotocol.registry/official'
const PAGE = 100
export const MIN_QUERY = 3

export const FEATURED = [
  'app.linear/linear',
  'com.notion/mcp',
  'io.github.github/github-mcp-server',
  'com.atlassian/atlassian-mcp-server',
  'net.todoist/mcp',
  'com.stripe/mcp',
  'com.supabase/mcp',
  'co.huggingface/hf-mcp-server',
  'io.github.upstash/context7',
  'io.github.microsoft/playwright-mcp',
]

interface Input {
  type?: string
  name?: string
  description?: string
  value?: string
  default?: string
  placeholder?: string
  valueHint?: string
  format?: string
  choices?: string[]
  isRequired?: boolean
  isSecret?: boolean
  variables?: Record<string, Input>
}

interface Remote {
  type: string
  url: string
  headers?: Input[]
  variables?: Record<string, Input>
}

interface Package {
  registryType: string
  identifier: string
  version?: string
  transport?: { type?: string }
  runtimeArguments?: Input[]
  packageArguments?: Input[]
  environmentVariables?: Input[]
}

export interface RegistryServer {
  name: string
  title?: string
  description?: string
  version: string
  websiteUrl?: string
  repository?: { url?: string }
  icons?: { src: string; sizes?: string[]; theme?: string }[]
  remotes?: Remote[]
  packages?: Package[]
  deprecated?: boolean
}

export interface Field {
  key: string
  label: string
  hint?: string
  placeholder?: string
  initial: string
  required: boolean
  secret: boolean
  choices?: string[]
}

export type Values = Record<string, string>

export interface InstallOption {
  id: string
  runtime?: string
  label: string
  fields: Field[]
  build: (values: Values) => McpServerEntry
}

type Row = { server: RegistryServer; _meta?: Record<string, { status?: string }> }

const toServer = (row: Row): RegistryServer => ({ ...row.server, deprecated: row._meta?.[META]?.status === 'deprecated' })

async function get<T>(path: string): Promise<T> {
  const r = await fetch(REGISTRY + path, { signal: AbortSignal.timeout(15_000) })
  if (!r.ok) throw new Error(`HTTP ${r.status}`)
  return r.json()
}

const byName = (name: string) => get<Row>(`/${encodeURIComponent(name)}/versions/latest`).then(toServer)

const byText = (search: string) =>
  get<{ servers: Row[] | null; metadata: { nextCursor?: string } }>(`?${new URLSearchParams({ search, version: 'latest', limit: String(PAGE) })}`)
    .then((r) => ({ servers: (r.servers ?? []).map(toServer), more: !!r.metadata.nextCursor }))

const settled = async (names: string[]) =>
  (await Promise.allSettled(names.map(byName))).flatMap((r) => (r.status === 'fulfilled' ? [r.value] : []))

let featured: Promise<RegistryServer[]> | null = null
export function featuredServers(): Promise<RegistryServer[]> {
  featured ??= settled(FEATURED).then((servers) => {
    if (!servers.length) {
      featured = null
      throw new Error('sin respuesta')
    }
    return servers
  })
  return featured
}

export async function searchServers(query: string): Promise<{ servers: RegistryServer[]; more: boolean }> {
  const words = wordsOf(query)
  const longest = words.reduce((a, b) => (b.length > a.length ? b : a), '')
  if (longest.length < MIN_QUERY) return { servers: [], more: false }
  const [own, ...pages] = await Promise.all([
    settled(FEATURED.filter((n) => n.includes(longest))),
    byText(longest),
    ...(words.length > 1 ? [byText(words.join('-'))] : []),
  ])
  const found = new Map([...own, ...pages.flatMap((p) => p.servers)].map((s) => [s.name, s]))
  return { servers: rank([...found.values()], words), more: pages.some((p) => p.more) }
}

export function rank(servers: RegistryServer[], words: string[]): RegistryServer[] {
  const slug = words.join('-')
  const score = (s: RegistryServer) => {
    const [ns, own = ''] = s.name.toLowerCase().split('/')
    const labels = ns.split('.')
    const title = plain(s.title ?? '')
    const place = FEATURED.includes(s.name) || ns === `io.github.${slug}` || (labels.length === 2 && labels[1] === slug) ? 0
      : labels[1] === slug ? 1
      : own === slug || title === words.join(' ') ? 2
      : own.includes(slug) || title.includes(words.join(' ')) ? 3 : 4
    return place + (s.deprecated ? 10 : 0)
  }
  return servers
    .filter((s) => hasWords(`${s.name} ${s.title ?? ''} ${s.description ?? ''}`, words))
    .map((s) => ({ s, n: score(s) }))
    .sort((a, b) => a.n - b.n || a.s.name.localeCompare(b.s.name))
    .map(({ s }) => s)
}

export function publisherOf(name: string): string {
  const ns = name.split('/')[0]
  return ns.startsWith('io.github.') ? `github.com/${ns.slice('io.github.'.length)}` : ns.split('.').reverse().join('.')
}

/** Where to look for a server's icon, best first: the registry's, then the publisher domain's favicon. */
export function iconsOf({ name, icons = [] }: RegistryServer): string[] {
  const size = (i: { sizes?: string[] }) => (i.sizes?.includes('any') ? Infinity : parseInt(i.sizes?.[0] ?? '') || 0)
  const own = icons.filter((i) => i.theme !== 'light' && /^https:\/\//i.test(i.src)).sort((a, b) => size(b) - size(a)).map((i) => i.src)
  const publisher = publisherOf(name)
  return publisher.startsWith('github.com/') ? own : [...own, `https://${publisher}/favicon.ico`]
}

type Resolved = { fields: Field[]; text: (values: Values) => string }

const field = (key: string, label: string, input: Input, required = !!input.isRequired): Field => ({
  key,
  label,
  hint: input.description,
  placeholder: input.placeholder ?? input.valueHint,
  initial: input.default ?? '',
  required,
  secret: !!input.isSecret,
  choices: input.choices,
})

function resolve(key: string, label: string, input: Input): Resolved {
  if (input.value == null) {
    return { fields: [field(key, label, input)], text: (v) => (v[key] ?? '').trim() }
  }
  const template = input.value
  const names = [...new Set([...template.matchAll(/\{([\w.-]+)\}/g)].map((m) => m[1]))]
  const of = (n: string) => `${key}.${n}`
  return {
    fields: names.map((n) => {
      const variable = input.variables?.[n]
      return field(of(n), n, { isSecret: input.isSecret, description: input.description, ...variable }, variable?.isRequired ?? !!input.isRequired)
    }),
    text: (v) => names.some((n) => !v[of(n)]?.trim()) ? '' : template.replace(/\{([\w.-]+)\}/g, (_, n) => v[of(n)].trim()),
  }
}

const isBareFlag = (a: Input) =>
  a.type === 'named' && a.value == null && a.default == null && !a.isRequired && !a.format && !a.valueHint && !a.placeholder && !a.choices && !a.isSecret

function argumentsOf(key: string, list: Input[] = []): { fields: Field[]; args: (values: Values) => string[] } {
  const parts = list.map((a, i) => {
    if (isBareFlag(a)) return { fields: [], args: () => [a.name ?? ''] }
    const { fields, text } = resolve(`${key}${i}`, a.name ?? a.valueHint ?? 'argumento', a)
    return { fields, args: (v: Values) => (text(v) ? [...(a.type === 'named' && a.name ? [a.name] : []), text(v)] : []) }
  })
  return { fields: parts.flatMap((p) => p.fields), args: (v) => parts.flatMap((p) => p.args(v)) }
}

function namedOf(key: string, list: Input[] = []): { fields: Field[]; record: (values: Values) => Record<string, string> } {
  const parts = list.filter((x) => x.name).map((x) => ({ name: x.name!, ...resolve(`${key}.${x.name}`, x.name!, x) }))
  return {
    fields: parts.flatMap((p) => p.fields),
    record: (v) => Object.fromEntries(parts.map((p) => [p.name, p.text(v)]).filter(([, text]) => text)),
  }
}

const RUNTIMES: Record<string, { command: string; needs: string }> = {
  npm: { command: 'npx', needs: 'Node.js' },
  pypi: { command: 'uvx', needs: 'uv' },
  oci: { command: 'docker', needs: 'Docker' },
}

const alreadyNamesPackage = (p: Package) =>
  (p.runtimeArguments ?? []).some((a) => a.value?.startsWith(p.identifier) && (a.type === 'positional' || ['-p', '--package', '--from'].includes(a.name ?? '')))

function localOption(p: Package, i: number): InstallOption | null {
  const runtime = RUNTIMES[p.registryType]
  if (!runtime || (p.transport?.type ?? 'stdio') !== 'stdio') return null
  const before = argumentsOf(`r${i}.`, p.runtimeArguments)
  const after = argumentsOf(`a${i}.`, p.packageArguments)
  const env = namedOf(`e${i}`, p.environmentVariables)
  const pinned = p.version && p.registryType !== 'oci' ? `${p.identifier}@${p.version}` : p.identifier
  return {
    id: `p${i}`,
    runtime: runtime.needs,
    label: `En este Mac · ${pinned}`,
    fields: [...env.fields, ...before.fields, ...after.fields],
    build: (v) => {
      const values = env.record(v)
      const args = {
        npm: () => ['-y', ...before.args(v).filter((a) => a !== '-y' && a !== '--yes')],
        pypi: () => before.args(v),
        oci: () => ['run', '-i', '--rm', ...before.args(v), ...Object.keys(values).flatMap((name) => ['-e', name])],
      }[p.registryType as 'npm' | 'pypi' | 'oci']()
      return {
        command: runtime.command,
        args: [...args, ...(alreadyNamesPackage(p) ? [] : [pinned]), ...after.args(v)],
        ...(Object.keys(values).length && { env: values }),
      }
    },
  }
}

const withBearerScheme = (headers: Record<string, string>) =>
  Object.fromEntries(Object.entries(headers).map(([k, v]) => [k, k.toLowerCase() === 'authorization' && !v.includes(' ') ? `Bearer ${v}` : v]))

const URL_EURUS_ACCEPTS = /^https:\/\/[^?#@]+$/

function remoteOption(r: Remote, i: number): InstallOption | null {
  if (r.type !== 'streamable-http' || !URL_EURUS_ACCEPTS.test(r.url)) return null
  const url = resolve(`u${i}`, 'URL', { value: r.url, variables: r.variables, isRequired: true })
  const headers = namedOf(`h${i}`, r.headers)
  return {
    id: `u${i}`,
    label: `En internet · ${r.url.replace('https://', '')}`,
    fields: [...url.fields, ...headers.fields],
    build: (v) => {
      const values = withBearerScheme(headers.record(v))
      return { type: 'http', url: url.text(v), ...(Object.keys(values).length && { headers: values }) }
    },
  }
}

export function installOptions(server: RegistryServer): InstallOption[] {
  const remotes = (server.remotes ?? []).filter((r, i, all) => all.findIndex((x) => x.url === r.url) === i)
  return [...remotes.map(remoteOption), ...(server.packages ?? []).map(localOption)].filter((o) => o !== null)
}

export function localId(name: string, taken: string[]): string {
  const [ns, own = ''] = name.toLowerCase().split('/')
  const withoutGenericWords = (s: string) => s.split(/[^a-z0-9]+/).filter((w) => w && w !== 'mcp' && w !== 'server').join('-')
  const service = ns.split('.').slice(1).filter((label) => label !== 'mcp').pop() ?? ''
  const words = withoutGenericWords(own) || withoutGenericWords(service) || 'mcp'
  const id = (/^[a-z]/.test(words) ? words : `mcp-${words}`).slice(0, 48)
  return freeId(id, (candidate) => taken.some((other) => sameServerId(other, candidate)))
}

export function installedId(server: RegistryServer, servers: Record<string, McpServerEntry>): string | undefined {
  const urls = new Set((server.remotes ?? []).map((r) => r.url))
  const ids = (server.packages ?? []).map((p) => p.identifier)
  return Object.entries(servers).find(([, e]) =>
    isHttpServer(e) ? urls.has(e.url) : (e.args ?? []).some((a) => ids.some((id) => a === id || a.startsWith(`${id}@`))))?.[0]
}
