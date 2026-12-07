import { expect, mock, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import type { On } from 'claude-code'

import type { View } from '../types'

const CTX = {
  plugin: 'dreamscope',
  component: 'Pane',
  requestId: 'dreamscope-ctx',
  props: {
    title: 'context', isFocused: true, bodyColumns: 50, placement: 'dock',
    scroll: { offset: 0, bodyRows: 20 }, view: {},
  },
} as const

const VIEW: View = {
  version: 3,
  rows: [],
  workers: { counts: {}, costUsd: 0 },
  pools: { sonnet: 2, haiku: 4 },
  ctx: {
    totalTokens: 430_000,
    rows: [
      { id: 'B1', label: 'Slurm scheduling', tokens: 120_000, estimated: true, pinned: true, hasDigest: true },
      { id: 'B2', label: 'AWS architecture', tokens: 180_000, estimated: true, pinned: false, hasDigest: true },
      { id: 'B3', label: 'GH repo commit audit', tokens: 10_000, estimated: true, pinned: false, hasDigest: false },
    ],
  },
}

function world(on: On) {
  const calls: string[][] = []
  const loads: unknown[] = []
  const opens: { id: string; columns?: number }[] = []
  on('fs.stat', () => ({ value: { kind: 'file', size: 10, mtimeMs: 1, isLink: false } }))
  on('fs.read', () => ({ value: JSON.stringify(VIEW) }))
  on('process.run', (_, e) => {
    const args = e.argv.slice(1) as string[]
    calls.push(args)
    const out = args[0] === 'primer' ? '# dreamscope context\n\n## Plan\nP1: Cluster\n' : `ok ${args.join(' ')}`
    return { value: { exitCode: 0, stdout: out, stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('session.load', (_, e) => {
    loads.push(e)
    return { skip: 'recorded by the test' }
  })
  on('command.register', () => ({ value: { command: 'x' } }))
  on('ui.open', (_, e) => {
    opens.push({ id: e.id, columns: e.columns })
    return { value: { isPlaced: true } }
  })
  on('ui.status', () => ({ value: undefined }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.measure', (_, e) => ({ changed: e.changed }))
  on('session.usage', () => ({
    value: { startedAt: 0, context: { tokens: 365_700, window: 400_000, percent: 91 }, rateLimits: [] },
  }))
  return { calls, loads, opens }
}

async function ready($: Engine, on: On) {
  const clock = mock.clock(on)
  on('ui.toast', () => ({ value: undefined }))
  const w = world(on)
  await $.session.start({ cwd: '/proj', surface: 'terminal', isInteractive: true })
  await clock.advance(500)
  const ui = await $.ui.mount({ ...CTX, surface: 'terminal' })
  const press = async (key: string) => {
    await ui.press({ key })
    await clock.advance(1)
  }
  const texts = async () => (await ui.findAll({ type: 'Text' })).map(t => t.text)
  return { w, ui, press, texts, clock }
}

test('lists blocks with estimated sizes and pins', async ($, on) => {
  const { ui, texts } = await ready($, on)
  const all = await texts()
  // the live session's window, as /context reports it, then the blocks kept outside it
  expect(all[0]?.startsWith('SESSION 365.7k / 400k · 91% █████████░')).toBe(true)
  expect(all[1]?.startsWith('blocks ~430k in 3 · kept outside the session')).toBe(true)
  expect(all.some(t => t.includes('/dreamscope-refresh → plan + live digests only'))).toBe(true) // ≥75%
  expect(all.some(t => t.startsWith('› Slurm scheduling'))).toBe(true)
  expect(all.some(t => t.includes('~120k 📌'))).toBe(true)
  expect(all.some(t => t.includes('~10k ·'))).toBe(true) // no digest yet
  await ui.unmount()
})

test('follows the session as it measures, and asks for a narrow dock', async ($, on) => {
  const { w, ui, texts, clock } = await ready($, on)
  await $.session.measure({
    context: { tokens: 41_200, window: 400_000, percent: 10 }, rateLimits: [], changed: ['context'],
  })
  await clock.advance(1)
  const all = await texts()
  expect(all[0]?.startsWith('SESSION 41.2k / 400k · 10% █░░░░░░░░░')).toBe(true)
  expect(all.some(t => t.includes('/dreamscope-refresh → plan + live digests only'))).toBe(false)
  expect(w.opens.length).toBeGreaterThan(0)
  expect(w.opens.every(o => o.columns === 56)).toBe(true)
  await ui.unmount()
})

test('pin, summarize, merge marked, and delete only on a second press', async ($, on) => {
  const { w, ui, press, texts } = await ready($, on)
  await press('down') // B2
  await press('pin')
  await press('summarize')
  expect(w.calls).toEqual([['ctx-pin', 'B2'], ['ctx-summarize', 'B2']])

  await press('merge')
  expect((await texts()).some(t => t.includes('mark two or more'))).toBe(true)
  await press('mark') // B2
  await press('down') // B3
  await press('mark')
  await press('merge')
  expect(w.calls.at(-1)).toEqual(['ctx-merge', 'B2', 'B3'])

  await press('delete')
  expect(w.calls.at(-1)).toEqual(['ctx-merge', 'B2', 'B3']) // armed, not deleted
  expect((await texts()).some(t => t.includes('press x again to delete B3'))).toBe(true)
  await press('delete')
  expect(w.calls.at(-1)).toEqual(['ctx-delete', 'B3'])
  await ui.unmount()
})

test('moving away disarms a delete', async ($, on) => {
  const { w, ui, press } = await ready($, on)
  await press('delete') // arm B1
  await press('down')
  await press('delete') // arms B2, deletes nothing
  expect(w.calls.some(c => c[0] === 'ctx-delete')).toBe(false)
  await ui.unmount()
})

test('/dreamscope-refresh clears the conversation and loads only the primer', async ($, on) => {
  const { w, ui, clock } = await ready($, on)
  const res = await $.command.run({
    command: 'dreamscope-refresh', args: '',
    origin: { kind: 'composer' }, presentation: { isFullscreen: true, columns: 160 },
  })
  expect(w.calls.at(-1)).toEqual(['primer'])
  expect(w.loads).toEqual([]) // not from inside the command's own hook
  await clock.advance(60)
  expect(w.loads).toEqual([{ messages: [{ role: 'user', text: '# dreamscope context\n\n## Plan\nP1: Cluster', toolUses: [] }] }])
  expect(JSON.stringify(res)).toContain('Refreshing')
  await ui.unmount()
})
