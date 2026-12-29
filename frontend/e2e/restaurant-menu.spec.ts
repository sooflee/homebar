import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('admin marks food and drink items and guests see clear sections', async ({
  context,
  page,
}) => {
  const id = crypto.randomUUID().slice(0, 8)
  const slug = `bistro-${id}`
  const restaurantName = `Bistro ${id}`
  const signup = await context.request.post('/api/auth/signup', {
    data: {
      email: `bistro-${id}@example.com`,
      password: 'correct horse',
      bar_name: restaurantName,
      slug,
    },
  })
  expect(signup.status()).toBe(201)

  await page.goto('/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
  await expect(page.getByText(restaurantName)).toBeVisible()

  const categoriesSection = page
    .locator('section')
    .filter({ has: page.getByRole('heading', { name: 'Categories' }) })
  const itemsSection = page
    .locator('section')
    .filter({ has: page.getByRole('heading', { name: 'Menu items' }) })

  await categoriesSection.getByLabel('Category name').fill('Kitchen')
  await categoriesSection.getByRole('button', { name: 'Add category' }).click()
  await expect(
    categoriesSection.getByRole('listitem').filter({ hasText: 'Kitchen' }),
  ).toBeVisible()

  await itemsSection.getByLabel('Item name').fill('Truffle Fries')
  await itemsSection.getByLabel('Kind').selectOption({ label: 'Food' })
  await itemsSection.getByLabel('Category').selectOption({ label: 'Kitchen' })
  await itemsSection.getByLabel('Description').fill('Parmesan and herbs')
  await itemsSection.getByLabel('Price').fill('8.50')
  await itemsSection.getByRole('button', { name: 'Add item' }).click()

  const fries = itemsSection.getByRole('listitem').filter({ hasText: 'Truffle Fries' })
  await expect(fries).toBeVisible()
  await expect(fries).toContainText('Food')
  await expect(fries).toContainText('$8.50')
  await screenshot(page, 'menu-manager-food-item.png')

  await itemsSection.getByLabel('Item name').fill('Lemonade')
  await itemsSection.getByLabel('Kind').selectOption({ label: 'Drink' })
  await itemsSection.getByLabel('Category').selectOption({ label: 'Kitchen' })
  await itemsSection.getByLabel('Price').fill('4.00')
  await itemsSection.getByRole('button', { name: 'Add item' }).click()

  const lemonade = itemsSection.getByRole('listitem').filter({ hasText: 'Lemonade' })
  await expect(lemonade).toBeVisible()
  await expect(lemonade).toContainText('Drink')
  await screenshot(page, 'menu-manager-food-and-drink.png')

  await itemsSection
    .getByRole('button', { name: 'Edit item Truffle Fries', exact: true })
    .click()
  await expect(itemsSection.getByLabel('Kind')).toHaveValue('food')
  await itemsSection.getByLabel('Kind').selectOption({ label: 'Drink' })
  await itemsSection.getByRole('button', { name: 'Save item' }).click()
  await expect(fries).toContainText('Drink')
  await itemsSection
    .getByRole('button', { name: 'Edit item Truffle Fries', exact: true })
    .click()
  await itemsSection.getByLabel('Kind').selectOption({ label: 'Food' })
  await itemsSection.getByRole('button', { name: 'Save item' }).click()
  await expect(fries).toContainText('Food')
  await screenshot(page, 'menu-manager-kind-edited.png')

  const tableResponse = await context.request.post('/api/admin/tables', {
    data: { label: '12' },
  })
  expect(tableResponse.status()).toBe(201)
  const { table } = (await tableResponse.json()) as {
    table: { qr_token: string }
  }

  await page.goto(`/t/${table.qr_token}`)
  await expect(page.getByRole('heading', { name: restaurantName })).toBeVisible()
  await expect(page.getByText('Table 12')).toBeVisible()
  await expect(page.getByRole('heading', { level: 2, name: 'Food' })).toBeVisible()
  await expect(page.getByRole('heading', { level: 2, name: 'Drinks' })).toBeVisible()
  await expect(
    page.locator('.menu-kind-food').getByRole('listitem').filter({ hasText: 'Truffle Fries' }),
  ).toBeVisible()
  await expect(
    page.locator('.menu-kind-drink').getByRole('listitem').filter({ hasText: 'Lemonade' }),
  ).toBeVisible()
  await screenshot(page, 'table-menu-food-drinks.png')

  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
  await page.getByRole('button', { name: 'New walk-up order' }).click()
  const walkupForm = page.getByRole('region', { name: 'New walk-up order' })
  await expect(
    walkupForm.locator('.walkup-drink').filter({ hasText: 'Truffle Fries' }),
  ).toContainText('Food')
  await expect(
    walkupForm.locator('.walkup-drink').filter({ hasText: 'Lemonade' }),
  ).toContainText('Drink')
  await screenshot(page, 'staff-walkup-kind-labels.png')

  await page.goto(`/b/${slug}`)
  await expect(page.getByRole('heading', { name: restaurantName })).toBeVisible()
  const foodHeading = page.getByRole('heading', { level: 2, name: 'Food' })
  const drinksHeading = page.getByRole('heading', { level: 2, name: 'Drinks' })
  await expect(foodHeading).toBeVisible()
  await expect(drinksHeading).toBeVisible()

  const foodSection = page.locator('.menu-kind-food')
  const foodCard = foodSection.getByRole('listitem').filter({ hasText: 'Truffle Fries' })
  await expect(foodCard).toBeVisible()
  await expect(foodCard).toContainText('$8.50')
  const drinksSection = page.locator('.menu-kind-drink')
  const drinkCard = drinksSection.getByRole('listitem').filter({ hasText: 'Lemonade' })
  await expect(drinkCard).toBeVisible()
  await expect(drinkCard).toContainText('$4.00')
  await screenshot(page, 'guest-menu-food-drinks.png')

  await page.getByRole('button', { name: 'Add Truffle Fries' }).click()
  await page.getByRole('button', { name: 'Add Lemonade' }).click()
  await page.getByRole('button', { name: 'Cart (2)' }).click()
  const dialog = page.getByRole('dialog', { name: 'Your cart' })
  await expect(dialog).toBeVisible()
  await expect(dialog).toContainText('Truffle Fries')
  await expect(dialog).toContainText('Lemonade')
  await expect(dialog).toContainText('$12.50')
  await screenshot(page, 'restaurant-menu-cart.png')

  await page.getByRole('button', { name: 'Place order' }).click()
  const success = page.getByRole('status', { name: 'Order confirmation' })
  await expect(success).toBeVisible()
  await expect(success.getByRole('heading', { name: 'Order placed' })).toBeVisible()
  await expect(success).toContainText('1 × Truffle Fries')
  await expect(success).toContainText('1 × Lemonade')
  await expect(success).toContainText('Total: $12.50')
  await screenshot(page, 'restaurant-menu-order-confirmation.png')
})
