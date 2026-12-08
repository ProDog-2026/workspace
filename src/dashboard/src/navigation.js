export const USER_ROUTES = ['', 'guide', 'states', 'settings']
export const ADMIN_ROUTES = ['scan', 'dynamic', 'admin']

export function currentRoute({ hash = '', search = '' }) {
  const query = new URLSearchParams(search)
  if (query.get('connected') === '1') return ''
  if (query.has('error')) return 'settings'
  return hash ? hash.split('?')[0].replace(/^#\/?/, '') : 'intro'
}

export const sessionIsAdmin = (session) => session?.authenticated === true
  && !session.needs_reconnect && session.is_admin === true

export const visibleRoutes = (session) => sessionIsAdmin(session)
  ? [...USER_ROUTES, ...ADMIN_ROUTES] : USER_ROUTES

export const allowedRoute = (route, session) => ADMIN_ROUTES.includes(route)
  && !sessionIsAdmin(session) ? '' : route
