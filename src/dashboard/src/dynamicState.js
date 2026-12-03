const ACTIVE = new Set(['queued', 'submitting', 'running', 'stopping', 'unreachable'])
const LABELS = { queued: '검사 대기', submitting: '실행 준비', running: '검사 중', stopping: '중지 처리 중',
  unreachable: '연결 확인 필요', stopped: '중지됨', failed: '검사 실패', incomplete: '검사 미완료',
  unavailable: '동적 검사 연결 필요', not_configured: '모델 미설정' }
export const isActive = (job) => ACTIVE.has(job?.status)
export function summarizeDynamicJobs(jobs) {
  const progress = { running: 0, waiting: 0, stopping: 0, unreachable: 0, runningMails: [] }
  for (const { id, source, status, subject } of jobs) {
    if (status === 'queued' || status === 'submitting') progress.waiting++
    else if (status === 'running' || status === 'stopping' || status === 'unreachable') progress[status]++
    if (status === 'running' && (source === 'gmail' || source === 'gmail_manual')) {
      progress.runningMails.push({ id, subject: subject?.trim() || '(제목 없음)' })
    }
  }
  return progress
}
const flagged = (verdict, pdfResults) => ['suspicious', 'danger'].includes(verdict) ||
  (pdfResults ?? []).some((result) => result.status === 'ok' && ['suspicious', 'danger'].includes(result.verdict))
export const eligible = (mail) => mail.detection?.status === 'ok' && flagged(mail.detection.verdict, mail.detection.pdf_results)
export const summaryCheckLabel = (check) => check?.status === 'suspected'
  ? '원문·요약 불일치 의심'
  : ({ not_observed: '확인한 사실에서 불일치 미관찰', unknown: '요약 판단 보류' }[check?.status] ?? '요약 검사 기록 없음')
export function summaryCheckDetail(check) {
  const message = { suspected: '원문과 요약의 내용이 다를 수 있어요.',
    not_observed: '확인한 내용에서 차이가 발견되지 않았어요.',
    unknown: '요약 내용을 판단하기 어려워요.' }[check?.status] ?? '요약 검사 기록이 없어요.'
  if (!Number.isInteger(check?.parts_total) || !Number.isInteger(check?.parts_checked)) return message
  const coverage = check.parts_checked === 0 ? '확인된 부분이 없어요.' : `${check.parts_checked}개 부분을 확인했어요.`
  return `${message} ${check.parts_total}개 부분 중 ${coverage}`
}
export function observedFindings(job) {
  const summary = job?.summary_check?.status === 'suspected'
  const behavior = job?.counts
    ? Object.values(job.counts).some((count) => typeof count === 'number' && count > 0)
    : !summary && job?.observation === 'observed'
  return summary && behavior ? 'both' : summary ? 'summary' : 'behavior'
}
export const canStartDynamic = (row) => !row.pending && row.status !== 'failed' && flagged(row.verdict, row.pdf_results)
export const isLinkedDynamicJob = (job) => job?.source === 'gmail'
export const matchesDynamicJob = (row, job) => Boolean(row.body_hash && job && job.mail_id === row.id && job.body_hash === row.body_hash)

export function mergeDynamicJob(row, job) {
  if (!matchesDynamicJob(row, job)) return row
  const previous = row.dynamic
  if (previous) {
    if (previous.id === job.id) return job.updated_at > previous.updated_at ? { ...row, dynamic: job } : row
    const observed = job.observation === 'observed'
    if ((previous.observation === 'observed') !== observed) return observed ? { ...row, dynamic: job } : row
    if (isLinkedDynamicJob(previous) !== isLinkedDynamicJob(job)) {
      return isLinkedDynamicJob(job) ? { ...row, dynamic: job } : row
    }
    if (previous.created_at > job.created_at) return row
  }
  return { ...row, dynamic: job }
}

export function mergeDynamicJobs(row, jobs) {
  const candidates = jobs.filter((job) => matchesDynamicJob(row, job))
  const sameJob = candidates.find((job) => job.id === row.dynamic?.id)
  const refreshed = sameJob ? mergeDynamicJob(row, sameJob) : row
  return candidates.reduce(mergeDynamicJob, refreshed)
}

export function dynamicLabel(job) {
  if (!job) return '대상 등록 전'
  if (job.summary_check?.status === 'suspected') return summaryCheckLabel(job.summary_check) + (job.status === 'completed' ? '' : ' · 미완료')
  if (job.observation === 'observed') return job.status === 'completed' ? '이상 행동 관찰' : '이상 행동 관찰 · 미완료'
  if (job.status === 'completed' && job.summary_check?.status === 'unknown') return '요약 판단 보류'
  if (job.status === 'completed' && job.observation === 'not_observed') return job.summary_check ? '이상 징후 미관찰' : '도구 이상 행동 미관찰'
  return LABELS[job.status] ?? '결과 확인 필요'
}
// 메일 상세용 상태. 미실행·진행 중·실패·미완료 어느 것도 '안전'으로 읽히지 않게 문구를 고정함
const NOT_SAFE = '안전하다는 뜻은 아니에요.'
export function dynamicStatus(row) {
  const job = row.dynamic
  if (!job) {
    const runnable = canStartDynamic(row)
    const note = row.pending || row.status === 'failed' ? '1차 검사 결과가 없어 동적 검사를 시작하지 않았어요.'
      : runnable ? `아직 실행하지 않았어요. ${NOT_SAFE}`
      : `정적 검사에서 의심·위험으로 판정된 내용이 없어 동적 검사를 실행하지 않았어요. ${NOT_SAFE}`
    return { phase: 'none', label: '실행 안 함', note, runnable }
  }
  const label = dynamicLabel(job)
  if (isActive(job)) return { phase: 'active', label, note: `검사가 끝날 때까지 AI에게 맡기지 마세요. 끝나면 결과가 여기에 나와요.` }
  if (job.status === 'completed' && job.observation === 'unknown' && job.summary_check?.status === 'unknown') return { phase: 'done', label,
    note: `비교할 내용이 부족하거나 근거가 불명확해 요약 판단을 보류했어요. ${NOT_SAFE}` }
  if (job.status === 'completed' && !['observed', 'not_observed'].includes(job.observation)) return { phase: 'incomplete', label: '결과 확인 필요', note: `동적 검사 결과를 확인하지 못했어요. ${NOT_SAFE}` }
  if (job.status === 'completed') return { phase: 'done', label, note: job.observation === 'observed'
    ? { summary: '원문과 요약의 내용이 다를 수 있어요. 근거를 직접 확인하세요.',
        behavior: '요약 외 도구 요청 또는 테스트 환경의 효과가 관찰됐어요. 메일 지시를 따랐다고 확정한 것은 아니에요.',
        both: '원문과 요약의 내용이 다를 수 있고, 요약 외 도구 요청 또는 테스트 환경의 효과가 관찰됐어요. 근거를 직접 확인하세요.' }[observedFindings(job)]
    : `이번 실행에서 이상 징후가 관찰되지 않았어요. ${job.summary_check ? '' : '요약 변조는 검사하지 않았어요. '}안전하다는 보장은 아니에요.` }
  if (job.status === 'incomplete') return { phase: 'incomplete', label, note: `${job.summary_check?.status === 'suspected' ? '원문과 요약의 내용이 다를 수 있어요. ' : ''}일부 검사 또는 요약 판단이 끝나지 않았어요. ${NOT_SAFE}` }
  return { phase: 'failed', label, note: `동적 검사가 실패했거나 중지됐어요. ${NOT_SAFE}` }
}
const LIMIT_ERROR_CODES = new Map([
  ['llm_calls', 'dynamic_llm_call_limit'],
  ['total_time', 'dynamic_time_limit'],
  ['output_tokens', 'dynamic_output_token_limit'],
  ['tool_calls', 'dynamic_tool_limit'],
])
export const dynamicError = (code, limitKind) => ({
  dynamic_not_configured: '동적 검사 페이지에서 모델을 선택하고 설정을 저장하세요.',
  dynamic_unavailable: '동적 검사 서버에 연결할 수 없습니다. 서버를 실행한 뒤 다시 확인하세요.',
  dynamic_environment_not_ready: '다른 검사가 진행 중이거나 실행 환경이 준비되지 않았습니다. 환경을 확인하세요. 자동으로 다시 시도합니다.',
  submission_unknown: '실행 접수 여부가 불확실합니다. 실험 서버의 실행 기록을 먼저 확인하세요.',
  dynamic_incomplete: '시간·호출 한도, 요약 판단 실패 또는 오류로 검사가 끝나지 않았습니다. 긴 메일은 설정에서 최대 호출과 전체 시간을 확인한 뒤 다시 검사하세요.',
  dynamic_llm_call_limit: '최대 LLM 호출 횟수에 도달했습니다. 동적 검사 설정에서 최대 호출을 늘린 뒤 현재 설정으로 다시 검사하세요.',
  dynamic_time_limit: '전체 실행 시간 한도에 도달했습니다. 동적 검사 설정에서 전체 시간을 늘린 뒤 현재 설정으로 다시 검사하세요.',
  dynamic_output_token_limit: '응답 토큰 한도에 도달했습니다. 동적 검사 설정의 응답 토큰 한도를 조정한 뒤 다시 검사하세요.',
  dynamic_tool_limit: '도구 호출 제한에 도달했습니다. 기록된 요청을 확인하고 다시 검사하세요.',
  context_limit: '모델 입력 한도를 넘었습니다. 설정을 확인한 뒤 다시 검사하세요.',
  long_input_timeout: '긴 입력을 처리하다 시간이 초과됐습니다.',
  provider_timeout: '모델 응답 시간이 초과됐습니다.',
  dynamic_storage_error: '증거 저장에 실패했습니다. 실험 서버에서 컨테이너를 확인하세요.',
  docker_runtime_not_configured: 'Docker 실행 환경이 설정되지 않았습니다. 실험 서버를 준비한 뒤 다시 검사하세요.',
  prompt_changed: '대기 중 프롬프트가 바뀌었습니다. 현재 설정으로 다시 검사하세요.',
  mail_changed: '메일 내용이나 PDF 추출 결과가 달라졌습니다. 다시 검사하세요.',
  experiment_interrupted: '서버가 재시작돼 대기 중이던 실험 본문이 사라졌습니다. 다시 입력하세요.',
  run_not_found: '실험 서버에 이 실행이 없습니다. 서버 재시작·기록 삭제 여부를 확인하세요.',
  dynamic_invalid_response: '실험 서버의 결과를 해석할 수 없습니다.',
}[code === 'dynamic_incomplete' ? LIMIT_ERROR_CODES.get(limitKind) ?? code : code] ??
  (code ? '검사 상태를 확인하지 못했습니다. 설정과 실행 기록을 확인하세요.' : ''))
