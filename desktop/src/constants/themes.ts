// Glass theme — the only theme. Native window vibrancy + translucent dark surfaces.
// CSS variables live in src/index.css under :root; this file is intentionally tiny.
import type { ThemeRegistrationRaw } from 'shiki'

export const IS_DARK = true

// Code in Eurus' own colours: no colour (the design rule in index.css), only brightness. Keywords
// brightest, names and calls near the text, strings and numbers a step down, comments faint. No
// background: the block lies on the glass like every other surface.
const w = (alpha: number) => `#ffffff${Math.round(alpha * 255).toString(16).padStart(2, '0')}`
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
    { scope: ['markup.inserted'], settings: { foreground: '#7ee2a8' } }, // diff: the allowed exception
    { scope: ['markup.deleted'], settings: { foreground: '#f87171' } },
    { scope: ['invalid'], settings: { foreground: '#f87171cc' } },
  ],
}
