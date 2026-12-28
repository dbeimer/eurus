import { useMemo } from 'react'
import { monacoBase } from '../constants/themes'
import { DiffEditor } from '@monaco-editor/react'
import type { editor as monacoEditor } from 'monaco-editor'
import { Check, X, FilePlus, FileEdit } from 'lucide-react'
import type { AgentEditRequest } from '../types/api'

// Matches Warp's CodeDiffView card: header (path + Accept/Reject),
// per-file body (Monaco DiffEditor inline). For now, single-file only —
// multiple pending edits queue and render one at a time.

interface Props {
  request: AgentEditRequest
  pending: number
  onAccept: () => void
  onReject: () => void
}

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
    case 'sql': return 'sql'
    case 'xml': return 'xml'
    default: return 'plaintext'
  }
}

export default function AgentEditCard({ request, pending, onAccept, onReject }: Props) {
  const language = useMemo(() => languageFromPath(request.path), [request.path])
  const filename = request.path.split('/').pop() ?? request.path
  const dir = request.path.slice(0, request.path.length - filename.length).replace(/\/$/, '')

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

  return (
    <div style={{
      display: 'flex',
      flexDirection: 'column',
      borderTop: '1px solid transparent', borderImage: 'var(--eu-line)',
      background: 'var(--eu-glass), var(--color-surface)',
      width: '100%',
      maxHeight: '50vh',
    }}>
      {/* Header */}
      <div style={{
        display: 'flex',
        alignItems: 'center',
        gap: '8px',
        padding: '6px 10px',
        borderBottom: '1px solid transparent', borderImage: 'var(--eu-line)',
        flexShrink: 0,
        fontSize: '12px',
      }}>
        {request.isNew ? (
          <FilePlus size={13} strokeWidth={1.5} style={{ color: 'var(--color-diff-add)' }} />
        ) : (
          <FileEdit size={13} strokeWidth={1.5} style={{ color: '#d29922' }} />
        )}
        <div style={{ display: 'flex', flexDirection: 'column', minWidth: 0, flex: 1 }}>
          <span style={{ fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {filename}
          </span>
          {dir && (
            <span style={{ fontSize: '10px', color: 'var(--color-fg-faint)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {dir}
            </span>
          )}
        </div>
        {pending > 1 && (
          <span style={{ fontSize: '10px', color: 'var(--color-fg-muted)', whiteSpace: 'nowrap' }}>
            {pending - 1} en cola
          </span>
        )}
        <button
          onClick={onReject}
          title="Rechazar (Esc)"
          style={{
            display: 'flex', alignItems: 'center', gap: '4px',
            background: 'transparent',
            border: '1px solid var(--color-edge-soft)',
            color: 'var(--color-fg-muted)',
            padding: '3px 8px',
            borderRadius: '5px',
            cursor: 'pointer',
            fontSize: '11px',
          }}
        >
          <X size={12} strokeWidth={1.5} />
          Rechazar
        </button>
        <button
          onClick={onAccept}
          title="Aceptar (Enter)"
          style={{
            display: 'flex', alignItems: 'center', gap: '4px',
            background: 'var(--color-accent)',
            border: '1px solid var(--color-accent)',
            color: 'rgb(var(--paper))',
            padding: '3px 10px',
            borderRadius: '5px',
            cursor: 'pointer',
            fontSize: '11px',
            fontWeight: 500,
          }}
        >
          <Check size={12} strokeWidth={2} />
          Aceptar
        </button>
      </div>

      {/* Diff body */}
      <div style={{ flex: 1, minHeight: '180px', position: 'relative' }}>
        <DiffEditor
          original={request.oldText}
          modified={request.newText}
          language={language}
          theme="cr-transparent"
          options={options}
          keepCurrentOriginalModel={false}
          keepCurrentModifiedModel={false}
          beforeMount={(monaco) => {
            monaco.editor.defineTheme('cr-transparent', {
              base: monacoBase(),
              inherit: true,
              rules: [],
              colors: { 'editor.background': '#00000000' },
            })
          }}
          onMount={(editor) => {
            editor.getOriginalEditor().updateOptions({ lineNumbers: 'off' })
          }}
        />
      </div>
    </div>
  )
}
