// A render/update never cancels the rest of the batch. Only unmount closes it.
const TRANSIENT = new Set(['dynamic_queue_full', 'rate_limited', 'server_unreachable', 'dynamic_unavailable'])
const retryable = (error) => TRANSIENT.has(error?.code) || [429, 502, 503, 504].includes(error?.status)
const backoff = (attempt) => Math.min(60000, 1000 * 2 ** Math.min(attempt - 1, 6)) * (0.9 + Math.random() * 0.1)

export function createInboxDispatcher(submit, onResult, onError, { retryDelay = backoff } = {}) {
  const seen = new Set(), waiting = [], timers = new Set()
  let closed = false, running = null
  const drain = async () => {
    while (!closed && waiting.length) {
      const { row, attempt } = waiting.shift()
      try { const result = await submit(row); if (!closed) onResult(row, result) }
      catch (error) {
        if (closed) continue
        const retry = retryable(error)
        onError(error, row, retry)
        if (retry) {
          const timer = setTimeout(() => {
            timers.delete(timer)
            if (!closed) { waiting.push({ row, attempt: attempt + 1 }); kick() }
          }, retryDelay(attempt + 1))
          timers.add(timer)
        }
      }
    }
  }
  const kick = () => {
    if (!running && !closed && waiting.length) running = drain().finally(() => { running = null; kick() })
  }
  return {
    add(rows) {
      for (const row of rows) {
        const key = row.id + ':' + row.body_hash
        if (!seen.has(key)) { seen.add(key); waiting.push({ row, attempt: 0 }) }
      }
      kick()
    },
    close() { closed = true; waiting.length = 0; for (const timer of timers) clearTimeout(timer); timers.clear() },
    finished() { return running ?? Promise.resolve() },
  }
}
