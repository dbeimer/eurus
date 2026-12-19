import JsonView from '@uiw/react-json-view'

const themeFromPreset: Record<string, string> = {
  '--w-rjv-font-family': 'ui-monospace, "SF Mono", Monaco, "Cascadia Code", Menlo, monospace',
  '--w-rjv-background-color': 'transparent',
  '--w-rjv-color': 'var(--color-fg)',
  '--w-rjv-key-string': 'var(--color-accent)',
  '--w-rjv-info-color': 'var(--color-fg-muted)',
  '--w-rjv-type-string-color': 'var(--color-green)',
  '--w-rjv-type-int-color': 'var(--color-orange)',
  '--w-rjv-type-float-color': 'var(--color-orange)',
  '--w-rjv-type-bigint-color': 'var(--color-orange)',
  '--w-rjv-type-boolean-color': 'var(--color-danger-text)',
  '--w-rjv-type-date-color': 'var(--color-accent)',
  '--w-rjv-type-url-color': 'var(--color-url)',
  '--w-rjv-type-null-color': 'var(--color-fg-dim)',
  '--w-rjv-type-undefined-color': 'var(--color-fg-dim)',
  '--w-rjv-type-nan-color': 'var(--color-fg-dim)',
  '--w-rjv-arrow-color': 'var(--color-fg-ghost)',
  '--w-rjv-copied-color': 'var(--color-green)',
  '--w-rjv-curlybraces-color': 'var(--color-fg-faint)',
  '--w-rjv-brackets-color': 'var(--color-fg-faint)',
  '--w-rjv-ellipsis-color': 'var(--color-fg-muted)',
  '--w-rjv-quotes-color': 'var(--color-fg-faint)',
  '--w-rjv-quotes-string-color': 'var(--color-fg-faint)',
  '--w-rjv-colon-color': 'var(--color-fg-ghost)',
  '--w-rjv-line-color': 'var(--color-edge-faint)',
}

export default function JsonTree({ data }: { data: unknown }) {
  return (
    <JsonView
      value={data as object}
      style={{ ...themeFromPreset, fontSize: '11px', lineHeight: '1.65' }}
      collapsed={2}
      displayDataTypes={false}
      enableClipboard={false}
      shortenTextAfterLength={80}
    />
  )
}
