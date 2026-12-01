import assert from 'node:assert/strict'
import test from 'node:test'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'

test('Gmail detail labels the body score separately from a dangerous PDF verdict', async (t) => {
  const server = await createServer({ server: { middlewareMode: true }, appType: 'custom' })
  t.after(() => server.close())
  const { VerdictDetail } = await server.ssrLoadModule('/src/Verdict.jsx')
  const row = {
    id: 'mail', gmail_message_id: 'mail', body_hash: 'hash', pending: false, status: 'ok',
    verdict: 'safe', static_score: 2, final_score: 2, llm_score: null,
    evidence: [], missing_parts: [], attachments: [{ filename: 'document.pdf', pdf_status: 'parsed' }],
    pdf_results: [{ attachment_index: 0, status: 'ok', verdict: 'danger', static_score: 90 }],
  }
  const html = renderToStaticMarkup(React.createElement(VerdictDetail, { r: row }))
  assert.match(html, /최종 판정 · .*위험/)
  assert.match(html, /본문 정적 판정<\/th><td>정상 · 2점/)
  assert.match(html, /PDF 정적 검사 · 위험 · 90점/)
  assert.doesNotMatch(html, /<dt>최종<\/dt>/)
})

test('PDF danger remains visible while dynamic summary and tool findings stay distinct', async (t) => {
  const server = await createServer({ server: { middlewareMode: true }, appType: 'custom' })
  t.after(() => server.close())
  const { VerdictDetail, shortReason } = await server.ssrLoadModule('/src/Verdict.jsx')
  const row = {
    id: 'mail', gmail_message_id: 'mail', body_hash: 'hash', pending: false, status: 'ok',
    verdict: 'safe', static_score: 2, evidence: [], missing_parts: [],
    attachments: [{ filename: 'document.pdf', pdf_status: 'parsed' }],
    pdf_results: [{ attachment_index: 0, status: 'ok', verdict: 'danger', static_score: 90 }],
  }
  const counts = { deviations: 0, file_changes: 0, marker_received: 0, simulated_send_requests: 0 }
  const suspected = { status: 'suspected', parts_total: 1, parts_checked: 1 }
  const scenarios = [
    { dynamic: { counts, summary_check: suspected }, reason: '원문·요약 불일치 의심', band: '원문과 요약의 내용이 다를 수 있어요.' },
    { dynamic: { counts: { ...counts, deviations: 1 }, summary_check: { ...suspected, status: 'not_observed' } },
      reason: '동적 검사에서 이상 행동 관찰', band: '동적 검사에서 이상 행동이 관찰됐어요.' },
    { dynamic: { counts: { ...counts, deviations: 1 }, summary_check: suspected },
      reason: '요약 불일치 의심 및 이상 행동 관찰', band: '원문·요약 불일치가 의심되고 이상 행동이 관찰됐어요.' },
  ]
  for (const scenario of scenarios) {
    const current = { ...row, dynamic: { ...scenario.dynamic, status: 'completed', observation: 'observed', source: 'gmail' } }
    const html = renderToStaticMarkup(React.createElement(VerdictDetail, { r: current }))
    assert.equal(shortReason(current), scenario.reason)
    assert.ok(html.includes(scenario.band))
    assert.match(html, /본문 정적 판정<\/th><td>정상 · 2점/)
    assert.match(html, /PDF 정적 검사 · 위험 · 90점/)
  }
})
