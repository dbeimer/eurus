// Check for src/lib/turnWindow.ts. Run: node scripts/check-turn-window.ts
import assert from 'node:assert/strict'
import { nextCount, previewOf, shouldFold, thumbSize, visibleSlice } from '../src/lib/turnWindow.ts'

const xs = Array.from({ length: 100 }, (_, i) => i)
assert.equal(visibleSlice(xs, 40).length, 40)
assert.equal(visibleSlice(xs, 40)[0], 60) // the most recent ones
assert.equal(visibleSlice(xs, 200), xs)
assert.equal(nextCount(40, 100), 80)
assert.equal(nextCount(80, 100), 100) // capped at the total

const lines = (n: number) => Array.from({ length: n }, (_, i) => `l${i}`).join('\n')
assert.equal(shouldFold(lines(80)), false)
assert.equal(shouldFold(lines(81)), true)
assert.equal(previewOf(lines(5000)).split('\n').length, 12)

assert.deepEqual(thumbSize(2048, 1024), { w: 512, h: 256 })
assert.deepEqual(thumbSize(300, 200), { w: 300, h: 200 }) // never enlarged
assert.deepEqual(thumbSize(1000, 1), { w: 512, h: 1 })
console.log('check-turn-window: ok')
