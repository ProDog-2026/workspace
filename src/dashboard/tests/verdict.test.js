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
