import assert from 'node:assert/strict'
import test from 'node:test'
import { collectedMailRows } from '../src/api.js'

const mail = (id, fields = {}) => ({
  id, body_hash: 'hash-' + id, sender: 'test@example.invalid', subject: id,
  attachments: [], warnings: [], detection: null, ...fields,
})

test('unavailable-mail placeholders do not become dashboard rows', () => {
  const messages = [mail('collected'), ...['mail_not_found', 'message_too_large', 'rate_limited']
    .map((reason) => mail(reason, { body_hash: null, warnings: [reason] }))]
  assert.deepEqual(collectedMailRows(messages).map((row) => row.id), ['collected'])
})

test('a collected mail with a real detector failure stays visible', () => {
  const [row] = collectedMailRows([mail('failed-analysis', { detection: { status: 'failed' } })])
  assert.equal(row.status, 'failed')
  assert.equal(row.subject, 'failed-analysis')
})

test('the subject text does not decide whether a real mail is hidden', () => {
  assert.equal(collectedMailRows([mail('real', { subject: '가져오지 못한 메일' })]).length, 1)
  assert.deepEqual(collectedMailRows([mail('missing', { body_hash: null })]), [])
})
