import type { EngineInterface } from 'claude-code'

export const VIEW_FILE = '.dreamscope/view.json'

/** Body columns both panes ask for when docked (the dock's default share is up to 45%
 * of the terminal). A width the person drags the dock to still wins. */
export const PANE_COLUMNS = 56

// The view.json atom ({ plugin: 'dreamscope', key: 'view' }, shape 'view-1') is declared in
// each file that reads it: the state scan only follows atoms made in the reading file.

/** Run the dreamscope CLI shipped with the plugin; stdout and stderr together. */
export async function cli($: EngineInterface, args: string[]): Promise<string> {
  const r = await $.process.run([`${$.plugin.root}/bin/dreamscope`, ...args], { timeoutMs: 120_000 })
  return (r.stdout + r.stderr).trim()
}
