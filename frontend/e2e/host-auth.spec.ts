import { expect, test, type Page } from '@playwright/test'

import { screenshot } from './helpers'

function uniqueId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
}

async function fillSignup(
  page: Page,
  fields: { email: string; password: string; barName: string; slug: string },
): Promise<void> {
  await page.getByLabel('Email').fill(fields.email)
  await page.getByLabel('Password').fill(fields.password)
  await page.getByLabel('Restaurant name').fill(fields.barName)
  await page.getByLabel('Slug').fill(fields.slug)
}

test('landing page links to signup, login, and staff entry', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Opentap' })).toBeVisible()

  const nav = page.getByRole('navigation', { name: 'Get started' })
  const signup = nav.getByRole('link', { name: 'Sign up' })
  const login = nav.getByRole('link', { name: 'Log in' })
  const staff = nav.getByRole('link', { name: 'Staff entry' })
  await expect(signup).toBeVisible()
  await expect(login).toBeVisible()
  await expect(staff).toBeVisible()
  await expect(signup).toHaveAttribute('href', '/signup')
  await expect(login).toHaveAttribute('href', '/login')
  await expect(staff).toHaveAttribute('href', '/staff')
  await screenshot(page, 'landing-host-links.png')
})

test('host login and signup link back to Opentap', async ({ page }) => {
  await page.goto('/login?next=%2Fadmin%2Fshift-codes')

  const loginBack = page.getByRole('link', { name: 'Back to Opentap' })
  await expect(loginBack).toBeVisible()
  await expect(loginBack).toHaveAttribute('href', '/')
  await expect(page.getByText('Log in to continue')).toBeVisible()
  const loginBox = await loginBack.boundingBox()
  expect(loginBox?.height ?? 0).toBeGreaterThanOrEqual(44)
  await screenshot(page, 'host-login-back-home.png')
  await loginBack.click()
  await expect(page).toHaveURL(/\/$/)
  await expect(page.getByRole('heading', { name: 'Opentap' })).toBeVisible()

  await page.goto('/signup')

  const signupBack = page.getByRole('link', { name: 'Back to Opentap' })
  await expect(signupBack).toBeVisible()
  await expect(signupBack).toHaveAttribute('href', '/')
  const signupBox = await signupBack.boundingBox()
  expect(signupBox?.height ?? 0).toBeGreaterThanOrEqual(44)
  await screenshot(page, 'signup-back-home.png')
  await signupBack.click()
  await expect(page).toHaveURL(/\/$/)
  await expect(page.getByRole('heading', { name: 'Opentap' })).toBeVisible()
})

test('host signs up with inline validation and lands on admin', async ({ page }) => {
  const id = uniqueId()
  const email = `host-${id}@example.com`
  const barName = `E2E Bar ${id}`
  const slug = `e2e-signup-${id}`

  await page.goto('/')
  await page.getByRole('link', { name: 'Sign up' }).click()
  await expect(page.getByRole('heading', { name: 'Create your restaurant' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Log in' })).toBeVisible()
  await screenshot(page, 'signup-form.png')

  await fillSignup(page, {
    email,
    password: 'password123',
    barName,
    slug: 'admin',
  })
  await page.getByRole('button', { name: 'Create restaurant' }).click()
  await expect(page.getByRole('alert')).toHaveText('Slug is reserved')
  expect(page.url()).toContain('/signup')
  await screenshot(page, 'signup-error.png')

  await page.getByLabel('Slug').fill(slug)
  await page.getByRole('button', { name: 'Create restaurant' }).click()
  await expect(page).toHaveURL(/\/admin$/)
  await expect(page.getByRole('heading', { name: barName })).toBeVisible()
  await expect(page.getByText(`Signed in as ${email}`)).toBeVisible()
  await expect(page.getByRole('link', { name: 'View guest menu' })).toHaveAttribute(
    'href',
    `/b/${slug}`,
  )
  await expect(page.getByText(`/b/${slug}`)).toBeVisible()
  await expect(
    page
      .getByRole('navigation', { name: 'Admin sections' })
      .getByRole('link', { name: 'Menu management' }),
  ).toBeVisible()
  await screenshot(page, 'signup-admin.png')
})

test('admin dashboard links to menu management and has no coming-soon card', async ({
  context,
  page,
}) => {
  const id = uniqueId()
  const barName = `Menu Link Bar ${id}`
  const response = await context.request.post('/api/auth/signup', {
    data: {
      email: `menu-link-${id}@example.com`,
      password: 'password123',
      bar_name: barName,
      slug: `e2e-menu-link-${id}`,
    },
  })
  expect(response.status()).toBe(201)

  await page.goto('/admin')
  await expect(page.getByRole('heading', { name: barName })).toBeVisible()
  const nav = page.getByRole('navigation', { name: 'Admin sections' })
  const menuLink = nav.getByRole('link', { name: 'Menu management' })
  await expect(menuLink).toBeVisible()
  await expect(menuLink).toHaveAttribute('href', '/staff/menu')
  await expect(page.getByText('Menu management is coming soon.')).toHaveCount(0)
  await expect(page.getByRole('heading', { name: 'Coming soon' })).toHaveCount(0)
  await screenshot(page, 'admin-dashboard-menu-link.png')

  await menuLink.click()
  await expect(page).toHaveURL(/\/staff\/menu$/)
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
  await expect(page.getByText(barName)).toBeVisible()
  await screenshot(page, 'admin-menu-management.png')
})

test('signup shows duplicate email and slug conflicts inline', async ({ context, page }) => {
  const id = uniqueId()
  const existingEmail = `existing-${id}@example.com`
  const existingSlug = `e2e-existing-${id}`
  const response = await context.request.post('/api/auth/signup', {
    data: {
      email: existingEmail,
      password: 'password123',
      bar_name: `Existing ${id}`,
      slug: existingSlug,
    },
  })
  expect(response.status()).toBe(201)

  await page.goto('/signup')
  await fillSignup(page, {
    email: existingEmail,
    password: 'password123',
    barName: `Conflict ${id}`,
    slug: `e2e-conflict-${id}`,
  })
  await page.getByRole('button', { name: 'Create restaurant' }).click()
  await expect(page.getByRole('alert')).toHaveText('Email is already registered')
  expect(page.url()).toContain('/signup')

  await fillSignup(page, {
    email: `other-${id}@example.com`,
    password: 'password123',
    barName: `Conflict ${id}`,
    slug: existingSlug,
  })
  await page.getByRole('button', { name: 'Create restaurant' }).click()
  await expect(page.getByRole('alert')).toHaveText('Slug is already taken')
  expect(page.url()).toContain('/signup')
  await screenshot(page, 'signup-conflict.png')
})

test('host logs in with inline 401 and logs out to the login page', async ({
  context,
  page,
}) => {
  const id = uniqueId()
  const email = `login-${id}@example.com`
  const password = 'password123'
  const barName = `Login Bar ${id}`

  await page.goto('/admin')
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible()

  const response = await context.request.post('/api/auth/signup', {
    data: {
      email,
      password,
      bar_name: barName,
      slug: `e2e-login-${id}`,
    },
  })
  expect(response.status()).toBe(201)

  await page.goto('/')
  await page.getByRole('link', { name: 'Log in' }).click()
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Sign up' })).toBeVisible()
  await screenshot(page, 'login-form.png')

  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill('wrong-password')
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page.getByRole('alert')).toHaveText('Invalid email or password')
  expect(page.url()).toContain('/login')
  await screenshot(page, 'login-error.png')

  await page.getByLabel('Password').fill(password)
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/admin$/)
  await expect(page.getByRole('heading', { name: barName })).toBeVisible()
  await screenshot(page, 'login-admin.png')

  await page.getByRole('button', { name: 'Log out' }).click()
  await expect(page).toHaveURL(/\/login$/)
  await page.goto('/admin')
  await expect(page).toHaveURL(/\/login$/)
})

test('signup trims leading and trailing slug whitespace', async ({ page }) => {
  const id = uniqueId()
  const email = `host-trim-${id}@example.com`
  const barName = `Trim Bar ${id}`
  const slug = `e2e-trim-${id}`

  await page.goto('/signup')
  await expect(page.getByRole('heading', { name: 'Create your restaurant' })).toBeVisible()
  await fillSignup(page, {
    email,
    password: 'password123',
    barName,
    slug: `  ${slug}  `,
  })
  await page.getByRole('button', { name: 'Create restaurant' }).click()

  await expect(page).toHaveURL(/\/admin$/)
  await expect(page.getByRole('heading', { name: barName })).toBeVisible()
  await expect(page.getByRole('link', { name: 'View guest menu' })).toHaveAttribute(
    'href',
    `/b/${slug}`,
  )
  await screenshot(page, 'host-auth-signup-trimmed-slug.png')

  await page.goto(`/b/${slug}`)
  await expect(page.getByRole('heading', { name: barName })).toBeVisible()
})
