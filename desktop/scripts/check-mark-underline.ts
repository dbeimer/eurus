// Check for remarkMarkUnderline (src/lib/remarkMarkUnderline.ts). Run: node scripts/check-mark-underline.ts
import assert from 'node:assert/strict'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkMarkUnderline from '../src/lib/remarkMarkUnderline.ts'

const html = (md: string) =>
  renderToStaticMarkup(createElement(ReactMarkdown, { remarkPlugins: [remarkGfm, remarkMarkUnderline] }, md))

assert.equal(html('a ==resaltado== b'), '<p>a <mark>resaltado</mark> b</p>')
assert.equal(html('a <u>subrayado</u> b'), '<p>a <u>subrayado</u> b</p>')
assert.equal(html('<ins>x</ins> y'), '<p><u>x</u> y</p>')
assert.equal(html('==**negrita** dentro=='), '<p><mark><strong>negrita</strong> dentro</mark></p>')
assert.equal(html('si a == b entonces'), '<p>si a == b entonces</p>')
assert.equal(html('==sin cerrar'), '<p>==sin cerrar</p>')
assert.equal(html('`==código==`'), '<p><code>==código==</code></p>')
assert.equal(html('<script>x</script>'), '&lt;script&gt;x&lt;/script&gt;') // other raw HTML stays escaped text
assert.equal(html('# Título ==clave=='), '<h1>Título <mark>clave</mark></h1>')
assert.equal(html('si x==y y a==b, a===b'), '<p>si x==y y a==b, a===b</p>')
assert.equal(html('(==dato==).'), '<p>(<mark>dato</mark>).</p>')
console.log('ok')
