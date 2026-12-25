// @vitest-environment node
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it, vi } from 'vitest'

const FRONTEND = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

function read(relativePath: string): string {
  return fs.readFileSync(path.join(FRONTEND, relativePath), 'utf8')
}

type FakeRoute = {
  request: () => { method: () => string; url: () => string }
  continue: ReturnType<typeof vi.fn>
  fulfill: ReturnType<typeof vi.fn>
}

function fakePage() {
  const handlers: { pattern: string; handler: (route: FakeRoute) => Promise<void> | void }[] = []
  const page = {
    route: async (pattern: string, handler: (route: FakeRoute) => Promise<void> | void) => {
      handlers.push({ pattern, handler })
    },
  }
  return { page, handlers }
}

function fakeRoute(method: string, url: string): FakeRoute {
  return {
    request: () => ({ method: () => method, url: () => url }),
    continue: vi.fn(async () => {}),
    fulfill: vi.fn(async () => {}),
  }
}

async function loadGuard() {
  const mod = await import('../live/readOnly')
  return mod.installReadOnlyGuard
}

describe('live smoke shared read-only fixture', () => {
  it('every live smoke browser test uses the shared read-only fixture', () => {
    const smoke = read('live/smoke.spec.ts')
    expect(smoke).toMatch(/import\s*\{\s*expect,\s*test\s*\}\s*from\s*['"]\.\/fixtures['"]/)
    expect(smoke).not.toContain('@playwright/test')
    expect(read('live/fixtures.ts')).toContain('installReadOnlyGuard')
  })

  it('live smoke fixture installs the read-only guard on the page fixture', () => {
    const fixtures = read('live/fixtures.ts')
    const guardIndex = fixtures.indexOf('installReadOnlyGuard')
    const useIndex = fixtures.indexOf('use(page)')
    const violationsIndex = fixtures.indexOf('violations')
    expect(guardIndex).toBeGreaterThanOrEqual(0)
    expect(useIndex).toBeGreaterThan(guardIndex)
    expect(violationsIndex).toBeGreaterThan(useIndex)
    expect(fixtures).toContain('toEqual([])')
  })

  it('read-only guard stubs funnel-events and client-errors with 204', async () => {
    const installReadOnlyGuard = await loadGuard()
    const { page, handlers } = fakePage()
    await installReadOnlyGuard(page as never)
    expect(handlers).toHaveLength(1)
    expect(handlers[0].pattern).toBe('**/api/**')

    for (const pathname of ['/api/bars/funnel-events', '/api/bars/client-errors']) {
      const route = fakeRoute('POST', `https://homebar-8d5.pages.dev${pathname}`)
      await handlers[0].handler(route)
      expect(route.fulfill).toHaveBeenCalledWith({ status: 204 })
      expect(route.continue).not.toHaveBeenCalled()
    }
  })

  it('read-only guard allows safe reads and blocks mutations', async () => {
    const installReadOnlyGuard = await loadGuard()
    const { page, handlers } = fakePage()
    const guard = await installReadOnlyGuard(page as never)

    const readRoute = fakeRoute('GET', 'https://homebar-8d5.pages.dev/api/bars/demo-bar')
    await handlers[0].handler(readRoute)
    expect(readRoute.continue).toHaveBeenCalledTimes(1)
    expect(readRoute.fulfill).not.toHaveBeenCalled()

    const writeRoute = fakeRoute('POST', 'https://homebar-8d5.pages.dev/api/bars/demo-bar/orders')
    await handlers[0].handler(writeRoute)
    expect(writeRoute.continue).not.toHaveBeenCalled()
    expect(writeRoute.fulfill).toHaveBeenCalledWith(
      expect.objectContaining({ status: 403 }),
    )
    expect(guard.violations).toEqual(['POST /api/bars/demo-bar/orders'])
  })
})
