// Check for splitCard/answerOf (src/lib/eurusCard.ts). Run: node scripts/check-eurus-card.ts
import assert from 'node:assert/strict'
import { answerOf, splitCard } from '../src/lib/eurusCard.ts'

const card = '```eurus-card\n{"kind":"choice","title":"¿Cómo?","options":[{"id":"a","label":"A"}]}\n```'
const split = splitCard(`Miré las dos.\n${card}\nSigo al responder.`)!
assert.equal(split.before, 'Miré las dos.')
assert.equal(split.after, 'Sigo al responder.')
assert.equal(split.card.options[0].label, 'A')

assert.equal(splitCard('sin tarjeta'), null)
assert.equal(splitCard('```eurus-card\n{"kind":'), null) // still streaming
assert.equal(splitCard('```eurus-card\nnada legible\n```')!.card.detail, 'nada legible')

const reply = 'Respuesta a tu pregunta «¿Cómo?»:\nOpción elegida: A (`a`).\nCon estas palabras: esa\nRespondió el usuario.'
assert.equal(answerOf(reply), 'A — esa')
assert.equal(answerOf('Opción elegida: A.'), null) // not an answer to a card
console.log('eurus card: ok')
