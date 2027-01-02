import assert from 'node:assert/strict'
import { flip, isRoutineRun, levelOf, outcomeText, NEW, parseRuns, runLabel, serverChoices, whenText, type ListedRoutine } from '../src/lib/routines.ts'

assert.equal(whenText(NEW), 'al encender')
assert.equal(whenText({ ...NEW, at: ['18:00', '09:00'] }), 'al encender · 09:00, 18:00 cada día')
assert.equal(whenText({ ...NEW, on_start: false, at: ['09:00'], days: [4, 0, 1, 2, 3] }), '09:00 de lunes a viernes')
assert.equal(whenText({ ...NEW, on_start: false, at: ['09:00'], days: [5, 0] }), '09:00 Lu, Sá')

const listed = (extra: Partial<ListedRoutine>): ListedRoutine => ({ ...NEW, id: 'a', running: false, next: null, session: false, last: { at: '', status: '', text: '' }, ...extra })
assert.equal(outcomeText(listed({})), 'Aún no se ha ejecutado')
assert.equal(outcomeText(listed({ running: true })), 'Revisando…')
assert.equal(outcomeText(listed({ running: true, level: 'ask' })), 'Trabajando…')
assert.equal(levelOf(NEW).label, 'Solo leer')
assert.equal(levelOf({ ...NEW, level: 'auto' }).label, 'Trabajar sola')
assert.equal(outcomeText(listed({ last: { at: '2026-12-28T10:00:00', status: 'quiet', text: '' } })), 'sin novedades')
assert.equal(outcomeText(listed({ last: { at: '2026-12-28T10:00:00', status: 'error', text: 'github no está conectado' } })), 'no se pudo revisar: github no está conectado')

assert.deepEqual(serverChoices([{ id: 'github', status: 'ready', reads: 12 }, { id: 'gmail', status: 'needs_auth', reads: null }, { id: 'notas', status: 'ready', reads: 0 }], ['github', 'linear']), [
  { id: 'github', note: '' },
  { id: 'gmail', note: 'falta iniciar sesión' },
  { id: 'notas', note: '' },
  { id: 'linear', note: 'sin conectar' },
])
assert.deepEqual(flip(['a', 'b'], 'a'), ['b'])
assert.deepEqual(flip(['a'], 'b'), ['a', 'b'])

// The line that closes a notice's bubble: one per run, each to its own session or to Ajustes.
const run = (extra: object) => JSON.stringify({ id: 'a', name: 'Correo', at: '2027-01-01T09:00:00', ...extra })
const runs = parseRuns([run({ session: 'c1', profile: 'Claude Code' }), run({ fix: 'mcp' }), run({ fix: 'routines' }), run({}), 'no', '[]'])
assert.deepEqual(runs.map(runLabel), ['Ver sesión', 'Revisar conexión', 'Ver rutina'])
assert.equal(runs[0].session, 'c1')
assert.ok(isRoutineRun({ type: 'tool_call', title: 'routine', toolCallId: 'routine_a_1' }))
assert.ok(!isRoutineRun({ type: 'tool_call', title: 'routines', toolCallId: 'call_1' }))
console.log('routines: ok')
