import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('staff manages categories, drinks, and availability from the menu manager', async ({
  page,
}) => {
  const suffix = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const categoryName = `E2E Specials ${suffix}`
  const drinkName = `E2E Spritz ${suffix}`
  const updatedDrinkName = `E2E Spritz Large ${suffix}`

  await page.goto('/staff')
  await page.getByLabel('Shift code').fill('DEMO-2345-6789')
  await page.getByRole('button', { name: 'Start shift' }).click()
  await page.waitForURL('**/staff/queue')

  const menuLink = page.locator('.queue-header').getByRole('link', { name: 'Menu' })
  await expect(menuLink).toBeVisible()
  await expect(menuLink).toHaveAttribute('href', '/staff/menu')
  const menuBox = await menuLink.boundingBox()
  expect(menuBox?.height ?? 0).toBeGreaterThanOrEqual(44)
  await screenshot(page, 'staff-queue-menu-link.png')

  await menuLink.click()
  await page.waitForURL('**/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
  await expect(page.getByText('The Home Bar')).toBeVisible()
  await expect(page.getByRole('link', { name: 'Back to admin' })).toHaveCount(0)

  const queueLink = page.getByRole('navigation', { name: 'Staff navigation' }).getByRole('link', {
    name: 'Order queue',
  })
  await expect(queueLink).toBeVisible()
  await expect(queueLink).toHaveAttribute('href', '/staff/queue')
  const queueBox = await queueLink.boundingBox()
  expect(queueBox?.height ?? 0).toBeGreaterThanOrEqual(44)
  const menuSignOut = page.getByRole('navigation', { name: 'Staff navigation' }).getByRole('button', {
    name: 'Sign out',
  })
  await expect(menuSignOut).toBeVisible()
  const signOutBox = await menuSignOut.boundingBox()
  expect(signOutBox?.height ?? 0).toBeGreaterThanOrEqual(44)
  await screenshot(page, 'menu-manager-header-nav.png')

  const categoriesSection = page
    .locator('section')
    .filter({ has: page.getByRole('heading', { name: 'Categories' }) })
  const drinksSection = page
    .locator('section')
    .filter({ has: page.getByRole('heading', { name: 'Menu items' }) })

  await expect(
    categoriesSection.getByRole('listitem').filter({ hasText: 'Classics' }),
  ).toBeVisible()
  await expect(
    categoriesSection.getByRole('listitem').filter({ hasText: 'Beer & Wine' }),
  ).toBeVisible()
  await expect(
    categoriesSection.getByRole('listitem').filter({ hasText: 'Zero Proof' }),
  ).toBeVisible()

  await expect(drinksSection.getByRole('heading', { name: 'Classics', level: 3 })).toBeVisible()
  expect(
    await drinksSection.getByRole('heading', { level: 3 }).allTextContents(),
  ).toEqual(['Classics', 'Beer & Wine', 'Zero Proof'])
  expect(
    await drinksSection.getByRole('listitem').locator('.item-main strong').allTextContents(),
  ).toEqual([
    'Negroni',
    'Margarita',
    'Old Fashioned',
    'House Lager',
    'Red Wine',
    'Sparkling Water',
  ])
  await screenshot(page, 'menu-manager-drinks-grouped.png')

  const negroni = drinksSection.getByRole('listitem').filter({ hasText: 'Negroni' })
  await expect(negroni).toBeVisible()
  await expect(negroni).toContainText('$12.00')
  const lager = drinksSection.getByRole('listitem').filter({ hasText: 'House Lager' })
  await expect(lager).toBeVisible()
  await expect(lager).toContainText('Sold out')
  await screenshot(page, 'menu-manager.png')

  await categoriesSection.getByLabel('Category name').fill(categoryName)
  await categoriesSection.getByRole('button', { name: 'Add category' }).click()
  await expect(
    categoriesSection.getByRole('listitem').filter({ hasText: categoryName }),
  ).toBeVisible()

  await drinksSection.getByLabel('Item name').fill(drinkName)
  await drinksSection.getByLabel('Category').selectOption({ label: categoryName })
  await drinksSection.getByLabel('Description').fill('E2E sparkling spritz')
  await drinksSection.getByLabel('Price').fill('9.50')
  await expect(drinksSection.getByRole('checkbox', { name: 'Available' })).toBeChecked()
  await drinksSection.getByRole('button', { name: 'Add item' }).click()

  let createdDrink = drinksSection.getByRole('listitem').filter({ hasText: drinkName })
  await expect(createdDrink).toBeVisible()
  await expect(createdDrink).toContainText('$9.50')
  await expect(createdDrink).toContainText('Available')
  await expect(createdDrink).toContainText(categoryName)
  await screenshot(page, 'menu-manager-drink-created.png')

  await drinksSection
    .getByRole('button', { name: `Mark sold out ${drinkName}`, exact: true })
    .click()
  await expect(createdDrink.getByText('Sold out', { exact: true })).toBeVisible()
  await expect(
    drinksSection.getByRole('button', { name: `Mark available ${drinkName}`, exact: true }),
  ).toBeVisible()
  await screenshot(page, 'menu-manager-soldout.png')

  await drinksSection.getByRole('button', { name: `Edit item ${drinkName}`, exact: true }).click()
  await drinksSection.getByLabel('Item name').fill(updatedDrinkName)
  await drinksSection.getByLabel('Price').fill('11.00')
  await drinksSection.getByRole('button', { name: 'Save item' }).click()

  const updatedDrink = drinksSection.getByRole('listitem').filter({ hasText: updatedDrinkName })
  await expect(updatedDrink).toBeVisible()
  await expect(updatedDrink).toContainText('$11.00')
  await expect(updatedDrink).toContainText('Sold out')

  await page.goto('/b/demo-bar')
  const guestDrink = page.getByRole('listitem').filter({ hasText: updatedDrinkName })
  await expect(guestDrink).toBeVisible()
  await expect(guestDrink).toContainText('$11.00')
  await expect(guestDrink).toContainText('Sold out')

  await page.goto('/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
  const managerCategories = page
    .locator('section')
    .filter({ has: page.getByRole('heading', { name: 'Categories' }) })
  const managerDrinks = page
    .locator('section')
    .filter({ has: page.getByRole('heading', { name: 'Menu items' }) })

  const drinkToDelete = managerDrinks.getByRole('button', {
    name: `Delete item ${updatedDrinkName}`,
    exact: true,
  })
  page.once('dialog', async (dialog) => {
    await dialog.accept()
  })
  await drinkToDelete.click()
  await expect(
    managerDrinks.getByRole('listitem').filter({ hasText: updatedDrinkName }),
  ).toHaveCount(0)

  const categoryToDelete = managerCategories.getByRole('button', {
    name: `Delete category ${categoryName}`,
    exact: true,
  })
  page.once('dialog', async (dialog) => {
    await dialog.accept()
  })
  await categoryToDelete.click()
  await expect(
    managerCategories.getByRole('listitem').filter({ hasText: categoryName }),
  ).toHaveCount(0)

  await page.getByRole('navigation', { name: 'Staff navigation' }).getByRole('link', {
    name: 'Order queue',
  }).click()
  await page.waitForURL('**/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Back to admin' })).toHaveCount(0)
})

test('new drink form defaults to the first category', async ({ page }) => {
  const suffix = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const drinkName = `E2E Classic ${suffix}`

  await page.goto('/staff')
  await page.getByLabel('Shift code').fill('DEMO-2345-6789')
  await page.getByRole('button', { name: 'Start shift' }).click()
  await page.waitForURL('**/staff/queue')
  await page.locator('.queue-header').getByRole('link', { name: 'Menu' }).click()
  await page.waitForURL('**/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()

  const drinksSection = page
    .locator('section')
    .filter({ has: page.getByRole('heading', { name: 'Menu items' }) })
  const categorySelect = drinksSection.getByLabel('Category', { exact: true })
  await expect(categorySelect).toHaveValue('cat-classics')
  await expect(categorySelect.locator('option:checked')).toHaveText('Classics')

  await drinksSection.getByLabel('Item name').fill(drinkName)
  await drinksSection.getByLabel('Price').fill('10.00')
  await drinksSection.getByRole('button', { name: 'Add item' }).click()

  const classicsGroup = drinksSection.locator('.drink-group').filter({
    has: page.getByRole('heading', { name: 'Classics', level: 3 }),
  })
  const createdDrink = classicsGroup.getByRole('listitem').filter({ hasText: drinkName })
  await expect(createdDrink).toBeVisible()
  await expect(createdDrink).toContainText('Classics')
  await expect(createdDrink).toContainText('$10.00')
  await expect(categorySelect).toHaveValue('cat-classics')
  await screenshot(page, 'menu-manager-default-category.png')

  page.once('dialog', async (dialog) => {
    await dialog.accept()
  })
  await drinksSection
    .getByRole('button', { name: `Delete item ${drinkName}`, exact: true })
    .click()
  await expect(
    drinksSection.getByRole('listitem').filter({ hasText: drinkName }),
  ).toHaveCount(0)
})

test('admin returns to the admin dashboard from staff pages and opens order history', async ({
  page,
}) => {
  const suffix = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const guestName = `E2E History Guest ${suffix}`
  const created = await page.request.post('/api/bars/demo-bar/orders', {
    data: {
      guest_token: `menu-history-${suffix}`,
      guest_name: guestName,
      items: [{ drink_id: 'drink-negroni', quantity: 1 }],
    },
  })
  expect(created.status()).toBe(201)
  const createdOrder = (await created.json()) as { id: string }

  try {
    await page.goto('/login')
    await page.getByLabel('Email').fill('demo@example.com')
    await page.getByLabel('Password').fill('demo-password')
    await page.getByRole('button', { name: 'Log in' }).click()
    await page.waitForURL('**/admin')

    const adminNav = page.getByRole('navigation', { name: 'Admin sections' })
    await adminNav.getByRole('link', { name: 'Menu management' }).click()
    await page.waitForURL('**/staff/menu')
    await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()

    const staffNav = page.getByRole('navigation', { name: 'Staff navigation' })
    const menuBack = staffNav.getByRole('link', { name: 'Back to admin' })
    await expect(menuBack).toBeVisible()
    await expect(menuBack).toHaveAttribute('href', '/admin')
    const menuBackBox = await menuBack.boundingBox()
    expect(menuBackBox?.height ?? 0).toBeGreaterThanOrEqual(44)
    await screenshot(page, 'admin-menu-back-to-admin.png')

    await staffNav.getByRole('link', { name: 'Order queue' }).click()
    await page.waitForURL('**/staff/queue')
    await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
    const queueHeader = page.locator('.queue-header')
    const queueBack = queueHeader.getByRole('link', { name: 'Back to admin' })
    await expect(queueBack).toBeVisible()
    await expect(queueBack).toHaveAttribute('href', '/admin')
    const queueBackBox = await queueBack.boundingBox()
    expect(queueBackBox?.height ?? 0).toBeGreaterThanOrEqual(44)
    await expect(queueHeader.getByRole('link', { name: 'Menu' })).toBeVisible()
    await expect(queueHeader.getByRole('button', { name: 'New walk-up order' })).toBeVisible()
    await expect(queueHeader.getByRole('button', { name: 'Send feedback' })).toBeVisible()
    await expect(queueHeader.getByRole('button', { name: 'Sign out' })).toBeVisible()
    await screenshot(page, 'admin-queue-back-to-admin.png')

    await queueBack.click()
    await page.waitForURL('**/admin')
    await adminNav.getByRole('link', { name: 'Order history' }).click()
    await page.waitForURL('**/admin/orders')
    await expect(page.getByRole('heading', { name: 'Order history' })).toBeVisible()
    await expect(page.getByText(guestName).first()).toBeVisible()
    await screenshot(page, 'admin-orders-after-back.png')
  } finally {
    await page.request.patch(`/api/staff/orders/${createdOrder.id}`, {
      data: { status: 'cancelled' },
    })
  }
})

test('admin dashboard links directly to the order queue', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByLabel('Password').fill('demo-password')
  await page.getByRole('button', { name: 'Log in' }).click()
  await page.waitForURL('**/admin')

  const adminNav = page.getByRole('navigation', { name: 'Admin sections' })
  const orderQueueLink = adminNav.getByRole('link', { name: 'Order queue' })
  await expect(orderQueueLink).toBeVisible()
  await expect(orderQueueLink).toHaveAttribute('href', '/staff/queue')
  const orderQueueBox = await orderQueueLink.boundingBox()
  expect(orderQueueBox?.height ?? 0).toBeGreaterThanOrEqual(44)
  await screenshot(page, 'admin-order-queue-link.png')

  await orderQueueLink.click()
  await page.waitForURL('**/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
  const queueBack = page.locator('.queue-header').getByRole('link', { name: 'Back to admin' })
  await expect(queueBack).toBeVisible()
  await expect(queueBack).toHaveAttribute('href', '/admin')
  await screenshot(page, 'admin-order-queue-from-dashboard.png')
})

test('repeated menu-manager row actions have distinct accessible names', async ({ page }) => {
  await page.goto('/staff')
  await page.getByLabel('Shift code').fill('DEMO-2345-6789')
  await page.getByRole('button', { name: 'Start shift' }).click()
  await page.waitForURL('**/staff/queue')
  await page.locator('.queue-header').getByRole('link', { name: 'Menu' }).click()
  await page.waitForURL('**/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()

  const editCategory = page.getByRole('button', {
    name: 'Edit category Classics',
    exact: true,
  })
  const deleteCategory = page.getByRole('button', {
    name: 'Delete category Beer & Wine',
    exact: true,
  })
  const markSoldOut = page.getByRole('button', {
    name: 'Mark sold out Negroni',
    exact: true,
  })
  const markAvailable = page.getByRole('button', {
    name: 'Mark available House Lager',
    exact: true,
  })
  const editDrink = page.getByRole('button', { name: 'Edit item Negroni', exact: true })
  const deleteDrink = page.getByRole('button', { name: 'Delete item Negroni', exact: true })

  await expect(editCategory).toBeVisible()
  await expect(editCategory).toHaveText('Edit')
  await expect(deleteCategory).toBeVisible()
  await expect(deleteCategory).toHaveText('Delete')
  await expect(markSoldOut).toBeVisible()
  await expect(markSoldOut).toHaveText('Mark sold out')
  await expect(markAvailable).toBeVisible()
  await expect(markAvailable).toHaveText('Mark available')
  await expect(editDrink).toBeVisible()
  await expect(editDrink).toHaveText('Edit')
  await expect(deleteDrink).toBeVisible()
  await expect(deleteDrink).toHaveText('Delete')

  for (const heading of ['Categories', 'Menu items']) {
    const section = page.locator('section').filter({
      has: page.getByRole('heading', { name: heading }),
    })
    const labels = await section.locator('.item-actions button').evaluateAll((buttons) =>
      buttons.map((button) => button.getAttribute('aria-label')),
    )
    expect(labels.length).toBeGreaterThan(0)
    expect(labels.every((label) => typeof label === 'string' && label.length > 0)).toBe(true)
    expect(new Set(labels).size).toBe(labels.length)
  }
  await screenshot(page, 'menu-manager-accessible-row-names.png')
})

test('staff signs out from the menu manager and returns to the sign-in page', async ({ page }) => {
  await page.goto('/staff')
  await page.getByLabel('Shift code').fill('DEMO-2345-6789')
  await page.getByRole('button', { name: 'Start shift' }).click()
  await page.waitForURL('**/staff/queue')

  await page.locator('.queue-header').getByRole('link', { name: 'Menu' }).click()
  await page.waitForURL('**/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()

  const signOut = page.getByRole('button', { name: 'Sign out' })
  await expect(signOut).toBeVisible()
  const box = await signOut.boundingBox()
  expect(box?.height ?? 0).toBeGreaterThanOrEqual(44)
  await screenshot(page, 'menu-manager-sign-out.png')

  await signOut.click()
  await page.waitForURL('**/staff')
  await expect(page.getByRole('heading', { name: 'Staff sign in' })).toBeVisible()

  const me = await page.request.get('/api/staff/me')
  expect(me.status()).toBe(401)
})

test('admin manages the menu on an isolated bar', async ({ context, page }) => {
  const id = crypto.randomUUID().slice(0, 8)
  const slug = `menu-admin-${id}`
  const signup = await context.request.post('/api/auth/signup', {
    data: {
      email: `menu-admin-${id}@example.com`,
      password: 'correct horse',
      bar_name: 'Menu Admin Bar',
      slug,
    },
  })
  expect(signup.status()).toBe(201)

  await page.goto('/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
  await expect(page.getByText('Menu Admin Bar')).toBeVisible()
  await expect(page.getByText('No categories yet.')).toBeVisible()

  const categoriesSection = page
    .locator('section')
    .filter({ has: page.getByRole('heading', { name: 'Categories' }) })
  const drinksSection = page
    .locator('section')
    .filter({ has: page.getByRole('heading', { name: 'Menu items' }) })

  const categorySelect = drinksSection.getByLabel('Category', { exact: true })
  await expect(categorySelect).toHaveValue('')
  await expect(categorySelect.locator('option:checked')).toHaveText('Uncategorized')
  await expect(categorySelect).toHaveAttribute('aria-describedby', 'drink-category-hint')
  await expect(
    drinksSection.getByText(
      'Add a category above to group new menu items; until then new items are saved as Uncategorized.',
    ),
  ).toBeVisible()
  await screenshot(page, 'menu-manager-no-categories-hint.png')

  await categoriesSection.getByLabel('Category name').fill('Cocktails')
  await categoriesSection.getByRole('button', { name: 'Add category' }).click()
  await expect(
    categoriesSection.getByRole('listitem').filter({ hasText: 'Cocktails' }),
  ).toBeVisible()
  await expect(categorySelect.locator('option:checked')).toHaveText('Cocktails')
  await expect(
    drinksSection.getByText(/until then new items are saved as Uncategorized/),
  ).toHaveCount(0)

  await drinksSection.getByLabel('Item name').fill('Paloma')
  await drinksSection.getByLabel('Category').selectOption({ label: 'Cocktails' })
  await drinksSection.getByLabel('Price').fill('8.00')
  await drinksSection.getByRole('button', { name: 'Add item' }).click()
  const paloma = drinksSection.getByRole('listitem').filter({ hasText: 'Paloma' })
  await expect(paloma).toBeVisible()
  await expect(paloma).toContainText('$8.00')
  await screenshot(page, 'menu-manager-admin.png')

  await page.goto(`/b/${slug}`)
  await expect(page.getByRole('heading', { name: 'Menu Admin Bar' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Cocktails' })).toBeVisible()
  const guestPaloma = page.getByRole('listitem').filter({ hasText: 'Paloma' })
  await expect(guestPaloma).toBeVisible()
  await expect(guestPaloma).toContainText('$8.00')

  await page.goto('/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
  const adminSignOut = page.getByRole('button', { name: 'Sign out' })
  await expect(adminSignOut).toBeVisible()
  const adminSignOutBox = await adminSignOut.boundingBox()
  expect(adminSignOutBox?.height ?? 0).toBeGreaterThanOrEqual(44)
  await screenshot(page, 'menu-manager-admin-sign-out.png')

  await adminSignOut.click()
  await page.waitForURL('**/login')
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible()

  const authMe = await page.request.get('/api/auth/me')
  expect(authMe.status()).toBe(401)
  const staffMe = await page.request.get('/api/staff/me')
  expect(staffMe.status()).toBe(401)
})

test('admin signs out from the staff queue and returns to the login page', async ({
  context,
  page,
}) => {
  const id = crypto.randomUUID().slice(0, 8)
  const slug = `queue-admin-${id}`
  const signup = await context.request.post('/api/auth/signup', {
    data: {
      email: `queue-admin-${id}@example.com`,
      password: 'correct horse',
      bar_name: 'Queue Admin Bar',
      slug,
    },
  })
  expect(signup.status()).toBe(201)

  await page.goto('/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()

  await page
    .getByRole('navigation', { name: 'Staff navigation' })
    .getByRole('link', { name: 'Order queue' })
    .click()
  await page.waitForURL('**/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
  const queueSignOut = page.getByRole('button', { name: 'Sign out' })
  await expect(queueSignOut).toBeVisible()
  await screenshot(page, 'staff-queue-admin-sign-out.png')

  await queueSignOut.click()
  await page.waitForURL('**/login')
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible()
  await screenshot(page, 'staff-queue-admin-signed-out.png')

  const authMe = await page.request.get('/api/auth/me')
  expect(authMe.status()).toBe(401)
  const staffMe = await page.request.get('/api/staff/me')
  expect(staffMe.status()).toBe(401)
})

test('signed-out visitor sees a sign-in prompt on the menu manager', async ({ page }) => {
  await page.goto('/staff/menu')
  await expect(
    page.getByRole('heading', { level: 1, name: 'Staff sign in required' }),
  ).toBeVisible()
  await expect(page).toHaveTitle('Staff sign in required — Opentap')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toHaveCount(0)
  await expect(page.getByRole('alert')).toHaveText('Sign in as staff or admin to continue.')
  const staffLink = page.getByRole('link', { name: 'Staff sign in' })
  await expect(staffLink).toBeVisible()
  await expect(staffLink).toHaveAttribute('href', '/staff')
  const hostLink = page.getByRole('link', { name: 'Host log in' })
  await expect(hostLink).toBeVisible()
  await expect(hostLink).toHaveAttribute('href', '/login')
  for (const link of [staffLink, hostLink]) {
    const box = await link.boundingBox()
    expect(box?.height ?? 0).toBeGreaterThanOrEqual(44)
  }
  await screenshot(page, 'menu-manager-signed-out.png')

  await hostLink.click()
  await page.waitForURL('**/login')
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible()
  await screenshot(page, 'menu-manager-signed-out-host-login.png')

  await page.goto('/staff/menu')
  await expect(
    page.getByRole('heading', { level: 1, name: 'Staff sign in required' }),
  ).toBeVisible()
  await page.getByRole('link', { name: 'Staff sign in' }).click()
  await page.waitForURL('**/staff')
  await expect(page.getByRole('heading', { name: 'Staff sign in' })).toBeVisible()
})
