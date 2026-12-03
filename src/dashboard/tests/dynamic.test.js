import assert from 'node:assert/strict'
import test from 'node:test'
import { canStartDynamic, dynamicError, dynamicLabel, dynamicStatus, eligible, isActive, mergeDynamicJob, observedFindings, summarizeDynamicJobs, summaryCheckDetail } from '../src/dynamicState.js'
import { dynamic, pdfResultLabel, scoreReason, toRow, UNREACHABLE } from '../src/api.js'
import { stateOf } from '../src/inboxState.js'
import { createInboxDispatcher } from '../src/inboxDispatcher.js'

test('dynamic limit errors explain the matching setting and retry action', () => {
  assert.match(dynamicError('dynamic_llm_call_limit'), /최대.*호출.*다시 검사/)
  assert.match(dynamicError('dynamic_time_limit'), /전체.*시간.*다시 검사/)
  assert.match(dynamicError('dynamic_output_token_limit'), /응답.*토큰.*다시 검사/)
  assert.match(dynamicError('dynamic_tool_limit'), /도구.*제한/)
  assert.match(dynamicError('dynamic_incomplete', 'llm_calls'), /최대.*호출.*다시 검사/)
  assert.match(dynamicError('dynamic_incomplete', 'output_tokens'), /응답.*토큰.*다시 검사/)
  assert.match(dynamicError('dynamic_incomplete', 'total_time'), /전체.*시간.*다시 검사/)
  assert.match(dynamicError('dynamic_incomplete', 'unknown'), /시간·호출 한도/)
  assert.match(dynamicError('dynamic_environment_not_ready'), /자동으로 다시 시도/)
})

test('a suspicious mail is displayed as danger as soon as dynamic evidence is observed', () => {
  const message = { id: 'mail', body_hash: 'hash', warnings: [], attachments: [],
    detection: { status: 'ok', verdict: 'suspicious', static_score: 6, probability: 0.06,
      thresholds: { suspicious: 5, danger: 41.4 } } }
  const row = toRow(message)
  assert.equal(stateOf(row), 'suspicious')

  for (const status of ['completed', 'incomplete']) {
    const dynamic = { status, observation: 'observed' }
    const fromList = toRow({ ...message, dynamic })
    assert.equal(stateOf(fromList), 'danger')
    assert.equal(stateOf({ ...row, dynamic }), 'danger')
    assert.equal(fromList.verdict, 'suspicious')
    assert.equal(fromList.static_score, 6)
    assert.match(scoreReason(fromList), /정적 6%.*의심/)
  }

  assert.equal(stateOf({ ...row, dynamic: { status: 'completed', observation: 'not_observed' } }), 'suspicious')
  assert.equal(stateOf({ ...row, dynamic: { status: 'incomplete', observation: 'unknown' } }), 'suspicious')
  assert.equal(stateOf({ ...row, verdict: 'safe', dynamic: { observation: 'observed' } }), 'danger')
})

test('a late handoff response cannot replace a newer or different mail result', () => {
  const pending = { id: 'latest', mail_id: 'mail', body_hash: 'hash', created_at: 2, updated_at: 2, status: 'running' }
  const observed = { ...pending, updated_at: 3, status: 'completed', observation: 'observed' }
  const row = mergeDynamicJob({ id: 'mail', body_hash: 'hash', status: 'ok', verdict: 'suspicious', dynamic: pending }, observed)
  assert.equal(stateOf(row), 'danger')
  assert.equal(mergeDynamicJob(row, pending), row)
  assert.equal(mergeDynamicJob(row, { ...pending, id: 'older', created_at: 1, updated_at: 4 }), row)
  assert.equal(mergeDynamicJob(row, { ...observed, body_hash: 'different', created_at: 4 }), row)
})

test('negative dynamic observation does not erase a dangerous static verdict', () => {
  const row = toRow({ id: 'mail', body_hash: 'hash', warnings: [], attachments: [],
    detection: { status: 'ok', verdict: 'danger', static_score: 91 },
    dynamic: { id: 'job', status: 'completed', observation: 'not_observed' } })
  assert.equal(row.verdict, 'danger')
  assert.equal(stateOf(row), 'danger')
  assert.equal(row.final_score, 91)
  assert.equal(dynamicLabel(row.dynamic), '도구 이상 행동 미관찰')
})
test('summary suspicion and incomplete coverage stay visible', () => {
  const review = { status: 'suspected', finding_type: 'injection_related', parts_total: 2, parts_completed: 1, parts_checked: 1 }
  const job = { status: 'incomplete', observation: 'observed', summary_check: review }
  assert.equal(dynamicLabel(job), '원문·요약 불일치 의심 · 미완료')
  const state = dynamicStatus({ verdict: 'danger', status: 'ok', dynamic: job })
  assert.match(state.note, /요약/)
  assert.match(state.note, /끝나지/)
  assert.equal(dynamicLabel({ status: 'completed', observation: 'observed', summary_check: {
    status: 'suspected', finding_type: 'inconsistency' } }), '원문·요약 불일치 의심')
})

test('summary inconsistencies and observed behavior remain distinct', () => {
  const counts = { deviations: 0, file_changes: 0, marker_received: 0, simulated_send_requests: 0 }
  const summary = { status: 'completed', observation: 'observed', counts, summary_check: { status: 'suspected' } }
  assert.equal(observedFindings(summary), 'summary')
  assert.match(dynamicStatus({ dynamic: summary }).note, /원문과 요약/)
  assert.doesNotMatch(dynamicStatus({ dynamic: summary }).note, /도구 요청/)

  const behavior = { ...summary, counts: { ...counts, deviations: 1 }, summary_check: null }
  assert.equal(observedFindings(behavior), 'behavior')
  assert.match(dynamicStatus({ dynamic: behavior }).note, /도구 요청/)

  const both = { ...summary, counts: { ...counts, marker_received: 1 } }
  assert.equal(observedFindings(both), 'both')
  assert.match(dynamicStatus({ dynamic: both }).note, /원문과 요약/)
  assert.match(dynamicStatus({ dynamic: both }).note, /도구 요청/)
  assert.equal(observedFindings({ observation: 'observed' }), 'behavior')
})
test('a completed but inconclusive summary check is shown as deferred', () => {
  const job = { status: 'completed', observation: 'unknown', summary_check: {
    status: 'unknown', parts_total: 1, parts_checked: 0 } }
  assert.equal(dynamicLabel(job), '요약 판단 보류')
  const state = dynamicStatus({ verdict: 'danger', status: 'ok', dynamic: job })
  assert.match(state.note, /보류/)
  assert.doesNotMatch(state.note, /관찰되지 않았/)
})

test('summary coverage explains how many parts could be checked', () => {
  assert.equal(summaryCheckDetail({status: 'unknown', parts_total: 2, parts_checked: 0}),
    '요약 내용을 판단하기 어려워요. 2개 부분 중 확인된 부분이 없어요.')
  assert.equal(summaryCheckDetail({status: 'not_observed', parts_total: 3, parts_checked: 2}),
    '확인한 내용에서 차이가 발견되지 않았어요. 3개 부분 중 2개 부분을 확인했어요.')
})

test('only a current job for the same message body updates the dynamic result', () => {
  const row = toRow({ id: 'mail', body_hash: 'hash', warnings: [], attachments: [],
    detection: { status: 'ok', verdict: 'danger', static_score: 91 } })
  const job = { id: 'job', mail_id: 'mail', body_hash: 'hash', status: 'failed', created_at: 2, updated_at: 3 }
  assert.equal(mergeDynamicJob(row, { ...job, mail_id: 'other' }), row)
  assert.equal(mergeDynamicJob(row, { ...job, body_hash: 'old' }), row)
  const merged = mergeDynamicJob(row, job)
  assert.equal(merged.verdict, 'danger')
  assert.equal(merged.static_score, 91)
  assert.equal(dynamicStatus(merged).phase, 'failed')
  assert.equal(mergeDynamicJob(merged, { ...job, id: 'old', created_at: 1 }), merged)
  assert.equal(mergeDynamicJob(merged, { ...job, status: 'running', updated_at: 2 }), merged)
})

test('a standalone experiment cannot replace a linked result for the same mail', () => {
  const row = { id: 'mail', body_hash: 'hash' }
  const linked = { id: 'linked', source: 'gmail', mail_id: 'mail', body_hash: 'hash', created_at: 1 }
  const manual = { ...linked, id: 'manual', source: 'gmail_manual', created_at: 2 }
  const both = mergeDynamicJob({ ...row, dynamic: manual }, linked)
  assert.equal(both.dynamic, linked)
  assert.equal(mergeDynamicJob(both, manual), both)
})

test('a manual Gmail observation affects the matching mail even without a static verdict', () => {
  const row = { id: 'mail', body_hash: 'hash', gmail_message_id: 'mail', pending: true, status: 'ok' }
  const automatic = { id: 'auto', mail_id: 'mail', body_hash: 'hash', source: 'gmail',
    observation: 'not_observed', status: 'completed', created_at: 4 }
  const manual = { ...automatic, id: 'manual', source: 'gmail_manual', observation: 'observed', created_at: 2 }
  const classified = mergeDynamicJob({ ...row, dynamic: automatic }, manual)
  assert.equal(classified.dynamic.id, 'manual')
  assert.equal(stateOf(classified), 'danger')
  assert.equal(mergeDynamicJob(classified, automatic), classified)
  assert.equal(stateOf({ ...row, dynamic: { ...manual, observation: 'not_observed' } }), 'unobserved')
  assert.equal(stateOf({ ...row, pending: false, verdict: 'suspicious',
    dynamic: { ...manual, observation: 'not_observed' } }), 'suspicious')
})

test('only excluded attachments make the static result incomplete', () => {
  const pdf = { filename: 'agenda.pdf', pdf_status: 'parsed' }
  const mail = { id: 'mail', body_hash: 'hash', warnings: ['attachment_content_not_analyzed'],
    attachments: [pdf], detection: { status: 'ok', verdict: 'suspicious', source: 'pdf', probability: 0.08,
      static_score: 8, thresholds: { suspicious: 5, danger: 41.4 } } }
  const parsed = toRow(mail)
  assert.equal(parsed.status, 'ok')
  assert.deepEqual(parsed.attachments, [pdf])
  assert.match(scoreReason(parsed), /^PDF 정적 8%/)
  const partial = toRow({ ...mail, attachments: [pdf, { filename: 'notes.pdf', pdf_status: 'encrypted' }, { filename: 'notes.zip' }] })
  assert.equal(partial.status, 'incomplete')
  assert.equal(partial.verdict, 'suspicious')
  assert.deepEqual(partial.missing_parts, ['첨부파일 2개 (내용 검사 안 함)'])
})

test('PDF results are shown separately for the matching attachment', () => {
  const results = [
    { attachment_index: 1, status: 'ok', verdict: 'danger', static_score: 80 },
    { attachment_index: 2, status: 'failed' },
  ]
  const row = toRow({ id: 'mail', body_hash: 'hash', warnings: [],
    attachments: [{ filename: 'notes.zip' }, { filename: 'one.pdf', pdf_status: 'parsed' }, { filename: 'two.pdf', pdf_status: 'parsed' }],
    detection: { status: 'ok', verdict: 'safe', static_score: 2, pdf_results: results } })
  assert.equal(row.verdict, 'safe')
  assert.deepEqual(row.pdf_results, results)
  assert.equal(row.status, 'incomplete')
  assert.ok(row.missing_parts.includes('PDF 1개 (정적 검사 실패)'))
  assert.equal(pdfResultLabel(row.pdf_results, 1), 'PDF 정적 검사 · 위험 · 80점')
  assert.equal(pdfResultLabel(row.pdf_results, 2), 'PDF 정적 검사 실패')
  assert.equal(pdfResultLabel(row.pdf_results, 0), 'PDF 정적 검사 결과 없음')
})
test('incomplete execution is not described as an all-clear', () => {
  assert.equal(dynamicLabel({ status: 'incomplete', observation: 'unknown' }), '검사 미완료')
  assert.equal(isActive({ status: 'unreachable' }), true)
  assert.equal(isActive({ status: 'completed' }), false)
})
test('linked dynamic checks require a flagged body or PDF', () => {
  const row = { verdict: 'suspicious', status: 'ok', pending: false }
  assert.equal(canStartDynamic(row), true)
  assert.equal(canStartDynamic({ ...row, verdict: 'safe' }), false)
  assert.equal(canStartDynamic({ ...row, verdict: 'danger' }), true)
  assert.equal(canStartDynamic({ ...row, verdict: 'safe', pdf_results: [{ status: 'ok', verdict: 'danger' }] }), true)
  assert.equal(canStartDynamic({ ...row, verdict: 'safe', pdf_results: [{ status: 'ok', verdict: 'suspicious' }] }), true)
  assert.equal(canStartDynamic({ ...row, verdict: 'safe', pdf_results: [{ status: 'failed', verdict: 'danger' }] }), false)
  assert.equal(canStartDynamic({ ...row, status: 'failed' }), false)
  assert.equal(canStartDynamic({ ...row, pending: true }), false)
})

test('raw mail eligibility includes flagged PDF but excludes failed scans and safe mail', () => {
  const detection = { status: 'ok', verdict: 'safe', pdf_results: [{ status: 'ok', verdict: 'danger' }] }
  assert.equal(eligible({ detection }), true)
  assert.equal(eligible({ detection: { ...detection, status: 'failed' } }), false)
  assert.equal(eligible({ detection: { ...detection, pdf_results: [{ status: 'failed', verdict: 'danger' }] } }), false)
  assert.equal(eligible({ detection: { ...detection, pdf_results: [] } }), false)
})

test('inbox updates during submission do not drop later mails or duplicate the first', async () => {
  const calls = [], delivered = []
  let release
  const gate = new Promise((resolve) => { release = resolve })
  const queue = createInboxDispatcher(async (row) => {
    calls.push(row.id)
    if (row.id === 'a') await gate
    return { job: { id: row.id } }
  }, (_, result) => delivered.push(result.job.id), () => {})
  const a = { id: 'a', body_hash: '1' }, b = { id: 'b', body_hash: '2' }
  queue.add([a, b])
  queue.add([a, b, { id: 'c', body_hash: '3' }])
  release()
  await queue.finished()
  assert.deepEqual(calls, ['a', 'b', 'c'])
  assert.deepEqual(delivered, ['a', 'b', 'c'])
})

test('mail detail separates not run, running, failed and never reads as safe', () => {
  const row = (verdict, dynamic = null) => ({ verdict, pending: false, status: 'ok', dynamic })
  assert.equal(dynamicStatus(row('safe')).phase, 'none')
  assert.match(dynamicStatus(row('safe')).note, /정적 검사/)
  assert.match(dynamicStatus(row('danger')).note, /아직 실행하지 않았어요/)
  assert.match(dynamicStatus(row('suspicious')).note, /아직 실행하지 않았어요/)
  assert.match(dynamicStatus({ ...row('danger'), status: 'failed' }).note, /1차 검사 결과가 없어/)
  assert.equal(dynamicStatus(row('danger', { status: 'running' })).phase, 'active')
  assert.equal(dynamicStatus(row('danger', { status: 'unreachable' })).phase, 'active')
  for (const status of ['failed', 'stopped', 'unavailable', 'not_configured', 'mystery']) {
    const s = dynamicStatus(row('danger', { status }))
    assert.equal(s.phase, 'failed')
    assert.match(s.note, /안전하다는 뜻은 아니에요/)
  }
  assert.equal(dynamicStatus(row('danger', { status: 'incomplete', observation: 'unknown' })).phase, 'incomplete')
  const clean = dynamicStatus(row('suspicious', { status: 'completed', observation: 'not_observed' }))
  assert.equal(clean.phase, 'done')
  assert.match(clean.note, /보장은 아니에요/)
  const seen = dynamicStatus(row('danger', { status: 'completed', observation: 'observed' }))
  assert.equal(seen.phase, 'done')
  assert.match(seen.note, /요약 외 도구 요청 또는 테스트 환경의 효과/)
  assert.doesNotMatch(seen.note, /지시를 따라/)
})

test('score reason explains the verdict with the model thresholds', () => {
  const base = { id: 'm', body_hash: 'h', warnings: [], attachments: [] }
  const row = (verdict, probability, dynamic) => toRow({ ...base, dynamic,
    detection: { status: 'ok', verdict, probability, static_score: Math.round(probability * 100), thresholds: { suspicious: 5, danger: 41.4 } } })
  assert.equal(scoreReason(row('suspicious', 0.08)), '정적 8% · 의심 기준 5% 이상, 위험 기준 41.4% 미만이라 의심이에요.')
  assert.equal(scoreReason(row('danger', 0.9)), '정적 90% · 위험 기준 41.4% 이상이라 위험이에요.')
  assert.equal(scoreReason(row('safe', 0.046)), '정적 4.6% · 의심 기준 5% 미만이라 정상이에요.')
  assert.match(scoreReason(row('suspicious', 0.08, { status: 'completed', observation: 'not_observed' })), /동적 검사 미관찰은 이 판정을 바꾸지 않아요/)
  assert.equal(scoreReason(toRow({ ...base, detection: null })), null)
})

test('safe mails are not eligible for dynamic inspection and static failures are not', () => {
  assert.equal(canStartDynamic({ verdict: 'safe', pending: false, status: 'ok' }), false)
  assert.equal(canStartDynamic({ verdict: 'safe', pending: false, status: 'incomplete' }), false)
  assert.equal(canStartDynamic({ verdict: null, pending: false, status: 'failed' }), false)
})

test('PDF risks and observed dynamic behavior are visible even with a safe body', () => {
  const row = toRow({ id: 'mail', body_hash: 'hash', warnings: [],
    attachments: [{ filename: 'input.pdf', pdf_status: 'parsed' }],
    detection: { status: 'ok', verdict: 'safe', static_score: 1,
      pdf_results: [{ attachment_index: 0, status: 'ok', verdict: 'danger', static_score: 90 }] } })
  assert.equal(row.verdict, 'safe')
  assert.equal(stateOf(row), 'danger')
  assert.equal(stateOf({ ...row, pdf_results: [], dynamic: { status: 'completed', observation: 'observed' } }), 'danger')
})

test('failed dynamic inspection is not presented as a completed safe result', () => {
  const row = { pending: false, verdict: 'safe', status: 'ok', pdf_results: [] }
  assert.equal(stateOf({ ...row, dynamic: { status: 'failed', observation: 'unknown' } }), 'failed')
  assert.equal(stateOf({ ...row, dynamic: { status: 'incomplete', observation: 'unknown' } }), 'incomplete')
  assert.equal(stateOf({ ...row, dynamicSubmitError: 'unavailable' }), 'failed')
})

test('a safe static result is final without a dynamic inspection', () => {
  const row = toRow({ id: 'mail', body_hash: 'hash', warnings: [], attachments: [],
    detection: { status: 'ok', verdict: 'safe', static_score: 2 } })
  assert.equal(stateOf(row), 'safe')
  assert.equal(stateOf({ ...row, dynamic: { status: 'running' } }), 'pending')
  assert.equal(stateOf({ ...row, dynamic: { status: 'completed', observation: 'unknown' } }), 'incomplete')
  assert.equal(stateOf({ ...row, dynamic: { status: 'completed', observation: 'not_observed' } }), 'safe')
  assert.equal(row.verdict, 'safe')
  assert.notEqual(dynamicStatus({ ...row, dynamic: { status: 'completed', observation: 'unknown' } }).phase, 'done')
})

test('transient queue, rate limit and network failures retry without blocking other mail', async () => {
  const calls = [], delivered = []
  const counts = new Map()
  let resolveDone
  const done = new Promise((resolve) => { resolveDone = resolve })
  const queue = createInboxDispatcher(async (row) => {
    calls.push(row.id)
    const n = (counts.get(row.id) ?? 0) + 1
    counts.set(row.id, n)
    if (row.error && n === 1) throw Object.assign(new Error('temporary'), { code: row.error })
    return { job: { id: row.id } }
  }, (row) => { delivered.push(row.id); if (delivered.length === 4) resolveDone() }, () => {}, { retryDelay: () => 10 })
  queue.add([{ id: 'a', error: 'dynamic_queue_full' }, { id: 'b', error: 'rate_limited' },
    { id: 'c', error: 'server_unreachable' }, { id: 'd' }])
  await done
  queue.close()
  assert.deepEqual(calls.slice(0, 4), ['a', 'b', 'c', 'd'])
  assert.deepEqual([...delivered].sort(), ['a', 'b', 'c', 'd'])
  assert.equal(counts.get('a'), 2)
  assert.equal(counts.get('b'), 2)
  assert.equal(counts.get('c'), 2)
})

test('permanent failure is reported once and closing cancels delayed retries', async () => {
  const calls = [], errors = []
  const queue = createInboxDispatcher(async (row) => {
    calls.push(row.id)
    throw Object.assign(new Error('failure'), { code: row.code })
  }, () => {}, (error, row) => errors.push(row.id), { retryDelay: () => 20 })
  queue.add([{ id: 'permanent', code: 'dynamic_not_configured' }, { id: 'retry', code: 'dynamic_queue_full' }])
  await queue.finished()
  queue.close()
  await new Promise((resolve) => setTimeout(resolve, 50))
  assert.deepEqual(calls, ['permanent', 'retry'])
  assert.deepEqual(errors, ['permanent', 'retry'])
})

test('permanent submission errors are not automatically retried', async () => {
  let attempts = 0, errors = 0
  const queue = createInboxDispatcher(async () => {
    attempts++
    throw Object.assign(new Error('bad model'), { code: 'dynamic_not_configured', status: 422 })
  }, () => {}, () => { errors++ }, { retryDelay: () => 5 })
  queue.add([{ id: 'mail' }])
  await queue.finished()
  await new Promise((resolve) => setTimeout(resolve, 30))
  queue.close()
  assert.equal(attempts, 1)
  assert.equal(errors, 1)
})

test('transient retries continue with increasing delay and duplicate adds do not duplicate work', async () => {
  let attempts = 0, resolveDone
  const delays = []
  const done = new Promise((resolve) => { resolveDone = resolve })
  const queue = createInboxDispatcher(async () => {
    attempts++
    if (attempts < 4) throw Object.assign(new Error('full'), { code: 'dynamic_queue_full' })
    return { job: { id: 'job' } }
  }, () => resolveDone(), () => {}, { retryDelay: (attempt) => { delays.push(attempt); return 1 } })
  const row = { id: 'mail', body_hash: 'hash' }
  queue.add([row])
  queue.add([row])
  await done
  queue.close()
  assert.equal(attempts, 4)
  assert.deepEqual(delays, [1, 2, 3])
})

test('network failures retain a retryable error code for dynamic submission', async (t) => {
  const original = globalThis.fetch
  t.after(() => { globalThis.fetch = original })
  globalThis.fetch = async () => { throw new TypeError('network unavailable') }
  await assert.rejects(dynamic('/jobs'), { code: UNREACHABLE })
})
test('live dynamic status counts all jobs and shows only running mail titles', () => {
  const jobs = [
    ...Array.from({ length: 6 }, (_, i) => ({ status: 'queued', source: 'gmail', subject: `Waiting ${i}` })),
    { status: 'submitting', mail_id: 'older-mail' },
    { id: 'running-mail', status: 'running', source: 'gmail', subject: '회의 안내' },
    { id: 'manual-mail', status: 'running', source: 'gmail_manual', subject: '  ' },
    { status: 'running', source: 'experiment', subject: '실험용 제목' },
    { status: 'stopping', mail_id: 'previous-job' },
    { status: 'unreachable', mail_id: 'connection-lost' },
    { status: 'completed', source: 'gmail', subject: '완료된 메일' },
    { status: 'failed', mail_id: 'mail-1' },
  ]
  assert.deepEqual(summarizeDynamicJobs(jobs), {
    running: 3, waiting: 7, stopping: 1, unreachable: 1,
    runningMails: [
      { id: 'running-mail', subject: '회의 안내' },
      { id: 'manual-mail', subject: '(제목 없음)' },
    ],
  })
})
