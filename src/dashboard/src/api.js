// Gmail 수집 모듈 API (vite.config.js 프록시). 계약: src/gmail/docs/integration.md
const DOWN = 'Gmail 모듈에 연결하지 못했어요. 대시보드(npm run dev)와 수집 서버(src/gmail, 8765)가 둘 다 켜져 있는지 확인하세요.'

// 서버가 답을 못 한 경우의 오류 코드. 서버가 준 오류(authentication_required 등)와 화면에서 구분하려고 붙임
export const UNREACHABLE = 'server_unreachable'

export async function gmail(path, csrf, { method = 'POST', body: payload } = {}) {
  const options = csrf ? { method, headers: { 'X-CSRF-Token': csrf } } : undefined
  if (options && payload !== undefined) {
    options.headers['Content-Type'] = 'application/json'
    options.body = JSON.stringify(payload)
  }
  // fetch 자체 실패 = dev 서버가 꺼짐. 502 = dev 서버는 켜졌는데 수집 서버가 꺼짐
  const res = await fetch(path, options)
    .catch(() => { throw Object.assign(new Error(DOWN), { code: UNREACHABLE }) })
  const body = await res.json().catch(() => ({}))
  // 오류 본문이 없으면(프록시의 502 등) 수집 서버가 답하지 못한 것
  if (!res.ok) throw Object.assign(new Error(body.error?.message ?? DOWN), { code: body.error ? body.error.code : UNREACHABLE })
  return body
}

export async function updateMailVerdict(id, verdict) {
  const { csrf_token } = await gmail('/api/session')
  return gmail(`/api/mails/${encodeURIComponent(id)}/verdict`, csrf_token, { method: 'PUT', body: { verdict } })
}

export function toExperimentRow(job) {
  const registered = new Date(job.created_at * 1000)
  return {
    id: `experiment:${job.id}`,
    uploaded_mail: true,
    subject: job.subject?.trim() || '(제목 없음)',
    received_at: Number.isFinite(registered.getTime()) ? registered.toISOString() : null,
    dynamic: job,
    status: 'ok',
    evidence: [],
    missing_parts: [],
  }
}

// 이미 로그인(Gmail 연결)된 세션인지. 재연결이 필요하면 로그인 안 된 것으로 봄. 서버가 꺼져 있으면 false
export const isLoggedIn = () => gmail('/api/session').then((s) => s.authenticated && !s.needs_reconnect).catch(() => false)

export async function dynamic(path, { method = 'GET', body, signal } = {}) {
  const headers = {}
  if (method !== 'GET') {
    headers['X-CSRF-Token'] = (await gmail('/api/session')).csrf_token
    if (body !== undefined) headers['Content-Type'] = 'application/json'
  }
  const res = await fetch('/api/dynamic' + path, { method, headers, signal,
    body: body === undefined ? undefined : JSON.stringify(body) }).catch((error) => {
    if (error.name === 'AbortError') throw error
    throw Object.assign(new Error(DOWN), { code: UNREACHABLE })
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw Object.assign(new Error(data.error?.message ?? DOWN), { code: data.error?.code, status: res.status })
  return data
}

// 수집 메타데이터(GET /api/mails) -> 대시보드 행 모양(schema.sql 의 scans).
// m.detection 은 수집 서버가 정적 탐지기를 돌린 결과. null 이면 탐지기 미설정이라 검사 전(pending).
// 근거·LLM 점수는 아직 없음
export const toRow = (m) => {
  const d = m.detection
  const scanned = d?.status === 'ok'
  const excluded = m.attachments.filter((attachment) => attachment.pdf_status !== 'parsed').length
  const failedPdfs = (d?.pdf_results ?? []).filter((result) => result.status === 'failed').length
  const missing = [
    ...m.warnings.filter((w) => w !== 'attachment_content_not_analyzed'), // 첨부는 아래 문장으로
    ...(excluded ? [`첨부파일 ${excluded}개 (내용 검사 안 함)`] : []),
    ...(failedPdfs ? [`PDF ${failedPdfs}개 (정적 검사 실패)`] : []),
  ]
  return {
    id: m.id,
    body_hash: m.body_hash,
    dynamic: m.dynamic ?? null,
    attachments: m.attachments,
    pdf_results: d?.pdf_results ?? [],
    gmail_message_id: m.id,
    sender: m.sender,
    subject: m.subject,
    received_at: m.received_at,
    manual_verdict: m.manual_verdict ?? null,
    pending: !d,
    status: m.body_hash == null || d?.status === 'failed' ? 'failed' : m.truncated || missing.length ? 'incomplete' : 'ok',
    status_detail: m.body_hash == null ? '메일 본문을 가져오지 못했어요.' : d?.status === 'failed' ? '탐지 중 오류가 났어요.' : null,
    missing_parts: missing,
    static_score: scanned ? d.static_score : null, llm_score: null,
    final_score: scanned ? d.static_score : null, verdict: scanned ? d.verdict : null,
    types: [], evidence: [], llm_reason: null,
    // 판정 근거 표시용. 소수 한 자리라 기준(5%) 바로 아래 값이 반올림돼 "5% · 5% 미만"으로 보이지 않음
    static_pct: scanned && d.probability != null ? Math.round(d.probability * 1000) / 10 : null,
    thresholds: scanned ? d.thresholds ?? null : null,
    static_source: scanned ? d.source ?? null : null,
  }
}

// A missing body hash is the connector's unavailable-mail placeholder, not a collected mail.
export const collectedMailRows = (messages) => messages.filter((m) => m.body_hash != null).map(toRow)

// PDF 결과는 첨부파일 인덱스로 연결하고 메일 본문 판정과 따로 표시한다.
export function pdfResultLabel(results, attachmentIndex) {
  const result = results?.find((item) => item.attachment_index === attachmentIndex)
  if (!result) return 'PDF 정적 검사 결과 없음'
  if (result.status !== 'ok') return 'PDF 정적 검사 실패'
  const label = { safe: '정상', suspicious: '의심', danger: '위험' }[result.verdict]
  if (!label) return 'PDF 정적 검사 결과 없음'
  return `PDF 정적 검사 · ${label}${result.static_score == null ? '' : ` · ${result.static_score}점`}`
}

// "정적 8% · 의심 기준 5% 이상 …" 한 줄. 판정은 다시 계산하지 않고 이미 나온 verdict 를 설명만 함
export function scoreReason(r) {
  const t = r.thresholds
  if (!t || r.static_pct == null || !r.verdict) return null
  const source = r.static_source === 'pdf' ? 'PDF 정적' : '정적'
  const base = `${source} ${r.static_pct}% · ` + {
    danger: `위험 기준 ${t.danger}% 이상이라 위험이에요.`,
    suspicious: `의심 기준 ${t.suspicious}% 이상, 위험 기준 ${t.danger}% 미만이라 의심이에요.`,
    safe: `의심 기준 ${t.suspicious}% 미만이라 정상이에요.`,
  }[r.verdict]
  return r.dynamic?.observation === 'not_observed' && r.verdict !== 'safe'
    ? `${base} 동적 검사 미관찰은 이 판정을 바꾸지 않아요.` : base
}
