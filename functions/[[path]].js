// SPA fallback for the classic Pages project: serve the matching static asset, or
// index.html for client-side routes (/b/:slug, /staff, /admin, ...).
import { withSecurityHeaders } from './_lib/security-headers.js'

export async function onRequest(context) {
  const response = await context.next()
  if (response.status !== 404) {
    return withSecurityHeaders(response)
  }
  const accepts = context.request.headers.get('accept') || ''
  if (context.request.method !== 'GET' || !accepts.includes('text/html')) {
    return withSecurityHeaders(response)
  }
  const url = new URL(context.request.url)
  const fallback = await context.env.ASSETS.fetch(new URL('/index.html', url).toString())
  return withSecurityHeaders(fallback)
}
