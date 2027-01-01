// Check for src/lib/sources.ts. Run: node scripts/check-sources.ts
import assert from 'node:assert/strict'
import { isSources, opensOutside, parseSources, sourceName } from '../src/lib/sources.ts'

const a = { note: 'Redes', heading: 'Puertos', text: 'El 80.', link: 'obsidian://open?vault=v&file=Redes' }
const b = { note: 'Pan', heading: '', text: 'Harina.', link: '' }
assert.deepEqual(parseSources([JSON.stringify([a, b]), JSON.stringify([a])]), [a, b])
assert.deepEqual(parseSources(['[{"note":"Redes","te', '{}', undefined, '[1,null]']), [])
assert.deepEqual([a, b].map(sourceName), ['Redes › Puertos', 'Pan'])

assert.ok(isSources({ type: 'tool_call', title: 'sources', toolCallId: 'sources_1' }))
assert.ok(!isSources({ type: 'tool_call', title: 'sources', toolCallId: 'call_1' }))

for (const url of [a.link, 'https://x.dev', 'HTTP://x.dev', 'mailto:a@b.c']) assert.ok(opensOutside(url), url)
for (const url of ['obsidian://new?file=x', 'obsidian://open', 'file:///etc/hosts', '/Applications/Calculator.app', 'javascript:1']) {
  assert.ok(!opensOutside(url), url)
}
console.log('sources ok')
