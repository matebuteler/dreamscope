import { expect, mock, test } from 'claude-code/testing'
import type { On } from 'claude-code'

import type { Row, View } from '../types'

const PANE = {
  plugin: 'dreamscope',
  component: 'Pane',
  requestId: 'dreamscope',
  props: {
    title: 'dreamscope',
    isFocused: true,
    bodyColumns: 60,
    placement: 'dock',
    scroll: { offset: 0, bodyRows: 30 },
    view: {},
  },
} as const

function row(id: string, label: string, prefix: string, ancestors: string[], extra: Partial<Row> = {}): Row {
  return {
    id, label, prefix, ancestors, depth: ancestors.length, status: 'todo', risk: 'low',
    model: null, effort: null, mark: '', held: false, escalated: false, hasChildren: false, glyphs: [],
    ...extra,
  }
}

function sample(version: number, i3aState: 'running' | 'done' = 'running'): View {
  const haiku = { glyph: '◆', model: 'haiku', effort: 'low', state: 'running' }
  const sonnet = { glyph: '●', model: 'sonnet', effort: 'xhigh', state: 'running' }
  const i3aGlyphs = i3aState === 'running' ? [haiku] : []
  return {
    version,
    rows: [
      row('P1', 'Proxmox cluster', '', [], { hasChildren: true, glyphs: [sonnet, ...i3aGlyphs] }),
      row('I1', 'CPU/RAM sizing', '├─ ', ['P1'], { glyphs: [sonnet] }),
      row('I3', 'OS image building', '└─ ', ['P1'], { hasChildren: true, glyphs: i3aGlyphs }),
      row('I3a', 'User-level utilities', '   └─ ', ['P1', 'I3'], {
        glyphs: i3aGlyphs, status: i3aState === 'done' ? 'done' : 'running', mark: i3aState === 'done' ? '✓' : '',
      }),
    ],
    workers: { counts: { running: i3aState === 'running' ? 2 : 1 }, costUsd: 0.12 },
    pools: { sonnet: 2, haiku: 4 },
    advisor: { enabled: true, budgetPerPhase: 2, calls: 1, costUsd: 0.05 },
    ctx: { totalTokens: 0, rows: [] },
  }
}

/** The world beneath: a view.json that the test can rewrite, and a CLI that records calls. */
function world(on: On, initial: View) {
  let file = JSON.stringify(initial)
  let mtime = 1
  const calls: string[][] = []
  on('fs.stat', () => ({ value: { kind: 'file', size: file.length, mtimeMs: mtime, isLink: false } }))
  on('fs.read', () => ({ value: file }))
  on('process.run', (_, e) => {
    calls.push(e.argv.slice(1) as string[])
    const out = e.argv[1] === 'details' ? 'I3a: User-level utilities — done\nsummary: did it'
      : e.argv[1] === 'costs' ? 'dreamscope spend $0.120\nby model\n  sonnet $0.100' : 'D9: queued 1 worker(s)'
    return { value: { exitCode: 0, stdout: out, stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('command.register', () => ({ value: { command: 'dreamscope-pane' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  return {
    calls,
    write(v: View) {
      file = JSON.stringify(v)
      mtime += 1
    },
  }
}

const texts = async (ui: { findAll: (q: { type: string }) => Promise<{ text: string }[]> }) =>
  (await ui.findAll({ type: 'Text' })).map(t => t.text)

test('empty project shows how to start', async $ => {
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await texts(ui)).join('\n')).toContain('/dreamscope:dream')
  await ui.unmount()
})

test('draws the tree with roll-up glyphs, on every surface', async ($, on) => {
  const clock = mock.clock(on)
  world(on, sample(1))
  await $.session.start({ cwd: '/proj', surface: 'terminal', isInteractive: true })
  await clock.advance(500)

  for (const surface of ['terminal', 'desktop', 'vscode', 'mobile'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    const all = await texts(ui)
    expect(all.some(t => t.includes('P1: Proxmox cluster'))).toBe(true)
    expect(all.some(t => t.includes('pools 2/4 · fable 1 ·'))).toBe(true)
    expect(all.some(t => t.includes('   └─ I3a: User-level utilities'))).toBe(true)
    expect(all.filter(t => t.trim() === '◆').length).toBe(3) // I3a, rolled up to I3 and P1
    expect(all.filter(t => t.trim() === '●').length).toBe(2)
    await ui.unmount()
  }
})

test('the pane follows a change to view.json within one poll (500 ms)', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, sample(1))
  await $.session.start({ cwd: '/proj', surface: 'terminal', isInteractive: true })
  await clock.advance(500)

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await texts(ui)).filter(t => t.trim() === '◆').length).toBe(3)

  w.write(sample(2, 'done')) // the worker on I3a finished
  await clock.advance(500)
  const after = await texts(ui)
  expect(after.filter(t => t.trim() === '◆').length).toBe(0)
  expect(after.some(t => t.trim() === '✓')).toBe(true)
  await ui.unmount()
})

test('hotkey buttons move, fold, focus, and run the CLI', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, sample(1))
  await $.session.start({ cwd: '/proj', surface: 'terminal', isInteractive: true })
  await clock.advance(500)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const press = async (key: string) => {
    await ui.press({ key })
    await clock.advance(1)
  }

  await press('down') // P1 -> I1
  await press('down') // -> I3
  expect((await texts(ui)).some(t => t.startsWith('›└─ I3: OS image building'))).toBe(true)

  await press('toggle') // fold I3
  let all = await texts(ui)
  expect(all.some(t => t.includes('I3: OS image building ▸'))).toBe(true)
  expect(all.some(t => t.includes('I3a'))).toBe(false)

  await press('toggle') // unfold, then focus I3
  await press('focus')
  all = await texts(ui)
  expect(all.some(t => t.includes('P1: Proxmox'))).toBe(false)
  expect(all.some(t => t.startsWith('›I3: OS image building'))).toBe(true)
  expect(all.some(t => t.startsWith(' └─ I3a'))).toBe(true) // re-rooted prefix

  await press('run')
  await press('details')
  expect(w.calls).toEqual([['dispatch', 'I3'], ['details', 'I3']])
  all = await texts(ui)
  expect(all.some(t => t.includes('D9: queued 1 worker(s)'))).toBe(true)
  expect(all.some(t => t.includes('summary: did it'))).toBe(true)

  await press('pause')
  expect(w.calls.at(-1)).toEqual(['pause', 'I3'])

  await press('costs')
  expect(w.calls.at(-1)).toEqual(['costs'])
  all = await texts(ui)
  expect(all.some(t => t.includes('dreamscope spend $0.120'))).toBe(true)
  expect(all.some(t => t.includes('summary: did it'))).toBe(false) // replaced the details
  await press('costs')
  expect((await texts(ui)).some(t => t.includes('dreamscope spend'))).toBe(false)

  const buttons = await ui.findAll({ type: 'Button' })
  expect(buttons.map(b => b.props.hotkey)).toEqual(['k', 'j', 'f', 'o', 'r', 'p', 'd', 'c'])
  await ui.unmount()
})
