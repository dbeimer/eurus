// Remark plugin: `==text==` → <mark>, and inline `<u>…</u>` / `<ins>…</ins>` / `<mark>…</mark>`
// → real elements. react-markdown shows raw HTML as escaped text (no rehype-raw, on purpose:
// content windows show untrusted text), so only these tags become elements; the rest stays text.
// ponytail: no deps, markers pair within one parent (paragraph, heading, cell…), like GFM ~~.

type Node = { type: string; value?: string; children?: Node[]; data?: { hName?: string } }
// open: true = opens, false = closes, null = either (pairs with an open one if any).
type Marker = { type: 'marker'; tag: string; open: boolean | null; raw: string }
type Token = Node | Marker

const TAG = /^<(\/?)(u|ins|mark)>$/i

function tokenize(children: Node[]): Token[] {
  const out: Token[] = []
  for (const node of children) {
    const tag = node.type === 'html' ? TAG.exec(node.value ?? '') : null
    if (tag) {
      const name = tag[2].toLowerCase() === 'ins' ? 'u' : tag[2].toLowerCase()
      out.push({ type: 'marker', tag: name, open: !tag[1], raw: '' })
      continue
    }
    if (node.type !== 'text' || !node.value?.includes('==')) {
      out.push(node)
      continue
    }
    const v = node.value
    let last = 0
    for (const m of v.matchAll(/==/g)) {
      const i = m.index!
      const before = v[i - 1]
      const after = v[i + 2]
      // `==` opens before a non-space and closes after one (`a == b` stays text); not inside
      // a word or a run of `=` (`x==y`, `a===b` stay text).
      if (before === '=' || after === '=') continue
      const word = (c?: string) => c !== undefined && /[\p{L}\p{N}_]/u.test(c)
      const canOpen = (after === undefined || !/\s/.test(after)) && !word(before)
      const canClose = (before === undefined || !/\s/.test(before)) && !word(after)
      if (!canOpen && !canClose) continue
      if (i > last) out.push({ type: 'text', value: v.slice(last, i) })
      out.push({ type: 'marker', tag: '==', open: canOpen && canClose ? null : canOpen, raw: '==' })
      last = i + 2
    }
    if (last < v.length) out.push({ type: 'text', value: v.slice(last) })
  }
  return out
}

function build(tokens: Token[]): Node[] {
  type Frame = { tag: string; raw: string; children: Node[] }
  const stack: Frame[] = [{ tag: '', raw: '', children: [] }]
  for (const t of tokens) {
    if (t.type !== 'marker') {
      stack[stack.length - 1].children.push(t as Node)
      continue
    }
    const m = t as Marker
    const top = stack[stack.length - 1]
    const closes = m.open !== true && top.tag === m.tag
    if (closes) {
      stack.pop()
      const hName = m.tag === '==' ? 'mark' : m.tag
      stack[stack.length - 1].children.push({ type: hName, data: { hName }, children: top.children })
    } else if (m.open !== false) {
      stack.push({ tag: m.tag, raw: m.raw, children: [] })
    } else if (m.raw) {
      top.children.push({ type: 'text', value: m.raw })
    }
  }
  // Unclosed markers: give back their text (`==`) and keep the content.
  while (stack.length > 1) {
    const f = stack.pop()!
    const parent = stack[stack.length - 1].children
    if (f.raw) parent.push({ type: 'text', value: f.raw })
    parent.push(...f.children)
  }
  return stack[0].children
}

function walk(node: Node) {
  if (!node.children) return
  if (node.type === 'code' || node.type === 'inlineCode') return
  node.children.forEach(walk)
  if (node.children.some((c) => c.type === 'html' || (c.type === 'text' && c.value?.includes('=='))))
    node.children = build(tokenize(node.children))
}

export default function remarkMarkUnderline() {
  return (tree: Node) => walk(tree)
}
