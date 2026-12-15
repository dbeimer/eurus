import { Handle, Position } from '@xyflow/react'
import type { ReactNode } from 'react'
import type { GraphAnnotations, NodeKind } from '../../../types/configGraph'
import { summarizeData } from '../utils/summarize'

// Shared chrome for every node component: handles, glassmorphic shell,
// hover-tooltip, hidden-state opacity, footer label.
//
// Each kind-specific component only provides the body content + a small
// configuration object describing its palette and footer text.

export interface NodeShellPalette {
  /** Glass background, e.g. 'rgba(20,15,30,0.65)'. */
  bg: string
  /** Border base color (will be used at idle), e.g. 'rgba(255,150,220'. */
  borderRgb: string
  /** Idle border alpha. */
  borderAlpha: number
  /** Selected border alpha. */
  selectedBorderAlpha: number
  /** 'solid' or 'dashed'. Static-derived nodes use dashed by convention. */
  borderStyle?: 'solid' | 'dashed'
  /** Boxshadow palette (color around the node). */
  shadow?: string
  /** Idle blur strength. Default 20. */
  blur?: number
}

export interface NodeShellProps {
  kind: NodeKind
  data: { annotations?: GraphAnnotations } & Record<string, unknown>
  selected?: boolean
  /** Override the auto-generated tooltip text. */
  title?: string
  width?: number
  padding?: string
  borderRadius?: number
  palette: NodeShellPalette
  /** Footer label, rendered as small uppercase text. */
  footer?: string
  children?: ReactNode
}

export function NodeShell({
  kind,
  data,
  selected,
  title,
  width = 200,
  padding = '10px 12px',
  borderRadius = 10,
  palette,
  footer,
  children,
}: NodeShellProps) {
  const idleAlpha = palette.borderAlpha
  const selAlpha = palette.selectedBorderAlpha
  const borderStyleStr = palette.borderStyle === 'dashed' ? 'dashed' : 'solid'
  const borderColor = `${palette.borderRgb},${selected ? selAlpha : idleAlpha})`
  const shadow =
    palette.shadow ??
    (selected
      ? `0 0 0 2px ${palette.borderRgb},0.14), 0 8px 22px rgba(0,0,0,0.45)`
      : '0 4px 14px rgba(0,0,0,0.35)')
  const blur = palette.blur ?? 20

  return (
    <div
      title={title ?? summarizeData(kind, data)}
      style={{
        width,
        padding,
        borderRadius,
        background: `var(--eu-glass), ${palette.bg}`,
        backdropFilter: `blur(${blur}px) saturate(140%)`,
        WebkitBackdropFilter: `blur(${blur}px) saturate(140%)`,
        border: `1px ${borderStyleStr} ${borderColor}`,
        boxShadow: shadow,
        display: 'flex',
        flexDirection: 'column',
        gap: 6,
        opacity: data.annotations?.hidden ? 0.4 : 1,
        transition: 'box-shadow 180ms ease, border-color 180ms ease',
      }}
    >
      <Handle type="target" position={Position.Left} />
      <Handle type="source" position={Position.Right} />
      {children}
      {footer && (
        <div
          style={{
            fontSize: 8,
            color: `${palette.borderRgb},0.55)`,
            letterSpacing: '0.08em',
            textTransform: 'uppercase',
            fontWeight: 600,
          }}
        >
          {footer}
        </div>
      )}
    </div>
  )
}
