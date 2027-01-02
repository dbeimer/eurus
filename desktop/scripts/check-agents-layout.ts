// Check for src/lib/agentsLayout.ts. Run: node scripts/check-agents-layout.ts
import assert from 'node:assert/strict'
import { arrange, gridFor, ordered, projectGroups, projectOf, resize, rowsFor, swap, tabsOf } from '../src/lib/agentsLayout.ts'

const b = (session: string, cwd: string, repo?: string) => ({ session, cwd, repo })
const ids = (xs: { session: string }[]) => xs.map((x) => x.session).join(',')

// Tabs: by project, worktrees with their repository, in order of first appearance.
const boxes = [b('1', '/a'), b('2', '/b'), b('3', '/tmp/wt-a', '/a'), b('4', '/c')]
assert.equal(projectOf(boxes[2]), '/a')
assert.deepEqual(tabsOf(boxes), ['/a', '/b', '/c'])

// Grid: 1 fills, 2 side by side, 3 wide on top, 4+ two columns.
assert.deepEqual(gridFor(1), { columns: 1, wideFirst: false })
assert.deepEqual(gridFor(2), { columns: 2, wideFirst: false })
assert.deepEqual(gridFor(3), { columns: 2, wideFirst: true })
assert.deepEqual(gridFor(4), { columns: 2, wideFirst: false })

// Order: only with three, the bridged session goes first; otherwise (or without one) opening order.
const three = [b('1', '/a'), b('2', '/a'), b('3', '/a')]
assert.equal(ids(arrange(three, '2')), '2,1,3')
assert.equal(ids(arrange(three, null)), '1,2,3') // none bridged: the oldest is on top
assert.equal(ids(arrange(three, 'x')), '1,2,3') // bridged to another project
assert.equal(ids(arrange(three, '1')), '1,2,3')
assert.equal(ids(arrange(three.slice(0, 2), '2')), '1,2') // only three get a wide box
assert.equal(ids(arrange([...three, b('4', '/a')], '3')), '1,2,3,4')

// Rows: the wide box of three has its own; 4 is 2×2, 5 three rows.
assert.deepEqual([1, 2, 3, 4, 5].map(rowsFor), [1, 1, 2, 2, 3])

// Resize: only the two tracks around the line move, within each one's minimum.
assert.deepEqual(resize([1, 1], 0, 250, 1000, 200), [1.5, 0.5])
assert.deepEqual(resize([1, 1], 0, 900, 1000, 200).map((t) => +t.toFixed(6)), [1.6, 0.4]) // keeps 200 px
assert.deepEqual(resize([1, 1, 1], 1, -150, 900, 100), [1, 0.5, 1.5])
assert.deepEqual(resize([1, 1], 0, 100, 300, 200), [1, 1]) // no room for both minimums: stays

// User order: swapped boxes keep their places; a new session goes last.
assert.deepEqual(swap(['1', '2', '3'], '1', '3'), ['3', '2', '1'])
assert.equal(ids(ordered([...three, b('4', '/a')], ['3', '1', '2'])), '3,1,2,4')

const groups = projectGroups([b('1', '/u/me'), b('2', '/w/zeta'), b('3', '/tmp/wt', '/w/alfa/'), { session: '4', cwd: null }, b('5', '/x/web'), b('6', '/y/web'), b('7', '/w/alfa')], '/u/me/')
assert.deepEqual(groups.map((g) => `${g.name}:${ids(g.sessions)}`), ['alfa:3,7', 'x/web:5', 'y/web:6', 'zeta:2', 'General:1,4'])

// A session with a task: the task's project, whatever folder it works in.
const t = (session: string, cwd: string, task: string) => ({ session, cwd, task })
const tasked = projectGroups([t('1', '/w/alfa/memory/tareas/x', 'alfa/x'), b('2', '/w/alfa'), t('3', '/w/alfa/sub', 'alfa/x'), t('4', '/m/tareas/y', 'beta/y'), t('5', '/m/tareas/z', 'general/z')], '/u/me')
assert.deepEqual(tasked.map((g) => `${g.name}:${ids(g.sessions)}`), ['alfa:1,2,3', 'beta:4', 'General:5'])

// A routine: with its project's sessions, or in General without one.
const routines = projectGroups([b('1', '/w/alfa'), b('2', '/u/me/.eurus/llm'), b('3', '/tmp/wt', '/w/alfa')], '/u/me')
assert.deepEqual(routines.map((g) => `${g.name}:${ids(g.sessions)}`), ['alfa:1,3', 'General:2'])

console.log('agentsLayout ok')
