// Check for the canvas ↔ FLOW.md conversion (src/components/flows/flowGraph.ts).
// Run: node scripts/check-flow-graph.ts
import assert from 'node:assert/strict'
import { START, asFlowCommand, connect, fromGraph, rename, toGraph, walked, type FlowData } from '../src/components/flows/flowGraph.ts'

// software-factory shape: a review that sends back to build, every stage placed.
const flow: FlowData = {
  name: 'software-factory',
  description: 'd',
  inputs: { objective: { required: true } },
  max_turns: 40,
  start: 'spec',
  stages: [
    { id: 'spec', run: 'acp', agent: 'claude', prompt: 'p', criteria: ['a'], next: 'build', ui: { x: 240, y: 0 } },
    { id: 'build', run: 'acp', prompt: 'q', checks: ['pytest'], next: 'review', ui: { x: 240, y: 150 } },
    { id: 'review', run: 'llm', provider: 'anthropic', model: 'm', prompt: 'r', input: 'El informe de build: {stages.build.output}', output: 'veredicto', on_fail: 'build', ui: { x: 240, y: 300 } },
  ],
}

// Round trip without loss.
const g = toGraph(flow)
assert.deepEqual(fromGraph(flow, g.nodes, g.edges), flow)
assert.equal(g.nodes[0].id, START)
assert.equal(g.nodes[0].deletable, false)
assert.deepEqual(g.edges.map((e) => e.id).sort(), ['__start:next', 'build:ok', 'review:fail', 'spec:ok'])

// A port takes one edge: connecting `spec ✓` again replaces it; ✓ and ✗ are separate ports.
let edges = connect(g.edges, { source: 'spec', sourceHandle: 'ok', target: 'review' })
assert.equal(edges.filter((e) => e.source === 'spec' && e.sourceHandle === 'ok').length, 1)
edges = connect(edges, { source: 'spec', sourceHandle: 'fail', target: 'build' })
const saved = fromGraph(flow, g.nodes, edges)
assert.deepEqual(
  saved.stages!.find((s) => s.id === 'spec'),
  { id: 'spec', run: 'acp', agent: 'claude', prompt: 'p', criteria: ['a'], next: 'review', on_fail: 'build', ui: { x: 240, y: 0 } },
)
assert.equal(connect(edges, { source: 'spec', target: START }), edges) // nothing goes into start

// No ui → automatic layout by depth, then saved with ui; empty fields are dropped.
const bare: FlowData = { name: 'x', description: 'd', start: 'a', stages: [{ id: 'a', run: 'shell', command: 'ls', next: 'b', tools: [] }, { id: 'b', run: 'llm', prompt: '' }] }
const laid = toGraph(bare)
const pos = Object.fromEntries(laid.nodes.map((n) => [n.id, n.position]))
assert.ok(pos.a.y < pos.b.y)
const out = fromGraph(bare, laid.nodes, laid.edges)
assert.deepEqual(out.stages![1], { id: 'b', run: 'llm', ui: pos.b })
assert.equal('tools' in out.stages![0], false)

// No start edge → no `start` (the validator reports it on the start node).
assert.equal('start' in fromGraph(flow, g.nodes, g.edges.filter((e) => e.source !== START)), false)

// Rename keeps the edges.
const r = rename(g.nodes, g.edges, 'build', 'impl')
const renamed = fromGraph(flow, r.nodes, r.edges)
assert.deepEqual(renamed.stages!.map((s) => [s.id, s.next ?? null, s.on_fail ?? null]), [
  ['spec', 'impl', null], ['impl', 'review', null], ['review', null, 'impl'],
])

// Walked edges of a run: spec → build → review → build.
assert.deepEqual([...walked(g.edges, ['spec', 'build', 'review', 'build'])].sort(), ['__start:next', 'build:ok', 'review:fail', 'spec:ok'])

// Written commands (D11): a known flow becomes the launch request; anything else is sent as is.
assert.equal(asFlowCommand('/goal que pasen los tests', ['goal']), 'Lanza el flujo goal: que pasen los tests')
assert.equal(asFlowCommand('/nada x', ['goal']), '/nada x')
assert.equal(asFlowCommand('/goal', ['goal']), '/goal') // no text: nothing to launch with

// Doubts (on_question): one `ask` edge per asking stage to the eurus stage, saved on the asker.
const asking: FlowData = {
  name: 'f',
  start: 'build',
  stages: [{ id: 'build', run: 'acp', on_question: 'eurus' }, { id: 'eurus', run: 'eurus', prompt: 'p' }],
}
const ag = toGraph(asking)
assert.deepEqual(ag.edges.map((e) => e.id).sort(), ['__start:next', 'build:ask']) // one edge per asker
const asked = fromGraph(asking, ag.nodes, ag.edges)
assert.equal(asked.stages![0].on_question, 'eurus')
assert.equal('on_question' in asked.stages![1], false)
assert.equal(connect([], { source: 'build', sourceHandle: 'ask', target: 'eurus' })[0].targetHandle, 'ask-in')

console.log('check-flow-graph: ok')
