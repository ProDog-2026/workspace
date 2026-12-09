import assert from 'node:assert/strict'
import test from 'node:test'
import { ADMIN_ROUTES, allowedRoute, currentRoute, sessionIsAdmin, visibleRoutes } from '../src/navigation.js'

test('OAuth success always enters the dashboard, including old settings hashes', () => {
  assert.equal(currentRoute({ search: '?connected=1' }), '')
  assert.equal(currentRoute({ search: '?connected=1', hash: '#/settings' }), '')
  assert.equal(currentRoute({ hash: '#/' }), '')
  assert.equal(currentRoute({ search: '?error=invalid_state' }), 'settings')
  assert.equal(currentRoute({}), 'intro')
})

test('normal users see exactly four destinations and cannot route to operations', () => {
  const user = { authenticated: true, is_admin: false }
  assert.deepEqual(visibleRoutes(user), ['', 'guide', 'states', 'settings'])
  for (const route of ADMIN_ROUTES) assert.equal(allowedRoute(route, user), '')
  assert.equal(allowedRoute('settings', user), 'settings')
})

test('admin navigation requires an authenticated, connected session and a strict server boolean', () => {
  const admin = { authenticated: true, is_admin: true }
  assert.equal(visibleRoutes(admin).length, 7)
  for (const route of ADMIN_ROUTES) assert.equal(allowedRoute(route, admin), route)
  for (const session of [undefined, false, {}, { is_admin: true },
    { ...admin, authenticated: false }, { ...admin, needs_reconnect: true },
    { ...admin, is_admin: 'true' }]) {
    assert.equal(sessionIsAdmin(session), false)
    assert.equal(allowedRoute('admin', session), '')
  }
})
