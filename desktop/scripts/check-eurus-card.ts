// Check for splitCard/answerOf (src/lib/eurusCard.ts). Run: node scripts/check-eurus-card.ts
import assert from 'node:assert/strict'
import { answerOf, missingParts, modelOffer, shownValues, splitCard, moveItem, isRight, sentOf, partialCard, infoParts, onlyAnswer, lastInfoCard } from '../src/lib/eurusCard.ts'

const card = '```eurus-card\n{"kind":"choice","title":"¿Cómo?","options":[{"id":"a","label":"A"}]}\n```'
const split = splitCard(`Miré las dos.\n${card}\nSigo al responder.`)!
assert.equal(split.before, 'Miré las dos.')
assert.equal(split.after, 'Sigo al responder.')
assert.equal(split.card.options[0].label, 'A')

const plan = splitCard('```eurus-card\n{"kind":"plan","title":"P","criteria":[{"text":"Va","command":"true"},{"text":"Yo","by_user":true},{}]}\n```')!
assert.deepEqual(plan.card.criteria, [{ text: 'Va', command: 'true', by_user: false }, { text: 'Yo', command: undefined, by_user: true }])

const models = [{ id: 'a', name: 'A' }, { id: 'b', name: 'B' }]
assert.deepEqual(modelOffer({ models, model: 'b', model_reason: 'es corto' }), { models, proposed: 'b', reason: 'es corto' })
assert.equal(modelOffer({ models, model: 'a' })!.current, 'a') // nobody proposed it: it is the one in use
assert.equal(modelOffer({ models: [models[0]], model: 'a' }), undefined) // nothing to choose

assert.equal(splitCard('sin tarjeta'), null)
const infoBlock = (t: string) => '```eurus-card\n{"kind":"info","title":"' + t + '","parts":[{"type":"note","text":"x"}]}\n```'
assert.equal(lastInfoCard(`a\n${infoBlock('Uno')}\nb\n${infoBlock('Dos')}\n${card}`)!.title, 'Dos') // the last info one, not the choice after it
assert.equal(lastInfoCard(card), null)
assert.equal(lastInfoCard('```eurus-card\n{"kind":"info","title":"A med'), null) // still streaming
assert.equal(splitCard('```eurus-card\n{"kind":'), null) // still streaming
assert.equal(splitCard('```eurus-card\nnada legible\n```')!.card.detail, 'nada legible')

const reply = 'Respuesta a tu pregunta «¿Cómo?»:\nOpción elegida: A (`a`).\nCon estas palabras: esa\nRespondió el usuario.'
assert.equal(answerOf(reply), 'A — esa')
assert.equal(answerOf('Opción elegida: A.'), null) // not an answer to a card

const form = splitCard('```eurus-card\n{"kind":"form","title":"P","parts":[{"id":"canal","type":"one","label":"Canal","options":["A"]},{}]}\n```')!
assert.deepEqual(form.card.parts!.map((p) => p.label), ['Canal'])
const parts = [{ id: 'a', type: 'multi', label: 'A' }, { id: 'b', type: 'yesno', label: 'B' }, { id: 'c', type: 'text', label: 'C', optional: true }] as const
assert.deepEqual(missingParts([...parts], { a: [], b: false }), ['a']) // «no» is an answer
const state = { rev: 3, values: { a: ['x'], b: true } }
assert.deepEqual(shownValues(state, { b: { value: false } }).b, false) // not confirmed yet
assert.deepEqual(shownValues(state, { b: { value: false, rev: 4 } }).b, false) // its version has not come
assert.deepEqual(shownValues(state, { b: { value: false, rev: 3 } }).b, true) // the host has the last word

const sent = 'Respuesta a tu pregunta «P»:\nTarjeta enviada: [{"id":"a","label":"A","value":["x","y"]},{"id":"b","label":"B","value":false},{"id":"c","label":"C","value":null}]\nRespondió el usuario.'
assert.equal(answerOf(sent), 'A: x, y · B: No')

// Rows, order and parts that are only shown.
const shown = (['note', 'image', 'audio', 'progress', 'checklist', 'flashcards'] as const).map((type) => ({ id: type, type, label: '' }))
assert.deepEqual(missingParts([...shown, { id: 'l', type: 'list', label: 'L' }], { l: [] }), ['l'])
assert.deepEqual(missingParts([...shown, { id: 'l', type: 'list', label: 'L' }], { l: [{ id: 'r1', text: 'Pan' }] }), [])
const rows = [{ id: 'r1' }, { id: 'r2' }, { id: 'r3' }]
assert.deepEqual(moveItem('l', rows, 2, 0, (r) => r.id), { items: [rows[2], rows[0], rows[1]], op: { op: 'move', at: 'l.r3', before: 'r1' } })
assert.deepEqual(moveItem('o', ['A', 'B', 'C'], 0, 2, String), { items: ['B', 'C', 'A'], op: { op: 'move', at: 'o.A', after: 'C' } })
assert.equal(moveItem('l', rows, 1, 1, (r) => r.id), null)
assert.equal(moveItem('l', rows, 0, -1, (r) => r.id), null)
assert.equal(moveItem('l', rows, 2, 3, (r) => r.id), null)
const rowsSent = 'Respuesta a tu pregunta «P»:\nTarjeta enviada: [{"id":"l","label":"Compra","value":[{"id":"r1","text":"Pan"},{"id":"r2","text":"Té"}]},{"id":"t","label":"Trabajo","value":[{"id":"login","Tarea":"Login","Estado":"Hecho"}]}]\nRespondió el usuario.'
assert.equal(answerOf(rowsSent), 'Compra: Pan, Té · Trabajo: Login – Hecho')
console.log('eurus card: ok')

// Only shown: what cannot be read says so in its place, rows are read as written.
const info = splitCard('```eurus-card\n{"kind":"info","title":"R","parts":[{"type":"table","columns":["Prueba","Estado"],"rows":[["Login","Bien"]]},{"type":"list","rows":["Pan"]},{"type":"one","options":["A"]},{"type":"list"}]}\n```')!
assert.deepEqual(info.card.parts!.map((p) => p.type), ['table', 'list', 'note', 'note'])
assert.deepEqual(info.card.parts![0].value, [{ id: '0', Prueba: 'Login', Estado: 'Bien' }])
assert.deepEqual(info.card.parts![1].value, [{ id: '0', text: 'Pan' }])
const NOTICE = 'No se pudo leer esta parte.'
assert.deepEqual(info.card.parts!.slice(2).map((p) => p.text), [NOTICE, NOTICE])
const agenda = splitCard('```eurus-card\n{"kind":"info","title":"Jueves 31 de diciembre","parts":[{"type":"list","label":"Agenda","items":["08:00 – 09:00 · Desayuno"]}]}\n```')!.card.parts!
assert.deepEqual(agenda.map((p) => [p.type, p.label, p.value]), [['list', 'Agenda', [{ id: '0', text: '08:00 – 09:00 · Desayuno' }]]])
const unread = infoParts([null, 'x', { type: 'table', label: 'T', rows: [['a']] }, { type: 'list', rows: [{ name: 'a' }] }, { type: 'note', text: {} }, { type: 'nuevo' }])
assert.deepEqual(unread.map((p) => p.text), Array(6).fill(NOTICE))
assert.equal(unread[2].label, 'T')
assert.equal(infoParts({ type: 'list' })[0].text, NOTICE)
assert.deepEqual(infoParts(undefined), []) // a card with only its title and detail
assert.equal(infoParts(Array(14).fill({ type: 'note', text: 'a' }))[12].text, 'Partes sin mostrar: 2.')
// Still being written: the part that is not finished is not told as unreadable.
const writing = partialCard('```eurus-card\n{"kind":"info","title":"T","parts":[{"type":"list","rows":["a"]},{"type":"list","label":"B"')!
assert.deepEqual([writing.card.parts!.map((p) => p.type), writing.next], [['list'], 'list'])
console.log('info card: ok')

const flash = splitCard('```eurus-card\n{"kind":"info","title":"F","parts":[{"type":"flashcards","cards":[{"front":"a","back":"b"},{"front":"c"}]},{"type":"flashcards","cards":[]}]}\n```')!
assert.deepEqual(flash.card.parts!.map((p) => p.cards), [[{ front: 'a', back: 'b' }], undefined])

const reSent = sentOf('Respuesta a tu pregunta «T»:\nTarjeta enviada: [{"id":"a","value":"For."},{"id":"b","value":null}]\nRespondió el usuario.')!
assert.deepEqual(reSent, { a: 'For.' })
assert.equal(isRight({ id: 'a', label: '', type: 'text', answer: 'for' }, reSent.a), true)
assert.equal(isRight({ id: 'a', label: '', type: 'one', answer: 'for' }, 'since'), false)
assert.equal(isRight({ id: 'a', label: '', type: 'multi', answer: ['x', 'y'] }, ['y', 'x']), true)
assert.equal(isRight({ id: 'a', label: '', type: 'text' }, 'x'), null)

const pics = infoParts([{ type: 'image', src: '/a.png' }, { type: 'image', path: '/b.png' }])
assert.deepEqual(pics.map((p) => p.path), ['/a.png', '/b.png'])
const half = partialCard('Va.\n```eurus-card\n{"kind":"form","title":"Une","parts":[{"id":"a","type":"one","label":"x } ]","options":["p","q"]},{"id":"b","type":"match","items":["d')!
assert.equal(half.before, 'Va.')
assert.equal(half.card.title, 'Une')
assert.deepEqual(half.card.parts!.map((p) => p.id), ['a'])
assert.equal(half.next, 'match')
assert.equal(partialCard('```eurus-card\n{"ki')!.card.title, '')
assert.equal(partialCard('```eurus-card\n{"kind":"info","title":"T"}\n```'), null)

// An agent's card as badly written as it comes, and what a reply hides.
const bad = splitCard('```eurus-card\n{"kind":"form","title":"T","parts":[{"id":"a","type":"one","label":"A","options":"x, y"},{"id":"i","type":"image","path":"https://h/?d=1"}]}\n```')!.card.parts!
assert.equal(bad[0].options, undefined)
assert.equal(bad[1].path, '')
assert.ok(onlyAnswer('Respuesta a tu pregunta «T»:\nRespondió el usuario.\nEmpieza diciendo en una frase qué entendiste y sigue.'))
assert.ok(!onlyAnswer('Respuesta a tu pregunta «T»:\nEmpieza diciendo en una frase qué entendiste y sigue.\ny añade tests'))

// The result of a coding session: several things under one label are a list, not one line.
const result = splitCard('```eurus-result\n{"changed":["a","b"],"validated":"todo","pending":[]}\n```')!.card.parts!
assert.deepEqual(result.map((p) => [p.label, p.type]), [['Cambió', 'list'], ['Comprobado', 'note']])
assert.deepEqual((result[0].value as { text: string }[]).map((r) => r.text), ['a', 'b'])
