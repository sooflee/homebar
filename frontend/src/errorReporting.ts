export const APP_RELEASE =
  typeof __APP_RELEASE__ === 'string' && __APP_RELEASE__ ? __APP_RELEASE__ : 'dev'

type ClientErrorPayload = {
  route: string
  error_name: string
  error_message: string
  release: string
  bar_slug?: string
}

function sanitizeRoute(route: string): string {
  const path = route.split('?')[0].split('#')[0].trim().slice(0, 200)
  return path || '/'
}

function barSlugFromPath(pathname: string): string | undefined {
  const match = /^\/b\/([^/]+)/.exec(pathname)
  if (!match) {
    return undefined
  }
  let slug = match[1]
  try {
    slug = decodeURIComponent(slug)
  } catch {
    // Keep the raw segment when it is not valid percent-encoding.
  }
  return slug.slice(0, 100) || undefined
}

function describeError(error: unknown): { errorName: string; errorMessage: string } {
  if (error instanceof Error) {
    return {
      errorName: (error.name || 'Error').slice(0, 100),
      errorMessage: (error.message || '').slice(0, 500),
    }
  }
  if (typeof error === 'string') {
    return { errorName: 'Error', errorMessage: error.slice(0, 500) }
  }
  let message = ''
  try {
    if (error !== null && typeof error === 'object') {
      const json = JSON.stringify(error)
      message = typeof json === 'string' ? json : String(error)
    } else {
      message = String(error)
    }
  } catch {
    message = ''
  }
  return { errorName: 'UnknownError', errorMessage: message.slice(0, 500) }
}

export function reportClientError(error: unknown, route?: string): void {
  const pathname = window.location.pathname
  const { errorName, errorMessage } = describeError(error)
  const payload: ClientErrorPayload = {
    route: sanitizeRoute(route ?? pathname),
    error_name: errorName,
    error_message: errorMessage,
    release: APP_RELEASE,
  }
  const barSlug = barSlugFromPath(pathname)
  if (barSlug) {
    payload.bar_slug = barSlug
  }

  try {
    const request = fetch('/api/bars/client-errors', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      keepalive: true,
    })
    void request.catch(() => undefined)
  } catch {
    // Reporting must never throw, recurse, or show a visible failure.
  }
}

export function installGlobalErrorHandlers(): () => void {
  const onError = (event: ErrorEvent) => {
    reportClientError(event.error ?? event.message)
  }
  const onUnhandledRejection = (event: PromiseRejectionEvent) => {
    reportClientError(event.reason)
  }
  window.addEventListener('error', onError)
  window.addEventListener('unhandledrejection', onUnhandledRejection)
  return () => {
    window.removeEventListener('error', onError)
    window.removeEventListener('unhandledrejection', onUnhandledRejection)
  }
}
