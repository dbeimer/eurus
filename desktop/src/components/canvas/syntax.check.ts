// Check for the short syntax (add-architecture-canvas D4). Run: node src/components/canvas/syntax.check.ts
// mermaid needs a browser, so the layout of new pieces is faked here the way ops.ts lands them.
import assert from 'node:assert/strict'
import { connect, edit, type El } from './model.ts'
import { parse, plan, summarize, toMermaid } from './syntax.ts'

const text = `flowchart LR
  api[API]:::servicio
  db[Postgres]:::base_de_datos
  cola[Cola]
  api -->|SQL| db
  api -.->|evento| cola
%% ref api file:src/api/main.py`

function land(els: El[], src: string): El[] {
  const p = parse(src)
  const pl = plan(p, els)
  let out = edit(els, pl.updates.map((u) => u.id), {}).elements
  for (const u of pl.updates) out = edit(out, [u.id], { text: u.text, kind: u.kind, ref: u.ref }).elements
  pl.created.forEach((n, i) => {
    out.push(
      { id: n.id, type: 'rectangle', x: 1000 + i * 200, y: 0, width: 120, height: 60, boundElements: [{ id: `${n.id}-t`, type: 'text' }], customData: { eurus: { id: n.id, kind: n.kind } } },
      { id: `${n.id}-t`, type: 'text', x: 0, y: 0, width: 1, height: 1, text: n.label ?? n.id, containerId: n.id },
    )
    if (p.refs.has(n.id)) out = edit(out, [n.id], { ref: p.refs.get(n.id) }).elements
  })
  for (const e of [...pl.inner, ...pl.connects]) out = connect(out, { from: [e.from], to: [e.to], label: e.label, style: e.style }).elements
  return out
}

// Parse: shapes, kinds, edges, refs, deletes.
const p = parse(text + '\n-viejo\n  db[(Postgres)]')
assert.deepEqual(p.nodes.get('db'), { id: 'db', label: 'Postgres', shape: 'db', kind: 'base_de_datos' })
assert.deepEqual(p.edges[1], { from: 'api', to: 'cola', label: 'evento', style: 'dashed' })
assert.equal(p.refs.get('api'), 'file:src/api/main.py')
assert.deepEqual(p.deletes, ['viejo'])
assert.throws(() => parse('api [ API'))
assert.equal(toMermaid('LR', [{ id: 'db', label: 'Postgres (main)', shape: 'db' }], [{ from: 'db', to: 'x', style: 'dashed' }]),
  'flowchart LR\n  db[("Postgres (main)")]\n  db -.-> x')

// Write then summarize gives back the same lines.
let els = land([], text)
const lines = (s: string) => s.split('\n').map((l) => l.trim()).sort()
assert.deepEqual(lines(summarize(els)), lines(text))

// A line with an existing id updates it in place; an edge to it goes through connect, not mermaid.
const before = els.find((e) => e.id === 'db')!
const pl = plan(parse('db[Postgres 16]\nworker[Worker]\nworker --> db\n-cola'), els)
assert.deepEqual(pl.updates, [{ id: 'db', text: 'Postgres 16', kind: undefined, ref: undefined }])
assert.deepEqual(pl.created.map((n) => n.id), ['worker'])
assert.equal(pl.inner.length, 0)
assert.equal(pl.connects.length, 1)
assert.deepEqual(pl.deletes, ['cola'])
els = land(els, 'db[Postgres 16]')
const after = els.find((e) => e.id === 'db')!
assert.deepEqual([after.x, after.y], [before.x, before.y])
assert.match(summarize(els), /db\[Postgres 16\]:::base_de_datos/)

// Free drawing is counted, not listed.
els.push({ id: 'f', type: 'freedraw', x: 0, y: 0, width: 5, height: 5 }, { id: 'n', type: 'text', x: 0, y: 0, width: 5, height: 5, text: 'ojo' })
assert.match(summarize(els), /%% dibujos: 1 trazos, 0 imágenes, 1 textos sueltos/)
console.log('syntax ok')
