import { test, before, after } from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { classifySyncStatus, createDashboardServer, parsePhases } from './server.mjs'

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
    getSyncStatus: async () => ({
      branch: 'main',
      behind: 12,
      ahead: 0,
      dirtyCount: 2,
      threshold: 10,
      warning: true,
      behindSome: true,
      fetched: true,
      fetchError: '',
    }),
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  port = server.address().port
})

after(async () => {
  await new Promise((resolve) => server.close(resolve))
})

function requestTo(targetPort, path, { method = 'GET', headers = {}, body } = {}) {
  return new Promise((resolve, reject) => {
    const req = http.request(
      { hostname: '127.0.0.1', port: targetPort, path, method, headers },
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

function request(path, options) {
  return requestTo(port, path, options)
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

test('parses current phase from GOALS and classifies sync warning threshold', () => {
  const phases = parsePhases(`## Current phase

**Phase 1 — MVP foundation (complete; exit review 0017).**
Old.

**Phase 2 — Party-proof hardening (current).** Now.

## Phases / roadmap

1. **Phase 1 — MVP foundation (complete; exit review 0017):** old.
2. **Phase 2 — Party-proof hardening (current):** now.
3. **Phase 3 — Guest payments:** next.
`)
  assert.deepEqual(
    phases.map(({ number, status }) => ({ number, status })),
    [
      { number: 1, status: 'completed' },
      { number: 2, status: 'current' },
      { number: 3, status: 'upcoming' },
    ],
  )
  assert.equal(classifySyncStatus({ behind: 9, ahead: 0 }, 10).warning, false)
  assert.equal(classifySyncStatus({ behind: 10, ahead: 0 }, 10).warning, true)
  assert.equal(classifySyncStatus({ behind: 12, ahead: 0 }, 10).behindSome, true)
})

test('returns local sync warning from /api/sync-status on loopback', async () => {
  const res = await request('/api/sync-status', { headers: { Host: localHost() } })
  assert.equal(res.status, 200)
  const body = JSON.parse(res.body)
  assert.equal(body.behind, 12)
  assert.equal(body.warning, true)
  assert.equal(body.dirtyCount, 2)
})

test('does not expose internal error details on unexpected failures', async () => {
  const errorServer = createDashboardServer({
    csrfToken: TOKEN,
    getState: async () => {
      throw new Error('secret internal stack detail')
    },
    getSyncStatus: async () => ({}),
  })
  await new Promise((resolve) => errorServer.listen(0, '127.0.0.1', resolve))
  const errorPort = errorServer.address().port
  try {
    const res = await requestTo(errorPort, '/api/state', {
      headers: { Host: `127.0.0.1:${errorPort}` },
    })
    assert.equal(res.status, 500)
    const body = JSON.parse(res.body)
    assert.equal(body.error, 'Internal dashboard error')
    assert.ok(!res.body.includes('secret internal stack detail'))
  } finally {
    await new Promise((resolve) => errorServer.close(resolve))
  }
})

test('handles a serialization failure after headers are sent without crashing', async () => {
  const errorServer = createDashboardServer({
    csrfToken: TOKEN,
    getState: async () => ({ bad: 1n }),
    getSyncStatus: async () => ({}),
  })
  await new Promise((resolve) => errorServer.listen(0, '127.0.0.1', resolve))
  const errorPort = errorServer.address().port
  try {
    const res = await requestTo(errorPort, '/api/state', {
      headers: { Host: `127.0.0.1:${errorPort}` },
    })
    assert.equal(res.status, 200)
    assert.equal(res.body, '')
  } finally {
    await new Promise((resolve) => errorServer.close(resolve))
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
