// Minimal parser for the output of `git diff <ref> -- <file>`. Splits a
// single-file unified diff into a file header (the metadata block before
// the first hunk) and a list of discrete hunks. The emitted hunks carry
// enough context to be re-piped into `git apply` independently.

export interface DiffHunk {
  // Original `@@ -A,B +C,D @@ <suffix>` line, verbatim.
  header: string
  oldStart: number
  oldCount: number
  newStart: number
  newCount: number
  // Lines BELOW the @@ header — i.e. the body of this hunk only,
  // each line still prefixed with ' ', '+', '-', or '\' (no-newline marker).
  lines: string[]
  // Self-contained patch text for `git apply` — `<header>\n<lines...>` with
  // a trailing newline, ready to be prefixed with the file header.
  body: string
}

export interface ParsedDiff {
  // Lines from `diff --git` up to (but not including) the first `@@`.
  // Includes `--- a/<path>` and `+++ b/<path>`. Empty when input had no
  // diff at all.
  fileHeader: string
  hunks: DiffHunk[]
}

const HUNK_RE = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/

export function parseUnifiedDiff(text: string): ParsedDiff {
  if (!text) return { fileHeader: '', hunks: [] }
  const lines = text.split('\n')
  const headerLines: string[] = []
  const hunks: DiffHunk[] = []

  let i = 0
  // 1. Eat the file header until the first `@@`.
  while (i < lines.length && !lines[i].startsWith('@@')) {
    headerLines.push(lines[i])
    i++
  }
  // 2. Parse each hunk: a `@@` line followed by content lines until the
  //    next `@@` or EOF. Content lines start with ' ', '+', '-', or '\'.
  while (i < lines.length) {
    const headerLine = lines[i]
    const m = HUNK_RE.exec(headerLine)
    if (!m) {
      // Should not happen on well-formed git diff output; skip.
      i++
      continue
    }
    const oldStart = parseInt(m[1], 10)
    const oldCount = m[2] ? parseInt(m[2], 10) : 1
    const newStart = parseInt(m[3], 10)
    const newCount = m[4] ? parseInt(m[4], 10) : 1
    i++
    const body: string[] = []
    while (i < lines.length && !lines[i].startsWith('@@')) {
      body.push(lines[i])
      i++
    }
    // Trim a trailing empty line that comes from the split (git output
    // is newline-terminated).
    if (body.length && body[body.length - 1] === '') body.pop()
    hunks.push({
      header: headerLine,
      oldStart,
      oldCount,
      newStart,
      newCount,
      lines: body,
      body: [headerLine, ...body, ''].join('\n'),
    })
  }

  return {
    fileHeader: headerLines.join('\n'),
    hunks,
  }
}

// Build a self-contained patch for one hunk that can be piped into
// `git apply`. Reuses the file header Git itself emitted so paths and
// `index ...` lines stay correct.
export function buildHunkPatch(fileHeader: string, hunk: DiffHunk): string {
  const fh = fileHeader.endsWith('\n') ? fileHeader : fileHeader + '\n'
  return fh + hunk.body
}
