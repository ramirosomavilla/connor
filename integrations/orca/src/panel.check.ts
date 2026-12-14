// `orca plugin check` / `orca plugin shot --scenario` render the panel once per scenario.
// The requests are stubbed, so no scenario reads or writes the real ~/.local/state/connor.
import { defineCheck } from 'orca/testing'
import { muted, three, two } from './fixtures'

const empty = { instances: [], activePid: null, stateDir: '~/.local/state/connor' }

export default defineCheck({
  empty: { requests: { 'connor.list': () => empty } },
  two: { requests: { 'connor.list': () => two() } },
  three: { requests: { 'connor.list': () => three() } },
  muted: { requests: { 'connor.list': () => muted() } }
})
