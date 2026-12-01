import assert from 'node:assert/strict'
import test from 'node:test'

import { startFlowPolling } from '../src/flowPolling.js'

const flush = () => new Promise((resolve) => setImmediate(resolve))

function timers() {
  const callbacks = new Map()
  let next = 0
  return {
    schedule(callback) { const id = ++next; callbacks.set(id, callback); return id },
    cancel(id) { callbacks.delete(id) },
    run() { const [id, callback] = callbacks.entries().next().value; callbacks.delete(id); callback() },
    get size() { return callbacks.size },
  }
}

test('a slow active flow finishes before the final state is fetched', async () => {
  let resolveFirst
  const pending = new Promise((resolve) => { resolveFirst = resolve })
  const jobs = { status: 'running' }
  const clock = timers()
  const observed = []
  const signals = []
  let calls = 0
  const stop = startFlowPolling({
    currentJob: () => jobs,
    get: (signal) => { signals.push(signal); return ++calls === 1 ? pending : Promise.resolve({ phase: 'finished' }) },
    onFlow: (flow) => observed.push(flow.phase), onError: () => {},
    schedule: clock.schedule, cancel: clock.cancel,
  })

  jobs.updated_at = 'newer'
  jobs.status = 'completed'
  assert.equal(calls, 1)
  assert.equal(signals[0].aborted, false)
  resolveFirst({ phase: 'executing' })
  await flush()
  assert.deepEqual(observed, ['executing'])
  assert.equal(clock.size, 1)
  clock.run()
  await flush()
  assert.deepEqual(observed, ['executing', 'finished'])
  assert.equal(calls, 2)
  assert.equal(clock.size, 0)
  stop()
})

test('an active flow failure is retried and the error clears', async () => {
  const job = { status: 'running' }, clock = timers(), errors = []
  let calls = 0
  const stop = startFlowPolling({
    currentJob: () => job,
    get: () => ++calls === 1 ? Promise.reject(new Error('offline')) : Promise.resolve({}),
    onFlow: () => {}, onError: (error) => errors.push(error?.message ?? null),
    schedule: clock.schedule, cancel: clock.cancel,
  })
  await flush()
  assert.deepEqual(errors, ['offline'])
  assert.equal(clock.size, 1)
  clock.run()
  await flush()
  assert.deepEqual(errors, ['offline', null])
  stop()
  assert.equal(clock.size, 0)
})

test('a completed flow retries transient failures with a finite limit', async () => {
  const clock = timers(), errors = [], observed = []
  let calls = 0
  const stop = startFlowPolling({
    currentJob: () => ({ status: 'completed' }),
    get: () => ++calls === 1 ? Promise.reject(new Error('temporary')) : Promise.resolve('final'),
    onFlow: (flow) => observed.push(flow), onError: (error) => errors.push(error?.message ?? null),
    schedule: clock.schedule, cancel: clock.cancel,
  })
  await flush()
  assert.equal(clock.size, 1)
  clock.run()
  await flush()
  assert.deepEqual(observed, ['final'])
  assert.deepEqual(errors, ['temporary', null])
  assert.equal(clock.size, 0)
  stop()

  let failures = 0
  const stopFailing = startFlowPolling({
    currentJob: () => ({ status: 'completed' }),
    get: () => { failures += 1; return Promise.reject(new Error('offline')) },
    onFlow: () => {}, onError: () => {}, schedule: clock.schedule, cancel: clock.cancel,
  })
  await flush()
  clock.run()
  await flush()
  clock.run()
  await flush()
  assert.equal(failures, 3)
  assert.equal(clock.size, 0)
  stopFailing()
})

test('switching runs aborts the old request without updating the new run', async () => {
  let resolveOld
  const pending = new Promise((resolve) => { resolveOld = resolve })
  const clock = timers(), updates = []
  let oldSignal
  const oldStop = startFlowPolling({
    currentJob: () => ({ status: 'running' }),
    get: (signal) => { oldSignal = signal; return pending },
    onFlow: () => updates.push('old'), onError: () => updates.push('old error'),
    schedule: clock.schedule, cancel: clock.cancel,
  })
  oldStop()
  assert.equal(oldSignal.aborted, true)
  const newStop = startFlowPolling({
    currentJob: () => ({ status: 'completed' }), get: () => Promise.resolve({}),
    onFlow: () => updates.push('new'), onError: () => {},
    schedule: clock.schedule, cancel: clock.cancel,
  })
  resolveOld({})
  await flush()
  assert.deepEqual(updates, ['new'])
  assert.equal(clock.size, 0)
  newStop()
})
