import { expect, test, type BrowserContext } from '@playwright/test'

import { screenshot } from './helpers'

async function signupAdmin(context: BrowserContext): Promise<string> {
  const id = crypto.randomUUID().slice(0, 8)
  const barName = `Bar ${id}`
  const response = await context.request.post('/api/auth/signup', {
    data: {
      email: `admin-${id}@example.com`,
      password: 'password123',
      bar_name: barName,
      slug: `bar-${id}`,
    },
  })
  expect(response.status()).toBe(201)
  return barName
}

test('admin returns to the dashboard from shift codes', async ({ context, page }) => {
  const barName = await signupAdmin(context)
  await page.goto('/admin/shift-codes')
  await expect(page.getByRole('heading', { name: 'Shift codes' })).toBeVisible()
  const backLink = page.getByRole('link', { name: 'Back to admin' })
  await expect(backLink).toBeVisible()
  await expect(backLink).toHaveAttribute('href', '/admin')
  await screenshot(page, 'admin-shift-codes-back-link.png')
  await backLink.click()
  await expect(page).toHaveURL(/\/admin$/)
  await expect(page.getByRole('heading', { name: barName })).toBeVisible()
})

test('back link stays visible while shift codes load and after a load error', async ({
  context,
  page,
}) => {
  const barName = await signupAdmin(context)
  let release!: () => void
  const gate = new Promise<void>((resolve) => {
    release = resolve
  })
  await page.route('**/api/admin/shift-codes', async (route) => {
    await gate
    await route.abort()
  })

  await page.goto('/admin/shift-codes')
  const backLink = page.getByRole('link', { name: 'Back to admin' })
  await expect(page.getByText('Loading shift codes…')).toBeVisible()
  await expect(backLink).toBeVisible()
  await expect(backLink).toHaveAttribute('href', '/admin')
  await screenshot(page, 'admin-shift-codes-back-link-loading.png')

  release()
  await expect(page.getByRole('alert')).toContainText('Could not load shift codes')
  await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible()
  await expect(backLink).toBeVisible()
  await screenshot(page, 'admin-shift-codes-back-link-error.png')

  await backLink.click()
  await expect(page).toHaveURL(/\/admin$/)
  await expect(page.getByRole('heading', { name: barName })).toBeVisible()
})

test('admin creates a shift code, sees the plaintext once, and copies it', async ({
  context,
  page,
}) => {
  await signupAdmin(context)
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], {
    origin: 'http://127.0.0.1:4173',
  })

  await page.goto('/admin/shift-codes')
  await expect(page.getByRole('heading', { name: 'Shift codes' })).toBeVisible()
  await expect(page.getByText('No shift codes yet.')).toBeVisible()
  await screenshot(page, 'admin-shift-codes-empty.png')

  await page.getByLabel('Label').fill('Friday night')
  await page.getByLabel('Role').selectOption('bartender')
  await page.getByRole('button', { name: 'Create code' }).click()

  const panel = page.getByRole('region', { name: 'New shift code' })
  await expect(panel).toBeVisible()
  const codeText = (await panel.locator('code').textContent())?.trim() ?? ''
  expect(codeText).toMatch(/^[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}$/)
  await expect(panel.getByText('This code will not be shown again.')).toBeVisible()

  await expect(panel).toContainText('Friday night')
  await expect(panel).toContainText('Bartender')
  await expect(panel).toContainText('Expires Never')

  const row = page.getByRole('listitem').filter({ hasText: 'Friday night' })
  await expect(row).toContainText('bartender')
  await expect(row).toContainText('Active')
  await expect(page.getByLabel('Label')).toHaveValue('')
  await screenshot(page, 'admin-shift-codes-created.png')

  await panel.getByRole('button', { name: 'Copy code' }).click()
  await expect(panel.getByRole('button', { name: 'Copied' })).toBeVisible()
  const clipboard = await page.evaluate(() => navigator.clipboard.readText())
  expect(clipboard).toBe(codeText)
  await screenshot(page, 'admin-shift-codes-copied.png')

  await page.reload()
  await expect(page.getByRole('listitem').filter({ hasText: 'Friday night' })).toContainText(
    'Active',
  )
  await expect(page.locator('body')).not.toContainText(codeText)
  await expect(page.getByRole('region', { name: 'New shift code' })).toHaveCount(0)
  await screenshot(page, 'admin-shift-codes-list.png')
})

test('created shift-code receipt shows the label, role, and expiry in the live region', async ({
  context,
  page,
}) => {
  await signupAdmin(context)
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], {
    origin: 'http://127.0.0.1:4173',
  })
  const future = new Date(Date.now() + 24 * 60 * 60 * 1000)
  const pad = (value: number) => String(value).padStart(2, '0')
  const expiry = `${future.getFullYear()}-${pad(future.getMonth() + 1)}-${pad(
    future.getDate(),
  )} ${pad(future.getHours())}:${pad(future.getMinutes())}`

  await page.goto('/admin/shift-codes')
  await expect(page.getByRole('heading', { name: 'Shift codes' })).toBeVisible()

  await page.getByLabel('Label').fill('Tonight bartender')
  await page.getByLabel('Role').selectOption('bartender')
  await page.getByLabel('Expires at (optional)').fill(expiry)
  await page.getByRole('button', { name: 'Create code' }).click()

  const panel = page.getByRole('region', { name: 'New shift code' })
  await expect(panel).toBeVisible()
  const codeText = (await panel.locator('code').textContent())?.trim() ?? ''
  const live = panel.getByRole('status')
  await expect(live).toContainText(codeText)
  await expect(live).toContainText('Tonight bartender')
  await expect(live).toContainText('Bartender')
  await expect(live).toContainText('Expires ')
  await expect(live).not.toContainText('Expires Never')
  const time = live.locator('time')
  await expect(time).toBeVisible()
  await expect(time).toHaveAttribute('datetime', /Z$/)
  await screenshot(page, 'admin-shift-codes-created-with-expiry.png')

  await panel.getByRole('button', { name: 'Copy code' }).click()
  await expect(panel.getByRole('button', { name: 'Copied' })).toBeVisible()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(codeText)
})

test('admin revokes a shift code only after confirming', async ({ context, page }) => {
  await signupAdmin(context)
  const created = await context.request.post('/api/admin/shift-codes', {
    data: { label: 'Revoke me', role: 'server' },
  })
  expect(created.status()).toBe(201)

  await page.goto('/admin/shift-codes')
  const row = page.getByRole('listitem').filter({ hasText: 'Revoke me' })
  await expect(row).toContainText('Active')

  let dismissedMessage = ''
  page.once('dialog', async (dialog) => {
    dismissedMessage = dialog.message()
    await dialog.dismiss()
  })
  await row.getByRole('button', { name: 'Revoke' }).click()
  await expect.poll(() => dismissedMessage).toBe('Revoke this shift code?')
  await expect(row).toContainText('Active')
  await expect(row.getByRole('button', { name: 'Revoke' })).toBeVisible()

  let acceptedMessage = ''
  page.once('dialog', async (dialog) => {
    acceptedMessage = dialog.message()
    await dialog.accept()
  })
  await row.getByRole('button', { name: 'Revoke' }).click()
  await expect.poll(() => acceptedMessage).toBe('Revoke this shift code?')
  await expect(row).toContainText('Revoked')
  await expect(row.getByRole('button', { name: 'Revoke' })).toHaveCount(0)
  await screenshot(page, 'admin-shift-codes-revoked.png')
})

test('repeated revoke buttons have distinct accessible names', async ({ context, page }) => {
  await signupAdmin(context)
  for (const [label, role] of [
    ['Friday night', 'bartender'],
    ['Saturday night', 'server'],
  ] as const) {
    const created = await context.request.post('/api/admin/shift-codes', {
      data: { label, role },
    })
    expect(created.status()).toBe(201)
  }

  await page.goto('/admin/shift-codes')
  await expect(page.getByRole('heading', { name: 'Shift codes' })).toBeVisible()

  const fridayButton = page.getByRole('button', {
    name: /^Revoke shift code Friday night created /,
  })
  const saturdayButton = page.getByRole('button', {
    name: /^Revoke shift code Saturday night created /,
  })
  await expect(fridayButton).toBeVisible()
  await expect(saturdayButton).toBeVisible()
  await expect(fridayButton).toHaveText('Revoke')
  await expect(saturdayButton).toHaveText('Revoke')

  const labels = await page
    .locator('.revoke-button')
    .evaluateAll((buttons) => buttons.map((button) => button.getAttribute('aria-label') ?? ''))
  expect(labels).toHaveLength(2)
  expect(new Set(labels).size).toBe(2)
  expect(labels.join('\n')).toContain('Friday night')
  expect(labels.join('\n')).toContain('Saturday night')
  await screenshot(page, 'admin-shift-codes-accessible-names.png')
})

test('admin sees expired codes and create validation errors', async ({ context, page }) => {
  await signupAdmin(context)
  const expiresAt = new Date(Date.now() + 2000).toISOString().slice(0, 19) + 'Z'
  const created = await context.request.post('/api/admin/shift-codes', {
    data: { label: 'Old code', role: 'bartender', expires_at: expiresAt },
  })
  expect(created.status()).toBe(201)
  await page.waitForTimeout(2500)

  await page.goto('/admin/shift-codes')
  const row = page.getByRole('listitem').filter({ hasText: 'Old code' })
  await expect(row).toContainText('Expired')
  await screenshot(page, 'admin-shift-codes-expired.png')

  await page.getByLabel('Label').fill('Past code')
  await page.getByLabel('Expires at (optional)').fill('2020-01-01T12:00')
  await page.getByRole('button', { name: 'Create code' }).click()
  await expect(page.getByRole('alert')).toContainText(
    'Expires at must be a future UTC timestamp',
  )
  await expect(page.getByRole('region', { name: 'New shift code' })).toHaveCount(0)
  await screenshot(page, 'admin-shift-codes-error.png')
})

test('signed-out deep link returns to the requested admin page after login', async ({
  page,
  request,
}) => {
  const id = crypto.randomUUID().slice(0, 8)
  const email = `deep-link-${id}@example.com`
  const password = 'password123'
  const signup = await request.post('/api/auth/signup', {
    data: {
      email,
      password,
      bar_name: `Deep Link Bar ${id}`,
      slug: `deep-link-bar-${id}`,
    },
  })
  expect(signup.status()).toBe(201)

  await page.goto('/admin/shift-codes')
  await expect(page).toHaveURL(/\/login\?next=%2Fadmin%2Fshift-codes$/)
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible()
  await expect(page.getByText('Log in to continue')).toBeVisible()
  await screenshot(page, 'admin-deep-link-login-hint.png')

  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(password)
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/admin\/shift-codes$/)
  await expect(page.getByRole('heading', { name: 'Shift codes' })).toBeVisible()
  await expect(page.getByText('No shift codes yet.')).toBeVisible()
  await screenshot(page, 'admin-deep-link-returned.png')
})

test('a new shift code is announced, focused, and Copy code is reachable by keyboard', async ({
  context,
  page,
}) => {
  await signupAdmin(context)
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], {
    origin: 'http://127.0.0.1:4173',
  })

  await page.goto('/admin/shift-codes')
  await expect(page.getByRole('heading', { name: 'Shift codes' })).toBeVisible()

  await page.getByLabel('Label').fill('Saturday night')
  await page.getByLabel('Role').selectOption('server')
  await page.getByRole('button', { name: 'Create code' }).click()

  const heading = page.getByRole('heading', { name: 'New shift code', level: 2 })
  await expect(heading).toBeVisible()
  await expect(heading).toBeFocused()

  const panel = page.getByRole('region', { name: 'New shift code' })
  const codeText = (await panel.locator('code').textContent())?.trim() ?? ''
  expect(codeText).toMatch(/^[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}$/)
  const live = panel.getByRole('status')
  await expect(live).toContainText(codeText)
  await expect(live).toContainText('This code will not be shown again.')
  await expect(page.getByRole('listitem').filter({ hasText: 'Saturday night' })).toContainText(
    'Active',
  )
  await screenshot(page, 'admin-shift-codes-created-announced.png')

  await page.keyboard.press('Tab')
  const copyButton = page.getByRole('button', { name: 'Copy code' })
  await expect(copyButton).toBeFocused()
  await copyButton.click()
  await expect(panel.getByText('Code copied to clipboard.')).toBeVisible()
  await expect(panel.getByRole('button', { name: 'Copied' })).toBeVisible()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(codeText)
  await screenshot(page, 'admin-shift-codes-copied-status.png')
})
