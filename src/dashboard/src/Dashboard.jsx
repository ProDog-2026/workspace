import { useEffect, useId, useRef, useState } from 'react'
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { collectedMailRows, gmail, updateMailVerdict } from './api'
import { inboxState } from './inboxState'
import { Mark, STATES, StatePanel, bySeverity, stateOf } from './ui'
import { MailDrawer, MailTable } from './Verdict'
import useDynamicInbox from './useDynamicInbox'

const dayStart = (daysAgo) => {
  const d = new Date()
  d.setHours(0, 0, 0, 0)
  d.setDate(d.getDate() - daysAgo)
  return d
}
const between = (rows, from, to) => rows.filter((r) => { const t = new Date(r.received_at); return t >= from && t < to })
const countOf = (rows, ...states) => rows.filter((r) => states.includes(stateOf(r))).length

// 판정 현황 줄 = 목록 필터 (스마트스토어센터 주문 현황처럼 숫자 칸을 누르면 아래 목록이 바뀜)
// 위험·의심 합계는 강조 카드(feature)로 따로 뺌. 나머지 6칸이 Stats Row
const STRIP = ['danger', 'suspicious', 'incomplete', 'failed', 'pending', 'all']
const FILTERS = {
  flagged: { label: '위험·의심', states: ['danger', 'suspicious'] },
  ...Object.fromEntries(['danger', 'suspicious', 'incomplete', 'failed', 'pending'].map((s) => [s, { label: STATES[s].label, states: [s] }])),
  all: { label: '전체', states: Object.keys(STATES) },
}
// ponytail: 받은편지함 최신 20건만. 메일마다 Gmail 본문 조회가 1번씩 나가서 50건이면 Gmail 초당 한도에 걸림.
// 더 보려면 '더 불러오기'로 next_page_token 을 넘겨 다음 20건을 이어 받음
const LIMIT = 20

// onReload: 다시 불러올 때 상단의 연결 표시도 같이 갱신 (서버가 다시 켜진 경우)
export default function Dashboard({ onReload, isAdmin = false }) {
  const [days, setDays] = useState(null) // null = 전체 기간
  const [filter, setFilter] = useState('all')
  const [selected, setSelected] = useState(null)
  const [scans, setScans] = useState(null)
  const [error, setError] = useState(null)
  const [next, setNext] = useState(null) // Gmail 다음 페이지 토큰. 없으면 끝
  const [more, setMore] = useState({ busy: false, error: '' })
  const [staticProgress, setStaticProgress] = useState(null)
  const [hasUnavailable, setHasUnavailable] = useState(false)
  const verdictWrites = useRef(new Set())
  const { notice: dynamicNotice, progress: dynamicProgress, experiments, refreshError, startDynamic } = useDynamicInbox(scans, setScans)
  const loadingMails = (!error && scans === null) || more.busy

  const load = async (token) => {
    setStaticProgress(null)
    const d = await gmail(`/api/mails?limit=${LIMIT}` + (token ? `&page_token=${encodeURIComponent(token)}` : ''))
    const incoming = collectedMailRows(d.messages)
    if (incoming.length < d.messages.length) setHasUnavailable(true)
    setScans((prev) => {
      const byId = new Map((prev ?? []).map((row) => [row.id, row]))
      for (const row of incoming) {
        const current = byId.get(row.id)
        // 추가 페이지의 중복 행이 기존 메일에 방금 저장한 판정을 덮어쓰지 않도록 한다.
        byId.set(row.id, current ? { ...row, manual_verdict: current.manual_verdict } : row)
      }
      return [...byId.values()]
    })
    setNext(d.next_page_token)
  }
  const saveVerdict = async (id, verdict) => {
    const pending = verdictWrites.current
    if (pending.has(id)) throw new Error('이전 판정을 저장 중이에요. 잠시 후 다시 시도해 주세요.')
    pending.add(id)
    try {
      const { manual_verdict } = await updateMailVerdict(id, verdict)
      setScans((prev) => prev?.map((row) => row.id === id ? { ...row, manual_verdict } : row) ?? prev)
    } finally {
      pending.delete(id)
    }
  }
  useEffect(() => { load().catch(setError) }, [])
  useEffect(() => {
    if (!loadingMails) return
    let stopped = false, timer
    const refresh = async () => {
      const progress = await gmail('/api/static-scan/status').catch(() => null)
      if (stopped) return
      setStaticProgress(progress)
      timer = setTimeout(refresh, 500)
    }
    refresh()
    return () => { stopped = true; clearTimeout(timer) }
  }, [loadingMails])
  // 처음부터 다시: 이전 목록을 비워 불러오는 동안 옛 결과가 새 결과처럼 보이지 않게 함
  const reload = () => { setError(null); setScans(null); setNext(null); setHasUnavailable(false); onReload?.(); load().catch(setError) }
  const loadMore = () => {
    setMore({ busy: true, error: '' })
    load(next).then(() => setMore({ busy: false, error: '' }), (e) => setMore({ busy: false, error: e.message }))
  }

  const results = scans && [...scans, ...experiments]
  const state = inboxState(error, results)
  const staticCounts = loadingMails ? staticProgress : { running: 0, waiting: 0 }
  const liveScanPanel = <LiveScanPanel staticCounts={staticCounts} dynamicProgress={dynamicProgress} refreshError={refreshError} />
  if (state) {
    const { action } = state
    const excludedPage = state.kind === 'empty' && hasUnavailable
    const canLoadNext = state.kind === 'empty' && Boolean(next)
    return (
      <>
        <header className="page-head"><h1>대시보드</h1></header>
        {(state.kind === 'loading' || state.kind === 'empty') && liveScanPanel}
        {state.kind !== 'loading' && (
          <section className="panel">
            <StatePanel title={excludedPage ? '표시할 메일이 없어요' : state.title} action={canLoadNext
              ? <button type="button" className="btn" disabled={more.busy} onClick={loadMore}>{more.busy ? '불러오는 중…' : '다음 메일 불러오기'}</button>
              : !action ? null
              : action.href ? <a className="btn primary" href={action.href}>{action.label}</a>
              : <button type="button" className="btn" onClick={reload}>{action.label}</button>}>
              {excludedPage ? '본문을 불러오지 못한 항목은 목록에서 제외했어요. 다시 불러와 확인할 수 있어요.' : state.body}
            </StatePanel>
            {more.error && <p className="note" role="alert">{more.error}</p>}
          </section>
        )}
      </>
    )
  }

  // 받은 메일은 수신일, 직접 올린 메일은 실험 등록일을 조회 기간에 사용한다.
  const cur = days ? between(results, dayStart(days - 1), dayStart(-1)) : results
  const period = days ? `최근 ${days}일` : '전체 기간'
  // 그래프 칸 수: 전체면 가장 오래된 메일 날짜부터 오늘까지. ponytail: 막대가 너무 가늘어지지 않게 최대 90일
  const oldest = Math.min(...results.filter((r) => r.received_at).map((r) => new Date(r.received_at)))
  const span = days ?? Math.min(90, Math.max(7, Math.ceil((dayStart(-1) - oldest) / 86400000)))
  const matched = cur.filter((r) => FILTERS[filter].states.includes(stateOf(r))).sort(bySeverity)
  const daily = Array.from({ length: span }, (_, i) => {
    const from = dayStart(span - 1 - i)
    const rows = between(cur, from, dayStart(span - 2 - i))
    const last = i === span - 1
    return {
      key: from.toISOString(),
      label: last ? '오늘' : `${from.getMonth() + 1}월 ${from.getDate()}일`,
      short: last ? '오늘' : `${from.getMonth() + 1}/${from.getDate()}`,
      danger: countOf(rows, 'danger'),
      suspicious: countOf(rows, 'suspicious'),
    }
  })
  const flaggedTotal = countOf(cur, 'danger', 'suspicious')
  const unobservedTotal = countOf(cur, 'unobserved')
  const selectedRow = selected && (results.find((r) => r.id === selected.id) ?? selected)

  return (
    <>
      <header className="page-head">
        <h1>대시보드</h1>
        <div className="ctl-row">
          <span id="period-label">조회 기간</span>
          <div className="btn-group" role="group" aria-labelledby="period-label">
            {[7, 30, null].map((d) => (
              <button key={d ?? 'all'} type="button" aria-pressed={days === d} onClick={() => setDays(d)}>{d ? `최근 ${d}일` : '전체'}</button>
            ))}
          </div>
        </div>
      </header>

      {dynamicNotice && <p className="dynamic-notice" role="status">{isAdmin ? dynamicNotice : '동적 검사 설정을 확인하려면 관리자에게 문의해 주세요.'} {isAdmin && <a href="#/dynamic">동적 검사 설정</a>}</p>}

      <section className="overview">
      <button type="button" className="feature" aria-pressed={filter === 'flagged'} onClick={() => setFilter('flagged')}>
        <span className="feature-label">{period} 위험·의심 메일</span>
        <span className="feature-num">{flaggedTotal}<small>건</small></span>
        <Sparkline data={daily} />
        <span className="feature-sub">누르면 아래 목록에 이 메일만 보여요</span>
      </button>
      <div className="stat-strip" role="group" aria-label="판정별 메일 수">
        {STRIP.map((k) => {
          const n = countOf(cur, ...FILTERS[k].states)
          return (
            <button key={k} type="button" className="stat" aria-pressed={filter === k} onClick={() => setFilter(k)}>
              <span className="stat-label">{STATES[k] && <Mark v={k} size={14} />}{FILTERS[k].label}</span>
              <span className={`stat-num${n > 0 && (k === 'danger' || k === 'suspicious') ? ` alert-${k}` : ''}`}>{n}<small>건</small></span>
              {k === 'all' && <span className="stat-sub">정상 {countOf(cur, 'safe')}건{unobservedTotal > 0 && ` · 미관찰 ${unobservedTotal}건`}</span>}
            </button>
          )
        })}
      </div>
      </section>

      <section className="chart-row">
        <div className="panel">
          <div className="panel-head">
            <div><h2>일별 탐지</h2><p className="panel-desc">{period} 위험·의심 메일 추이</p></div>
            <div className="legend" aria-hidden="true"><span><i className="danger" />위험</span><span><i className="suspicious" />의심</span></div>
          </div>
          <div className="panel-body"><DailyChart data={daily} /></div>
        </div>
        {liveScanPanel}
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>{FILTERS[filter].label} 메일<span className="count">총 <b>{matched.length}</b>건</span></h2>
          {experiments.length === 0 && <span className="note">받은편지함 최신 {scans.length}건 중</span>}
        </div>
        <MailTable
          rows={matched}
          onSelect={setSelected}
          empty={filter === 'flagged' ? `${period} 동안 위험하거나 의심되는 메일이 없어요.` : '해당하는 메일이 없어요.'}
        />
        {next && (
          <div className="panel-body more">
            <button type="button" className="btn" disabled={more.busy} onClick={loadMore}>
              {more.busy ? '불러오는 중…' : `더 불러오기 (${LIMIT}건)`}
            </button>
            {more.error && <p className="note" role="alert">{more.error}</p>}
          </div>
        )}
      </section>

      {selectedRow && <MailDrawer r={selectedRow} isAdmin={isAdmin}
        onSaveVerdict={selectedRow.gmail_message_id ? saveVerdict : undefined}
        onStartDynamic={startDynamic} onClose={() => setSelected(null)} />}
    </>
  )
}

const SERIES = [['danger', '위험', 'var(--danger)'], ['suspicious', '의심', 'var(--warn)']]

function ChartTip({ active, payload }) {
  if (!active || !payload?.length) return null
  const d = payload[0].payload
  return (
    <div className="chart-tip">
      <b>{d.label}</b>
      {SERIES.map(([k, name, color]) => <div key={k}><i style={{ background: color }} />{name}<span>{d[k]}건</span></div>)}
    </div>
  )
}

// 일별 위험·의심 누적 영역 (shadcn Area Chart - Stacked 형태). 표 대신 읽을 수 있게 aria-label 에 합계를 둠
function DailyChart({ data }) {
  const id = useId().replace(/:/g, '')
  const total = (k) => data.reduce((n, d) => n + d[k], 0)
  return (
    <div className="area-chart" role="img" aria-label={`일별 탐지: 위험 ${total('danger')}건, 의심 ${total('suspicious')}건`}>
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 8, right: 8, left: 8, bottom: 0 }}>
          <defs>
            {SERIES.map(([k, , color]) => (
              <linearGradient key={k} id={`${id}-${k}`} x1="0" y1="0" x2="0" y2="1">
                <stop offset="5%" stopColor={color} stopOpacity={0.8} />
                <stop offset="95%" stopColor={color} stopOpacity={0.1} />
              </linearGradient>
            ))}
          </defs>
          <CartesianGrid vertical={false} />
          <XAxis dataKey="short" tickLine={false} axisLine={false} tickMargin={8} minTickGap={24} />
          <YAxis allowDecimals={false} tickLine={false} axisLine={false} width={24} />
          <Tooltip content={<ChartTip />} cursor={{ strokeDasharray: '3 3' }} />
          {[...SERIES].reverse().map(([k, , color]) => (
            <Area key={k} dataKey={k} type="monotone" stackId="a" stroke={color} strokeWidth={2} fill={`url(#${id}-${k})`} isAnimationActive={false} />
          ))}
        </AreaChart>
      </ResponsiveContainer>
    </div>
  )
}

// 강조 카드 안 작은 추이선 (흰색 60%). 장식이라 스크린리더에서 숨김
function Sparkline({ data }) {
  const points = data.map((d) => ({ n: d.danger + d.suspicious }))
  return (
    <div className="feature-spark" aria-hidden="true">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={points} margin={{ top: 2, right: 0, left: 0, bottom: 2 }}>
          <Area dataKey="n" type="monotone" stroke="#fff" strokeWidth={2} fill="#fff" fillOpacity={0.15} isAnimationActive={false} />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  )
}

function LiveScanPanel({ staticCounts, dynamicProgress, refreshError }) {
  return (
    <section className="panel" aria-labelledby="live-scan-title">
      <div className="panel-head">
        <div>
          <h2 id="live-scan-title">실시간 탐지 현황</h2>
          <p className="panel-desc">동적 검사는 실행 내역 전체 기준</p>
        </div>
      </div>
      <div className="panel-body live-scan-body">
        <div className="live-scan-stage">
          <h3>정적 검사</h3>
          <div role="status">
            <ScanCounts running={staticCounts?.running} waiting={staticCounts?.waiting} />
          </div>
        </div>
        <div className="live-scan-stage">
          <h3>동적 검사</h3>
          <DynamicScanStatus progress={dynamicProgress} refreshError={refreshError} />
        </div>
      </div>
    </section>
  )
}

function ScanCounts({ running, waiting, waitingLabel = '대기 중', refreshError }) {
  return (
    <dl className="live-scan-counts">
      {[['진행 중', running, running > 0 && !refreshError], [waitingLabel, waiting]].map(([label, n, active]) => (
        <div key={label}>
          <dt>{label}{active && <span className="live-scan-heartbeat" aria-hidden="true" />}</dt>
          <dd className="stat-num">{n == null ? <span aria-label="확인 중">—</span> : <>{n}<small>건</small></>}</dd>
        </div>
      ))}
    </dl>
  )
}

function DynamicScanStatus({ progress, refreshError }) {
  const { running, waiting, stopping, unreachable, runningMails = [] } = progress ?? {}
  const active = running + waiting + stopping + unreachable
  let message = '동적 검사 상태를 확인 중이에요.'
  if (refreshError) message = progress ? '갱신이 지연되어 마지막으로 확인한 상태를 표시하고 있어요.' : '동적 검사 상태를 확인하지 못했어요.'
  else if (progress) message = active ? '' : '확인된 대기·진행 작업이 없어요.'

  return (
    <div role="status">
      <ScanCounts running={running} waiting={waiting} waitingLabel="대기·준비" refreshError={refreshError} />
      {!refreshError && runningMails.length > 0 && (
        <ul className="live-scan-mail-titles" aria-label="검사 중인 메일 제목">
          {runningMails.map(({ id, subject }) => <li key={id}>{subject}</li>)}
        </ul>
      )}
      {(stopping > 0 || unreachable > 0) && <p className="live-scan-extra">
        {stopping > 0 && <span>중지 처리 중 {stopping}건</span>}
        {unreachable > 0 && <span>연결 확인 필요 {unreachable}건</span>}
      </p>}
      {message && <p className="live-scan-message">{message}</p>}
    </div>
  )
}
