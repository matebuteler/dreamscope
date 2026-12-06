import type { Row } from '../types'

/** Rows left showing once collapsed nodes hide their descendants and a focus narrows to a subtree. */
export function visibleRows(rows: readonly Row[], collapsed: readonly string[], focus: string | null): Row[] {
  const hidden = new Set(collapsed)
  const out: Row[] = []
  const focusRow = focus ? rows.find(r => r.id === focus) : undefined
  for (const r of rows) {
    if (focusRow && r.id !== focusRow.id && !r.ancestors.includes(focusRow.id)) continue
    if (r.ancestors.some(a => hidden.has(a))) continue
    out.push(r)
  }
  if (!focusRow) return out
  // re-root the drawing at the focused node: drop the prefix columns above it
  const cut = focusRow.prefix.length
  return out.map(r => ({ ...r, prefix: r.prefix.slice(cut) }))
}

/** The row `step` rows after (or before) `cursor`, clamped. A missing cursor stands on the
 *  first row, where the pane draws it. */
export function moveCursor(rows: readonly Row[], cursor: string | null, step: number): string | null {
  if (rows.length === 0) return null
  const at = Math.max(0, rows.findIndex(r => r.id === cursor))
  return rows[Math.max(0, Math.min(rows.length - 1, at + step))]?.id ?? null
}

/** Fit `text` into `width` cells (one cell per code point is close enough for these glyphs). */
export function fit(text: string, width: number): string {
  const chars = [...text]
  if (chars.length <= width) return text + ' '.repeat(width - chars.length)
  return chars.slice(0, Math.max(0, width - 1)).join('') + '…'
}

/** First non-empty line of a command's output, for the pane's one-line flash. */
export function firstLine(text: string): string {
  return text.split('\n').find(l => l.trim() !== '')?.trim() ?? ''
}
