import { expect, test, type APIRequestContext, type BrowserContext } from '@playwright/test'

import { screenshot } from './helpers'

function uniqueId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
}

async function signupAdmin(
  context: BrowserContext,
  id: string,
): Promise<{ barName: string; slug: string }> {
  const barName = `Settings Bar ${id}`
  const slug = `settings-bar-${id}`
  const response = await context.request.post('/api/auth/signup', {
    data: {
      email: `settings-${id}@example.com`,
      password: 'password123',
      bar_name: barName,
      slug,
    },
  })
  expect(response.status()).toBe(201)
  return { barName, slug }
}

async function signupOtherBar(request: APIRequestContext, id: string): Promise<string> {
  const slug = `other-bar-${id}`
  const response = await request.post('/api/auth/signup', {
    data: {
      email: `other-${id}@example.com`,
      password: 'password123',
      bar_name: `Other Bar ${id}`,
      slug,
    },
  })
  expect(response.status()).toBe(201)
  return slug
}

test('admin returns to the dashboard from bar settings', async ({ context, page }) => {
  const id = uniqueId()
  const { barName } = await signupAdmin(context, id)
  await page.goto('/admin/settings')
  await expect(page.getByRole('heading', { name: 'Restaurant settings' })).toBeVisible()
  const backLink = page.getByRole('link', { name: 'Back to admin' })
  await expect(backLink).toBeVisible()
  await expect(backLink).toHaveAttribute('href', '/admin')
  await screenshot(page, 'admin-settings-back-link.png')
  await backLink.click()
  await expect(page).toHaveURL(/\/admin$/)
  await expect(page.getByRole('heading', { name: barName })).toBeVisible()
})

test('back link stays visible while settings load and after a load error', async ({
  context,
  page,
}) => {
  const id = uniqueId()
  const { barName } = await signupAdmin(context, id)
  let release!: () => void
  const gate = new Promise<void>((resolve) => {
    release = resolve
  })
  await page.route('**/api/admin/bar', async (route) => {
    await gate
    await route.abort()
  })

  await page.goto('/admin/settings')
  const backLink = page.getByRole('link', { name: 'Back to admin' })
  await expect(page.getByText('Loading restaurant settings…')).toBeVisible()
  await expect(backLink).toBeVisible()
  await expect(backLink).toHaveAttribute('href', '/admin')
  await screenshot(page, 'admin-settings-back-link-loading.png')

  release()
  await expect(page.getByRole('alert')).toContainText('Could not load restaurant settings')
  await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible()
  await expect(backLink).toBeVisible()
  await screenshot(page, 'admin-settings-back-link-error.png')

  await backLink.click()
  await expect(page).toHaveURL(/\/admin$/)
  await expect(page.getByRole('heading', { name: barName })).toBeVisible()
})

test('slug field explains guest-link impact and previews changes before saving', async ({
  context,
  page,
}) => {
  const id = uniqueId()
  const { slug } = await signupAdmin(context, id)
  const newSlug = `party-bar-${id}`

  await page.goto('/admin/settings')
  await expect(page.getByRole('heading', { name: 'Restaurant settings' })).toBeVisible()

  const slugInput = page.getByLabel('Slug')
  await expect(slugInput).toHaveValue(slug)
  await expect(slugInput).toHaveAttribute('aria-describedby', 'settings-slug-hint')
  const hint = page.locator('#settings-slug-hint')
  await expect(hint).toBeVisible()
  await expect(hint).toContainText('guest link and QR code')
  await expect(hint).toContainText('breaks links already shared')
  await expect(page.locator('#settings-slug-change')).toHaveCount(0)
  await screenshot(page, 'admin-settings-slug-helper.png')

  await slugInput.fill(newSlug)
  const warning = page.locator('#settings-slug-change')
  await expect(warning).toBeVisible()
  await expect(warning).toHaveAttribute('aria-live', 'polite')
  await expect(warning).toContainText(`/b/${slug}`)
  await expect(warning).toContainText(`/b/${newSlug}`)
  await expect(warning).toContainText('already shared will stop working')
  await screenshot(page, 'admin-settings-slug-warning.png')

  await page.getByRole('button', { name: 'Save settings' }).click()
  await expect(page.getByRole('status')).toHaveText('Settings saved.')
  await expect(page.locator('#settings-slug-change')).toHaveCount(0)
  await expect(page.locator('.guest-link')).toContainText(`/b/${newSlug}`)
  await expect(page.getByRole('link', { name: 'View guest menu' })).toHaveAttribute(
    'href',
    `/b/${newSlug}`,
  )
  await screenshot(page, 'admin-settings-slug-saved.png')
})

test('signed-out visitor is redirected from settings to login', async ({ page }) => {
  await page.goto('/admin/settings')
  await expect(page).toHaveURL(/\/login\?next=%2Fadmin%2Fsettings$/)
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible()
  await expect(page.getByText('Log in to continue')).toBeVisible()
})

test('admin edits bar settings and the guest menu moves to the new slug', async ({
  context,
  page,
}) => {
  const id = uniqueId()
  const { barName, slug } = await signupAdmin(context, id)
  const newSlug = `new-slug-${id}`

  await page.goto('/admin')
  await expect(page.getByRole('heading', { name: barName })).toBeVisible()
  await expect(page.locator('body')).not.toContainText('Restaurant settings, menu management')
  const menuLink = page
    .getByRole('navigation', { name: 'Admin sections' })
    .getByRole('link', { name: 'Menu management' })
  await expect(menuLink).toBeVisible()
  await expect(menuLink).toHaveAttribute('href', '/staff/menu')
  await expect(page.getByText('Menu management is coming soon.')).toHaveCount(0)

  const settingsLink = page.getByRole('link', { name: 'Restaurant settings' })
  await expect(settingsLink).toBeVisible()
  await expect(settingsLink).toHaveAttribute('href', '/admin/settings')
  await settingsLink.click()

  await expect(page).toHaveURL(/\/admin\/settings$/)
  await expect(page.getByRole('heading', { name: 'Restaurant settings' })).toBeVisible()
  await expect(page.getByLabel('Name')).toHaveValue(barName)
  await expect(page.getByLabel('Tagline')).toHaveValue('')
  await expect(page.getByLabel('Slug')).toHaveValue(slug)
  await expect(page.getByLabel('Currency')).toHaveValue('USD')
  await expect(page.getByText(`/b/${slug}`)).toBeVisible()
  await expect(page.getByRole('link', { name: 'View guest menu' })).toHaveAttribute(
    'href',
    `/b/${slug}`,
  )
  await screenshot(page, 'admin-settings-form.png')

  await page.getByLabel('Name').fill('The New Bar')
  await page.getByLabel('Tagline').fill('Cold drinks, good company')
  await page.getByLabel('Slug').fill(newSlug)
  await page.getByLabel('Currency').fill('eur')
  await page.getByRole('button', { name: 'Save settings' }).click()

  await expect(page.getByRole('status')).toHaveText('Settings saved.')
  await expect(page.getByLabel('Name')).toHaveValue('The New Bar')
  await expect(page.getByLabel('Tagline')).toHaveValue('Cold drinks, good company')
  await expect(page.getByLabel('Slug')).toHaveValue(newSlug)
  await expect(page.getByLabel('Currency')).toHaveValue('EUR')
  await expect(page.getByText(`/b/${newSlug}`)).toBeVisible()
  await expect(page.getByRole('link', { name: 'View guest menu' })).toHaveAttribute(
    'href',
    `/b/${newSlug}`,
  )
  await screenshot(page, 'admin-settings-saved.png')

  await page.getByLabel('Name').fill('The New Bar Edited')
  await expect(page.getByRole('status')).toHaveCount(0)
  await page.getByLabel('Name').fill('The New Bar')

  const updated = await context.request.get(`/api/bars/${newSlug}`)
  expect(updated.status()).toBe(200)
  const updatedBody = (await updated.json()) as { bar: { name: string; tagline: string } }
  expect(updatedBody.bar.name).toBe('The New Bar')
  expect(updatedBody.bar.tagline).toBe('Cold drinks, good company')
  const old = await context.request.get(`/api/bars/${slug}`)
  expect(old.status()).toBe(404)

  await page.goto(`/b/${newSlug}`)
  await expect(page.getByRole('heading', { name: 'The New Bar' })).toBeVisible()
  await expect(page.getByText('Cold drinks, good company')).toBeVisible()
  await screenshot(page, 'admin-settings-guest-menu.png')
})

test('admin sees inline validation and slug-conflict errors', async ({
  context,
  page,
  request,
}) => {
  const id = uniqueId()
  const { barName, slug } = await signupAdmin(context, id)
  const otherSlug = await signupOtherBar(request, id)

  await page.goto('/admin/settings')
  await expect(page.getByRole('heading', { name: 'Restaurant settings' })).toBeVisible()

  await page.getByLabel('Name').fill('')
  await page.getByRole('button', { name: 'Save settings' }).click()
  await expect(page.getByRole('alert')).toHaveText('Bar name must be 1-80 characters')
  await expect(page.getByRole('status')).toHaveCount(0)
  await screenshot(page, 'admin-settings-error.png')

  await page.getByLabel('Name').fill('Typed Name')
  await expect(page.getByRole('alert')).toHaveCount(0)

  await page.getByLabel('Tagline').fill('x'.repeat(121))
  await page.getByRole('button', { name: 'Save settings' }).click()
  await expect(page.getByRole('alert')).toHaveText('Tagline must be at most 120 characters')
  await expect(page.getByLabel('Name')).toHaveValue('Typed Name')
  await page.getByLabel('Tagline').fill('Fine tagline')

  await page.getByLabel('Slug').fill('Bad Slug!')
  await page.getByRole('button', { name: 'Save settings' }).click()
  await expect(page.getByRole('alert')).toHaveText('Invalid slug')

  await page.getByLabel('Slug').fill('admin')
  await page.getByRole('button', { name: 'Save settings' }).click()
  await expect(page.getByRole('alert')).toHaveText('Slug is reserved')

  await page.getByLabel('Slug').fill(slug)
  await page.getByLabel('Currency').fill('US')
  await page.getByRole('button', { name: 'Save settings' }).click()
  await expect(page.getByRole('alert')).toHaveText('Currency must be a 3-letter code')
  await expect(page.getByLabel('Name')).toHaveValue('Typed Name')
  await expect(page.getByLabel('Currency')).toHaveValue('US')

  await page.getByLabel('Slug').fill(otherSlug)
  await page.getByLabel('Currency').fill('gbp')
  await page.getByRole('button', { name: 'Save settings' }).click()
  await expect(page.getByRole('alert')).toHaveText('Slug is already taken')
  await expect(page.getByLabel('Name')).toHaveValue('Typed Name')
  await expect(page.getByLabel('Currency')).toHaveValue('gbp')
  await expect(page.getByRole('status')).toHaveCount(0)
  await expect(page.getByText(`/b/${slug}`)).toBeVisible()
  await screenshot(page, 'admin-settings-conflict.png')

  const current = await context.request.get('/api/admin/bar')
  expect(current.status()).toBe(200)
  const currentBody = (await current.json()) as { name: string; slug: string; currency: string }
  expect(currentBody.name).toBe(barName)
  expect(currentBody.slug).toBe(slug)
  expect(currentBody.currency).toBe('USD')
})

test('saving a slug with surrounding whitespace trims it to match the preview', async ({
  context,
  page,
}) => {
  const id = uniqueId()
  await signupAdmin(context, id)
  const newSlug = `trimmed-bar-${id}`

  await page.goto('/admin/settings')
  await expect(page.getByRole('heading', { name: 'Restaurant settings' })).toBeVisible()
  await page.getByLabel('Slug').fill(`  ${newSlug}  `)

  const warning = page.locator('#settings-slug-change')
  await expect(warning).toBeVisible()
  await expect(warning).toContainText(`/b/${newSlug}.`)
  await screenshot(page, 'admin-settings-slug-trimmed-warning.png')

  await page.getByRole('button', { name: 'Save settings' }).click()
  await expect(page.getByRole('status')).toHaveText('Settings saved.')
  await expect(page.getByLabel('Slug')).toHaveValue(newSlug)
  await expect(page.locator('.guest-link')).toContainText(`/b/${newSlug}`)
  await expect(page.getByRole('link', { name: 'View guest menu' })).toHaveAttribute(
    'href',
    `/b/${newSlug}`,
  )
  await screenshot(page, 'admin-settings-slug-trimmed-saved.png')

  const updated = await context.request.get(`/api/bars/${newSlug}`)
  expect(updated.status()).toBe(200)
})
