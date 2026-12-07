import { atom, read, update } from 'claude-code'
import type { EngineInterface, On } from 'claude-code'

import type { CtxRow, SessionCtx } from '../types'
import { cli, PANE_COLUMNS } from './shared'
import { firstLine, fit } from './tree'

// The context pane (PLAN.md §4.2) and /dreamscope-refresh. Blocks come from view.json
// (the tree pane's poll keeps it fresh); actions run the dreamscope CLI.

export const CTX_PANE = 'dreamscope-ctx'

// view.json as last read; the same key as in register.tsx, so one value.
const view = atom({ plugin: 'dreamscope', key: 'view' } as const, null, { shape: 'view-1' })
const ctxCursor = atom({ plugin: 'dreamscope', key: 'ctxCursor' } as const, null)
const marked = atom({ plugin: 'dreamscope', key: 'ctxMarked' } as const, [], { shape: 'ids-1' })
const armed = atom({ plugin: 'dreamscope', key: 'ctxArmed' } as const, null)
const ctxFlash = atom({ plugin: 'dreamscope', key: 'ctxFlash' } as const, '')
// The live session's context window, as /context and the status line report it.
const sessionCtx = atom({ plugin: 'dreamscope', key: 'sessionCtx' } as const, null, { shape: 'sessctx-1' })

type CtxAction = 'up' | 'down' | 'pin' | 'summarize' | 'mark' | 'merge' | 'delete'

const BUTTONS: { action: CtxAction; hotkey: string; label: string }[] = [
  { action: 'up', hotkey: 'k', label: '↑' },
  { action: 'down', hotkey: 'j', label: '↓' },
  { action: 'pin', hotkey: 't', label: 'pin' },
  { action: 'summarize', hotkey: 's', label: 'summarize' },
  { action: 'mark', hotkey: 'v', label: 'mark' },
  { action: 'merge', hotkey: 'm', label: 'merge' },
  { action: 'delete', hotkey: 'x', label: 'delete' },
]

function kTokens(n: number): string {
  return `~${n >= 1000 ? `${Math.round(n / 1000)}k` : n}`
}

/** 365700 -> "365.7k", as /context writes it. */
function exactK(n: number): string {
  return n >= 1000 ? `${(n / 1000).toFixed(1).replace(/\.0$/, '')}k` : String(n)
}

function toSessionCtx(c: { tokens?: number; window: number; percent?: number }): SessionCtx {
  return { tokens: c.tokens ?? null, window: c.window, percent: c.percent ?? null }
}

async function rows($: EngineInterface): Promise<CtxRow[]> {
  return (await read($, view))?.ctx.rows ?? []
}

async function actCtx($: EngineInterface, action: CtxAction): Promise<void> {
  const list = await rows($)
  const at = await read($, ctxCursor)
  const idx = Math.max(0, list.findIndex(r => r.id === at))
  const row = list[idx]
  const say = (out: string) => update($, ctxFlash, () => firstLine(out))
  if (action !== 'delete') await update($, armed, () => null)

  switch (action) {
    case 'up':
    case 'down': {
      const next = list[Math.max(0, Math.min(list.length - 1, idx + (action === 'up' ? -1 : 1)))]
      await update($, ctxCursor, () => next?.id ?? null)
      break
    }
    case 'pin':
      if (row) void cli($, [row.pinned ? 'ctx-unpin' : 'ctx-pin', row.id]).then(say)
      break
    case 'summarize':
      if (row) {
        await say(`summarizing ${row.id}…`)
        void cli($, ['ctx-summarize', row.id]).then(say)
      }
      break
    case 'mark':
      if (row) await update($, marked, m => (m.includes(row.id) ? m.filter(x => x !== row.id) : [...m, row.id]))
      break
    case 'merge': {
      const ids = (await read($, marked)).filter(id => list.some(r => r.id === id))
      if (ids.length < 2) {
        await say('mark two or more blocks (v), then merge (m)')
        break
      }
      await say(`merging ${ids.join(', ')}…`)
      await update($, marked, () => [])
      void cli($, ['ctx-merge', ...ids]).then(say)
      break
    }
    case 'delete':
      if (!row) break
      if ((await read($, armed)) !== row.id) {
        await update($, armed, () => row.id)
        await say(`press x again to delete ${row.id} "${row.label}"`)
      } else {
        await update($, armed, () => null)
        void cli($, ['ctx-delete', row.id]).then(say)
      }
      break
  }
}

/** Called from the mod's one session.start hook: commands, and the pane where there is a plan. */
export async function startCtx($: EngineInterface, hasPlan: boolean): Promise<void> {
  await $.command.register({ name: 'dreamscope-ctx', description: 'Open the dreamscope context-blocks pane' })
  await $.command.register({
    name: 'dreamscope-refresh',
    description: 'Clear this conversation and reload only the plan and pinned/active block digests',
  })
  try {
    const { context } = await $.session.usage()
    await update($, sessionCtx, () => toSessionCtx(context))
  } catch {
    // no reading yet: session.measure fills it after the first response
  }
  if (hasPlan) void $.ui.open({ id: CTX_PANE, title: 'context', columns: PANE_COLUMNS })
}

export function registerCtx(on: On): void {
  on('command.run', { command: 'dreamscope-ctx' }, async $ => {
    const opened = await $.ui.open({ id: CTX_PANE, title: 'context', focus: true, columns: PANE_COLUMNS })
    return { text: opened.isPlaced ? 'Context pane opened.' : `Context pane waits: ${opened.reason}` }
  })

  on('command.run', { command: 'dreamscope-refresh' }, async $ => {
    const primer = await cli($, ['primer'])
    if (primer === '') return { text: 'No dreamscope plan in this project: nothing to refresh to.' }
    // The conversation can't be swapped from inside the command's own hook: do it just after.
    $.clock.after(50, async () => {
      await $.session.load({ messages: [{ role: 'user', text: primer, toolUses: [] }] })
      $.ui.toast('dreamscope: session refreshed (plan + pinned/active digests)')
    })
    const lines = primer.split('\n').length
    return { text: `Refreshing: the conversation will be cleared and the dreamscope primer (${lines} lines: plan, pinned and active block digests) loaded in its place.` }
  })

  on('session.measure', async ($, e, next) => {
    if (e.changed.includes('context')) await update($, sessionCtx, () => toSessionCtx(e.context))
    return next(e)
  })

  on('ui.key', { component: 'Pane', requestId: CTX_PANE, key: ['up', 'down'] }, async ($, e) => {
    await actCtx($, e.key === 'up' ? 'up' : 'down')
    return {}
  })

  on('ui.render', { component: 'Pane', requestId: CTX_PANE }, async ($, e) => {
    const { Box, Button, Text } = $.ui.resolve(e)
    const v = await read($, view)
    const list = v?.ctx.rows ?? []
    const width = Math.max(24, (e.props.bodyColumns ?? 50) - 2)
    const at = (await read($, ctxCursor)) ?? list[0]?.id ?? null
    const marks = new Set(await read($, marked))
    const note = await read($, ctxFlash)
    const armedId = await read($, armed)
    const live = await read($, sessionCtx)
    const pct = live?.percent ?? null
    const fill = pct === null ? '' : `${'█'.repeat(Math.round(pct / 10))}${'░'.repeat(10 - Math.round(pct / 10))}`
    const sessionLine = live
      ? live.tokens === null
        ? `SESSION — / ${exactK(live.window)} (no reading yet)`
        : `SESSION ${exactK(live.tokens)} / ${exactK(live.window)} · ${pct}% ${fill}`
      : 'SESSION (no reading yet)'
    const sessionColor = pct === null ? undefined : pct >= 90 ? 'error' : pct >= 75 ? 'warning' : undefined

    return (
      <Box flexDirection="column">
        <Text weight="bold" color={sessionColor}>{fit(sessionLine, width)}</Text>
        <Text dimColor>
          {fit(`blocks ${kTokens(v?.ctx.totalTokens ?? 0)} in ${list.length} · kept outside the session`, width)}
        </Text>
        {pct !== null && pct >= 75 && (
          <Text dimColor>{fit('/dreamscope-refresh → plan + live digests only', width)}</Text>
        )}
        {list.length === 0 && <Text dimColor>No context blocks yet.</Text>}
        {list.map(r => {
          const isAt = r.id === at
          const flags = `${r.pinned ? ' 📌' : ''}${r.hasDigest ? '' : ' ·'}`
          const head = `${isAt ? '›' : ' '}${marks.has(r.id) ? '*' : ' '}${r.label}`
          const tail = `${kTokens(r.tokens)}${flags}`
          return (
            <Box key={r.id} flexDirection="row">
              <Text color={armedId === r.id ? 'error' : isAt ? 'suggestion' : undefined} weight={isAt ? 'bold' : undefined}>
                {fit(head, Math.max(8, width - [...tail].length - 1))}
              </Text>
              <Text dimColor>{` ${tail}`}</Text>
            </Box>
          )
        })}
        {note !== '' && <Text dimColor>{fit(note, width)}</Text>}
        <Box flexDirection="row">
          {BUTTONS.map(b => (
            <Button key={b.action} hotkey={b.hotkey} label={b.label} dimColor onPress={() => actCtx($, b.action)} />
          ))}
        </Box>
      </Box>
    )
  })
}
