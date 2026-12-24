// Check for the Tasks bar's grouping and search (src/lib/tasks.ts). Run: node scripts/check-tasks-view.ts
import assert from 'node:assert/strict'
import { groupTasks, looseRuns, mentionedTask, searchDone, taskStatus } from '../src/lib/tasks.ts'
import type { Task } from '../src/hooks/useTasks.ts'

const task = (ref: string, extra: Partial<Task> = {}): Task => ({
  ref, title: ref, type: '', project: 'demo', due: null, overdue: false, stage: null,
  waiting: null, session: null, codeSessions: [], ...extra,
})
const { running, pending } = groupTasks([
  task('a'), task('b', { busy: true }), task('c', { waiting: { card: { title: '¿Cómo?' } } }),
  task('d', { overdue: true }), task('e', { project: 'otro' }),
])
assert.deepEqual(running.map((t) => t.ref), ['c', 'b'])
assert.deepEqual(pending.map(([p, ts]) => [p, ts.map((t) => t.ref)]), [['demo', ['d', 'a']], ['otro', ['e']]])
assert.equal(taskStatus(running[0]), 'espera: ¿Cómo?')

const done = [task('1', { title: 'Cerrar sesión', done: '2026-12-01' }), task('2', { title: 'SESION nueva', done: '2026-12-02' })]
assert.deepEqual(searchDone(done, 'sesion').map((t) => t.ref), ['2', '1'])
assert.deepEqual(mentionedTask('task', '{"ok":true,"task":{"ref":"demo/a","title":"A"}}'), { ref: 'demo/a', title: 'A' })
assert.equal(mentionedTask('task', '{"ok":false,"code":"busy"}'), null)
assert.equal(mentionedTask('task', '{"ref":"x","title":"y","discarded":"2026-12-03"}'), null)
assert.equal(mentionedTask('recall', '{"ref":"x","title":"y"}'), null)
const runs = [{ run: 'r1', sessions: ['acp-2'] }, { run: 'r2', sessions: ['acp-9'] }]
assert.deepEqual(looseRuns(runs, [task('a', { codeSessions: ['acp-2'] })]).map((r) => r.run), ['r2'])
console.log('tasks view: ok')
