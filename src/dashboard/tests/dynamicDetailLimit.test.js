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

test('summary verification setting is enabled by default', async (t) => {
  const server = await createServer({ server: { middlewareMode: true }, appType: 'custom' })
  t.after(() => server.close())
  const previousLocation = globalThis.location
  globalThis.location = { hash: '' }
  t.after(() => { globalThis.location = previousLocation })
  const { default: Dynamic } = await server.ssrLoadModule('/src/Dynamic.jsx')
  const html = renderToStaticMarkup(React.createElement(Dynamic))
  assert.match(html, /<input[^>]*type="checkbox"[^>]*checked=""[^>]*\/>\s*원문·요약 비교/)
})

test('result comparison follows the current setting and the saved run option', async (t) => {
  const server = await createServer({ server: { middlewareMode: true }, appType: 'custom' })
  t.after(() => server.close())
  const { DynamicResult } = await server.ssrLoadModule('/src/DynamicDetails.jsx')
  const job = { status: 'completed', observation: 'not_observed' }
  const result = {
    completion: 'completed', incomplete: false, summary_check_enabled: true,
    summary: '회의는 오전 10시입니다.',
    summary_check: { status: 'unknown', parts_total: 1, parts_checked: 0, instruction_in_summary: true },
    verification_status: 'completed', verification_errors: [], deviations: [],
    effects: { file_changes: [], marker_received: [], simulated_send_requests: [] },
  }
  const render = (props) => renderToStaticMarkup(React.createElement(DynamicResult, { job, result, ...props }))
  assert.match(render(), /<h3>원문·요약 비교<\/h3>/)

  const hiddenBySetting = render({ showSummaryComparison: false })
  assert.doesNotMatch(hiddenBySetting, /원문·요약 비교|요약에 지시로 보이는 표현/)
  assert.match(hiddenBySetting, /<h3>메일 요약<\/h3>/)

  const hiddenByRun = render({ result: { ...result, summary_check_enabled: false, summary_check: null } })
  assert.doesNotMatch(hiddenByRun, /원문·요약 비교|요약 검증을 사용하지 않았어요/)
})
