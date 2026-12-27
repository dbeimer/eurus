// The «Diseño» window (add-architecture-canvas D2/D6/D7): Excalidraw with its native look inside the
// Eurus frame. Saves the `.excalidraw` file, follows it on disk, opens element refs, answers the
// voice tools (`canvas:command`) through ops.ts and publishes what the user points at and selects.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Excalidraw, getSceneVersion, serializeAsJSON, CaptureUpdateAction } from '@excalidraw/excalidraw'
import type { ExcalidrawImperativeAPI } from '@excalidraw/excalidraw/types'
import '@excalidraw/excalidraw/index.css'
import { Type } from 'lucide-react'
import { EuCard } from '../components/EuWindow'
import { useNativeDrag } from '../hooks/useNativeDrag'
import * as ops from '../components/canvas/ops'
import * as M from '../components/canvas/model'
import { diff } from '../components/canvas/diff'
import { summarize } from '../components/canvas/syntax'
import type { ContentWindowData } from '../types/content'

// Fonts from the bundle, not the CDN: the window works offline (D2).
;(window as any).EXCALIDRAW_ASSET_PATH = new URL('excalidraw-assets/', window.location.href).href

const KINDS = ['servicio', 'base_de_datos', 'cola', 'cliente', 'externo', 'nota', 'grupo', 'cache', 'almacenamiento']
const SAVE_MS = 300
const PUBLISH_MS = 150
const POINTER_HOLD_MS = 2000
const STATE_MAX = 4096
/** macOS titlebar height: Excalidraw's UI starts below it. */
const TITLEBAR = 52 // = --eu-titlebar
/** Ops that edit: after them the scene is "the last version Eurus made" (D7 baseline). */
const EDITS = new Set(['write', 'edit', 'move', 'connect', 'disconnect', 'remove', 'undo', 'redo'])

type View = { scrollX: number; scrollY: number; zoom: number }
type Pointer = { id: string; label: string; type: string; ref?: string; at: number } | null

function parseScene(text: string | undefined) {
  try {
    const j = JSON.parse(text || '{}')
    // Transparent: the window's glass shows through the canvas.
    return { elements: j.elements ?? [], appState: { ...(j.appState ?? {}), viewBackgroundColor: 'transparent', collaborators: new Map() }, files: j.files ?? {} }
  } catch {
    return { elements: [], appState: { viewBackgroundColor: 'transparent' }, files: {} }
  }
}

export default function CanvasWindow({ data }: { data: ContentWindowData }) {
  const [api, setApi] = useState<ExcalidrawImperativeAPI | null>(null)
  const [view, setView] = useState<View>({ scrollX: 0, scrollY: 0, zoom: 1 })
  const [selected, setSelected] = useState<string[]>([])
  const [panel, setPanel] = useState<string | null>(null)
  const [panelError, setPanelError] = useState('')
  const [broken, setBroken] = useState<string[]>([])
  const path = data.path ?? ''
  const initial = useMemo(() => parseScene(data.content), []) // eslint-disable-line react-hooks/exhaustive-deps
  const lastWritten = useRef(data.content ?? '')
  const savedVersion = useRef(getSceneVersion(initial.elements))
  const saveTimer = useRef<number | undefined>(undefined)
  const baseline = useRef<{ rev: number; elements: M.El[] }>({ rev: savedVersion.current, elements: initial.elements })
  const pointer = useRef<Pointer>(null)
  const publishTimer = useRef<number | undefined>(undefined)

  const drag = useNativeDrag()
  const elements = useCallback(() => (api?.getSceneElementsIncludingDeleted() ?? []) as unknown as M.El[], [api])

  // ---- viewer-focus state (D7) ----
  const viewerState = useCallback(() => {
    if (!api) return null
    const all = elements()
    const describe = (e: M.El) => ({ id: M.publicId(e), label: M.label(all, e), type: M.isArrow(e) ? 'edge' : 'node', ...(M.eurus(e).ref ? { ref: M.eurus(e).ref } : {}) })
    const sel = Object.keys(api.getAppState().selectedElementIds).map((id) => all.find((e) => e.id === id && !e.isDeleted)).filter(Boolean) as M.El[]
    const d = diff(baseline.current.elements, all)
    const state: Record<string, any> = {
      v: 1, window: data.id, kind: 'canvas', doc: path, rev: getSceneVersion(api.getSceneElements()),
      pointer: pointer.current, selection: sel.map(describe), selection_count: sel.length,
      baseline_rev: baseline.current.rev, diff: { count: d.count, text: d.text },
    }
    // ≤4 KiB: drop selection entries, then diff phrases, keeping the counts.
    while (JSON.stringify(state).length > STATE_MAX && state.selection.length) state.selection.pop()
    while (JSON.stringify(state).length > STATE_MAX && state.diff.text.length) state.diff.text.pop()
    return { state, diff: d }
  }, [api, data.id, path, elements])

  const publish = useCallback(() => {
    window.clearTimeout(publishTimer.current)
    publishTimer.current = window.setTimeout(() => {
      const v = viewerState()
      if (!v) return
      window.eurus?.viewerFocus(v.state)
    }, PUBLISH_MS)
  }, [viewerState])

  useEffect(() => {
    if (!api) return
    publish()
    const onFocus = () => publish()
    window.addEventListener('focus', onFocus)
    return () => {
      window.removeEventListener('focus', onFocus)
      window.eurus?.viewerFocus(null) // closing empties the state
    }
  }, [api, publish])

  // ---- save (D1): debounced, only when the scene version moved; disk reloads don't count as edits ----
  const onChange = useCallback((els: readonly any[], appState: any, files: any) => {
    // Excalidraw calls onChange after every render: a new object each time would loop forever.
    setView((v) => (v.scrollX === appState.scrollX && v.scrollY === appState.scrollY && v.zoom === appState.zoom.value
      ? v : { scrollX: appState.scrollX, scrollY: appState.scrollY, zoom: appState.zoom.value }))
    const sel = Object.keys(appState.selectedElementIds ?? {})
    setSelected((prev) => (prev.join() === sel.join() ? prev : sel))
    publish()
    const version = getSceneVersion(els)
    if (version === savedVersion.current) return
    window.clearTimeout(saveTimer.current)
    saveTimer.current = window.setTimeout(() => {
      savedVersion.current = version
      const text = serializeAsJSON(els, appState, files, 'local')
      lastWritten.current = text
      if (path) window.eurus?.contentSaveFile(path, text)
    }, SAVE_MS)
  }, [path, publish])

  useEffect(() => {
    if (!api) return
    return window.eurus?.onContentUpdate((partial) => {
      if (partial.content == null || partial.content === lastWritten.current) return
      lastWritten.current = partial.content
      const s = parseScene(partial.content)
      savedVersion.current = getSceneVersion(s.elements)
      // A disk rewrite is a new version, not the user's edit: diff against it from now on.
      baseline.current = { rev: savedVersion.current, elements: s.elements }
      api.updateScene({ elements: s.elements, captureUpdate: CaptureUpdateAction.NEVER })
    })
  }, [api])

  // ---- refs (D3): open in the app, flag broken ones ----
  const refsKey = api ? elements().filter((e) => !e.isDeleted && M.eurus(e).ref).map((e) => `${e.id}=${M.eurus(e).ref}`).join('|') : ''
  useEffect(() => {
    if (!api || !path) return
    const withRef = elements().filter((e) => !e.isDeleted && M.eurus(e).ref)
    window.eurus?.canvasBrokenRefs(path, withRef.map((e) => M.eurus(e).ref!)).then((bad) => {
      setBroken(withRef.filter((e) => bad.includes(M.eurus(e).ref!)).map((e) => e.id))
    }).catch(() => {})
  }, [api, path, refsKey, elements])

  const openRef = useCallback((ref: string) => {
    if (ref.startsWith('canvas:')) {
      try {
        const id = M.resolve(elements(), ref.slice(7))
        ops.select(api!, [id], 'replace')
        api!.scrollToContent(id as any, { animate: true })
      } catch { /* missing element: nothing to show */ }
      return
    }
    if (ref.startsWith('file:') || ref.startsWith('dir:')) window.eurus?.canvasOpenRef(path, ref).catch(() => {})
    // ponytail: `sim:` opens when add-physics-viewer lands.
  }, [api, path, elements])

  // ---- voice tools (D5): canvas:command → ops → result ----
  useEffect(() => {
    if (!api) return
    return window.eurus?.onCanvasCommand(async (reqId, { op, args = {} }) => {
      const a = args as any
      const result = await ops.run(async () => {
        switch (op) {
          case 'get_context': {
            const v = viewerState()!
            return { ...ops.read(api), window: data.id, doc: path, pointer: pointer.current, diff: v.state.diff, baseline_rev: baseline.current.rev }
          }
          case 'write': return ops.write(api, String(a.text ?? ''))
          case 'edit': return ops.edit(api, a.ids, a)
          case 'select': return ops.select(api, a.ids, a.mode)
          case 'move': return ops.move(api, a.ids, a)
          case 'connect': return ops.connect(api, a)
          case 'disconnect': return ops.disconnect(api, a)
          case 'remove': return ops.remove(api, a.ids)
          case 'undo': case 'redo': return ops.history(api, op, a.steps ?? 1)
          default: throw new M.CanvasError('bad_args', { reason: `unknown op ${op}` })
        }
      })
      if (result.ok && EDITS.has(op)) {
        baseline.current = { rev: getSceneVersion(api.getSceneElements()), elements: elements() }
        publish()
      }
      window.eurus?.contentCommandResult(reqId, result as any)
    })
  }, [api, data.id, path, viewerState, publish, elements])

  // ---- pointer (D7): what is under the cursor, held 2 s after leaving it ----
  const onPointerUpdate = useCallback(({ pointer: p }: { pointer: { x: number; y: number } }) => {
    const all = elements()
    const e = M.hit(all, p)
    const prev = pointer.current
    if (e) {
      if (prev?.id === M.publicId(e)) { prev.at = Date.now(); return }
      pointer.current = { id: M.publicId(e), label: M.label(all, e), type: M.isArrow(e) ? 'edge' : 'node', ...(M.eurus(e).ref ? { ref: M.eurus(e).ref } : {}), at: Date.now() }
      publish()
    } else if (prev && Date.now() - prev.at > POINTER_HOLD_MS) {
      pointer.current = null
      publish()
    }
  }, [elements, publish])

  // ---- kind of the single selected shape (D6) ----
  const single = api && selected.length === 1 ? elements().find((e) => e.id === selected[0] && M.isNode(e)) : undefined
  const setKind = (kind: string) => api && single && ops.edit(api, [single.id], { kind: kind || undefined })

  const openPanel = () => {
    setPanelError('')
    setPanel(panel == null ? summarize(elements()) : null)
  }
  const applyPanel = async () => {
    const r = await ops.run(() => ops.write(api!, panel ?? ''))
    if (r.ok) setPanel(summarize(elements()))
    else setPanelError(String((r as any).message ?? r.code))
  }

  // Viewport rect of an element for the overlay.
  const rect = (e: M.El) => ({ x: (e.x + view.scrollX) * view.zoom - 4, y: (e.y + view.scrollY) * view.zoom - 4, w: e.width * view.zoom + 8, h: e.height * view.zoom + 8 })
  const overlay = api ? elements().filter((e) => !e.isDeleted && broken.includes(e.id) && !e.containerId) : []

  return (
    // No header of our own: macOS's titlebar sits over the canvas (traffic lights close it). Our
    // controls go in Excalidraw's top-right slot; the strip under the titlebar drags the window.
    <EuCard className="eu-canvas" style={{ borderRadius: 0 }}>
      <div {...drag} title={path} style={{ position: 'absolute', top: 0, left: 0, right: 0, height: TITLEBAR, zIndex: 4 }} />
      {/* The canvas fills the whole window, under the titlebar. */}
      <div style={{ position: 'absolute', inset: 0, display: 'flex' }}>
        <div style={{ flex: 1, position: 'relative', minWidth: 0 }}>
          <Excalidraw
            excalidrawAPI={setApi}
            renderTopRightUI={() => (
              <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                {single && (
                  <>
                    <input
                      className="eu-input" list="canvas-kinds" placeholder="tipo" defaultValue={M.eurus(single).kind ?? ''} key={single.id}
                      onKeyDown={(e) => e.key === 'Enter' && setKind((e.target as HTMLInputElement).value.trim())}
                      onBlur={(e) => setKind(e.target.value.trim())}
                      style={{ width: 130 }}
                    />
                    <datalist id="canvas-kinds">{KINDS.map((k) => <option key={k} value={k} />)}</datalist>
                  </>
                )}
                <button className="eu-ghost" title="Texto del diagrama" data-active={panel != null} onClick={openPanel}>
                  <Type size={15} strokeWidth={1.5} />
                </button>
              </div>
            )}
            initialData={initial as any}
            theme="dark"
            onChange={onChange}
            onPointerUpdate={onPointerUpdate as any}
            onLinkOpen={(el, ev) => {
              const ref = M.eurus(el as any).ref ?? (el.link?.startsWith('eurus:') ? el.link.slice(6) : null)
              if (!ref || /^https?:/.test(ref)) return
              ev.preventDefault()
              openRef(ref)
            }}
          />
          <svg style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', pointerEvents: 'none', zIndex: 3 }}>
            {overlay.map((e) => {
              const r = rect(e)
              return <rect key={e.id} x={r.x} y={r.y} width={r.w} height={r.h} rx={6} fill="none"
                stroke="var(--color-danger)" strokeDasharray="2 3" strokeWidth={1.5}>
                <title>Referencia rota</title>
              </rect>
            })}
          </svg>
        </div>
        {panel != null && (
          <div className="eu-well" style={{ width: 320, marginTop: TITLEBAR, display: 'flex', flexDirection: 'column', gap: 8, padding: 8 }}>
            <textarea
              value={panel} onChange={(e) => setPanel(e.target.value)} spellCheck={false}
              style={{ flex: 1, resize: 'none', background: 'transparent', color: 'rgb(var(--ink))', border: 'none', outline: 'none', font: '12px ui-monospace, monospace' }}
            />
            <div className="eu-save-bar" style={{ margin: 0, paddingBottom: 0 }}>
              <span role="alert" data-error title={panelError || undefined}>{panelError}</span>
              <button className="eu-primary" onClick={applyPanel}>Aplicar</button>
            </div>
          </div>
        )}
      </div>
    </EuCard>
  )
}
