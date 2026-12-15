import React from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import type { Components } from 'react-markdown'
import CodeBlock from './CodeBlock'
import Collapsible from './Collapsible'
import MermaidDiagram from './MermaidDiagram'

function extractText(node: React.ReactNode): string {
  if (typeof node === 'string') return node
  if (typeof node === 'number') return String(node)
  if (!node) return ''
  if (Array.isArray(node)) return node.map(extractText).join('')
  if (typeof node === 'object' && 'props' in node) {
    const el = node as React.ReactElement<{ children?: React.ReactNode }>
    return extractText(el.props.children)
  }
  return ''
}

const IMAGE_EXTS = ['png', 'jpg', 'jpeg', 'gif', 'webp', 'svg', 'bmp', 'ico']
const MODEL_EXTS = ['glb', 'gltf', 'obj', 'fbx']
const MD_EXTS = ['md', 'mdx']
const AUDIO_EXTS = ['mp3', 'wav', 'm4a', 'aac', 'ogg', 'oga', 'opus', 'flac', 'aif', 'aiff']
const VIDEO_EXTS = ['mp4', 'm4v', 'mov', 'webm', 'ogv']
// Code / text files openable in Monaco. Whitelist intentional — only files
// the assistant can actually visualize. Folders and unknown binaries are NOT
// clickable.
const TEXT_EXTS = [
  'txt', 'json', 'jsonc', 'json5', 'yaml', 'yml', 'toml', 'xml', 'csv', 'log', 'env',
  'js', 'jsx', 'ts', 'tsx', 'mjs', 'cjs',
  'py', 'rb', 'go', 'rs', 'c', 'cpp', 'cc', 'h', 'hpp', 'java', 'kt', 'swift',
  'php', 'sh', 'bash', 'zsh', 'fish', 'ps1',
  'html', 'htm', 'css', 'scss', 'sass', 'less',
  'sql', 'graphql', 'gql', 'proto',
  'lock', 'gitignore', 'dockerfile', 'editorconfig', 'prettierrc', 'eslintrc',
  'ini', 'cfg', 'conf', 'tf', 'hcl',
  'vue', 'svelte', 'astro',
]
const SUPPORTED_EXTS = new Set([...IMAGE_EXTS, ...MODEL_EXTS, ...MD_EXTS, ...AUDIO_EXTS, ...VIDEO_EXTS, 'pdf', ...TEXT_EXTS])

function getFileExt(p: string): string {
  const dot = p.lastIndexOf('.')
  return dot > 0 ? p.slice(dot + 1).toLowerCase() : ''
}

function isFilePath(s: string): boolean {
  if (!s) return false
  const trimmed = s.trim()
  // Reject obvious folders
  if (trimmed.endsWith('/') || trimmed.endsWith('\\')) return false
  // No whitespace inside paths
  if (/\s/.test(trimmed)) return false
  // Must look like a path: absolute / home / relative-prefixed / Windows / contains a slash
  const looksLikePath =
    /^(\/|~\/|\.\/|\.\.\/)/.test(trimmed) ||
    /^[a-zA-Z]:\\/.test(trimmed) ||
    trimmed.includes('/')
  if (!looksLikePath) return false
  // Must have a recognized extension we can handle
  const ext = getFileExt(trimmed)
  if (!ext) return false
  return SUPPORTED_EXTS.has(ext)
}

function contentTypeForPath(p: string): string {
  const ext = getFileExt(p)
  if (IMAGE_EXTS.includes(ext)) return 'image'
  if (MODEL_EXTS.includes(ext)) return '3d'
  if (MD_EXTS.includes(ext)) return 'markdown'
  if (AUDIO_EXTS.includes(ext)) return 'audio'
  if (VIDEO_EXTS.includes(ext)) return 'video'
  if (ext === 'pdf') return 'pdf'
  return 'text'
}

function openFilePath(filePath: string) {
  const type = contentTypeForPath(filePath)
  const title = filePath.split('/').pop() || filePath
  window.eurus?.contentShow({
    type: type as any,
    title,
    path: filePath,
    source: { sourceType: 'panel', sourceId: 'markdown-link' },
  })
}

const components: Components = {
  p: ({ children }) => (
    <p style={{ margin: '0 0 8px', lineHeight: 1.6, color: 'var(--color-fg)' }}>{children}</p>
  ),
  h1: ({ children }) => (
    <h1 style={{ margin: '16px 0 8px', fontSize: '18px', fontWeight: 700, color: 'var(--color-fg)', lineHeight: 1.3 }}>{children}</h1>
  ),
  h2: ({ children }) => (
    <h2 style={{ margin: '14px 0 6px', fontSize: '16px', fontWeight: 700, color: 'var(--color-fg)', lineHeight: 1.3 }}>{children}</h2>
  ),
  h3: ({ children }) => (
    <h3 style={{ margin: '12px 0 4px', fontSize: '14px', fontWeight: 600, color: 'var(--color-fg)', lineHeight: 1.3 }}>{children}</h3>
  ),
  h4: ({ children }) => (
    <h4 style={{ margin: '10px 0 4px', fontSize: '13px', fontWeight: 600, color: 'var(--color-fg)', lineHeight: 1.3 }}>{children}</h4>
  ),
  ul: ({ children }) => (
    <ul style={{ margin: '4px 0 8px', paddingLeft: '20px', listStyleType: 'disc' }}>{children}</ul>
  ),
  ol: ({ children }) => (
    <ol style={{ margin: '4px 0 8px', paddingLeft: '20px', listStyleType: 'decimal' }}>{children}</ol>
  ),
  li: ({ children }) => (
    <li style={{ margin: '2px 0', lineHeight: 1.6, color: 'var(--color-fg)' }}>{children}</li>
  ),
  blockquote: ({ children }) => (
    <blockquote
      style={{
        margin: '8px 0',
        paddingLeft: '12px',
        borderLeft: '3px solid var(--color-accent)',
        color: 'var(--color-fg-secondary)',
        fontStyle: 'italic',
      }}
    >
      {children}
    </blockquote>
  ),
  pre: ({ children }) => {
    // Extract lang and code text from the <code> child
    const child = React.Children.toArray(children)[0]
    if (React.isValidElement(child) && child.props) {
      const className = (child.props as { className?: string }).className ?? ''
      const lang = className.replace('language-', '') || 'text'
      const code = extractText((child.props as { children?: React.ReactNode }).children).replace(/\n$/, '')
      if (lang === 'mermaid') return <MermaidDiagram code={code} />
      return <Collapsible text={code}>{(t) => <CodeBlock code={t} lang={lang} />}</Collapsible>
    }
    // Fallback for non-code pre blocks
    return (
      <pre
        style={{
          margin: '8px 0',
          padding: '12px 14px',
          background: '#0d1117',
          border: '1px solid var(--color-edge-soft)',
          borderRadius: '8px',
          overflow: 'auto',
          scrollbarWidth: 'thin',
          fontSize: '12px',
          lineHeight: 1.5,
          color: '#e6edf3',
        }}
      >
        {children}
      </pre>
    )
  },
  code: ({ children, className }) => {
    // Inline code only — block code is handled by `pre` above
    if (className?.startsWith('language-')) {
      return <code>{children}</code>
    }
    const text = extractText(children)
    if (isFilePath(text)) {
      return (
        <code
          onClick={() => openFilePath(text)}
          style={{
            fontFamily: 'ui-monospace, "SF Mono", Monaco, "Cascadia Code", Menlo, monospace',
            fontSize: '0.9em',
            background: 'rgba(255,255,255,0.08)',
            padding: '2px 6px',
            borderRadius: '4px',
            color: 'var(--color-accent)',
            cursor: 'pointer',
            textDecoration: 'underline',
            textUnderlineOffset: '2px',
          }}
        >
          {children}
        </code>
      )
    }
    return (
      <code
        style={{
          fontFamily: 'ui-monospace, "SF Mono", Monaco, "Cascadia Code", Menlo, monospace',
          fontSize: '0.9em',
          background: 'rgba(255,255,255,0.08)',
          padding: '2px 6px',
          borderRadius: '4px',
          color: '#e2e8f0',
        }}
      >
        {children}
      </code>
    )
  },
  a: ({ children, href }) => {
    // react-markdown URL-encodes href for HTTP safety; filesystem paths need raw spaces.
    const raw = href || extractText(children)
    let target = raw
    try { target = decodeURIComponent(raw) } catch { /* malformed, keep raw */ }
    if (isFilePath(target)) {
      return (
        <a
          onClick={(e) => { e.preventDefault(); openFilePath(target) }}
          style={{ color: 'var(--color-accent)', textDecoration: 'underline', textUnderlineOffset: '2px', cursor: 'pointer' }}
        >
          {children}
        </a>
      )
    }
    return (
      <a
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        style={{ color: 'var(--color-accent)', textDecoration: 'underline', textUnderlineOffset: '2px' }}
      >
        {children}
      </a>
    )
  },
  strong: ({ children }) => (
    <strong style={{ fontWeight: 600, color: 'var(--color-fg)' }}>{children}</strong>
  ),
  em: ({ children }) => (
    <em style={{ fontStyle: 'italic' }}>{children}</em>
  ),
  hr: () => (
    <hr style={{ border: 'none', borderTop: '1px solid var(--color-edge-soft)', margin: '12px 0' }} />
  ),
  table: ({ children }) => (
    <div style={{ overflowX: 'auto', margin: '8px 0' }}>
      <table style={{ borderCollapse: 'collapse', width: '100%', fontSize: '12px' }}>{children}</table>
    </div>
  ),
  th: ({ children }) => (
    <th
      style={{
        textAlign: 'left',
        padding: '6px 10px',
        borderBottom: '2px solid var(--color-edge-secondary)',
        fontWeight: 600,
        color: 'var(--color-fg)',
        fontSize: '11px',
      }}
    >
      {children}
    </th>
  ),
  td: ({ children }) => (
    <td
      style={{
        padding: '5px 10px',
        borderBottom: '1px solid var(--color-edge-faint)',
        color: 'var(--color-fg-2)',
        fontSize: '12px',
      }}
    >
      {children}
    </td>
  ),
}

interface MarkdownRendererProps {
  content: string
}

export default function MarkdownRenderer({ content }: MarkdownRendererProps) {
  return (
    <div style={{ fontSize: '13px', lineHeight: 1.6, wordBreak: 'break-word' }}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {content}
      </ReactMarkdown>
    </div>
  )
}
