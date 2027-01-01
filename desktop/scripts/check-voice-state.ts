// Check for src/lib/voiceState.ts. Run: node scripts/check-voice-state.ts
import assert from 'node:assert/strict'
import { isWorking, voiceOf } from '../src/lib/voiceState.ts'

const tool = { 'eurus.tool': 'Leyendo a.ts' }
assert.equal(voiceOf(false, 'thinking', tool), 'disconnected')
assert.equal(voiceOf(true, 'speaking', tool), 'working')
assert.equal(voiceOf(true, 'thinking', tool), 'working')
assert.equal(voiceOf(true, 'listening', { ...tool, 'eurus.listening': 'asleep' }), 'working')
assert.equal(voiceOf(true, 'listening', { ...tool, 'eurus.failed': '1' }), 'working')
assert.equal(voiceOf(true, 'speaking', { ...tool, 'eurus.external.state': 'speaking' }), 'speaking')
assert.equal(voiceOf(true, 'listening', { 'eurus.external.state': 'working' }), 'working')
assert.equal(voiceOf(true, 'speaking', {}), 'speaking')
assert.equal(voiceOf(true, 'listening', { 'eurus.listening': 'asleep' }), 'asleep')
assert.equal(voiceOf(true, 'listening', { 'eurus.failed': '1' }), 'failed')
assert.equal(voiceOf(true, 'listening', undefined), 'listening')
assert.equal(voiceOf(true, 'initializing', {}), 'idle')
assert.equal(isWorking({ 'eurus.tool': '' }), false)
console.log('voiceState ok')
