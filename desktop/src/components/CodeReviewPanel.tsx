import { useEffect, useMemo, useRef, useState } from 'react'
import { monacoBase } from '../constants/themes'
import { createPortal } from 'react-dom'
import { RotateCcw, FileText, Plus, X as XIcon, MessageSquarePlus } from 'lucide-react'
import { DiffEditor } from '@monaco-editor/react'
import type { editor as monacoEditor } from 'monaco-editor'
import { useGitRepo } from '../hooks/useGitRepo'
import { parseUnifiedDiff, buildHunkPatch, type DiffHunk } from '../utils/parseUnifiedDiff'
import type { GitFileStatus } from '../types/api'

// Inspired by Warp's app/src/code_review/code_review_view.rs:
//   - header_revamp.rs (branch chip on top)
//   - diff_selector.rs (left list of changed files)
//   - DiffViewer/InlineDiffView (right pane with the unified diff)
// We render a unified diff string directly (output of `git diff`) — no
// custom hunk renderer yet, parity with the existing DiffView.tsx style.

interface Props {
  cwd: string | null
  // Optional: invoked when the user clicks "Send to agent" on a hunk.
  // The host (PanelWindow) decides where the text lands — typically the
  // chat input of the panel that owns this Code Review.
  onSendChunkToAgent?: (text: string) => void
}

// Map porcelain v2 (x, y, kind) to a one-letter badge + color for the list.
// y (worktree) takes precedence for unstaged display, fallback to x.
function statusBadge(f: GitFileStatus): { label: string; color: string } {
  if (f.kind === 'untracked') return { label: 'U', color: 'var(--color-fg-secondary)' }
  if (f.kind === 'unmerged') return { label: '!', color: 'var(--color-danger)' }
  const code = f.y !== ' ' && f.y !== '.' ? f.y : f.x
  switch (code) {
    case 'M': return { label: 'M', color: 'var(--color-fg-secondary)' }
    case 'A': return { label: 'A', color: 'var(--color-diff-add)' }
    case 'D': return { label: 'D', color: 'var(--color-diff-del)' }
    case 'R': return { label: 'R', color: 'var(--color-fg-secondary)' }
    case 'C': return { label: 'C', color: 'var(--color-fg-secondary)' }
    case 'T': return { label: 'T', color: 'var(--color-fg-secondary)' }
    default: return { label: '·', color: 'var(--color-fg-faint)' }
  }
}

// Map common extensions to Monaco language IDs. Only the ones we're likely
// to hit in this project; Monaco falls back to plaintext otherwise.
function languageFromPath(p: string): string {
  const ext = (p.split('.').pop() || '').toLowerCase()
  switch (ext) {
    case 'ts': case 'tsx': return 'typescript'
    case 'js': case 'jsx': case 'mjs': case 'cjs': return 'javascript'
    case 'json': return 'json'
    case 'css': return 'css'
    case 'html': return 'html'
    case 'md': case 'mdx': return 'markdown'
    case 'rs': return 'rust'
    case 'py': return 'python'
    case 'go': return 'go'
    case 'sh': case 'bash': case 'zsh': return 'shell'
    case 'yml': case 'yaml': return 'yaml'
    case 'toml': return 'plaintext'
    case 'sql': return 'sql'
    case 'xml': return 'xml'
    default: return 'plaintext'
  }
}

export default function CodeReviewPanel({ cwd, onSendChunkToAgent }: Props) {
  const { snapshot, loading, error, getFileContents, getDiff, revertFile, applyHunk } = useGitRepo(cwd)
  const [selected, setSelected] = useState<string | null>(null)
  const [contents, setContents] = useState<{ original: string; current: string } | null>(null)
  const [parsedDiff, setParsedDiff] = useState<{ fileHeader: string; hunks: DiffHunk[] } | null>(null)
  const [diffLoading, setDiffLoading] = useState(false)

  const files = snapshot?.files ?? []

  // Auto-select first file when list changes; keep selection if still present.
  useEffect(() => {
    if (!files.length) {
      setSelected(null)
      return
    }
    if (selected && files.some((f) => f.path === selected)) return
    setSelected(files[0].path)
  }, [files, selected])

  // Refetch original+current on every snapshot push from main (file list
  // can look identical while the *selected* file's contents changed).
  // Only show the spinner the first time we ask for a given path —
  // subsequent refreshes happen silently to avoid flicker / Monaco
  // remount on every keystroke.
  const lastFetchedPathRef = useRef<string | null>(null)
  useEffect(() => {
    if (!selected) {
      setContents(null)
      setParsedDiff(null)
      lastFetchedPathRef.current = null
      return
    }
    let cancelled = false
    const isFirstForPath = lastFetchedPathRef.current !== selected
    if (isFirstForPath) setDiffLoading(true)
    lastFetchedPathRef.current = selected
    // Parallel: full file contents (for Monaco) + raw diff text (so we
    // can parse out hunks for per-hunk action toolbars).
    Promise.all([getFileContents(selected), getDiff(selected)]).then(([c, d]) => {
      if (cancelled) return
      setContents(c)
      setParsedDiff(d ? parseUnifiedDiff(d) : null)
      setDiffLoading(false)
    })
    return () => { cancelled = true }
  }, [snapshot, selected, getFileContents, getDiff])

  const count = files.length

  return (
    <div style={{
      display: 'flex',
      flexDirection: 'column',
      height: '100%',
      width: '100%',
      background: 'var(--color-surface)',
      color: 'var(--color-fg)',
      fontSize: '12px',
    }}>
      {/* Body: split list + diff. Header omitted — the parent panel
          already shows cwd/branch info, and the GitBranch toggle button
          in the panel header opens/closes this view. */}
      <div style={{ display: 'flex', flex: 1, minHeight: 0 }}>
        {/* File list */}
        <div style={{
          width: '220px',
          flexShrink: 0,
          borderRight: '1px solid transparent', borderImage: 'var(--eu-line-y)',
          overflowY: 'auto',
          scrollbarWidth: 'thin',
        }}>
          {!loading && !error && count === 0 && (
            <div style={{ padding: '12px', color: 'var(--color-fg-muted)', fontSize: '11px' }}>
              Working tree limpio
            </div>
          )}
          {error === 'not-a-repo' && (
            <div style={{ padding: '12px', color: 'var(--color-fg-muted)', fontSize: '11px' }}>
              Este directorio no es un repositorio git.
            </div>
          )}
          {files.map((f) => {
            const badge = statusBadge(f)
            const isSel = selected === f.path
            const filename = f.path.split('/').pop() ?? f.path
            const dir = f.path.slice(0, f.path.length - filename.length).replace(/\/$/, '')
            return (
              <div
                key={f.path}
                onClick={() => setSelected(f.path)}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: '8px',
                  padding: '4px 10px',
                  cursor: 'pointer',
                  background: isSel ? 'var(--color-surface-hover)' : 'transparent',
                  borderLeft: `2px solid ${isSel ? 'var(--color-accent)' : 'transparent'}`,
                }}
                title={f.path}
              >
                <span style={{
                  width: '14px',
                  textAlign: 'center',
                  fontFamily: 'monospace',
                  fontSize: '10.5px',
                  color: badge.color,
                  flexShrink: 0,
                }}>
                  {badge.label}
                </span>
                <div style={{
                  display: 'flex',
                  flexDirection: 'column',
                  minWidth: 0,
                  flex: 1,
                }}>
                  <span style={{
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}>
                    {filename}
                  </span>
                  {dir && (
                    <span style={{
                      fontSize: '10px',
                      color: 'var(--color-fg-faint)',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                    }}>
                      {dir}
                    </span>
                  )}
                </div>
                <button
                  onClick={async (e) => {
                    e.stopPropagation()
                    if (!(await confirm(`Revertir ${f.path} a HEAD?`))) return
                    await revertFile(f.path)
                  }}
                  title="Revert"
                  style={{
                    background: 'transparent',
                    border: 'none',
                    color: 'var(--color-fg-faint)',
                    cursor: 'pointer',
                    padding: '2px',
                    display: 'flex',
                    flexShrink: 0,
                  }}
                >
                  <RotateCcw size={11} strokeWidth={1.5} />
                </button>
              </div>
            )
          })}
        </div>

        {/* Diff pane — Monaco DiffEditor: gutter line numbers, hidden
            unchanged regions, no +/- prefixes. Same look as VS Code/Warp. */}
        <div style={{ flex: 1, minWidth: 0, position: 'relative' }}>
          {!selected && (
            <div style={{ padding: '16px', color: 'var(--color-fg-muted)', display: 'flex', alignItems: 'center', gap: '6px' }}>
              <FileText size={13} strokeWidth={1.5} />
              <span>Selecciona un archivo</span>
            </div>
          )}
          {selected && diffLoading && (
            <div style={{ padding: '16px', color: 'var(--color-fg-muted)' }}>
              Cargando diff…
            </div>
          )}
          {selected && !diffLoading && contents && (
            <MonacoDiffPane
              path={selected}
              original={contents.original}
              current={contents.current}
              hunks={parsedDiff?.hunks ?? []}
              fileHeader={parsedDiff?.fileHeader ?? ''}
              onStageHunk={async (h) => {
                const patch = buildHunkPatch(parsedDiff?.fileHeader ?? '', h)
                const res = await applyHunk(patch, 'stage')
                if (!res.ok) console.warn('stage hunk failed:', res.reason)
              }}
              onDiscardHunk={async (h) => {
                if (!(await confirm('¿Descartar este chunk del working tree?'))) return
                const patch = buildHunkPatch(parsedDiff?.fileHeader ?? '', h)
                const res = await applyHunk(patch, 'discard')
                if (!res.ok) console.warn('discard hunk failed:', res.reason)
              }}
              onSendHunk={(h) => {
                if (!onSendChunkToAgent) return
                const block = [
                  `Estoy iterando este chunk en \`${selected}\`:`,
                  '',
                  '```diff',
                  h.header,
                  ...h.lines,
                  '```',
                  '',
                ].join('\n')
                onSendChunkToAgent(block)
              }}
              canSendToAgent={!!onSendChunkToAgent}
            />
          )}
        </div>
      </div>
    </div>
  )
}

// Wraps Monaco's DiffEditor + injects per-hunk action toolbars via
// `editor.changeViewZones`. Each hunk gets a DOM node anchored just
// above its first modified line; we react-portal a `<HunkToolbar/>`
// into that node so users can stage / discard / send-to-agent on a
// per-chunk basis without leaving the editor.
//
// View-zone lifecycle: zones are recreated whenever the hunks list
// changes (file selection or post-apply refresh). Old zones are removed
// in the same `changeViewZones` call to avoid flicker.
interface MonacoDiffPaneProps {
  path: string
  original: string
  current: string
  hunks: DiffHunk[]
  fileHeader: string
  onStageHunk: (h: DiffHunk) => void
  onDiscardHunk: (h: DiffHunk) => void
  onSendHunk: (h: DiffHunk) => void
  canSendToAgent: boolean
}

// Define a transparent-background diff theme once. Only `editor.background`
// is overridden; every other color (line highlights, diff fills, gutter)
// inherits from `vs-dark` so syntax highlighting + diff colors stay intact.
function defineTransparentTheme(monaco: typeof import('monaco-editor')) {
  monaco.editor.defineTheme('cr-transparent', {
    base: monacoBase(),
    inherit: true,
    rules: [],
    colors: {
      'editor.background': '#00000000',
    },
  })
}

function MonacoDiffPane({
  path, original, current, hunks,
  onStageHunk, onDiscardHunk, onSendHunk, canSendToAgent,
}: MonacoDiffPaneProps) {
  const language = useMemo(() => languageFromPath(path), [path])
  const editorRef = useRef<monacoEditor.IStandaloneDiffEditor | null>(null)
  // Single floating toolbar implemented as a Monaco *content widget* —
  // anchored to one line, floats above content (no layout cost). We
  // move it as the user hovers different hunks. Style/UX mirrors
  // Warp / VS Code's per-hunk action chip.
  const [widgetNode, setWidgetNode] = useState<HTMLDivElement | null>(null)
  const [activeHunk, setActiveHunk] = useState<number | null>(null)
  // Bumped on onMount so the widget-install effect runs even if hunks
  // arrived before Monaco finished loading.
  const [editorReadyTick, setEditorReadyTick] = useState(0)

  const options = useMemo<monacoEditor.IDiffEditorConstructionOptions>(() => ({
    readOnly: true,
    originalEditable: false,
    renderSideBySide: false,
    renderMarginRevertIcon: false,
    automaticLayout: true,
    fontSize: 12,
    lineHeight: 18,
    minimap: { enabled: false },
    scrollBeyondLastLine: false,
    glyphMargin: false,
    folding: false,
    overviewRulerBorder: false,
    overviewRulerLanes: 0,
    renderOverviewRuler: false,
    renderLineHighlight: 'none',
    scrollbar: { verticalScrollbarSize: 8, horizontalScrollbarSize: 8 },
    diffWordWrap: 'off',
    hideUnchangedRegions: {
      enabled: true,
      contextLineCount: 3,
      minimumLineCount: 3,
      revealLineCount: 20,
    },
  }), [])

  // Install the floating action widget + mouse listeners once the
  // editor is mounted. We use an *overlay* widget pinned to the
  // top-right corner of the modified editor — this avoids the layout
  // collisions that a content widget had with Monaco's collapsed-region
  // placeholders ("X hidden lines"). The widget hides when activeHunk
  // is null. A 300 ms grace period lets the cursor cross non-hunk lines
  // (or leave the editor) on its way to the toolbar without losing it.
  const activeHunkRefForMonaco = useRef<number | null>(null)
  const widgetRef = useRef<monacoEditor.IOverlayWidget | null>(null)
  const widgetNodeRef = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    const diffEditor = editorRef.current
    if (!diffEditor) return
    const modified = diffEditor.getModifiedEditor()

    const node = document.createElement('div')
    // Overlay widget DOM lives in Monaco's overlay layer; we make it
    // pointer-events:auto only on the inner buttons via the React
    // toolbar's own styles.
    node.style.position = 'absolute'
    widgetNodeRef.current = node
    setWidgetNode(node)

    // OverlayWidgetPositionPreference.TOP_RIGHT_CORNER === 0
    const TOP_RIGHT = 0
    const widget: monacoEditor.IOverlayWidget = {
      getId: () => 'cr.hunk-actions',
      getDomNode: () => node,
      getPosition: () => {
        if (activeHunkRefForMonaco.current == null) return null
        return { preference: TOP_RIGHT }
      },
    }
    widgetRef.current = widget
    modified.addOverlayWidget(widget)

    let clearTimer: ReturnType<typeof setTimeout> | null = null
    const moveSub = modified.onMouseMove((e) => {
      const pos = e.target?.position
      if (!pos) return // Mouse over a widget / gutter → keep current state.
      const line = pos.lineNumber
      const idx = hunks.findIndex(
        (h) => line >= h.newStart && line < h.newStart + Math.max(1, h.newCount),
      )
      if (idx >= 0) {
        if (clearTimer) { clearTimeout(clearTimer); clearTimer = null }
        if (idx !== activeHunkRefForMonaco.current) setActiveHunk(idx)
      } else if (activeHunkRefForMonaco.current != null) {
        // Schedule a clear; cancel if the cursor returns to a hunk or
        // ends up over the widget itself (matches `:hover`).
        if (clearTimer) clearTimeout(clearTimer)
        clearTimer = setTimeout(() => {
          if (!node.matches(':hover')) setActiveHunk(null)
        }, 300)
      }
    })
    const leaveSub = modified.onMouseLeave(() => {
      if (clearTimer) clearTimeout(clearTimer)
      clearTimer = setTimeout(() => {
        if (!node.matches(':hover')) setActiveHunk(null)
      }, 300)
    })

    return () => {
      if (clearTimer) clearTimeout(clearTimer)
      moveSub.dispose()
      leaveSub.dispose()
      modified.removeOverlayWidget(widget)
      widgetRef.current = null
      widgetNodeRef.current = null
      setWidgetNode(null)
    }
  }, [hunks, editorReadyTick])

  // Tell Monaco to recompute the widget's position class whenever
  // activeHunk flips (visible vs hidden).
  useEffect(() => {
    activeHunkRefForMonaco.current = activeHunk
    const diffEditor = editorRef.current
    const widget = widgetRef.current
    if (diffEditor && widget) {
      diffEditor.getModifiedEditor().layoutOverlayWidget(widget)
    }
  }, [activeHunk])

  return (
    <>
      <DiffEditor
        original={original}
        modified={current}
        language={language}
        theme="cr-transparent"
        options={options}
        keepCurrentOriginalModel={false}
        keepCurrentModifiedModel={false}
        beforeMount={defineTransparentTheme}
        onMount={(editor) => {
          editorRef.current = editor
          // Hide the original-side line numbers in the inline gutter.
          // Monaco renders both columns by default (orig | modified)
          // even in inline mode; turning the original editor's option
          // off collapses that column.
          editor.getOriginalEditor().updateOptions({ lineNumbers: 'off' })
          setEditorReadyTick((t) => t + 1)
        }}
      />
      {widgetNode && activeHunk != null && hunks[activeHunk] && createPortal(
        <HunkToolbar
          hunk={hunks[activeHunk]}
          onStage={() => onStageHunk(hunks[activeHunk])}
          onDiscard={() => onDiscardHunk(hunks[activeHunk])}
          onSend={() => onSendHunk(hunks[activeHunk])}
          canSendToAgent={canSendToAgent}
          // Keep activeHunk pinned while the cursor is over the toolbar
          // itself, otherwise mouseLeave would hide it before clicks land.
          onMouseEnter={() => activeHunkRefForMonaco.current = activeHunk}
        />,
        widgetNode,
      )}
    </>
  )
}

// Floating action chip rendered as a Monaco content widget — appears
// only when the cursor is hovering the active hunk. Sits as a small
// pill in the upper-right area of the line, mimicking Warp / GitHub's
// per-hunk hover toolbar.
function HunkToolbar({ hunk, onStage, onDiscard, onSend, canSendToAgent, onMouseEnter }: {
  hunk: DiffHunk
  onStage: () => void
  onDiscard: () => void
  onSend: () => void
  canSendToAgent: boolean
  onMouseEnter?: () => void
}) {
  const range = `${hunk.newStart}–${hunk.newStart + Math.max(0, hunk.newCount - 1)}`
  // Buttons themselves carry the only visual weight — no pill/background
  // around the toolbar so it blends into Monaco's overlay layer.
  const btn: React.CSSProperties = {
    display: 'inline-flex',
    alignItems: 'center',
    gap: '4px',
    background: 'transparent',
    border: 'none',
    color: 'rgb(var(--ink) / 0.85)',
    cursor: 'pointer',
    fontSize: '10.5px',
    padding: '3px 7px',
    borderRadius: '4px',
    fontFamily: 'inherit',
    pointerEvents: 'auto',
  }
  const handle = (e: React.MouseEvent, fn: () => void) => {
    // Stop Monaco from picking the click up as an editor selection /
    // mouseDown — content/overlay widgets can leak events otherwise.
    e.preventDefault()
    e.stopPropagation()
    fn()
  }
  return (
    <div
      onMouseEnter={onMouseEnter}
      style={{
        position: 'absolute',
        top: 6,
        right: 18, // clears Monaco's vertical scrollbar (8px) + a bit
        display: 'inline-flex',
        alignItems: 'center',
        gap: '2px',
        whiteSpace: 'nowrap',
        pointerEvents: 'auto',
      }}
    >
      <span style={{
        fontSize: 9.5,
        color: 'rgb(var(--ink) / 0.4)',
        fontFamily: 'ui-monospace, monospace',
        padding: '0 6px',
      }}>
        L{range}
      </span>
      <button
        style={btn}
        title="Stage chunk"
        onMouseEnter={(e) => (e.currentTarget.style.background = 'rgb(var(--ink) / 0.08)')}
        onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
        onMouseDown={(e) => e.stopPropagation()}
        onClick={(e) => handle(e, onStage)}
      >
        <Plus size={11} strokeWidth={1.7} />
        Stage
      </button>
      <button
        style={btn}
        title="Discard chunk"
        onMouseEnter={(e) => (e.currentTarget.style.background = 'rgb(var(--ink) / 0.08)')}
        onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
        onMouseDown={(e) => e.stopPropagation()}
        onClick={(e) => handle(e, onDiscard)}
      >
        <XIcon size={11} strokeWidth={1.7} />
        Discard
      </button>
      {canSendToAgent && (
        <button
          style={btn}
          title="Send chunk to agent as context"
          onMouseEnter={(e) => (e.currentTarget.style.background = 'rgb(var(--ink) / 0.08)')}
          onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
          onMouseDown={(e) => e.stopPropagation()}
          onClick={(e) => handle(e, onSend)}
        >
          <MessageSquarePlus size={11} strokeWidth={1.7} />
          Al agente
        </button>
      )}
    </div>
  )
}
