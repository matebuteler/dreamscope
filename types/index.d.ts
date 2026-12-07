// dreamscope mod: the shape of view.json (written by the daemon) and the pane's own state.

export type Glyph = { glyph: string; model: string; effort: string; state: string }

export type Row = {
  id: string
  label: string
  status: 'todo' | 'running' | 'blocked' | 'done' | 'failed'
  risk: 'low' | 'med' | 'high'
  model: string | null
  effort: string | null
  prefix: string
  depth: number
  ancestors: string[]
  mark: string
  held: boolean
  escalated: boolean
  hasChildren: boolean
  glyphs: Glyph[]
}

export type CtxRow = {
  id: string
  label: string
  tokens: number
  estimated: boolean
  pinned: boolean
  hasDigest: boolean
}

export type View = {
  version: number
  rows: Row[]
  workers: { counts: Record<string, number>; costUsd: number }
  pools: { sonnet: number; haiku: number }
  advisor?: { enabled: boolean; budgetPerPhase: number; calls: number; costUsd: number }
  ctx: { totalTokens: number; rows: CtxRow[] }
}

export type Details = { id: string; text: string }

/** The live session's context window (tokens/percent null before the first reading). */
export type SessionCtx = { tokens: number | null; window: number; percent: number | null }

declare module 'claude-code' {
  interface PluginState {
    dreamscope: {
      view: Shaped<View | null>
      cursor: string | null
      collapsed: Shaped<string[]>
      focus: string | null
      details: Shaped<Details | null>
      pulse: boolean
      flash: string
      ctxCursor: string | null
      ctxMarked: Shaped<string[]>
      ctxArmed: string | null
      ctxFlash: string
      sessionCtx: Shaped<SessionCtx | null>
    }
  }
}
