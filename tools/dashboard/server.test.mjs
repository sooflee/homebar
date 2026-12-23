import { test, before, after } from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { createDashboardServer } from './server.mjs'

const TOKEN = 'test-token'
let server
let port
let stateCalls = 0

before(async () => {
  server = createDashboardServer({
    csrfToken: TOKEN,
    getState: async () => {
      stateCalls += 1
      return { ok: true }
    },
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  port = server.address().port
})

after(async () => {
  await new Promise((resolve) => server.close(resolve))
})

function request(path, { method = 'GET', headers = {}, body } = {}) {
  return new Promise((resolve, reject) => {
    const req = http.request(
      { hostname: '127.0.0.1', port, path, method, headers },
      (res) => {
        let data = ''
        res.on('data', (chunk) => (data += chunk))
        res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, body: data }))
      },
    )
    req.on('error', reject)
    if (body !== undefined) req.write(body)
    req.end()
  })
}

const localHost = () => `127.0.0.1:${port}`
const localOrigin = () => `http://127.0.0.1:${port}`

test('includes per-run csrfToken in /api/state response', async () => {
  const res = await request('/api/state', { headers: { Host: localHost() } })
  assert.equal(res.status, 200)
  const body = JSON.parse(res.body)
  assert.equal(body.csrfToken, TOKEN)
  assert.equal(body.ok, true)
})

test('rejects non-local Host on /api/state and /api/action with 403', async () => {
  const before = stateCalls
  const stateRes = await request('/api/state', { headers: { Host: 'evil.example' } })
  assert.equal(stateRes.status, 403)
  assert.equal(JSON.parse(stateRes.body).error, 'Invalid Host header')
  assert.equal(stateRes.headers['content-type'], 'application/json; charset=utf-8')
  assert.equal(stateCalls, before)

  const actionRes = await request('/api/action', {
    method: 'POST',
    headers: {
      Host: 'evil.example',
      Origin: 'http://evil.example',
      'Content-Type': 'text/plain',
      'X-Dashboard-Token': TOKEN,
    },
    body: JSON.stringify({ action: 'nope' }),
  })
  assert.equal(actionRes.status, 403)
  assert.equal(JSON.parse(actionRes.body).error, 'Invalid Host header')
})

test('rejects cross-origin Origin header with 403', async () => {
  const res = await request('/api/state', {
    headers: { Host: localHost(), Origin: 'http://evil.example' },
  })
  assert.equal(res.status, 403)
  assert.equal(JSON.parse(res.body).error, 'Cross-origin request rejected')
})

test('rejects non-JSON Content-Type on /api/action with 415', async () => {
  const res = await request('/api/action', {
    method: 'POST',
    headers: {
      Host: localHost(),
      Origin: localOrigin(),
      'Content-Type': 'text/plain',
      'X-Dashboard-Token': TOKEN,
    },
    body: JSON.stringify({ action: 'nope' }),
  })
  assert.equal(res.status, 415)
  assert.equal(JSON.parse(res.body).error, 'Content-Type must be application/json')
})

test('rejects missing or wrong X-Dashboard-Token with 403', async () => {
  for (const headers of [
    { Host: localHost(), 'Content-Type': 'application/json' },
    { Host: localHost(), 'Content-Type': 'application/json', 'X-Dashboard-Token': 'wrong' },
  ]) {
    const res = await request('/api/action', {
      method: 'POST',
      headers,
      body: JSON.stringify({ action: 'nope' }),
    })
    assert.equal(res.status, 403)
    assert.equal(JSON.parse(res.body).error, 'Invalid or missing CSRF token')
  }
})

test('allows valid local request with token and reaches action validation (400 unknown action)', async () => {
  const res = await request('/api/action', {
    method: 'POST',
    headers: {
      Host: localHost(),
      Origin: localOrigin(),
      'Content-Type': 'application/json; charset=utf-8',
      'X-Dashboard-Token': TOKEN,
    },
    body: JSON.stringify({ action: 'nope' }),
  })
  assert.equal(res.status, 400)
  assert.match(JSON.parse(res.body).error, /Unknown action/)
})
