// The panel <-> worker contract, declared once: src/panel.tsx and src/worker.ts both read it.
export {}

declare global {
  /** What a running Connor writes to ~/.local/state/connor/instances/<pid>.json (see connor/instances.py). */
  interface ConnorInstance {
    pid: number
    session: string | null
    agent: string
    cwd: string
    project: string
    /** listening | hearing | working | speaking | paused | asking */
    state: string
    step: string
    /** Seconds since the epoch, as Python's time.time(). */
    state_since: number
    started: number
    updated: number
    /** Where it runs inside Orca, when it was started from an Orca terminal. */
    orca?: { terminal?: string; workspace?: string; pane?: string } | null
    /** Resolved from control.json by the worker. */
    has_mic: boolean
    speed: number
    /** No heartbeat for a while: still listed, shown as "sin señal". */
    silent: boolean
  }

  interface ConnorSnapshot {
    instances: ConnorInstance[]
    /** Pid that has the mic, 0 when every Connor is muted, null when none runs. */
    activePid: number | null
    stateDir: string
    error?: string
  }
}

declare module 'orca' {
  interface PluginRequests {
    /** Every running Connor, newest first. */
    'connor.list': { output: ConnorSnapshot }
    /** Give the mic to one instance; pid 0 mutes all. */
    'connor.focus': { input: { pid: number }; output: ConnorSnapshot }
    /** Reply speed for one instance (or the default for all when pid is left out). */
    'connor.speed': { input: { speed: number; pid?: number }; output: ConnorSnapshot }
    /** Show the instance's terminal (or its workspace) in Orca. */
    'connor.reveal': { input: { pid: number }; output: { shown: 'terminal' | 'workspace' | null; message?: string } }
  }
  interface PluginPanelEvents {
    /** Posted to every open panel when the registry or control.json changes. */
    'connor.changed': ConnorSnapshot
  }
}
