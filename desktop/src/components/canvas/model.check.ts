// Check for the pure canvas ops (add-architecture-canvas D5). Run: node src/components/canvas/model.check.ts
import assert from 'node:assert/strict'
import { CanvasError, connect, disconnect, edit, edgePoint, hit, label, move, newId, remove, resolve, select, type El } from './model.ts'

const box = (id: string, x: number, y: number, text: string, eid?: string): El[] => [
  { id, type: 'rectangle', x, y, width: 100, height: 60, boundElements: [{ id: `${id}-t`, type: 'text' }], customData: eid ? { eurus: { id: eid } } : undefined },
  { id: `${id}-t`, type: 'text', x: x + 10, y: y + 20, width: 80, height: 20, text, containerId: id },
]
let els: El[] = [...box('a', 0, 0, 'API', 'api'), ...box('d', 300, 0, 'Base de datos'), ...box('w1', 0, 200, 'Worker'), ...box('w2', 200, 200, 'Worker')]
const get = (id: string) => els.find((e) => e.id === id)!
const err = (f: () => unknown, code: string) => assert.throws(f, (e) => e instanceof CanvasError && e.code === code)

// resolve: Eurus id, Excalidraw id, text without case/accents, ambiguous, missing.
assert.equal(resolve(els, 'api'), 'a')
assert.equal(resolve(els, 'd'), 'd')
assert.equal(resolve(els, 'base de DATOS'), 'd')
err(() => resolve(els, 'worker'), 'ambiguous')
err(() => resolve(els, 'cola'), 'not_found')
assert.equal(newId(els, 'API'), 'api-2')
assert.equal(newId(els, 'Réplica de lectura'), 'replica-de-lectura')

// connect: bindings on both sides, no duplicate, label.
let r = connect(els, { from: ['a'], to: ['d'], label: 'SQL' })
els = r.elements
const arrow = get(r.selected[0])
assert.equal(arrow.startBinding?.elementId, 'a')
assert.equal(arrow.endBinding?.elementId, 'd')
assert.ok(get('a').boundElements!.some((b) => b.id === arrow.id))
assert.ok(get('d').boundElements!.some((b) => b.id === arrow.id))
assert.equal(label(els, arrow), 'SQL')
assert.equal(connect(els, { from: ['a'], to: ['d'] }).elements.length, els.length) // duplicate → nothing new
r = connect(els, { from: ['w1', 'w2'], to: ['d'] })
assert.equal(r.elements.length, els.length + 2)
err(() => connect(els, { from: ['a'] }), 'bad_args')

// The arrow's ends touch the shapes (border + gap) before and after move.
const touches = (b: El, p: { x: number; y: number }) =>
  Math.abs(p.x - b.x) <= 5 || Math.abs(p.x - b.x - b.width) <= 5 || Math.abs(p.y - b.y) <= 5 || Math.abs(p.y - b.y - b.height) <= 5
const ends = (a: El) => [{ x: a.x, y: a.y }, { x: a.x + a.points![a.points!.length - 1][0], y: a.y + a.points![a.points!.length - 1][1] }]
r = move(els, ['d'], { dx: 200, dy: 100 })
els = r.elements
assert.equal(get('d').x, 500)
assert.equal(get('d-t').x, 510) // bound text follows
const [s, e] = ends(get(arrow.id))
assert.ok(touches(get('a'), s) && touches(get('d'), e))
assert.equal(get('a').x, 0) // the other end did not move

// move: absolute keeps layout; align row/left.
r = move(els, ['w1', 'w2'], { to: { x: 50, y: 400 } })
assert.deepEqual([r.elements.find((x) => x.id === 'w1')!.x, r.elements.find((x) => x.id === 'w2')!.x], [50, 250])
r = move(els, ['a', 'd', 'w1'], { align: 'row' })
const ys = ['a', 'd', 'w1'].map((id) => r.elements.find((x) => x.id === id)!.y)
assert.ok(ys.every((y) => y === ys[0]))
r = move(els, ['a', 'd'], { align: 'left' })
assert.equal(r.elements.find((x) => x.id === 'd')!.x, 0)
err(() => move(els, [], { dx: 1 }), 'bad_args')

// reconnect the end to w1.
r = connect(els, { reconnect: arrow.id, to: ['w1'] })
els = r.elements
assert.equal(get(arrow.id).endBinding?.elementId, 'w1')
assert.ok(!get('d').boundElements!.some((b) => b.id === arrow.id))
assert.ok(get('w1').boundElements!.some((b) => b.id === arrow.id))

// disconnect by pair (either direction) removes arrow + label and cleans shapes.
const dr = disconnect(els, { pairs: [['w1', 'a']] })
els = dr.elements
assert.deepEqual(dr.removed, [arrow.id])
assert.ok(get(arrow.id).isDeleted && get(`${arrow.id}-label`).isDeleted)
assert.ok(!get('a').boundElements!.some((b) => b.id === arrow.id))
err(() => disconnect(els, { pairs: [['w1', 'a']] }), 'not_found')

// disconnect by nodes, remove with arrows.
els = connect(els, { from: ['w1', 'w2'], to: ['d'] }).elements
assert.equal(disconnect(els, { nodes: ['d'] }).removed.length, 2)
r = remove(els, ['d'])
assert.ok(r.elements.find((x) => x.id === 'd')!.isDeleted && r.elements.find((x) => x.id === 'd-t')!.isDeleted)
assert.ok(r.elements.filter((x) => x.type === 'arrow' && !x.isDeleted).length === 0)

// edit: text, kind, ref mirrored to link.
r = edit(els, ['w1'], { text: 'Worker pagos', kind: 'servicio', ref: 'dir:workers' })
const w1 = r.elements.find((x) => x.id === 'w1')!
assert.equal(r.elements.find((x) => x.id === 'w1-t')!.text, 'Worker pagos')
assert.deepEqual(w1.customData!.eurus, { kind: 'servicio', ref: 'dir:workers' })
assert.equal(w1.link, 'eurus:dir:workers')
assert.equal(edit(r.elements, ['w1'], { ref: 'https://x.io' }).elements.find((x) => x.id === 'w1')!.link, 'https://x.io')

// select modes and hit test.
assert.deepEqual(select(['a'], ['d'], 'add'), ['a', 'd'])
assert.deepEqual(select(['a', 'd'], ['a'], 'remove'), ['d'])
assert.deepEqual(select(['a'], [], 'clear'), [])
assert.equal(hit(els, { x: 50, y: 30 })!.id, 'a')
assert.equal(hit(els, { x: -500, y: -500 }), null)
assert.deepEqual(edgePoint({ x: 0, y: 0, width: 100, height: 60 }, { x: 1000, y: 30 }), { x: 104, y: 30 })
console.log('model ok')
