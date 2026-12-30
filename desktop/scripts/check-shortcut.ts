// node --experimental-strip-types scripts/check-shortcut.ts
import assert from 'node:assert/strict'
import { recorded, shortcutLabel } from '../src/lib/shortcut.ts'

const press = (code: string, ...held: string[]) => recorded({
  code, metaKey: held.includes('⌘'), ctrlKey: held.includes('⌃'), altKey: held.includes('⌥'), shiftKey: held.includes('⇧'),
})
assert.deepEqual(press('KeyE', '⌥', '⌃'), { accel: 'Control+Alt+KeyE' })
assert.deepEqual(press('Space', '⌘'), { accel: 'Command+Space' })
assert.deepEqual(press('F5'), { accel: 'F5' })
assert.equal(press('MetaLeft', '⌘'), null)
for (const refused of [press('KeyC', '⌘'), press('KeyE', '⌥'), press('KeyA', '⇧'), press('Space', '⇧'), press('KeyA')]) assert.ok(refused && 'refused' in refused)
assert.equal(shortcutLabel('Control+Alt+KeyE'), '⌃ ⌥ E')
assert.equal(shortcutLabel('CommandOrControl+Space'), '⌘ Espacio')
console.log('ok')
