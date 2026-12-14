// Fake registry snapshots for tests, checks and screenshots.
import './protocol'

const now = Math.floor(Date.now() / 1000)

function instance(over: Partial<ConnorInstance>): ConnorInstance {
  return {
    pid: 1,
    session: '3f2a9c1e-5b7d-4e8f-9a0b-1c2d3e4f5a6b',
    agent: 'claude',
    cwd: '/Users/me/Desktop/connor',
    project: 'connor',
    state: 'listening',
    step: '',
    state_since: now - 20,
    started: now - 600,
    updated: now,
    orca: { terminal: 'term_1' },
    has_mic: false,
    speed: 1,
    silent: false,
    ...over
  }
}

export function two(): ConnorSnapshot {
  return {
    activePid: 4102,
    stateDir: '~/.local/state/connor',
    instances: [
      instance({ pid: 4102, project: 'connor-orca', cwd: '/Users/me/Desktop/connor-orca', has_mic: true, started: now - 90 }),
      instance({
        pid: 4101,
        project: 'roxtarsverse',
        cwd: '/Users/me/Desktop/roxtarsverse',
        session: '9b1c7d20-aaaa-bbbb-cccc-111122223333',
        state: 'working',
        step: 'Corriendo los tests de tx…',
        speed: 1.5
      })
    ]
  }
}

export function three(): ConnorSnapshot {
  const snap = two()
  snap.instances[0].state = 'speaking'
  snap.instances.push(
    instance({
      pid: 3990,
      project: 'door',
      cwd: '/Users/me/Desktop/door',
      session: null,
      agent: 'codex',
      state: 'paused',
      speed: 0.5,
      started: now - 3600
    })
  )
  return snap
}

export function muted(): ConnorSnapshot {
  const snap = three()
  snap.activePid = 0
  snap.instances = snap.instances.map((r) => ({ ...r, has_mic: false, state: r.state === 'speaking' ? 'listening' : r.state }))
  return snap
}
