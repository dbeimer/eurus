import { ClipboardList, Link, FolderOpen, Code, Palette, Image, type LucideProps } from 'lucide-react'
import React from 'react'

export const TYPE_ICONS: Record<string, React.FC<LucideProps>> = {
  text: ClipboardList,
  url: Link,
  path: FolderOpen,
  code: Code,
  color: Palette,
  image: Image,
}

export const TYPE_ACCENTS: Record<string, string> = {
  text: 'var(--color-clip-text)', url: 'var(--color-clip-url)',
  path: 'var(--color-clip-path)', code: 'var(--color-clip-code)',
  color: 'var(--color-clip-color)', image: 'var(--color-clip-image)',
}

export const TYPE_LABELS: Record<string, string> = {
  text: 'Texto', url: 'URL', path: 'Ruta', code: 'Codigo', color: 'Color', image: 'Imagen',
}

export function truncate(text: string, max: number) {
  return text.length > max ? text.slice(0, max) + '...' : text
}
