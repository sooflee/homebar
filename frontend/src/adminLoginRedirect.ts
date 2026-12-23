export const ADMIN_HOME = '/admin'

const ADMIN_PATH_RE = /^\/admin(?:\/[A-Za-z0-9_-]+)*$/

export function safeAdminNext(raw: string | null | undefined): string | null {
  if (typeof raw !== 'string') return null
  if (raw.length === 0 || raw.length > 200) return null
  if (!ADMIN_PATH_RE.test(raw)) return null
  return raw
}

export function adminLoginPath(pathname: string): string {
  const next = safeAdminNext(pathname)
  if (next === null || next === ADMIN_HOME) {
    return '/login'
  }
  return `/login?next=${encodeURIComponent(next)}`
}
