import { expect, test as base } from '@playwright/test'

import { installReadOnlyGuard } from './readOnly'

// Shared live smoke fixture: every test using `page` installs the read-only /api/** guard
// before any page code runs, then fails if the test attempted a production mutation.
export const test = base.extend({
  page: async ({ page }, use) => {
    const guard = await installReadOnlyGuard(page)
    // oxlint-disable-next-line react-hooks/rules-of-hooks -- Playwright's fixture callback, not a hook.
    await use(page)
    expect(guard.violations, 'live smoke attempted a production mutation').toEqual([])
  },
})

export { expect }
