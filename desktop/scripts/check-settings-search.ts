// Check for the search in Ajustes (src/lib/settingsSearch.ts). Run: node scripts/check-settings-search.ts
import assert from 'node:assert/strict'
import { matches, tabsFor } from '../src/lib/settingsSearch.ts'

const tabs = [['eurus', 'Eurus'], ['mcp', 'MCP'], ['sounds', 'Sonidos'], ['updates', 'Actualizaciones']] as const

assert.deepEqual(tabsFor('', tabs), ['eurus', 'mcp', 'sounds', 'updates'])
assert.deepEqual(tabsFor('  ', tabs), ['eurus', 'mcp', 'sounds', 'updates'])
assert.deepEqual(tabsFor('sonido', tabs), ['sounds'])
assert.deepEqual(tabsFor('VERSION', tabs), ['updates'])
assert.deepEqual(tabsFor('oauth', tabs), ['mcp'])
assert.deepEqual(tabsFor('umbral', tabs), [])
assert.deepEqual(tabsFor('umbral', tabs, ['eurus']), ['eurus'])

assert.ok(matches('activacion', 'Eurus duerme hasta oír su nombre.', 'pipeline.wake_word.enabled', 'Activación'))
assert.ok(matches('wake umbral', 'Umbral del detector', 'pipeline.wake_word.threshold'))
assert.ok(!matches('wake sonido', 'Umbral del detector', 'pipeline.wake_word.threshold'))
console.log('check-settings-search: ok')
