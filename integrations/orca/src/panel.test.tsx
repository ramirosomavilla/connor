// `orca plugin test .` runs this in Node with the same runtime and checks Orca uses.
import { assert, mockHost, mount, test } from 'orca/testing'
import * as panel from './panel'
import { two } from './fixtures'

test('lists Connors and gives the mic to another one', async () => {
  let snap = two()
  const focusCalls: number[] = []
  const host = mockHost({
    requests: {
      'connor.list': () => snap,
      'connor.focus': ({ pid }) => {
        focusCalls.push(pid)
        snap = { ...snap, activePid: pid, instances: snap.instances.map((r) => ({ ...r, has_mic: r.pid === pid })) }
        return snap
      }
    }
  })
  const view = await mount(panel, { host })
  assert.ok(view.find({ text: 'roxtarsverse' }))
  assert.ok(view.find({ text: 'Tiene el micrófono' }))
  await view.press({ text: 'Darle el mic' })
  assert.deepEqual(focusCalls, [4101])
  await view.post('connor.changed', { ...snap, instances: [] })
  assert.equal(view.find({ type: 'EmptyState' })?.label, 'No hay ningún Connor corriendo')
  assert.deepEqual(view.errors, [])
  assert.deepEqual(view.refusals, [])
  await view.unmount()
})
