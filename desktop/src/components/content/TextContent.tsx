import { useState, useRef, useCallback, useEffect } from 'react'
import { monacoBase } from '../../constants/themes'
import { createPortal } from 'react-dom'
import { Eye, Code } from 'lucide-react'
import Editor, { OnMount } from '@monaco-editor/react'
import type { editor } from 'monaco-editor'
import MarkdownRenderer from '../MarkdownRenderer'
import type { EditorContextState } from '../../types/content'

const EXT_TO_LANG: Record<string, string> = {
  ts: 'typescript', tsx: 'typescript', js: 'javascript', jsx: 'javascript',
  py: 'python', rb: 'ruby', rs: 'rust', go: 'go',
  java: 'java', kt: 'kotlin', swift: 'swift',
  c: 'c', cpp: 'cpp', h: 'c', hpp: 'cpp',
  cs: 'csharp', php: 'php', sh: 'shell', zsh: 'shell', bash: 'shell',
  yml: 'yaml', yaml: 'yaml', json: 'json', toml: 'ini',
  xml: 'xml', html: 'html', css: 'css', scss: 'scss',
  sql: 'sql', md: 'markdown', markdown: 'markdown', mdx: 'markdown', dockerfile: 'dockerfile',
  graphql: 'graphql', prisma: 'plaintext',
}

function detectLang(path?: string): string {
  if (!path) return 'plaintext'
  const name = path.split('/').pop()?.toLowerCase() || ''
  if (name === 'dockerfile') return 'dockerfile'
  const ext = name.split('.').pop() || ''
  return EXT_TO_LANG[ext] || 'plaintext'
}

interface TextContentProps {
  content: string
  path?: string
  isMarkdown?: boolean
  onChange?: (value: string) => void
  onEditorStateChange?: (state: EditorContextState | null) => void
  /** Window footer (path row) to draw the Vim/Preview controls into; without it they get their own bar. */
  footer?: HTMLElement | null
}

export default function TextContent({ content, path, isMarkdown, onChange, onEditorStateChange, footer }: TextContentProps) {
  const lang = detectLang(path)
  const canPreview = isMarkdown || lang === 'markdown'
  // Markdown opens in reading mode; the toggle switches to the editor.
  const [preview, setPreview] = useState(canPreview)
  const [vim, setVim] = useState(false)
  const editorRef = useRef<editor.IStandaloneCodeEditor | null>(null)
  const vimRef = useRef<{ dispose: () => void } | null>(null)
  const statusRef = useRef<HTMLDivElement>(null)
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const onEditorStateChangeRef = useRef(onEditorStateChange)
  onEditorStateChangeRef.current = onEditorStateChange

  // Read current editor state and emit it
  const emitCurrentState = useCallback(() => {
    const ed = editorRef.current
    if (!ed) return
    const model = ed.getModel()
    if (!model) return
    const sel = ed.getSelection()
    if (!sel) return
    const selectedText = model.getValueInRange(sel)
    onEditorStateChangeRef.current?.({
      cursorLine: sel.positionLineNumber,
      cursorColumn: sel.positionColumn,
      selectionStartLine: sel.startLineNumber,
      selectionEndLine: sel.endLineNumber,
      selectedText: selectedText.length > 0 ? selectedText.slice(0, 2000) : null,
      lineCount: model.getLineCount(),
    })
  }, [])

  const handleMount: OnMount = useCallback((ed) => {
    editorRef.current = ed

    // Emit state immediately on mount
    setTimeout(emitCurrentState, 0)

    ed.onDidChangeCursorSelection(() => {
      if (debounceRef.current) clearTimeout(debounceRef.current)
      debounceRef.current = setTimeout(emitCurrentState, 150)
    })
  }, [emitCurrentState])

  const handleChange = useCallback((value: string | undefined) => {
    if (value != null && onChange) onChange(value)
  }, [onChange])

  // Re-emit state when window gains focus
  useEffect(() => {
    const onFocus = () => { if (!preview) emitCurrentState() }
    window.addEventListener('focus', onFocus)
    return () => window.removeEventListener('focus', onFocus)
  }, [preview, emitCurrentState])

  // Notify null when in preview mode
  useEffect(() => {
    if (preview) onEditorStateChange?.(null)
  }, [preview, onEditorStateChange])

  // Clean up debounce timer
  useEffect(() => {
    return () => { if (debounceRef.current) clearTimeout(debounceRef.current) }
  }, [])

  // Vim mode toggle
  useEffect(() => {
    if (!editorRef.current) return
    if (vim) {
      import('monaco-vim').then(({ initVimMode }) => {
        if (editorRef.current && statusRef.current) {
          vimRef.current = initVimMode(editorRef.current, statusRef.current)
        }
      })
    } else {
      vimRef.current?.dispose()
      vimRef.current = null
    }
    return () => {
      vimRef.current?.dispose()
      vimRef.current = null
    }
  }, [vim])

  return (
    <div data-bare style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
      <div style={{ flex: 1, minHeight: 0 }}>
        {preview ? (
          <div data-reading style={{ padding: '12px 16px', height: '100%', overflow: 'auto' }}>
            <MarkdownRenderer content={content} path={path} />
          </div>
        ) : (
          <Editor
            value={content}
            language={lang}
            theme="cr-transparent"
            beforeMount={(monaco) => monaco.editor.defineTheme('cr-transparent', { base: monacoBase(), inherit: true, rules: [], colors: { 'editor.background': '#00000000' } })}
            onChange={handleChange}
            onMount={handleMount}
            options={{
              minimap: { enabled: false },
              fontSize: 12,
              lineHeight: 1.5,
              fontFamily: 'ui-monospace, "SF Mono", Monaco, "Cascadia Code", Menlo, monospace',
              scrollBeyondLastLine: false,
              renderLineHighlight: 'line',
              padding: { top: 8, bottom: 8 },
              overviewRulerLanes: 0,
              hideCursorInOverviewRuler: true,
              scrollbar: { verticalScrollbarSize: 6, horizontalScrollbarSize: 6 },
              wordWrap: 'on',
              automaticLayout: true,
            }}
          />
        )}
      </div>
      {(() => {
      const bar = (
      <div style={footer ? { display: 'flex', alignItems: 'center', gap: '8px', flexShrink: 0 } : {
        display: 'flex', alignItems: 'center', gap: '8px',
        padding: '3px 12px',
        fontSize: '10px',
        color: 'var(--color-fg-muted)',
        borderTop: '1px solid var(--color-edge-faint)',
        flexShrink: 0,
      }}>
        <div ref={statusRef} style={{ flex: footer ? undefined : 1, fontFamily: 'ui-monospace, monospace', fontSize: '10px' }} />

        <button
          onClick={() => setVim((v) => !v)}
          title={vim ? 'Desactivar Vim' : 'Activar Vim'}
          style={{
            background: vim ? 'var(--color-accent-bg)' : 'transparent',
            border: vim ? '1px solid var(--color-accent-border)' : '1px solid transparent',
            color: vim ? 'var(--color-accent)' : 'var(--color-fg-ghost)',
            cursor: 'pointer',
            padding: '1px 6px', borderRadius: '3px',
            fontSize: '10px', fontFamily: 'ui-monospace, monospace',
            fontWeight: 600,
          }}
        >
          VIM
        </button>

        {canPreview && (
          <button
            onClick={() => setPreview((p) => !p)}
            title={preview ? 'Ver código' : 'Vista previa'}
            style={{
              display: 'flex', alignItems: 'center', gap: '3px',
              background: 'transparent', border: 'none',
              color: 'var(--color-fg-muted)', cursor: 'pointer',
              padding: '1px 4px', borderRadius: '3px',
              fontSize: '10px', fontFamily: 'inherit',
            }}
          >
            {preview
              ? <><Code size={10} strokeWidth={1.5} /> Código</>
              : <><Eye size={10} strokeWidth={1.5} /> Preview</>
            }
          </button>
        )}
      </div>
      )
      return footer ? createPortal(bar, footer) : bar
      })()}
    </div>
  )
}
