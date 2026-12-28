import React, { createContext, useContext, useEffect, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkMarkUnderline from '../lib/remarkMarkUnderline'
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
const SUPPORTED_EXTS = new Set([...IMAGE_EXTS, ...MODEL_EXTS, ...MD_EXTS, ...AUDIO_EXTS, ...VIDEO_EXTS, ...TEXT_EXTS])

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

// Folder of the file being shown, to resolve relative links and images (`otra.md`, `img/a.png`).
const BaseDir = createContext<string | undefined>(undefined)

function resolvePath(p: string, base?: string): string {
  if (!base || /^([a-z][a-z0-9+.-]*:|\/|~|#)/i.test(p)) return p
  const parts = `${base}/${p}`.split('/')
  const out: string[] = []
  for (const part of parts) {
    if (part === '..') out.pop()
    else if (part !== '.' && (part !== '' || out.length === 0)) out.push(part)
  }
  return out.join('/')
}

// GitHub-style heading anchors so `[ver](#mi-titulo)` jumps there.
// ponytail: no de-dup of repeated titles (GitHub adds -1, -2); add if notes repeat headings.
function slug(children: React.ReactNode): string {
  return extractText(children).toLowerCase().trim().replace(/[^\p{L}\p{N}\s-]/gu, '').replace(/\s+/g, '-')
}

function MdImage({ src, alt }: { src?: string; alt?: string }) {
  const base = useContext(BaseDir)
  const raw = typeof src === 'string' ? src : ''
  let path = raw
  try { path = decodeURIComponent(raw) } catch { /* keep raw */ }
  path = resolvePath(path, base)
  const remote = /^(https?:|data:)/.test(path)
  const [url, setUrl] = useState<string | null>(remote ? path : null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    if (remote) { setUrl(path); return }
    let live = true
    // Local files: the webview can't load file paths, the backend returns them as base64.
    window.eurus?.filesAttach([path]).then((r) => {
      const f = r?.[0] as { data?: string; mimeType?: string } | undefined
      if (!live) return
      if (f?.data) setUrl(`data:${f.mimeType || 'image/png'};base64,${f.data}`)
      else setFailed(true)
    }).catch(() => live && setFailed(true))
    return () => { live = false }
  }, [path, remote])
  if (failed || !path) {
    return <span style={{ color: 'var(--color-fg-muted)', fontStyle: 'italic' }}>[imagen no disponible{alt ? `: ${alt}` : ''}]</span>
  }
  if (!url) return null
  return (
    <img
      src={url}
      alt={alt ?? ''}
      title={alt || undefined}
      onError={() => setFailed(true)}
      onClick={remote ? undefined : () => openFilePath(path)}
      style={{ maxWidth: '100%', height: 'auto', borderRadius: '8px', margin: '4px 0', cursor: remote ? undefined : 'zoom-in', verticalAlign: 'middle' }}
    />
  )
}

function MdLink({ children, href, id }: { children?: React.ReactNode; href?: string; id?: string }) {
  const base = useContext(BaseDir)
  // In-document anchors (footnotes, headings): scroll there, never open a browser window.
  if (href?.startsWith('#')) {
    let target = href.slice(1)
    try { target = decodeURIComponent(target) } catch { /* keep */ }
    return (
      <a
        id={id}
        href={href}
        onClick={(e) => {
          e.preventDefault()
          const el = (e.currentTarget.closest('[data-md-root]') ?? document).querySelector(`[id="${CSS.escape(target)}"]`)
          el?.scrollIntoView({ behavior: 'smooth', block: 'center' })
        }}
        style={{ color: 'var(--color-accent)', textDecoration: 'underline', textUnderlineOffset: '2px', cursor: 'pointer' }}
      >
        {children}
      </a>
    )
  }
  // react-markdown URL-encodes href for HTTP safety; filesystem paths need raw spaces.
  const raw = href || extractText(children)
  let target = raw
  try { target = decodeURIComponent(raw) } catch { /* malformed, keep raw */ }
  target = resolvePath(target.split('#')[0], base)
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
}

const components: Components = {
  p: ({ children }) => (
    <p style={{ margin: '0 0 8px', lineHeight: 1.6, color: 'var(--color-fg)' }}>{children}</p>
  ),
  h1: ({ children, id }) => (
    <h1 id={id ?? slug(children)} style={{ margin: '16px 0 8px', fontSize: '18px', fontWeight: 700, color: 'var(--color-fg)', lineHeight: 1.3 }}>{children}</h1>
  ),
  h2: ({ children, id }) => (
    <h2 id={id ?? slug(children)} style={{ margin: '14px 0 6px', fontSize: '16px', fontWeight: 700, color: 'var(--color-fg)', lineHeight: 1.3 }}>{children}</h2>
  ),
  h3: ({ children, id }) => (
    <h3 id={id ?? slug(children)} style={{ margin: '12px 0 4px', fontSize: '14px', fontWeight: 600, color: 'var(--color-fg)', lineHeight: 1.3 }}>{children}</h3>
  ),
  h4: ({ children, id }) => (
    <h4 id={id ?? slug(children)} style={{ margin: '10px 0 4px', fontSize: '13px', fontWeight: 600, color: 'var(--color-fg)', lineHeight: 1.3 }}>{children}</h4>
  ),
  ul: ({ children }) => (
    <ul style={{ margin: '4px 0 8px', paddingLeft: '20px', listStyleType: 'disc' }}>{children}</ul>
  ),
  ol: ({ children }) => (
    <ol style={{ margin: '4px 0 8px', paddingLeft: '20px', listStyleType: 'decimal' }}>{children}</ol>
  ),
  li: ({ children, id }) => (
    <li id={id} style={{ margin: '2px 0', lineHeight: 1.6, color: 'var(--color-fg)' }}>{children}</li>
  ),
  blockquote: ({ children }) => (
    <blockquote
      style={{
        margin: '8px 0',
        paddingLeft: '12px',
        borderLeft: '2px solid var(--color-edge)',
        color: 'var(--color-fg-secondary)',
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
          background: 'var(--color-surface-dim)',
          border: '1px solid var(--color-edge-soft)',
          borderRadius: '10px',
          overflow: 'auto',
          scrollbarWidth: 'thin',
          fontSize: '12px',
          lineHeight: 1.5,
          color: 'var(--color-fg)',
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
            background: 'var(--color-accent-bg)',
            padding: '1px 5px',
            borderRadius: '5px',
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
          background: 'var(--color-accent-bg)',
          padding: '1px 5px',
          borderRadius: '5px',
          color: 'var(--color-fg)',
        }}
      >
        {children}
      </code>
    )
  },
  a: ({ children, href, id }) => <MdLink href={href} id={id}>{children}</MdLink>,
  img: ({ src, alt }) => <MdImage src={typeof src === 'string' ? src : undefined} alt={alt} />,
  strong: ({ children }) => (
    <strong style={{ fontWeight: 600, color: 'var(--color-fg)' }}>{children}</strong>
  ),
  em: ({ children }) => (
    <em style={{ fontStyle: 'italic' }}>{children}</em>
  ),
  u: ({ children }) => (
    <u style={{ textDecoration: 'underline', textDecorationColor: 'var(--color-underline)', textUnderlineOffset: '3px' }}>{children}</u>
  ),
  mark: ({ children }) => (
    <mark style={{ background: 'var(--color-highlight)', color: 'var(--color-highlight-fg)', padding: '0 3px', boxDecorationBreak: 'clone', WebkitBoxDecorationBreak: 'clone' }}>{children}</mark>
  ),
  hr: () => (
    <hr style={{ border: 'none', borderTop: '1px solid transparent', borderImage: 'var(--eu-line)', margin: '12px 0' }} />
  ),
  table: ({ children }) => (
    <div style={{ overflowX: 'auto', margin: '8px 0' }}>
      <table style={{ borderCollapse: 'collapse', width: '100%', fontSize: '12px' }}>{children}</table>
    </div>
  ),
  th: ({ children, style }) => (
    <th
      style={{
        textAlign: style?.textAlign ?? 'left',
        padding: '6px 10px',
        borderBottom: '1px solid var(--color-edge)',
        fontWeight: 600,
        color: 'var(--color-fg)',
        fontSize: '11px',
      }}
    >
      {children}
    </th>
  ),
  td: ({ children, style }) => (
    <td
      style={{
        textAlign: style?.textAlign,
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
  /** Path of the file shown, so relative links and images resolve next to it. */
  path?: string
}

const rehypeOptions = { footnoteLabel: 'Notas', footnoteBackLabel: 'Volver al texto' }

export default function MarkdownRenderer({ content, path }: MarkdownRendererProps) {
  const base = path?.includes('/') ? path.slice(0, path.lastIndexOf('/')) : undefined
  return (
    <BaseDir.Provider value={base}>
      <div data-md-root style={{ fontSize: '13px', lineHeight: 1.6, wordBreak: 'break-word' }}>
        <ReactMarkdown remarkPlugins={[remarkGfm, remarkMarkUnderline]} remarkRehypeOptions={rehypeOptions} components={components}>
          {content}
        </ReactMarkdown>
      </div>
    </BaseDir.Provider>
  )
}
