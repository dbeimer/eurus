// Check for groupToolRuns (src/components/toolGroups.ts). Run: node scripts/check-tool-groups.ts
import assert from 'node:assert/strict'
import { groupToolRuns, summarizeCounts, toolState } from '../src/components/toolGroups.ts'
import { toolMedia } from '../src/components/toolMedia.ts'
import type { Part, ToolCallPart } from '../src/types/acp.ts'

let n = 0
const tc = (kind: string, status = 'completed', extra: object = {}): Part =>
  ({ type: 'tool_call', toolCallId: `t${n++}`, title: kind, status, kind, ...extra }) as Part
const text: Part = { type: 'text', text: 'hola' }
const shape = (parts: Part[]) =>
  groupToolRuns(parts).map((s) => (s.type === 'group' ? `G${s.items.length}` : s.type === 'edits' ? `E${s.items.length}` : s.part.type === 'tool_call' ? s.part.kind! : s.part.type))

// Run of reads and commands → one group with per-kind counts.
const run = groupToolRuns([tc('read'), tc('read'), tc('execute')])
assert.equal(run.length, 1)
assert.equal(run[0].type, 'group')
if (run[0].type === 'group') {
  assert.deepEqual(run[0].counts, { read: 2, execute: 1 })
  assert.equal(run[0].running, false)
  assert.equal(summarizeCounts(run[0].counts), 'leyó 2 · ejecutó 1 comando')
}

// Lone exploration call stays its own row.
assert.deepEqual(shape([text, tc('read'), text]), ['text', 'read', 'text'])

// Neither does a call that waits for approval, or did not get it.
assert.deepEqual(shape([tc('read'), tc('read'), tc('execute', 'needs_approval'), tc('other', 'rejected')]), ['G2', 'execute', 'other'])
assert.deepEqual(['in_progress', 'failed', 'needs_approval', 'completed'].map(toolState), ['running', 'error', 'needs_approval', 'completed'])

// An edit cuts the run: 3 reads, edit, 2 reads.
assert.deepEqual(shape([tc('read'), tc('read'), tc('read'), tc('edit'), tc('read'), tc('read')]), ['G3', 'edit', 'G2'])

// A failed command is never grouped and cuts the run; subagents too.
assert.deepEqual(shape([tc('read'), tc('read'), tc('execute', 'failed'), tc('read')]), ['G2', 'execute', 'read'])
assert.deepEqual(shape([tc('read'), tc('think', 'completed', { subagent: 'Explore' }), tc('read')]), ['read', 'think', 'read'])

// Run still in progress.
const live = groupToolRuns([tc('read'), tc('execute', 'in_progress')])
assert.equal(live[0].type === 'group' && live[0].running, true)

// Indices point back into the original parts.
const idx = groupToolRuns([text, tc('read'), tc('search')])
assert.deepEqual(idx[1].type === 'group' && idx[1].items.map((i) => i.index), [1, 2])

// MCP tools (kind 'other') group too.
assert.deepEqual(shape([tc('other'), tc('other'), text]), ['G2', 'text'])

// Media: one image per generation folder (preview as thumb), across polls; base64 blocks too.
const media = (rawOutput: unknown, content?: unknown) => toolMedia([{ ...tc('other'), rawOutput, content } as ToolCallPart])
const gen = (id: string) => ({ content_url: `https://cdn.x/gen/${id}/content.png?sig=1`, thumbnail_url: `https://cdn.x/gen/${id}/preview_content.webp?sig=2` })
const poll = (ids: string[]) => ({ ...tc('other'), rawOutput: JSON.stringify({ generations: ids.map(gen) }) }) as ToolCallPart
const block = { ...tc('other'), content: [{ type: 'content', content: { type: 'image', data: 'AAA', mimeType: 'image/png' } }] } as ToolCallPart
assert.deepEqual(toolMedia([poll(['a']), poll(['a', 'b']), block]).map((m) => [m.kind, m.thumb?.split('?')[0], m.src.split('?')[0]]), [
  ['image', 'https://cdn.x/gen/a/preview_content.webp', 'https://cdn.x/gen/a/content.png'],
  ['image', 'https://cdn.x/gen/b/preview_content.webp', 'https://cdn.x/gen/b/content.png'],
  ['image', undefined, 'data:image/png;base64,AAA'],
])
// Two full images in one folder stay two (search results from one CDN).
assert.equal(media('https://i.cdn.com/a.jpg y https://i.cdn.com/b.jpg').length, 2)
// Extension-less links under a telling key (search results), audio, video and local files.
assert.deepEqual(media(JSON.stringify({ results: [{ title: 'Gato', thumbnail: 'https://img.search/abc?id=1', url: 'https://web.com/page' }] })).map((m) => m.kind), ['image'])
assert.deepEqual(media('listo: https://x.io/voz.mp3 y https://x.io/clip.mp4').map((m) => m.kind), ['audio', 'video'])
assert.deepEqual(media('Render en /Users/me/out/short.mp4. Portada: ~/out/cover.png').map((m) => [m.kind, m.src, m.local]), [
  ['video', '/Users/me/out/short.mp4', true],
  ['image', '~/out/cover.png', true],
])
assert.deepEqual(media(null, [{ type: 'content', content: { type: 'audio', data: 'BBB', mimeType: 'audio/wav' } }]).map((m) => m.src), ['data:audio/wav;base64,BBB'])
assert.deepEqual(media('nada aquí https://x.com/a.txt /tmp/notas.md'), [])

// Edits of one file in a row join; another file or anything between cuts them.
const ed = (path: string) => tc('edit', 'completed', { content: [{ type: 'diff', path, newText: 'x' }] })
assert.deepEqual(shape([ed('a'), ed('a'), ed('b'), ed('a'), text, ed('a'), ed('a')]), ['E2', 'edit', 'edit', 'text', 'E2'])
assert.deepEqual(shape([tc('read'), tc('read'), ed('a'), ed('a'), tc('read')]), ['G2', 'E2', 'read'])

console.log('OK: groupToolRuns, toolMedia')
