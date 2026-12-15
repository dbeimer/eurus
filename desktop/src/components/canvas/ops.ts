// The one layer that reads and edits an Excalidraw scene (add-architecture-canvas D5). Thin wrapper:
// the logic lives in model.ts / syntax.ts; each op is one updateScene, i.e. one native undo step.

import { CaptureUpdateAction, convertToExcalidrawElements, getSceneVersion } from '@excalidraw/excalidraw'
import type { ExcalidrawImperativeAPI } from '@excalidraw/excalidraw/types'
import * as M from './model'
import { parse, plan, summarize, toMermaid } from './syntax'

type Api = ExcalidrawImperativeAPI
const els = (api: Api) => api.getSceneElementsIncludingDeleted() as unknown as M.El[]
const selectedIds = (api: Api) => Object.keys(api.getAppState().selectedElementIds).filter((id) => els(api).some((e) => e.id === id && !e.isDeleted))
const commit = (api: Api, r: { elements: M.El[]; selected?: string[] }, select = true) =>
  api.updateScene({
    elements: r.elements as any,
    ...(select && r.selected ? { appState: { selectedElementIds: Object.fromEntries(r.selected.map((id) => [id, true])) } as any } : {}),
    captureUpdate: CaptureUpdateAction.IMMEDIATELY,
  })

const describe = (all: M.El[], id: string) => {
  const e = all.find((x) => x.id === id)!
  const d = M.eurus(e)
  return { id: M.publicId(e), label: M.label(all, e), type: M.isArrow(e) ? 'edge' : 'node', ...(d.kind ? { kind: d.kind } : {}), ...(d.ref ? { ref: d.ref } : {}) }
}

/** Refs → element ids; empty means "the current selection". */
const targets = (api: Api, refs?: string[]) => (refs?.length ? M.resolveAll(els(api), refs) : selectedIds(api))

export function read(api: Api) {
  const all = els(api)
  const live = all.filter((e) => !e.isDeleted)
  return {
    rev: getSceneVersion(api.getSceneElements()),
    summary: summarize(all),
    selection: selectedIds(api).map((id) => describe(all, id)),
    refs: live.filter((e) => M.eurus(e).ref).map((e) => ({ id: M.publicId(e), label: M.label(all, e), ref: M.eurus(e).ref })),
  }
}

export async function write(api: Api, text: string) {
  const p = parse(text)
  let all = els(api)
  const pl = plan(p, all)
  for (const u of pl.updates) all = M.edit(all, [u.id], { text: u.text, kind: u.kind, ref: u.ref }).elements
  const added: string[] = []
  if (pl.created.length) {
    const { parseMermaidToExcalidraw } = await import('@excalidraw/mermaid-to-excalidraw')
    const { elements: skeletons } = await parseMermaidToExcalidraw(toMermaid(p.direction, pl.created, pl.inner))
    const fresh = convertToExcalidrawElements(skeletons as any, { regenerateIds: false }) as unknown as M.El[]
    // Placed as one block right of what is there.
    const live = all.filter((e) => !e.isDeleted)
    const right = live.length ? Math.max(...live.map((e) => e.x + e.width)) + 120 : 0
    const top = live.length ? Math.min(...live.map((e) => e.y)) : 0
    const minX = Math.min(...fresh.map((e) => e.x))
    const minY = Math.min(...fresh.map((e) => e.y))
    const decl = new Map(pl.created.map((n) => [n.id, n]))
    all = all.concat(fresh.map((e) => {
      const n = decl.get(e.id)
      const ref = n && p.refs.get(n.id)
      return {
        ...e, x: e.x - minX + right, y: e.y - minY + top,
        ...(n ? { customData: { ...e.customData, eurus: { id: n.id, ...(n.kind ? { kind: n.kind } : {}), ...(ref ? { ref } : {}) } }, link: M.linkFor(ref) } : {}),
      }
    }))
    added.push(...pl.created.map((n) => n.id))
  }
  for (const c of pl.connects) {
    const r = M.connect(all, { from: [M.resolve(all, c.from)], to: [M.resolve(all, c.to)], label: c.label, style: c.style })
    all = r.elements
  }
  if (pl.deletes.length) all = M.remove(all, pl.deletes).elements
  commit(api, { elements: all, selected: added }, added.length > 0)
  return { created: added, updated: pl.updates.map((u) => describe(all, u.id).id), connected: pl.connects.length + pl.inner.length, removed: pl.deletes.length }
}

export function edit(api: Api, ids: string[] | undefined, patch: M.EditPatch) {
  const t = targets(api, ids)
  if (!t.length) throw new M.CanvasError('bad_args', { reason: 'nothing selected' })
  const r = M.edit(els(api), t, patch)
  commit(api, r, false)
  return { edited: t.map((id) => describe(r.elements, id)) }
}

export function select(api: Api, ids: string[] | undefined, mode: M.SelectMode = 'replace') {
  const sel = M.select(selectedIds(api), mode === 'clear' ? [] : M.resolveAll(els(api), ids ?? []), mode)
  api.updateScene({ appState: { selectedElementIds: Object.fromEntries(sel.map((id) => [id, true])) } as any, captureUpdate: CaptureUpdateAction.NEVER })
  return { selection: sel.map((id) => describe(els(api), id)) }
}

export function move(api: Api, ids: string[] | undefined, args: M.MoveArgs) {
  const r = M.move(els(api), targets(api, ids), args)
  commit(api, r)
  return { moved: r.selected.map((id) => describe(r.elements, id)) }
}

export function connect(api: Api, args: { from?: string[]; to?: string[]; label?: string; style?: 'solid' | 'dashed'; reconnect?: string }) {
  const all = els(api)
  const res = (refs?: string[]) => (refs ? M.resolveAll(all, refs) : undefined)
  const r = M.connect(all, { ...args, from: res(args.from), to: res(args.to), reconnect: args.reconnect ? M.resolve(all, args.reconnect) : undefined })
  commit(api, r)
  return { arrows: r.selected.map((id) => edgeName(r.elements, id)) }
}

const edgeName = (all: M.El[], id: string) => {
  const a = all.find((e) => e.id === id)!
  const end = (b?: M.Binding | null) => { const n = b && all.find((e) => e.id === b.elementId); return n ? M.label(all, n) || M.publicId(n) : '?' }
  return { id: M.publicId(a), from: end(a.startBinding), to: end(a.endBinding), ...(M.label(all, a) ? { label: M.label(all, a) } : {}) }
}

export function disconnect(api: Api, args: { ids?: string[]; pairs?: [string, string][]; nodes?: string[] }) {
  const all = els(api)
  const r = M.disconnect(all, {
    ids: args.ids && M.resolveAll(all, args.ids),
    pairs: args.pairs?.map(([a, b]) => [M.resolve(all, a), M.resolve(all, b)] as [string, string]),
    nodes: args.nodes && M.resolveAll(all, args.nodes),
  })
  const removed = r.removed.map((id) => edgeName(all, id))
  commit(api, r, false)
  return { removed }
}

export function remove(api: Api, ids?: string[]) {
  const t = targets(api, ids)
  if (!t.length) throw new M.CanvasError('bad_args', { reason: 'nothing selected' })
  const all = els(api)
  const names = t.map((id) => describe(all, id))
  commit(api, { ...M.remove(all, t), selected: [] })
  return { removed: names }
}

/** Native undo/redo: Excalidraw has no public API, so its own shortcut is sent (verified in spike 1.1). */
export function history(api: Api, kind: 'undo' | 'redo', steps = 1, root: HTMLElement | null = document.querySelector('.excalidraw')) {
  const before = getSceneVersion(api.getSceneElementsIncludingDeleted())
  for (let i = 0; i < steps; i++) {
    const ev = { key: 'z', code: 'KeyZ', metaKey: true, shiftKey: kind === 'redo', bubbles: true, cancelable: true }
    ;(root ?? document).dispatchEvent(new KeyboardEvent('keydown', ev))
  }
  return { steps, changed: getSceneVersion(api.getSceneElementsIncludingDeleted()) !== before }
}

/** Runs an op and turns CanvasError into the `{ok:false, code}` reply of the RPC handlers. */
export async function run<T>(f: () => T | Promise<T>): Promise<{ ok: true } & T | { ok: false; code: string; [k: string]: unknown }> {
  try {
    return { ok: true, ...(await f()) } as any
  } catch (e) {
    if (e instanceof M.CanvasError) return { ok: false, code: e.code, ...e.detail }
    return { ok: false, code: 'error', message: String((e as Error)?.message ?? e) }
  }
}
