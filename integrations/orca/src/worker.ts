// The plugin's worker: reads Connor's registry (~/.local/state/connor) for the panel, changes who
// has the mic and the reply speed, and jumps to an instance's terminal in Orca. It checks the
// registry every second, posts `connor.changed` to open panels when something changed, and keeps
// a status bar item naming the Connor that has the mic (pressing it passes the mic on). Having a
// status bar item also keeps the worker running while the plugin is enabled.
import type { OrcaWorkerApi } from 'orca/worker'
import './protocol'
import { focus, setSpeed, signature, snapshot } from './registry'

const POLL_MS = 1000

let timer: ReturnType<typeof setInterval> | undefined

function sameDir(a: string, b: string): boolean {
  return a.replace(/\/+$/, '') === b.replace(/\/+$/, '')
}

async function reveal(orca: OrcaWorkerApi, pid: number) {
  const rec = snapshot().instances.find((r) => r.pid === pid)
  if (!rec) return { shown: null, message: 'Ese Connor ya no está corriendo.' } as const
  const terminal = rec.orca?.terminal
  if (terminal) {
    try {
      const { focused } = await orca.host.call('terminal.focus', { terminalId: terminal })
      if (focused) return { shown: 'terminal' } as const
    } catch (error) {
      orca.log(`terminal.focus ${terminal}: ${(error as Error).message}`)
    }
  }
  // Not started from an Orca terminal (or the terminal is gone): open the workspace of its folder.
  try {
    const { workspaces } = await orca.host.call('workspace.list', {})
    const matches = workspaces.filter(
      (w) => w.path && (sameDir(w.path, rec.cwd) || rec.cwd.startsWith(w.path.replace(/\/+$/, '') + '/'))
    )
    const best = matches.sort((a, b) => b.path.length - a.path.length)[0]
    if (best) {
      await orca.host.call('workspace.open', { workspaceId: best.id })
      return { shown: 'workspace' } as const
    }
  } catch (error) {
    orca.log(`workspace lookup for ${rec.cwd}: ${(error as Error).message}`)
  }
  return { shown: null, message: `No encontré ${rec.project || rec.cwd} en Orca.` } as const
}

/** The pid after the one that has the mic, oldest to newest and around (0 when none runs). */
export function nextPid(snap: ConnorSnapshot): number {
  const pids = snap.instances.map((r) => r.pid).reverse()
  if (!pids.length) return 0
  const at = pids.indexOf(snap.activePid ?? -1)
  return pids[(at + 1) % pids.length]
}

function statusText(snap: ConnorSnapshot) {
  const owner = snap.instances.find((r) => r.has_mic)
  if (!snap.instances.length) return { visible: false }
  if (!owner) return { visible: true, text: 'Connor · mic apagado', tone: 'neutral' as const }
  const others = snap.instances.length - 1
  return {
    visible: true,
    text: `Connor · ${owner.project || owner.pid}${others ? ` (+${others})` : ''}`,
    tone: 'success' as const
  }
}

export default function activate(orca: OrcaWorkerApi): void {
  let last = ''
  let lastStatus = ''
  const showStatus = (snap: ConnorSnapshot) => {
    const status = statusText(snap)
    const key = JSON.stringify(status)
    if (key === lastStatus) return
    lastStatus = key
    orca.host.call('statusBar.update', { id: 'connor-mic', ...status }).catch(() => {
      lastStatus = ''     // desktop app not ready yet: try again on the next poll
    })
  }
  const publish = () => {
    const snap = snapshot()
    const sig = signature(snap)
    if (sig !== last) {
      last = sig
      orca.panels.post('connor.changed', snap)
    }
    showStatus(snap)
    return snap
  }

  orca.commands.register('connor.nextMic', () => {
    const pid = nextPid(snapshot())
    if (!pid) return 'No hay ningún Connor corriendo.'
    focus(pid)
    const owner = publish().instances.find((r) => r.pid === pid)
    return `Micrófono → ${owner?.project || pid}`
  })
  orca.commands.register('connor.muteAll', () => {
    focus(0)
    publish()
    return 'Ningún Connor te escucha.'
  })

  orca.panels.handle('connor.list', async () => snapshot())
  orca.panels.handle('connor.focus', async ({ pid }) => {
    focus(pid)
    return publish()
  })
  orca.panels.handle('connor.speed', async ({ speed, pid }) => {
    setSpeed(speed, pid)
    return publish()
  })
  orca.panels.handle('connor.reveal', async ({ pid }) => reveal(orca, pid))

  publish()
  timer = setInterval(() => {
    try {
      publish()
    } catch (error) {
      orca.log(`poll: ${(error as Error).message}`)
    }
  }, POLL_MS)
}

export function deactivate(): void {
  if (timer) clearInterval(timer)
  timer = undefined
}
