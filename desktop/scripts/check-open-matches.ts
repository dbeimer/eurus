import assert from 'node:assert/strict'
import { clipQuery, matchApps, matchClips, matchFiles } from '../src/lib/openMatches.ts'

const app = (name: string, file = name) => ({ name, file, path: `/Applications/${file}.app` })
const apps = [app('Safari'), app('Visual Studio Code'), app('Música', 'Music'), app('Mail'), app('Maps'), app('Android Studio')]
const names = (text: string, recent: string[] = []) => matchApps(apps, text, recent).map((a) => a.name)

assert.deepEqual(names('saf'), ['Safari'])
assert.deepEqual(names('Abre safari'), ['Safari'])
assert.deepEqual(names('musica'), ['Música'])
assert.deepEqual(names('music'), ['Música'])
assert.deepEqual(names('vsc'), ['Visual Studio Code'])
assert.deepEqual(names('studio'), ['Android Studio', 'Visual Studio Code'])
assert.deepEqual(names('ma'), ['Mail', 'Maps'])
assert.deepEqual(names('ma', ['/Applications/Safari.app', '/Applications/Maps.app']), ['Maps', 'Mail'])
assert.deepEqual(names('resume mis correos de hoy'), [])
assert.deepEqual(names(' '), [])

const files = [{ path: 'Documents/Factura diciembre.pdf' }, { path: 'factura/otra.pdf' }, { path: 'Diseños/' }]
assert.deepEqual(matchFiles(files, 'factura dic'), [files[0]])
assert.deepEqual(matchFiles(files, 'diseno'), [files[2]])

assert.equal(clipQuery('clp'), '')
assert.equal(clipQuery('CLP  Factura '), 'Factura')
assert.equal(clipQuery('clpx'), null)
assert.equal(clipQuery('abre clp'), null)
const clips = [{ type: 'text', content: 'Dirección de envío' }, { type: 'image', content: 'data:image/png;base64,envio' }, { type: 'url', content: 'https://eurus.dev' }] as const
assert.equal(matchClips([...clips], '').length, 3)
assert.deepEqual(matchClips([...clips], 'envio direccion'), [clips[0]])
assert.deepEqual(matchClips([...clips], 'imag'), [clips[1]])
console.log('check-open-matches: ok')
