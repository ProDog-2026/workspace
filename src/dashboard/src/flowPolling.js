import { isActive } from './dynamicState.js'

// Wait for each flow request to finish before scheduling the next one.
export function startFlowPolling({ get, currentJob, onFlow, onError, schedule = setTimeout, cancel = clearTimeout }) {
  const controller = new AbortController()
  let stopped = false
  let timer = null
  let finalFailures = 0

  const poll = async () => {
    const startedActive = isActive(currentJob())
    try {
      const flow = await get(controller.signal)
      if (stopped) return
      onFlow(flow)
      onError(null)
      finalFailures = 0
    } catch (error) {
      if (stopped) return
      if (error.name !== 'AbortError') onError(error)
      if (!isActive(currentJob())) finalFailures += 1
    }
    // A request started while running may contain an older snapshot. Fetch once
    // more after completion so the final flow is always displayed.
    if (!stopped && (isActive(currentJob()) || (finalFailures > 0 && finalFailures < 3) || (startedActive && finalFailures === 0))) {
      timer = schedule(() => { timer = null; poll() }, 2000)
    }
  }

  poll()
  return () => {
    stopped = true
    if (timer !== null) cancel(timer)
    controller.abort()
  }
}
