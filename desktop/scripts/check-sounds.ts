import assert from 'node:assert/strict'
import { DEFAULT_SOUNDS, parseSounds, soundOf, TYPING } from '../src/lib/soundPrefs.ts'

assert.deepEqual(parseSounds(null), DEFAULT_SOUNDS)
assert.deepEqual(parseSounds('{roto'), DEFAULT_SOUNDS)
const p = parseSounds(JSON.stringify({ thinking: { on: false, sound: 'Tink' }, mic: { sound: TYPING }, tools: { sound: '../x' } }))
assert.deepEqual(p.thinking, { on: false, sound: 'Tink' })
assert.equal(p.mic.sound, 'Submarine') // typing is not for the mic
assert.equal(parseSounds(JSON.stringify({ heard: { sound: TYPING } })).heard.sound, 'Tink') // nor for the heard one
assert.equal(p.tools.sound, TYPING) // an unknown sound never reaches the file path
assert.equal(soundOf(p, 'thinking'), null)
assert.equal(soundOf(p, 'mic'), 'Submarine')
assert.equal(soundOf({ ...p, on: false }, 'mic'), null)
assert.equal(p.pauseMedia, true) // saved before it existed: on
assert.equal(parseSounds(JSON.stringify({ on: false })).pauseMedia, true) // apart from the sounds
assert.equal(parseSounds(JSON.stringify({ pauseMedia: false })).pauseMedia, false)
console.log('sounds: ok')
