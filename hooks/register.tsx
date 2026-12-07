import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { Details, Glyph, Row, View } from '../types'
import { registerCtx, startCtx } from './ctx'
import { cli, PANE_COLUMNS, VIEW_FILE } from './shared'
import { firstLine, fit, moveCursor, visibleRows } from './tree'

// The phase-tree pane (PLAN.md §4.1). It draws .dreamscope/view.json, which the
// daemon rewrites on every state change, polled every 500 ms (the pane follows a
// worker's change within ~0.5-1 s). Keys run the dreamscope CLI.

const PANE = 'dreamscope'
const POLL_MS = 500

// view.json as last read; the same key as in ctx.tsx, so one value.
const view = atom({ plugin: 'dreamscope', key: 'view' } as const, null, { shape: 'view-1' })
const cursor = atom({ plugin: 'dreamscope', key: 'cursor' } as const, null)
const collapsed = atom({ plugin: 'dreamscope', key: 'collapsed' } as const, [], { shape: 'ids-1' })
const focus = atom({ plugin: 'dreamscope', key: 'focus' } as const, null)
const details = atom({ plugin: 'dreamscope', key: 'details' } as const, null, { shape: 'details-1' })
const pulse = atom({ plugin: 'dreamscope', key: 'pulse' } as const, false)
const flash = atom({ plugin: 'dreamscope', key: 'flash' } as const, '')

type Action = 'up' | 'down' | 'fold' | 'unfold' | 'toggle' | 'focus' | 'run' | 'pause' | 'details' | 'costs'

const BUTTONS: { action: Action; hotkey: string; label: string }[] = [
  { action: 'up', hotkey: 'k', label: '↑' },
  { action: 'down', hotkey: 'j', label: '↓' },
  { action: 'toggle', hotkey: 'f', label: 'fold' },
  { action: 'focus', hotkey: 'o', label: 'focus' },
  { action: 'run', hotkey: 'r', label: 'run' },
  { action: 'pause', hotkey: 'p', label: 'pause' },
  { action: 'details', hotkey: 'd', label: 'details' },
  { action: 'costs', hotkey: 'c', label: 'costs' },
]

const COSTS = '$costs' // the details area's id while it shows the cost dashboard

async function shown($: EngineInterface): Promise<Row[]> {
  const v = await read($, view)
  if (!v) return []
  return visibleRows(v.rows, await read($, collapsed), await read($, focus))
}

async function act($: EngineInterface, action: Action): Promise<void> {
  const rows = await shown($)
  const at = await read($, cursor)
  const row = rows.find(r => r.id === at) ?? rows[0]
  const id = row?.id ?? null

  switch (action) {
    case 'up':
      await update($, cursor, c => moveCursor(rows, c, -1))
      break
    case 'down':
      await update($, cursor, c => moveCursor(rows, c, +1))
      break
    case 'fold':
      if (row?.hasChildren) await update($, collapsed, c => (c.includes(row.id) ? c : [...c, row.id]))
      break
    case 'unfold':
      if (row) await update($, collapsed, c => c.filter(x => x !== row.id))
      break
    case 'toggle':
      if (row?.hasChildren)
        await update($, collapsed, c => (c.includes(row.id) ? c.filter(x => x !== row.id) : [...c, row.id]))
      break
    case 'focus':
      await update($, focus, f => (f === id ? null : id))
      break
    case 'run':
      if (id) {
        await update($, flash, () => `running ${id}…`)
        void cli($, ['dispatch', id]).then(out => update($, flash, () => firstLine(out)))
      }
      break
    case 'pause':
      if (id) void cli($, ['pause', id]).then(out => update($, flash, () => firstLine(out)))
      break
    case 'details':
      if (id) {
        const open = await read($, details)
        if (open?.id === id) await update($, details, () => null)
        else void cli($, ['details', id]).then(text => update($, details, (): Details => ({ id, text })))
      }
      break
    case 'costs':
      if ((await read($, details))?.id === COSTS) await update($, details, () => null)
      else void cli($, ['costs']).then(text => update($, details, (): Details => ({ id: COSTS, text })))
      break
  }
}

function glyphStyle(g: Glyph, isPulseOn: boolean) {
  if (g.state === 'held') return { color: 'claude' as const, weight: 'bold' as const }
  switch (g.effort) {
    case 'low':
      return { dimColor: true }
    case 'high':
      return { weight: 'bold' as const }
    case 'xhigh':
      return { weight: 'bold' as const, color: 'warning' as const, dimColor: !isPulseOn }
    default:
      return {}
  }
}

function markColor(r: Row) {
  return r.status === 'failed' ? 'error' : r.status === 'blocked' ? 'warning' : 'success'
}

export const register: Register = on => {
  registerCtx(on)

  on('session.start', async ($, e, next) => {
    await $.command.register({ name: 'dreamscope-pane', description: 'Open the dreamscope plan-tree pane' })

    let seen = ''
    $.clock.every(POLL_MS, async () => {
      let stamp = ''
      try {
        const st = await $.fs.stat(VIEW_FILE)
        stamp = `${st.mtimeMs}:${st.size}`
      } catch {
        return // no plan in this project (yet)
      }
      const v = await read($, view)
      const hasXhigh = v?.rows.some(r => r.glyphs.some(g => g.effort === 'xhigh' && g.state === 'running'))
      if (hasXhigh) await update($, pulse, p => !p)
      if (stamp === seen) return
      seen = stamp
      let fresh: View
      try {
        fresh = JSON.parse(await $.fs.read(VIEW_FILE)) as View
      } catch {
        return // caught mid-replace: the next tick reads it whole
      }
      await update($, view, () => fresh)
      const running = fresh.workers.counts.running ?? 0
      const queued = fresh.workers.counts.queued ?? 0
      $.ui.status(running + queued > 0
        ? `dreamscope ${running} running · ${queued} queued · $${fresh.workers.costUsd.toFixed(2)}`
        : undefined)
    })

    let hasPlan = false
    try {
      await $.fs.stat(VIEW_FILE)
      hasPlan = true
      void $.ui.open({ id: PANE, title: 'dreamscope', columns: PANE_COLUMNS })
    } catch {
      // nothing planned here: open on /dreamscope-pane
    }
    await startCtx($, hasPlan)
    return next(e)
  })

  on('command.run', { command: 'dreamscope-pane' }, async $ => {
    const opened = await $.ui.open({ id: PANE, title: 'dreamscope', focus: true, columns: PANE_COLUMNS })
    return { text: opened.isPlaced ? 'dreamscope pane opened.' : `dreamscope pane waits: ${opened.reason}` }
  })

  // Terminal keys (arrows, Enter, Space) map onto the same actions as the footer's hotkey Buttons,
  // which also work by click on the desktop app and in VS Code, where ui.key is never raised.
  on('ui.key', { component: 'Pane', requestId: PANE, key: ['up', 'down', 'left', 'right', ' ', 'return'] },
    async ($, e) => {
      const map: Record<string, Action> = { up: 'up', down: 'down', left: 'fold', right: 'unfold', ' ': 'toggle', return: 'focus' }
      const action = map[e.key]
      if (action) await act($, action)
      return {}
    })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Button, Text } = $.ui.resolve(e)
    const v = await read($, view)
    if (!v || v.rows.length === 0) {
      return (
        <Box flexDirection="column">
          <Text dimColor>No plan yet. Use /dreamscope:dream, then /dreamscope:ground.</Text>
        </Box>
      )
    }
    const rows = await shown($)
    const at = (await read($, cursor)) ?? rows[0]?.id ?? null
    const hidden = new Set(await read($, collapsed))
    const isPulseOn = await read($, pulse)
    const open = await read($, details)
    const note = await read($, flash)
    const focused = await read($, focus)

    const width = Math.max(20, (e.props.bodyColumns ?? 60) - 2)
    const glyphCols = Math.min(12, Math.max(4, ...rows.map(r => r.glyphs.filter(g => g.state !== 'queued').length + 2)))
    const labelCols = Math.max(10, width - glyphCols)
    const counts = v.workers.counts
    const openLines = open ? (open.id === COSTS ? 16 : 8) : 0
    const room = Math.max(3, (e.props.scroll?.bodyRows ?? 30) - 4 - openLines)
    const start = Math.max(0, Math.min(rows.findIndex(r => r.id === at) - Math.floor(room / 2), rows.length - room))
    const window = rows.slice(start, start + room)

    return (
      <Box flexDirection="column">
        <Text dimColor>
          {fit(`${focused ? `focus ${focused} · ` : ''}● ${counts.running ?? 0} running · ${counts.queued ?? 0} queued · pools ${v.pools.sonnet}/${v.pools.haiku}${v.advisor?.enabled ? ` · fable ${v.advisor.calls}` : ''} · $${v.workers.costUsd.toFixed(2)}`, width)}
        </Text>
        {window.map(r => {
          const isAt = r.id === at
          const fold = r.hasChildren && hidden.has(r.id) ? ' ▸' : ''
          const active = r.glyphs.filter(g => g.state !== 'queued')
          return (
            <Box key={r.id} flexDirection="row">
              <Text color={isAt ? 'suggestion' : undefined} weight={isAt ? 'bold' : undefined}
                dimColor={r.status === 'done' && !isAt}>
                {fit(`${isAt ? '›' : ' '}${r.prefix}${r.id}: ${r.label}${fold}`, labelCols)}
              </Text>
              {active.map(g => <Text {...glyphStyle(g, isPulseOn)}>{g.glyph} </Text>)}
              {r.mark !== '' && <Text color={markColor(r)} dimColor={r.status === 'done'}>{r.mark}</Text>}
            </Box>
          )
        })}
        {open && (
          <Box flexDirection="column">
            <Text dimColor>{'─'.repeat(Math.min(width, 40))}</Text>
            {open.text.split('\n').slice(0, openLines).map(line => <Text>{fit(line, width)}</Text>)}
          </Box>
        )}
        {note !== '' && <Text dimColor>{fit(note, width)}</Text>}
        <Box flexDirection="row">
          {BUTTONS.map(b => (
            <Button key={b.action} hotkey={b.hotkey} label={b.label} dimColor onPress={() => act($, b.action)} />
          ))}
        </Box>
      </Box>
    )
  })
}
