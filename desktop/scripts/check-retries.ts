import assert from 'node:assert/strict'
import { RETRY_DELAYS_MS, STABLE_MS, createRetries } from '../src/lib/retries.ts'

let clock = 0
const retries = createRetries(() => clock)
const drain = () => { const all: number[] = []; for (let d = retries.next(); d !== null; d = retries.next()) all.push(d); return all }

assert.deepEqual(drain(), RETRY_DELAYS_MS)
assert.equal(retries.next(), null)

retries.connected()
clock += STABLE_MS - 1
assert.equal(retries.next(), null)

retries.connected()
clock += STABLE_MS
assert.deepEqual(drain(), RETRY_DELAYS_MS)

retries.reset()
assert.equal(retries.next(), 0)
console.log('check-retries: ok')
