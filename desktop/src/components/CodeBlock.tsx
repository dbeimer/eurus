import { useState, useEffect, useCallback } from 'react'
import { codeToHtml } from 'shiki'
import { Copy, Check } from 'lucide-react'
import { SHIKI_THEME } from '../constants/themes'

interface CodeBlockProps {
  code: string
  lang: string
  bare?: boolean
}

export default function CodeBlock({ code, lang, bare }: CodeBlockProps) {
  const [html, setHtml] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    let cancelled = false
    codeToHtml(code, { lang: lang || 'text', theme: SHIKI_THEME })
      .then((result) => {
        if (!cancelled) setHtml(result)
      })
      .catch(() => {
        if (!cancelled) {
          codeToHtml(code, { lang: 'text', theme: SHIKI_THEME })
            .then((r) => { if (!cancelled) setHtml(r) })
            .catch(() => { if (!cancelled) setHtml(null) })
        }
      })
    return () => { cancelled = true }
  }, [code, lang])

  const handleCopy = useCallback(() => {
    navigator.clipboard.writeText(code).then(() => {
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    })
  }, [code])

  const header = !bare ? (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        padding: '4px 10px',
        background: 'var(--color-surface-alt)',
        borderBottom: '1px solid var(--color-edge-soft)',
        fontSize: '11px',
        color: 'var(--color-fg-muted)',
      }}
    >
      <span>{lang && lang !== 'text' ? lang : ''}</span>
      <button
        onClick={handleCopy}
        title="Copiar código"
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: '4px',
          background: 'transparent',
          border: 'none',
          color: copied ? 'var(--color-green)' : 'var(--color-fg-muted)',
          cursor: 'pointer',
          padding: '2px 4px',
          borderRadius: '4px',
          fontFamily: 'inherit',
          fontSize: '10px',
          transition: 'color 0.15s',
        }}
      >
        {copied ? <Check size={12} strokeWidth={1.5} /> : <Copy size={12} strokeWidth={1.5} />}
        {copied ? 'Copiado' : 'Copiar'}
      </button>
    </div>
  ) : null

  const wrapStyle = bare
    ? {}
    : { margin: '8px 0', borderRadius: '8px', overflow: 'hidden' as const, border: '1px solid var(--color-edge-soft)' }

  const preStyle = {
    margin: 0,
    padding: '12px 14px',
    overflow: 'auto' as const,
    scrollbarWidth: 'thin' as const,
    fontSize: '12px',
    lineHeight: 1.5,
    color: 'var(--color-fg)',
    fontFamily: 'ui-monospace, "SF Mono", Monaco, "Cascadia Code", Menlo, monospace',
  }

  if (!html) {
    return (
      <div style={{ ...wrapStyle, background: bare ? undefined : 'var(--color-surface-dim)' }}>
        {header}
        <pre style={preStyle}>
          <code>{code}</code>
        </pre>
      </div>
    )
  }

  return (
    <div className="shiki-block" style={wrapStyle}>
      {header}
      <div dangerouslySetInnerHTML={{ __html: html }} />
    </div>
  )
}
