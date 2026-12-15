export function computeUnifiedDiff(oldContent: string, newContent: string): string {
  const a = oldContent ? oldContent.split('\n') : []
  const b = newContent ? newContent.split('\n') : []
  if (a.length > 500 || b.length > 500) return ''

  const m = a.length
  const n = b.length
  const dp: number[][] = Array.from({ length: m + 1 }, () => new Array(n + 1).fill(0))
  for (let i = m - 1; i >= 0; i--) {
    for (let j = n - 1; j >= 0; j--) {
      dp[i][j] = a[i] === b[j] ? 1 + dp[i + 1][j + 1] : Math.max(dp[i + 1][j], dp[i][j + 1])
    }
  }

  type Edit = { type: '=' | '+' | '-'; line: string }
  const edits: Edit[] = []
  let i = 0
  let j = 0
  while (i < m || j < n) {
    if (i < m && j < n && a[i] === b[j]) {
      edits.push({ type: '=', line: a[i] })
      i++
      j++
    } else if (j < n && (i >= m || dp[i][j + 1] >= dp[i + 1][j])) {
      edits.push({ type: '+', line: b[j] })
      j++
    } else {
      edits.push({ type: '-', line: a[i] })
      i++
    }
  }

  if (edits.every((e) => e.type === '=')) return ''

  const CONTEXT = 3
  const changed = new Set<number>()
  edits.forEach((e, idx) => {
    if (e.type !== '=') changed.add(idx)
  })

  const show = new Set<number>()
  changed.forEach((idx) => {
    for (let k = Math.max(0, idx - CONTEXT); k <= Math.min(edits.length - 1, idx + CONTEXT); k++) {
      show.add(k)
    }
  })

  const indices = [...show].sort((x, y) => x - y)
  const lines: string[] = []
  for (let k = 0; k < indices.length; k++) {
    if (k === 0 || indices[k] !== indices[k - 1] + 1) lines.push('@@')
    const e = edits[indices[k]]
    lines.push((e.type === '=' ? ' ' : e.type) + e.line)
  }
  return lines.join('\n')
}
