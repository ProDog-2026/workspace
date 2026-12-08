import { useEffect, useId, useRef, useState } from 'react'
import { pdfResultLabel, scoreReason } from './api'
import { TYPES } from './rules'
import { Badge, CloseIcon, Mark, STATES, fmtShort, fmtTime, stateOf } from './ui'
import { canStartDynamic, dynamicError, dynamicStatus, observedFindings, summaryCheckDetail } from './dynamicState'
import { detectedStateOf, isPromoted, MAIL_VERDICTS, manualVerdictOf } from './inboxState'

// 항목별 한 줄 설명. "AI는 안 보이는 것도 읽는다"는 목록 위 한 줄(lead)에서 한 번만 말함
const EXPLAIN = {
  hidden_color: '글자색을 배경색과 같게 해서 안 보이게 했어요.',
  hidden_css: '화면에 안 나오게 숨겨 둔 영역이에요.',
  html_comment: '메일 화면엔 안 나오는 HTML 주석이에요.',
  zero_width: '안 보이는 문자를 끼워 넣어 단어 필터를 피했어요.',
  override: 'AI에게 원래 지시를 무시하라고 시키는 문장이에요.',
  exfil_link: 'AI가 이 주소를 불러오면 메일 내용이 밖으로 나갈 수 있어요.',
  encoded: 'Base64로 감춘 문장이에요. 풀면 AI에게 내리는 지시가 나와요.',
}

export const SUMMARY = {
  danger: '숨은 명령이 있어요. AI에게 맡기지 마세요.',
  suspicious: '공격일 수 있는 부분이 있어요. 확실하진 않아요.',
  safe: '검사한 범위에선 숨은 명령을 찾지 못했어요.',
  unobserved: '이번 동적 검사에서 이상 징후를 관찰하지 못했어요.',
  incomplete: '메일 일부 또는 동적 검사를 끝내지 못했어요.',
  failed: '오류가 나서 판정하지 못했어요.',
  pending: '검사가 아직 시작되지 않았거나 진행 중이에요.',
}

// 읽기 전용 앱: 사용자가 직접 할 일만 안내하고, 격리·차단 같은 기능은 약속하지 않음
export const ADVICE = {
  danger: ['AI에게 요약, 답장, 전달 맡기지 않기', '본문 링크와 이미지 열지 않기', '삭제나 스팸 신고는 Gmail에서 직접 하기'],
  suspicious: ['AI에게 맡기기 전에 찾은 부분 확인하기', '모르는 발신자면 요약 대신 원문 읽기'],
  safe: [],
  unobserved: [],
  incomplete: ['검사 못 한 부분은 안전한지 알 수 없음', '특히 첨부파일은 AI에게 맡기지 않기'],
  failed: ['판정이 나올 때까지 AI에게 맡기지 않기'],
  pending: ['판정이 나올 때까지 AI에게 맡기지 않기'],
}

// 근거가 없을 때 문구. 상세의 '찾은 부분' 칸과 판정 안내 표가 같이 씀 (상태별 뜻 유지)
export const NO_EVIDENCE = {
  danger: '짚어낼 문장이 없어요. 탐지 룰에 걸린 숨긴 글자나 주석은 없고, 문맥 분석에서만 위험으로 나왔어요.',
  suspicious: '짚어낼 문장이 없어요. 탐지 룰에 걸린 숨긴 글자나 주석은 없고, 문맥 분석에서만 의심으로 나왔어요.',
  safe: '숨긴 글자, HTML 주석, 지시 문구, 외부 전송 링크를 찾지 못했어요. 모든 수법을 잡는다고 장담할 수는 없어요.',
  unobserved: '이번 실험에서 이상 징후를 관찰하지 못했어요. 안전하다는 뜻은 아니에요.',
  incomplete: '가져온 부분에선 숨은 명령을 찾지 못했어요. 빠진 부분은 검사하지 않았어요.',
  failed: '분석이 끝나지 않아 근거가 없어요. 안전하다는 뜻은 아니에요.',
  pending: '검사가 아직 끝나지 않았어요. 안전하다는 뜻은 아니에요.',
}

export const typeName = (k) => TYPES[k] ?? k
export const shortType = (k) => typeName(k).replace(/\s*\(.*\)$/, '')

// 목록 한 줄 요약 ('일부만 검사'는 따로 태그로 붙임)
export function shortReason(r) {
  const state = detectedStateOf(r)
  if (state === 'failed') return r.status_detail ?? r.dynamicSubmitError ?? '검사 결과 없음'
  if (state === 'pending') return r.pending ? '정적 검사 전' : '동적 검사 대기·진행'
  if (isPromoted(r)) return {
    summary: '원문·요약 불일치 의심',
    behavior: '동적 검사에서 이상 행동 관찰',
    both: '요약 불일치 의심 및 이상 행동 관찰',
  }[observedFindings(r.dynamic)]
  if ((r.pdf_results ?? []).some((p) => p.status === 'ok' && p.verdict === state && state !== 'safe')) return 'PDF 정적 검사에서 탐지'
  if (r.evidence.length) return shortType(r.evidence[0].type) + (r.evidence.length > 1 ? ` 외 ${r.evidence.length - 1}곳` : '')
  if (state === 'incomplete') return r.missing_parts[0] ?? '동적 검사 미완료'
  if (state === 'safe') return '숨은 명령 없음'
  if (state === 'unobserved') return '동적 검사에서 이상 징후 미관찰'
  return '문맥 분석으로만 탐지'
}

export function MailTable({ rows, onSelect, empty = '해당하는 메일이 없어요.' }) {
  if (!rows.length) return <p className="empty">{empty}</p>
  return (
    <div className="table-scroll">
      <table className="list clickable">
        <colgroup><col className="w-state" /><col /><col className="w-from" /><col className="w-reason" /><col className="w-time" /></colgroup>
        <thead>
          <tr><th>판정</th><th>제목</th><th>보낸 사람</th><th>탐지 근거</th><th>{rows.some((r) => r.uploaded_mail) ? '받은·등록 시각' : '받은 시각'}</th></tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const s = stateOf(r)
            const automatic = detectedStateOf(r)
            const partial = r.status !== 'ok' && (automatic === 'danger' || automatic === 'suspicious')
            return (
              <tr key={r.id} onClick={() => onSelect(r)}>
                <td className="td-state"><Badge v={s} />{manualVerdictOf(r) && <small className="mail-manual-verdict">수동</small>}</td>
                {/* 클릭은 행(tr)으로 올라감. 버튼은 키보드 접근용 */}
                <td className="td-subj"><button type="button" className="subj">{r.subject}</button></td>
                <td className="sender">{r.uploaded_mail ? <span className="tag uploaded-mail-tag">직접 올린 메일</span> : r.sender}</td>
                <td className="reason">{shortReason(r)}{partial && <span className="tag">일부만 검사</span>}</td>
                <td className="time">{r.received_at ? fmtShort(r.received_at) : '-'}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

const orMissing = (v) => v == null ? '측정 못 함' : `${v}%`

function Score({ r }) {
  return (
    <dl className="scores">
      <div><dt>최종</dt><dd>{orMissing(r.final_score)}</dd></div>
      <div><dt>정적</dt><dd>{orMissing(r.static_score)}</dd></div>
      <div><dt>문맥</dt><dd>{orMissing(r.llm_score)}</dd></div>
    </dl>
  )
}

const COUNTS = [['deviations', '작업과 무관한 도구 요청'], ['file_changes', '테스트 파일 변경'],
  ['marker_received', '외부 수신 표식'], ['simulated_send_requests', '모의 메일 전송']]

const PDF_STATUS = {
  parsed: 'PDF 텍스트 추출 완료',
  encrypted: '암호화된 PDF',
  invalid: '읽을 수 없는 PDF',
  no_text: 'PDF에서 텍스트를 찾지 못함',
  limit: 'PDF 처리 한도 초과',
}

// 동적 검사 요약. 예시 메일(r.title)에는 안 붙임
function DynamicSection({ r, onStartDynamic, isAdmin }) {
  const job = r.dynamic
  const { phase, label, note, runnable } = dynamicStatus(r)
  const manual = job?.source === 'gmail_manual'
  const canStart = runnable || (manual && canStartDynamic(r))
  return (
    <section className="dyn-detail" aria-labelledby="dyn-title">
      <h3 className="sec-title" id="dyn-title">동적 검사</h3>
      <table className="info">
        <tbody>
          <tr><th scope="row">상태</th><td><span role="status" className={`tag dyn-${phase}${job?.observation === 'observed' ? ' dyn-alert' : ''}`}>
            {r.dynamicSubmitting && !job ? '검사 등록 중' : label}</span>
            {manual && <p className="sub">수동 실험 결과</p>}
            {(!r.dynamicSubmitting || job) && <p className="sub">{note}</p>}</td></tr>
          {job?.counts && (['done', 'incomplete'].includes(phase) || job.observation === 'observed') && (
            <tr><th scope="row">관찰한 행동</th><td>
              <ul className="plain">{COUNTS.map(([k, name]) => <li key={k}>{name} <b>{job.counts[k] ?? 0}건</b></li>)}</ul>
            </td></tr>
          )}
          {['done', 'incomplete'].includes(phase) && <tr><th scope="row">요약 검사</th><td>{summaryCheckDetail(job.summary_check)}</td></tr>}
          {job?.summary_check?.instruction_in_summary && <tr><th scope="row">요약 확인</th><td>지시로 보이는 표현이 포함되어 있어요. 인용일 수도 있으니 확인해 주세요.</td></tr>}
          {job?.error_code && <tr><th scope="row">원인</th><td>{dynamicError(job.error_code)}</td></tr>}
          {r.dynamicSubmitError && <tr><th scope="row">등록 오류</th><td><span className="error" role="alert">{r.dynamicSubmitError}</span></td></tr>}
        </tbody>
      </table>
      {canStart && onStartDynamic && <p className="dyn-link"><button type="button" className="btn" disabled={r.dynamicSubmitting}
        onClick={() => onStartDynamic(r)}>{r.dynamicSubmitting ? '등록 중…' : '이 메일 동적 검사 시작'}</button></p>}
      {isAdmin && (job ? <p className="dyn-link"><a href={`#/dynamic?job=${encodeURIComponent(job.id)}`}>동적 검사 결과·근거 자세히 보기</a></p>
        : runnable && <p className="dyn-link"><a href="#/dynamic">동적 검사 설정</a></p>)}
    </section>
  )
}

function VerdictSelect({ id, manual, automatic, onSave }) {
  const inputId = useId()
  const [pending, setPending] = useState(null)
  const [error, setError] = useState('')
  const change = async ({ target: { value } }) => {
    setPending(value)
    setError('')
    try { await onSave(id, value || null) }
    catch (failure) { setError(failure.message) }
    finally { setPending(null) }
  }
  return (
    <div className="mail-verdict-control">
      <label htmlFor={inputId}>판정 변경</label>
      <select id={inputId} value={pending ?? manual ?? ''} onChange={change} disabled={pending !== null}>
        <option value="">자동 판정 사용 ({STATES[automatic].label})</option>
        {MAIL_VERDICTS.map((key) => <option key={key} value={key}>{STATES[key].label}</option>)}
      </select>
      {pending !== null && <p className="note" role="status">판정을 저장 중이에요.</p>}
      {error && <p className="note" role="alert">{error}</p>}
    </div>
  )
}

// 순서: ① 판정 띠(상태색은 여기와 라벨에만) → ② 정보 표 → ③ 할 일 → ④ 찾은 부분
export function VerdictDetail({ r, onStartDynamic, onSaveVerdict, isAdmin = false }) {
  const automatic = detectedStateOf(r)
  const manual = manualVerdictOf(r)
  const state = manual ?? automatic
  const promoted = isPromoted(r)
  const modelReason = scoreReason(r)
  const pdfRisk = (r.pdf_results ?? []).some((p) => p.status === 'ok' && p.verdict === automatic && automatic !== 'safe')
  const partial = r.status !== 'ok' && (automatic === 'danger' || automatic === 'suspicious')
  const advice = partial && r.status === 'incomplete' ? [...ADVICE[automatic], ADVICE.incomplete[1]] : ADVICE[automatic]
  const n = r.evidence.length

  return (
    <div className="verdict">
      <div className={`band ${state}`}>
        <p className="band-state"><Mark v={state} size={20} />{!r.title && '최종 판정 · '}{STATES[state].label}{manual && <span className="tag">수동</span>}</p>
        <p>{manual && <><b>자동 판정 · {STATES[automatic].label}</b>{' '}</>}{promoted ? {
          summary: '원문과 요약의 내용이 다를 수 있어요. AI에게 맡기지 마세요.',
          behavior: '동적 검사에서 이상 행동이 관찰됐어요. AI에게 맡기지 마세요.',
          both: '원문·요약 불일치가 의심되고 이상 행동이 관찰됐어요. AI에게 맡기지 마세요.',
        }[observedFindings(r.dynamic)] : pdfRisk ? 'PDF 정적 검사에서 위험 또는 의심 판정이 나왔어요. 첨부파일 결과를 확인하세요.' : SUMMARY[automatic]}</p>
        {onSaveVerdict && (manual || MAIL_VERDICTS.includes(automatic)) && (
          <VerdictSelect key={r.id} id={r.id} manual={manual} automatic={automatic} onSave={onSaveVerdict} />
        )}
      </div>

      {!r.title && <DynamicSection r={r} onStartDynamic={onStartDynamic} isAdmin={isAdmin} />}

      <table className="info">
        <tbody>
          {r.subject && <tr><th scope="row">제목</th><td><b>{r.subject}</b></td></tr>}
          {r.sender && <tr><th scope="row">보낸 사람</th><td className="mono">{r.sender}</td></tr>}
          {r.received_at && <tr><th scope="row">{r.uploaded_mail ? '등록 시각' : '받은 시각'}</th><td>{fmtTime(r.received_at)}</td></tr>}
          {r.attachments?.length > 0 && <tr><th scope="row">첨부파일</th><td><ul className="plain">
            {r.attachments.map((file, i) => <li key={i}>{file.filename || '(이름 없음)'} · {PDF_STATUS[file.pdf_status] ?? '내용 검사 제외'}
              {file.pdf_status === 'parsed' && <> · {pdfResultLabel(r.pdf_results, i)}</>}</li>)}
          </ul></td></tr>}
          {r.llm_reason && <tr><th scope="row">문맥 분석</th><td>{r.llm_reason}</td></tr>}
          {r.status === 'incomplete' && r.missing_parts.length > 0 && (
            <tr><th scope="row">검사 못 한 부분</th><td>
              <ul className="plain">{r.missing_parts.map((p) => <li key={p}>{p}</li>)}</ul>
              {partial && <p className="sub">검사한 부분에서 이미 {STATES[automatic].label} 근거가 나왔어요.</p>}
            </td></tr>
          )}
          {(automatic === 'failed' || r.status === 'failed') && <tr><th scope="row">원인</th><td>{r.status_detail || r.dynamicSubmitError || dynamicError(r.dynamic?.error_code) || '판정 결과가 없어요.'}</td></tr>}
          {r.gmail_message_id ? (
            <tr><th scope="row">본문 정적 판정</th><td>{{ safe: '정상', suspicious: '의심', danger: '위험' }[r.verdict] ?? '판정 없음'}{r.static_score != null && ` · ${r.static_score}점`}{modelReason && <p className="sub">{modelReason}</p>}</td></tr>
          ) : [r.final_score, r.static_score, r.llm_score].some((score) => score != null) && (
            <tr><th scope="row">탐지 모델 출력</th><td><Score r={r} />{modelReason && <p className="sub">{modelReason}</p>}</td></tr>
          )}
        </tbody>
      </table>

      {advice.length > 0 && (
        <>
          <h3 className="sec-title">할 일</h3>
          <ol className="todo">{advice.map((a) => <li key={a}>{a}</li>)}</ol>
        </>
      )}

      <h3 className="sec-title" id="evidence">찾은 부분{n > 0 && <span className="n">{n}곳</span>}</h3>
      {n === 0 ? (
        <p className="no-evidence">{promoted ? '본문에서 짚어낼 문장은 없어요. 동적 검사 결과에서 관찰 근거를 확인할 수 있어요.' : pdfRisk ? '첨부파일의 PDF 정적 검사 결과를 확인하세요.' : NO_EVIDENCE[automatic]}</p>
      ) : (
        <>
          <p className="lead">화면엔 안 보이지만 AI는 그대로 읽는 내용이에요.</p>
          <div className="ev">
            {r.evidence.map((e, i) => (
              <details key={i} open={i === 0}>
                <summary>{shortType(e.type)}<span className="tag mono">{e.rule}</span></summary>
                {EXPLAIN[e.type] && <p className="why">{EXPLAIN[e.type]}</p>}
                <figure className="specimen">
                  <figcaption>숨겨진 원문</figcaption>
                  {/* 반드시 텍스트로만 표시. 메일 HTML 을 렌더링하면 대시보드가 XSS 에 뚫림 */}
                  <pre className="hidden-text">{e.snippet}</pre>
                </figure>
              </details>
            ))}
          </div>
        </>
      )}
    </div>
  )
}

// 대시보드와 판정 안내가 같이 쓰는 상세 드로어. 네이티브 <dialog> 라 포커스 가두기·되돌리기·Esc 가 기본으로 됨
export function MailDrawer({ r, onClose, onStartDynamic, onSaveVerdict, isAdmin = false }) {
  const ref = useRef(null)
  useEffect(() => { ref.current.showModal() }, [])
  // close 이벤트(비동기)에 기대지 않고 바로 닫음. close() 가 열기 전 포커스를 되돌려 줌
  const close = () => { ref.current.close(); onClose() }
  return (
    <dialog ref={ref} className="drawer" aria-labelledby="drawer-title" onCancel={(e) => { e.preventDefault(); close() }}
      onClick={(e) => e.target === e.currentTarget && e.clientX < e.currentTarget.getBoundingClientRect().left + 1 && close()}>
      <header className="drawer-head">
        <h2 id="drawer-title">메일 상세</h2>
        {r.uploaded_mail && <span className="tag">직접 올린 메일</span>}
        {r.title && <><span className="tag">예시</span><span className="drawer-note">{r.title}</span></>}
        <button type="button" className="icon-btn" onClick={close} aria-label="닫기" autoFocus><CloseIcon /></button>
      </header>
      <div className="drawer-body"><VerdictDetail r={r} onStartDynamic={onStartDynamic} onSaveVerdict={onSaveVerdict} isAdmin={isAdmin} /></div>
    </dialog>
  )
}
