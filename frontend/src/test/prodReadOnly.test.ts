import { describe, expect, it } from 'vitest'
import { classifyRequest } from '../../production/readOnly'

describe('classifyRequest (read-only production audit guard)', () => {
  it('allows safe read methods', () => {
    expect(classifyRequest('GET', '/api/bars/demo-bar')).toBe('allow')
    expect(classifyRequest('HEAD', '/api/health')).toBe('allow')
    expect(classifyRequest('OPTIONS', '/api/staff/session')).toBe('allow')
    expect(classifyRequest('get', '/api/staff/orders')).toBe('allow')
  })

  it('allows the staff session sign-in POST (cookie only)', () => {
    expect(classifyRequest('POST', '/api/staff/session')).toBe('allow')
    expect(classifyRequest('post', '/api/staff/session')).toBe('allow')
  })

  it('stubs analytics and client-error beacons instead of writing production rows', () => {
    expect(classifyRequest('POST', '/api/bars/funnel-events')).toBe('stub')
    expect(classifyRequest('POST', '/api/bars/client-errors')).toBe('stub')
  })

  it('blocks every mutating request across guest, staff, admin and auth paths', () => {
    const blocked: [string, string][] = [
      ['POST', '/api/bars/demo-bar/orders'],
      ['POST', '/api/bars/demo-bar/feedback'],
      ['POST', '/api/staff/orders'],
      ['PATCH', '/api/staff/orders/order-1'],
      ['DELETE', '/api/staff/orders/order-1'],
      ['POST', '/api/staff/menu/categories'],
      ['PATCH', '/api/staff/menu/categories/cat-1'],
      ['DELETE', '/api/staff/menu/categories/cat-1'],
      ['POST', '/api/staff/menu/drinks'],
      ['PATCH', '/api/staff/menu/drinks/drink-1'],
      ['DELETE', '/api/staff/menu/drinks/drink-1'],
      ['POST', '/api/admin/shift-codes'],
      ['DELETE', '/api/admin/shift-codes/code-1'],
      ['PATCH', '/api/admin/bar'],
      ['POST', '/api/auth/login'],
      ['POST', '/api/auth/signup'],
      ['POST', '/api/auth/logout'],
      ['DELETE', '/api/staff/session'],
      ['PUT', '/api/staff/session'],
      ['DELETE', '/api/bars/funnel-events'],
      ['PATCH', '/api/bars/client-errors'],
    ]
    for (const [method, pathname] of blocked) {
      expect(classifyRequest(method, pathname), `${method} ${pathname}`).toBe('block')
    }
    expect(classifyRequest('POST', '/api/staff/session/extra')).toBe('block')
  })
})
