// Runs src/worker.ts's activate(orca) over a mock host and a throwaway state dir with fake Connors.
import { spawn } from 'node:child_process'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { assert, mockHost, mountWorker, test } from 'orca/testing'
import * as main from './worker'

function fakeState(pids: number[]): string {
  const dir = mkdtempSync(join(tmpdir(), 'connor-orca-'))
  mkdirSync(join(dir, 'instances'))
  const now = Date.now() / 1000
  pids.forEach((pid, i) =>
    writeFileSync(
      join(dir, 'instances', `${pid}.json`),
      JSON.stringify({
        pid,
        session: `session-${i}`,
        agent: 'claude',
        cwd: `/tmp/proj${i}`,
        project: `proj${i}`,
        state: 'listening',
        step: '',
        state_since: now,
        started: now - 100 + i,
        updated: now,
        orca: i === 0 ? { terminal: 'term_abc' } : null
      })
    )
  )
  return dir
}

test('lists Connors, moves the mic, sets speed and reveals a terminal', async () => {
  const sleepers = [spawn('sleep', ['30']), spawn('sleep', ['30'])]
  const [a, b] = sleepers.map((p) => p.pid as number)
  const dir = fakeState([a, b, 999999])     // 999999: a dead pid, never listed
  process.env.CONNOR_STATE_DIR = dir
  const host = mockHost({ results: { 'terminal.focus': { focused: true } } })
  const worker = await mountWorker(main, { host })
  try {
    const listed = await worker.request('connor.list')
    assert.deepEqual(listed.instances.map((r) => r.pid), [b, a])
    assert.equal(listed.activePid, b)                // newest has the mic by default

    const focused = await worker.request('connor.focus', { pid: a })
    assert.equal(focused.activePid, a)
    assert.equal(JSON.parse(readFileSync(join(dir, 'control.json'), 'utf8')).active_pid, a)
    assert.equal(worker.posts.at(-1)?.event, 'connor.changed')

    const sped = await worker.request('connor.speed', { pid: b, speed: 1.5 })
    assert.equal(sped.instances.find((r) => r.pid === b)?.speed, 1.5)
    assert.equal(sped.instances.find((r) => r.pid === a)?.speed, 1)

    const muted = await worker.request('connor.focus', { pid: 0 })
    assert.equal(muted.activePid, 0)
    assert.ok(muted.instances.every((r) => !r.has_mic))

    assert.deepEqual(await worker.request('connor.reveal', { pid: a }), { shown: 'terminal' })
    assert.deepEqual(host.callsOf('terminal.focus'), [{ terminalId: 'term_abc' }])
    assert.deepEqual(worker.refusals, [])
  } finally {
    await worker.deactivate()
    sleepers.forEach((p) => p.kill())
    rmSync(dir, { recursive: true, force: true })
    delete process.env.CONNOR_STATE_DIR
  }
})

test('passes the mic on in start order and wraps around', async () => {
  const { nextPid } = main
  const snap = (activePid: number | null) => ({
    activePid,
    stateDir: '',
    instances: [{ pid: 3 }, { pid: 2 }, { pid: 1 }] as ConnorInstance[]   // newest first
  })
  assert.equal(nextPid(snap(1)), 2)
  assert.equal(nextPid(snap(3)), 1)
  assert.equal(nextPid(snap(0)), 1)
  assert.equal(nextPid({ activePid: null, stateDir: '', instances: [] }), 0)
})
