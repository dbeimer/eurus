// Glass theme, light or dark as the system. CSS variables live in src/index.css under :root.
import type { ThemeRegistrationRaw } from 'shiki'

// Monaco has no CSS variables: its base theme is picked when an editor mounts.
// ponytail: a system switch reaches open editors on their next mount.
export const monacoBase = () => (matchMedia("(prefers-color-scheme: light)").matches ? "vs" : "vs-dark")

// Code in Eurus' own colours: no colour (the design rule in index.css), only brightness. Keywords
// brightest, names and calls near the text, strings and numbers a step down, comments faint. No
// background: the block lies on the glass like every other surface.
const w = (alpha: number) => `rgb(var(--ink) / ${alpha})` // flips with the theme
export const SHIKI_THEME: ThemeRegistrationRaw = {
  name: 'eurus',
  type: 'dark',
  colors: { 'editor.background': '#00000000', 'editor.foreground': w(0.8) },
  settings: [
    { settings: { foreground: w(0.8), background: '#00000000' } },
    { scope: ['comment', 'punctuation.definition.comment'], settings: { foreground: w(0.32), fontStyle: 'italic' } },
    { scope: ['keyword', 'storage', 'storage.type', 'storage.modifier', 'keyword.control', 'keyword.operator.new', 'keyword.operator.expression'],
      settings: { foreground: w(0.97), fontStyle: 'bold' } },
    { scope: ['entity.name.function', 'support.function', 'meta.function-call', 'entity.name.type', 'entity.name.class', 'support.type', 'support.class', 'entity.name.tag'],
      settings: { foreground: w(0.92) } },
    { scope: ['string', 'string.quoted', 'string.template', 'markup.inline.raw'], settings: { foreground: w(0.6) } },
    { scope: ['constant', 'constant.numeric', 'constant.language', 'support.constant'], settings: { foreground: w(0.7) } },
    { scope: ['variable', 'variable.parameter', 'meta.definition.variable', 'entity.other.attribute-name'], settings: { foreground: w(0.82) } },
    { scope: ['punctuation', 'meta.brace', 'keyword.operator'], settings: { foreground: w(0.45), fontStyle: '' } },
    { scope: ['markup.heading', 'markup.bold'], settings: { foreground: w(0.97), fontStyle: 'bold' } },
    { scope: ['markup.italic'], settings: { fontStyle: 'italic' } },
    { scope: ['markup.inserted'], settings: { foreground: 'var(--color-code-add)' } }, // diff: the allowed exception
    { scope: ['markup.deleted'], settings: { foreground: 'var(--color-code-del)' } },
    { scope: ['invalid'], settings: { foreground: '#f87171cc' } },
  ],
}
