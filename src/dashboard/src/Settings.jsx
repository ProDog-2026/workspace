import { useEffect, useState } from 'react'
import { gmail } from './api'

const PREFERENCE_PREFIX = 'prodog.settings.v1.'
const DEFAULT_PREFERENCES = {
  autoScan: true,
  interval: '15',
  dangerAlerts: true,
  suspiciousAlerts: false,
  report: 'weekly',
  retention: '90',
}
const OPTIONS = {
  interval: [['0', '실시간'], ['15', '15분마다'], ['60', '1시간마다']],
  report: [['off', '받지 않음'], ['weekly', '매주 월요일']],
  retention: [['30', '30일'], ['90', '90일'], ['365', '1년']],
}

function readPreferences() {
  const preferences = { ...DEFAULT_PREFERENCES }
  try {
    for (const [name, fallback] of Object.entries(DEFAULT_PREFERENCES)) {
      const saved = localStorage.getItem(PREFERENCE_PREFIX + name)
      if (typeof fallback === 'boolean') {
        if (saved === 'true' || saved === 'false') preferences[name] = saved === 'true'
      } else if (OPTIONS[name].some(([value]) => value === saved)) {
        preferences[name] = saved
      }
    }
  } catch { /* 브라우저 저장소를 사용할 수 없으면 기본값을 표시한다. */ }
  return preferences
}

export default function Settings() {
  const [session, setSession] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [preferences, setPreferences] = useState(readPreferences)
  const [saveError, setSaveError] = useState(false)

  const changePreference = (name, value) => {
    setPreferences((previous) => ({ ...previous, [name]: value }))
    try {
      localStorage.setItem(PREFERENCE_PREFIX + name, String(value))
      setSaveError(false)
    } catch {
      setSaveError(true)
    }
  }

  const run = async (job) => {
    setBusy(true)
    setError('')
    try { await job() } catch (e) { setError(e.message) } finally { setBusy(false) }
  }
  const refresh = async () => {
    setSession(await gmail('/api/session'))
    dispatchEvent(new Event('prodog-session-change'))
  }
  useEffect(() => {
    const code = new URLSearchParams(location.search).get('error')
    if (location.search) history.replaceState(null, '', '/' + (location.hash || '#/settings'))
    run(async () => {
      await refresh()
      if (code) throw new Error(`Google 연결에 실패했어요 (${code}). 다시 시도해 주세요.`)
    })
  }, [])

  // POST 직전에 세션을 다시 읽어 CSRF 토큰을 받음. 첫 방문 때 상단(App)도 /api/session 을 동시에 불러
  // 세션 쿠키가 하나 더 생기면, 화면에 들고 있던 토큰은 쿠키와 안 맞아 csrf_failed 가 남
  const post = async (path) => gmail(path, (await gmail('/api/session')).csrf_token)
  const connect = () => run(async () => {
    if (session.mode === 'demo') {
      await post('/api/demo/connect')
      return refresh()
    }
    const { authorization_url } = await post('/api/oauth/google/start')
    location.assign(authorization_url)
  })
  const disconnect = () => run(async () => {
    await post('/api/disconnect')
    await refresh()
  })
  const switchAccount = () => run(async () => {
    await post('/api/logout')
    location.hash = '#/login'
  })

  const connected = session?.authenticated && !session.needs_reconnect

  return (
    <>
      <header className="page-head"><h1>설정<span className="tag">{session?.mode === 'google' ? 'Gmail 연동' : '데모'}</span></h1></header>
      <p className="note page-note">Gmail 연동 외의 항목은 데모예요. 선택한 값은 이 브라우저에 저장돼요.</p>
      {saveError && <p className="note page-note" role="alert">선택한 값을 브라우저에 저장하지 못했어요.</p>}

      <section className="panel settings">
        <table className="form-table">
          <tbody>
            <tr>
              <th scope="row">Gmail 연동</th>
              <td><div className="cell">
                {!session ? (
                  <span className="muted">{busy ? '연결 상태 확인 중…' : '연결 상태를 알 수 없어요.'}</span>
                ) : session.cleanup_pending ? (
                  <>
                    <span className="muted">연결 해제가 끝나지 않았어요. 다시 시도하면 남은 데이터를 정리해요.</span>
                    <button type="button" className="btn primary" disabled={busy} onClick={disconnect}>연결 해제 다시 시도</button>
                    <button type="button" className="btn" disabled={busy} onClick={switchAccount}>다른 계정으로 로그인</button>
                  </>
                ) : connected ? (
                  <>
                    <span>{session.email}</span>
                    <span className="tag ro">읽기 전용</span>
                    <button type="button" className="btn" disabled={busy} onClick={disconnect}>연동 해제</button>
                    {session.mode === 'google' && <button type="button" className="btn" disabled={busy} onClick={switchAccount}>다른 계정으로 로그인</button>}
                  </>
                ) : (
                  <>
                    <span className="muted">{session.needs_reconnect ? 'Gmail 권한이 만료됐어요. 다시 연결해 주세요.' : '연결된 계정이 없어요.'}</span>
                    <button type="button" className="btn primary" disabled={busy || !session.configured} onClick={connect}>
                      {session.needs_reconnect ? '다시 연결하기' : 'Gmail 연결하기'}
                    </button>
                  </>
                )}
              </div>
              {error && <p className="note" role="alert">{error}</p>}
              </td>
            </tr>
            <tr>
              <th scope="row">자동 검사</th>
              <td><label className="sw"><input type="checkbox" role="switch" checked={preferences.autoScan}
                onChange={(e) => changePreference('autoScan', e.target.checked)} />새 메일이 오면 바로 검사</label></td>
            </tr>
            <tr>
              <th scope="row"><label htmlFor="set-interval">검사 주기</label></th>
              <td><select id="set-interval" value={preferences.interval} onChange={(e) => changePreference('interval', e.target.value)}>
                {OPTIONS.interval.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select></td>
            </tr>
            <tr>
              <th scope="row">위험 메일 알림</th>
              <td><label className="sw"><input type="checkbox" role="switch" checked={preferences.dangerAlerts}
                onChange={(e) => changePreference('dangerAlerts', e.target.checked)} />위험 메일을 찾으면 팝업 알림</label></td>
            </tr>
            <tr>
              <th scope="row">의심 메일 알림</th>
              <td><label className="sw"><input type="checkbox" role="switch" checked={preferences.suspiciousAlerts}
                onChange={(e) => changePreference('suspiciousAlerts', e.target.checked)} />의심 메일도 팝업 알림</label></td>
            </tr>
            <tr>
              <th scope="row"><label htmlFor="set-report">주간 리포트</label></th>
              <td><select id="set-report" value={preferences.report} onChange={(e) => changePreference('report', e.target.value)}>
                {OPTIONS.report.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select></td>
            </tr>
            <tr>
              <th scope="row"><label htmlFor="set-keep">기록 보관 기간</label></th>
              <td><select id="set-keep" value={preferences.retention} onChange={(e) => changePreference('retention', e.target.value)}>
                {OPTIONS.retention.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select></td>
            </tr>
          </tbody>
        </table>
      </section>
    </>
  )
}
