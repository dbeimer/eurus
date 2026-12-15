// Check for the canvas diff (D7). Run: node src/components/canvas/diff.check.ts
import assert from 'node:assert/strict'
import { connect, edit, move, remove, type El } from './model.ts'
import { diff } from './diff.ts'

const box = (id: string, x: number, text: string): El[] => [
  { id, type: 'rectangle', x, y: 0, width: 100, height: 60, boundElements: [{ id: `${id}-t`, type: 'text' }], customData: { eurus: { id } } },
  { id: `${id}-t`, type: 'text', x, y: 0, width: 1, height: 1, text, containerId: id },
]
let base = [...box('api', 0, 'API'), ...box('db', 300, 'DB'), ...box('cola', 600, 'Cola'), ...box('w', 900, 'Worker')]
base = connect(base, { from: ['api'], to: ['db'] }).elements
base = connect(base, { from: ['cola'], to: ['w'] }).elements
const arrow = base.find((e) => e.type === 'arrow' && e.startBinding?.elementId === 'api')!

assert.deepEqual(diff(base, base), { count: 0, text: [], changed: [] })
let cur = [...base, ...box('cdn', 0, 'CDN')]
cur = edit(cur, ['cdn'], { kind: 'borde_de_red' }).elements
cur = remove(cur, ['cola']).elements // node + its arrow
cur = edit(cur, ['api'], { text: 'Gateway', ref: 'file:src/api/main.py' }).elements
cur = connect(cur, { reconnect: arrow.id, to: ['w'] }).elements
cur = move(cur, ['db', 'w'], { dx: 10 }).elements
const d = diff(base, cur)
for (const t of ['añadió nodo CDN (borde_de_red)', 'quitó nodo Cola', 'desconectó Cola → Worker', 'renombró API a Gateway',
  'enlazó Gateway con file:src/api/main.py', 'reenganchó API → DB a Gateway → Worker', 'movió 2 elementos']) assert.ok(d.text.includes(t), t)
assert.equal(d.count, d.text.length)
assert.ok(d.changed.includes('cdn') && d.changed.includes('cola'))
console.log('diff ok')
