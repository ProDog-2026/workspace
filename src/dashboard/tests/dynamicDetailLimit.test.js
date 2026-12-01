import assert from 'node:assert/strict'
import test from 'node:test'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'

test('old incomplete job displays the limit saved in its result', async (t) => {
  const server = await createServer({ server: { middlewareMode: true }, appType: 'custom' })
  t.after(() => server.close())
  const { DynamicResult } = await server.ssrLoadModule('/src/DynamicDetails.jsx')
  const job = { status: 'incomplete', observation: 'unknown', error_code: 'dynamic_incomplete' }
  const result = {
    completion: 'limit_reached', incomplete: true, limit_kind: 'llm_calls',
    verification_status: 'completed', verification_errors: [], deviations: [],
    effects: { file_changes: [], marker_received: [], simulated_send_requests: [] },
  }
  const html = renderToStaticMarkup(React.createElement(DynamicResult, { job, result }))
  assert.match(html, /최대 LLM 호출 횟수에 도달했습니다/)
  assert.match(html, /현재 설정으로 다시 검사하세요/)
})
