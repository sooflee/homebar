// Read-only request policy for the production persona audit. Every /api/** request made by
// the audit journeys is classified here: safe reads pass through, non-mutating beacons are
// stubbed locally, and every other non-safe request is blocked (and fails the journey).

const SAFE_METHODS = new Set(['GET', 'HEAD', 'OPTIONS'])

const STUB_RESPONSES = new Set(['/api/bars/funnel-events', '/api/bars/client-errors'])

const ALLOWED_POSTS = new Set(['/api/staff/session'])

export type RequestDecision = 'allow' | 'stub' | 'block'

export function classifyRequest(method: string, pathname: string): RequestDecision {
  const normalizedMethod = method.toUpperCase()
  if (SAFE_METHODS.has(normalizedMethod)) {
    return 'allow'
  }
  if (normalizedMethod === 'POST') {
    if (ALLOWED_POSTS.has(pathname)) {
      return 'allow'
    }
    if (STUB_RESPONSES.has(pathname)) {
      return 'stub'
    }
  }
  return 'block'
}
