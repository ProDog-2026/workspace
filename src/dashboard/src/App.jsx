import { lazy, Suspense, useEffect, useState } from 'react'
import { BookOpenCheck, CircleHelp, FlaskConical, LayoutDashboard, ScanSearch, Settings as SettingsIcon, ShieldCheck } from 'lucide-react'
import { UNREACHABLE, gmail } from './api'
import Admin from './Admin'
import Dashboard from './Dashboard'
import Landing from './Landing'
import Guide from './Guide'
import Login from './Login'
import Scan from './Scan'
import Settings from './Settings'
import States from './States'
import { DEFAULT_RULES } from './rules'
import { Logo, ThemeToggle } from './ui'
import { ADMIN_ROUTES, allowedRoute, currentRoute, sessionIsAdmin, visibleRoutes } from './navigation'

const Dynamic = lazy(() => import('./Dynamic'))
const MENU = [['', '대시보드', LayoutDashboard], ['guide', '사용법', CircleHelp], ['states', '판정 안내', BookOpenCheck], ['scan', '메일 검사', ScanSearch], ['dynamic', '동적 검사', FlaskConical], ['settings', '설정', SettingsIcon], ['admin', '관리자', ShieldCheck]]
export default function App() {
  const [route, setRoute] = useState(() => currentRoute(location))
  // 관리자 페이지에서 바꾼 근거 탐지 룰이 메일 검사 데모에 바로 반영되도록 여기서 들고 있음
  const [rules, setRules] = useState(DEFAULT_RULES)
  const [session, setSession] = useState(undefined)
  const email = session === undefined ? undefined : session === false ? false : session?.email ?? null
  const isAdmin = sessionIsAdmin(session)
  const activeRoute = allowedRoute(route, session)
  // 상단 연결 주소: 처음과 메뉴를 옮길 때마다 다시 읽음 (설정에서 연결·해제한 결과 반영)
  // false = 서버가 답하지 않음. 'Gmail 연결 안 됨'(null)과 구분해야 로그인 버튼을 잘못 권하지 않음
  const loadEmail = () => gmail('/api/session').then(setSession).catch((e) => setSession(e.code === UNREACHABLE ? false : null))
  useEffect(() => {
    if (new URLSearchParams(location.search).get('connected') === '1') history.replaceState(null, '', '/#/')
    loadEmail()
  }, [])

  useEffect(() => {
    if (session !== undefined && activeRoute !== route) {
      history.replaceState(null, '', '/#/')
      setRoute('')
    }
  }, [route, activeRoute, session])

  useEffect(() => {
    const onChange = () => { setRoute(currentRoute(location)); loadEmail() }
    const onSessionChange = () => { setSession(undefined); loadEmail() }
    addEventListener('hashchange', onChange)
    addEventListener('prodog-session-change', onSessionChange)
    return () => {
      removeEventListener('hashchange', onChange)
      removeEventListener('prodog-session-change', onSessionChange)
    }
  }, [])

  if (route === 'intro') return <Landing />
  if (route === 'login') return <Login />

  return (
    <div className="app">
      <aside className="sidebar">
        <a href="#/intro" className="brand" aria-label="ProDog"><span className="brand-mark"><Logo size={36} /></span></a>
        <nav className="sidenav" aria-label="메뉴">
          {MENU.filter(([path]) => visibleRoutes(session).includes(path)).map(([path, label, Icon]) => (
            <a key={path} href={`#/${path}`} aria-current={activeRoute === path ? 'page' : undefined}><Icon size={18} strokeWidth={1.75} aria-hidden="true" />{label}</a>
          ))}
        </nav>
        <div className="side-foot">
          <span className="side-user">{email === undefined ? '연결 확인 중' : email === false ? '서버 연결 안 됨' : email ?? 'Gmail 연결 안 됨'}</span>
          <div className="side-actions">
            {email === undefined || email === false ? null : email
              ? <a className="btn nav-cta" href="#/settings">연동 관리</a>
              : <a className="btn nav-cta" href="#/login">로그인</a>}
            <ThemeToggle />
          </div>
        </div>
      </aside>
      <main className="page">
        {session === undefined && ADMIN_ROUTES.includes(route) ? <p className="empty" role="status">접근 권한을 확인하는 중…</p>
          : activeRoute === 'scan' ? <Scan rules={rules} />
          : activeRoute === 'guide' ? <Guide isAdmin={isAdmin} />
          : activeRoute === 'states' ? <States />
          : activeRoute === 'settings' ? <Settings />
          : activeRoute === 'admin' ? <Admin rules={rules} setRules={setRules} />
          : activeRoute === 'dynamic' ? <Suspense fallback={<p className="empty">동적 검사 페이지를 불러오는 중…</p>}><Dynamic /></Suspense>
          : <Dashboard onReload={loadEmail} isAdmin={isAdmin} />}
      </main>
    </div>
  )
}
