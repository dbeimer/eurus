// Check for src/lib/stickToBottom.ts. Run: node scripts/check-stick-to-bottom.ts
import assert from 'node:assert/strict'
import { nextStuck } from '../src/lib/stickToBottom.ts'

assert.equal(nextStuck(true, 500, 500, 120), true) // llega texto: sigue enganchado
assert.equal(nextStuck(true, 500, 490, 10), false) // sube un poco: se suelta
assert.equal(nextStuck(false, 300, 300, 400), false) // llega texto leyendo arriba: quieto
assert.equal(nextStuck(false, 300, 350, 200), false) // baja, pero aún lejos
assert.equal(nextStuck(false, 300, 480, 30), true) // vuelve cerca del final
assert.equal(nextStuck(false, 500, 400, 0), true) // el contenido encoge: está al final
console.log('check-stick-to-bottom: ok')
