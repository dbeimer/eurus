// Check for the «Rutinas» tab's texts (src/lib/routines.ts). Run: node scripts/check-routines.ts
import assert from 'node:assert/strict'
import { flip, lastText, NEW, serverChoices, whenText, type ListedRoutine } from '../src/lib/routines.ts'

assert.equal(whenText(NEW), 'al encender')
assert.equal(whenText({ ...NEW, at: ['18:00', '09:00'] }), 'al encender · 09:00, 18:00 cada día')
assert.equal(whenText({ ...NEW, on_start: false, at: ['09:00'], days: [4, 0, 1, 2, 3] }), '09:00 de lunes a viernes')
assert.equal(whenText({ ...NEW, on_start: false, at: ['09:00'], days: [5, 0] }), '09:00 Lu, Sá')

const listed = (extra: Partial<ListedRoutine>): ListedRoutine => ({ ...NEW, id: 'a', running: false, next: null, last: { at: '', status: '', text: '' }, ...extra })
assert.equal(lastText(listed({})), 'Aún no se ha ejecutado')
assert.equal(lastText(listed({ running: true })), 'Revisando…')
assert.match(lastText(listed({ last: { at: '2026-12-28T10:00:00', status: 'quiet', text: '' } }), 'es'), /10:00: sin novedades$/)
assert.match(lastText(listed({ last: { at: '2026-12-28T10:00:00', status: 'error', text: 'github no está conectado' } }), 'es'), /no se pudo revisar: github no está conectado$/)

assert.deepEqual(serverChoices([{ id: 'github', status: 'ready', reads: 12 }, { id: 'gmail', status: 'needs_auth', reads: null }, { id: 'notas', status: 'ready', reads: 0 }], ['github', 'linear']), [
  { id: 'github', note: '' },
  { id: 'gmail', note: 'falta iniciar sesión' },
  { id: 'notas', note: 'no indica qué herramientas solo leen' },
  { id: 'linear', note: 'sin conectar' },
])
assert.deepEqual(flip(['a', 'b'], 'a'), ['b'])
assert.deepEqual(flip(['a'], 'b'), ['a', 'b'])
console.log('routines: ok')
