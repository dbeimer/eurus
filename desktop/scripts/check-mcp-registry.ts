import assert from 'node:assert/strict'
import { iconsOf, installedId, installOptions, localId, publisherOf, rank, type RegistryServer } from '../src/lib/mcpRegistry.ts'
import { targetOf } from '../src/lib/mcpManage.ts'
import { wordsOf } from '../src/lib/tasks.ts'

const server = (s: Partial<RegistryServer>): RegistryServer => ({ name: 'com.acme/mcp', version: '1.0.0', ...s })
const only = (s: Partial<RegistryServer>) => {
  const options = installOptions(server(s))
  assert.equal(options.length, 1)
  return options[0]
}

assert.equal(publisherOf('com.notion/mcp'), 'notion.com')
assert.equal(publisherOf('app.vercel.notion/mcp'), 'notion.vercel.app')
assert.equal(publisherOf('io.github.Ana/notion'), 'github.com/Ana')

assert.equal(localId('com.notion/mcp', []), 'notion')
assert.equal(localId('com.figma.mcp/mcp', []), 'figma')
assert.equal(localId('io.github.github/github-mcp-server', []), 'github')
assert.equal(localId('com.acme/my_tool', ['my-tool']), 'my-tool-2')
assert.equal(localId('com.acme/my-tool', ['my_tool']), 'my-tool-2')
assert.equal(localId('com.acme/3d', []), 'mcp-3d')

const names = (list: RegistryServer[]) => list.map((s) => s.name)
assert.deepEqual(
  names(rank([
    server({ name: 'ai.other/notion-sync', title: 'Notion' }),
    server({ name: 'app.vercel.notion/x' }),
    server({ name: 'com.notion/old', deprecated: true }),
    server({ name: 'com.notion/mcp' }),
    server({ name: 'com.unrelated/mcp' }),
  ], wordsOf('Notion'))),
  ['com.notion/mcp', 'ai.other/notion-sync', 'app.vercel.notion/x', 'com.notion/old'],
)
assert.deepEqual(names(rank([server({ name: 'x.y/calendar', description: 'Google events' }), server({ name: 'x.y/calendar-b' })], wordsOf('google calendar'))), ['x.y/calendar'])

const http = only({ remotes: [{ type: 'streamable-http', url: 'https://mcp.acme.com/mcp' }, { type: 'sse', url: 'https://mcp.acme.com/sse' }] })
assert.deepEqual(http.build({}), { type: 'http', url: 'https://mcp.acme.com/mcp' })
for (const url of ['http://acme.com/mcp', 'https://acme.com/mcp?k={key}', 'https://user@acme.com/mcp']) {
  assert.equal(installOptions(server({ remotes: [{ type: 'streamable-http', url }] })).length, 0)
}

const token = only({ remotes: [{ type: 'streamable-http', url: 'https://{team}.acme.com/mcp', headers: [{ name: 'Authorization', isSecret: true }, { name: 'X-Key', value: 'k {key}', isRequired: true }] }] })
assert.deepEqual(token.fields.map((f) => [f.label, f.required, f.secret]), [['team', true, false], ['Authorization', false, true], ['key', true, false]])
assert.deepEqual(token.build({ 'u0.team': 'a', 'h0.Authorization': 'abc', 'h0.X-Key.key': '1' }), { type: 'http', url: 'https://a.acme.com/mcp', headers: { Authorization: 'Bearer abc', 'X-Key': 'k 1' } })
assert.deepEqual(token.build({ 'u0.team': 'a', 'h0.Authorization': 'Basic abc' }), { type: 'http', url: 'https://a.acme.com/mcp', headers: { Authorization: 'Basic abc' } })

const npm = only({ packages: [{ registryType: 'npm', identifier: '@acme/mcp', version: '1.2.3', runtimeArguments: [{ type: 'positional', value: '-y' }], packageArguments: [{ type: 'named', name: '--stdio' }, { type: 'named', name: '--dir', isRequired: true }, { type: 'named', name: '--log', format: 'string' }], environmentVariables: [{ name: 'KEY', isRequired: true, isSecret: true }, { name: 'MODE', value: 'mcp' }] }] })
assert.deepEqual(npm.fields.map((f) => f.label), ['KEY', '--dir', '--log'])
assert.deepEqual(npm.build({ 'e0.KEY': 's', 'a0.1': '/tmp/my dir; rm x' }), { command: 'npx', args: ['-y', '@acme/mcp@1.2.3', '--stdio', '--dir', '/tmp/my dir; rm x'], env: { KEY: 's', MODE: 'mcp' } })

const bin = only({ packages: [{ registryType: 'npm', identifier: '@acme/cli', version: '1.0.0', runtimeArguments: [{ type: 'named', name: '--package', value: '@acme/cli' }, { type: 'positional', value: 'acme-mcp' }] }] })
assert.deepEqual(bin.build({}), { command: 'npx', args: ['-y', '--package', '@acme/cli', 'acme-mcp'] })
const extra = only({ packages: [{ registryType: 'pypi', identifier: 'acme', version: '2.0', runtimeArguments: [{ type: 'named', name: '--with', value: 'acme[pg]' }] }] })
assert.deepEqual(extra.build({}), { command: 'uvx', args: ['--with', 'acme[pg]', 'acme@2.0'] })

const oci = only({ packages: [{ registryType: 'oci', identifier: 'ghcr.io/acme/mcp:1', runtimeArguments: [{ type: 'named', name: '-e', value: 'TOKEN={token}', variables: { token: { isSecret: true } } }], environmentVariables: [{ name: 'KEY', isSecret: true }] }] })
assert.deepEqual(oci.build({ 'e0.KEY': 's' }), { command: 'docker', args: ['run', '-i', '--rm', '-e', 'KEY', 'ghcr.io/acme/mcp:1'], env: { KEY: 's' } })
assert.equal(installOptions(server({ packages: [{ registryType: 'mcpb', identifier: 'https://x/a.mcpb' }, { registryType: 'npm', identifier: 'a', transport: { type: 'streamable-http' } }] })).length, 0)

const both = server({ remotes: [{ type: 'streamable-http', url: 'https://mcp.acme.com/mcp' }], packages: [{ registryType: 'npm', identifier: '@acme/mcp' }] })
assert.equal(installedId(both, { a: { type: 'http', url: 'https://mcp.acme.com/mcp' } }), 'a')
assert.equal(installedId(both, { b: { command: 'npx', args: ['-y', '@acme/mcp@0.9.0'] } }), 'b')
assert.equal(installedId(both, { c: { command: 'npx', args: ['@acme/mcp-other'] } }), undefined)

assert.equal(targetOf({ type: 'http', url: 'https://mcp.acme.com/mcp' }), 'https://mcp.acme.com/mcp')
assert.equal(targetOf({ command: 'npx', args: ['-y', '@acme/mcp@1.0.0', "/tmp/it's mine"] }), `npx -y @acme/mcp@1.0.0 '/tmp/it'\\''s mine'`)
const icons = [{ src: 'https://a/16.png', sizes: ['16x16'] }, { src: 'http://a/no.png' }, { src: 'https://a/light.png', theme: 'light' }, { src: 'https://a/64.png', sizes: ['64x64'] }]
assert.deepEqual(iconsOf(server({ icons })), ['https://a/64.png', 'https://a/16.png', 'https://acme.com/favicon.ico'])
assert.deepEqual(iconsOf(server({ name: 'io.github.ana/x' })), [])
console.log('mcp registry: ok')
