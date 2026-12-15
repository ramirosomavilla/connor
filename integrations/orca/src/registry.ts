// Reads and changes Connor's registry on disk, with the same rules as connor/instances.py:
//   <stateDir>/instances/<pid>.json   one file per running Connor, refreshed every few seconds
//   <stateDir>/control.json           { active_pid, speed: { default, last, "<pid>": n }, updated }
// Writes are atomic (temp file + rename) so Connor never reads half a file.
import { existsSync, mkdirSync, readdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
import './protocol'

/** Connor drops a file whose heartbeat is older than this (connor/instances.py STALE_AFTER). */
const STALE_AFTER = 30
/** Shown as "sin señal" after this many seconds without a heartbeat (Connor refreshes every 3 s). */
const SILENT_AFTER = 10
const MIN_SPEED = 0.25
const MAX_SPEED = 3

interface Control {
  active_pid?: number | null
  speed?: Record<string, number>
  updated?: number
}

export function defaultStateDir(): string {
  const configured = process.env.CONNOR_STATE_DIR
  if (configured) return configured.replace(/^~(?=\/|$)/, homedir())
  return join(homedir(), '.local', 'state', 'connor')
}

function readJson(path: string): Record<string, unknown> | null {
  try {
    const data = JSON.parse(readFileSync(path, 'utf8'))
    return data && typeof data === 'object' && !Array.isArray(data) ? data : null
  } catch {
    return null
  }
}

function writeJson(path: string, dir: string, data: unknown): void {
  mkdirSync(dir, { recursive: true })
  const tmp = join(dir, `.tmp-${process.pid}-${Date.now()}-${Math.random().toString(36).slice(2)}.json`)
  writeFileSync(tmp, JSON.stringify(data, null, 1))
  renameSync(tmp, path)
}

export function alive(pid: number): boolean {
  try {
    process.kill(pid, 0)
    return true
  } catch (error) {
    return (error as { code?: string }).code === 'EPERM'
  }
}

function readControl(stateDir: string): Control {
  const data = (readJson(join(stateDir, 'control.json')) ?? {}) as Control
  const speed = data.speed && typeof data.speed === 'object' ? data.speed : {}
  return { active_pid: data.active_pid ?? null, speed, updated: data.updated }
}

function micOwner(control: Control, live: { pid: number; started: number }[]): number | null {
  if (control.active_pid === 0) return 0
  if (live.some((r) => r.pid === control.active_pid)) return control.active_pid as number
  const newest = [...live].sort((a, b) => b.started - a.started)[0]
  return newest ? newest.pid : null
}

function speedOf(control: Control, pid: number): number {
  const speeds = control.speed ?? {}
  const value = Number(speeds[String(pid)] ?? speeds.default ?? 1)
  return Number.isFinite(value) ? Math.min(MAX_SPEED, Math.max(MIN_SPEED, value)) : 1
}

export function snapshot(stateDir = defaultStateDir(), now = Date.now() / 1000): ConnorSnapshot {
  const dir = join(stateDir, 'instances')
  const live: ConnorInstance[] = []
  let names: string[] = []
  try {
    names = existsSync(dir) ? readdirSync(dir) : []
  } catch (error) {
    return { instances: [], activePid: null, stateDir, error: String((error as Error).message ?? error) }
  }
  for (const name of names) {
    if (!name.endsWith('.json') || name.startsWith('.')) continue
    const rec = readJson(join(dir, name)) as Partial<ConnorInstance> | null
    if (!rec || typeof rec.pid !== 'number' || !alive(rec.pid)) continue
    const age = now - Number(rec.updated ?? 0)
    if (age > STALE_AFTER) continue
    live.push({
      pid: rec.pid,
      session: typeof rec.session === 'string' ? rec.session : null,
      agent: String(rec.agent ?? 'claude'),
      cwd: String(rec.cwd ?? ''),
      project: String(rec.project ?? ''),
      state: String(rec.state ?? 'listening'),
      step: String(rec.step ?? ''),
      state_since: Number(rec.state_since ?? rec.started ?? now),
      started: Number(rec.started ?? 0),
      updated: Number(rec.updated ?? 0),
      orca: rec.orca ?? null,
      has_mic: false,
      speed: 1,
      silent: age > SILENT_AFTER
    })
  }
  live.sort((a, b) => b.started - a.started)
  const control = readControl(stateDir)
  const owner = micOwner(control, live)
  for (const rec of live) {
    rec.has_mic = rec.pid === owner
    rec.speed = speedOf(control, rec.pid)
  }
  return { instances: live, activePid: owner, stateDir }
}

function changeControl(stateDir: string, change: (control: Control) => void): void {
  const control = readControl(stateDir)
  change(control)
  control.updated = Date.now() / 1000
  writeJson(join(stateDir, 'control.json'), stateDir, control)
}

/** Give the mic to `pid`; 0 mutes every Connor. */
export function focus(pid: number, stateDir = defaultStateDir()): void {
  if (pid !== 0 && !snapshot(stateDir).instances.some((r) => r.pid === pid)) {
    throw Object.assign(new Error(`Connor ${pid} is not running`), { code: 'not_found' })
  }
  changeControl(stateDir, (c) => {
    c.active_pid = pid
  })
}

/** Reply speed for one instance, or the default for all (clearing per-instance values). */
export function setSpeed(speed: number, pid?: number, stateDir = defaultStateDir()): void {
  if (!Number.isFinite(speed) || speed < MIN_SPEED || speed > MAX_SPEED) {
    throw Object.assign(new Error(`speed must be between ${MIN_SPEED} and ${MAX_SPEED}`), { code: 'invalid_speed' })
  }
  const live = new Set(snapshot(stateDir).instances.map((r) => String(r.pid)))
  changeControl(stateDir, (c) => {
    // `last` is what a Connor started later (a restart) inherits
    const speeds: Record<string, number> =
      pid === undefined ? { default: speed } : { ...c.speed, [String(pid)]: speed, last: speed }
    c.speed = Object.fromEntries(Object.entries(speeds).filter(([k]) => k === 'default' || k === 'last' || live.has(k)))
  })
}

/** A string that changes whenever what the panel shows would change. */
export function signature(snap: ConnorSnapshot): string {
  return JSON.stringify([
    snap.activePid,
    snap.error ?? '',
    snap.instances.map((r) => [r.pid, r.session, r.cwd, r.state, r.step, r.state_since, r.speed, r.has_mic, r.silent])
  ])
}
