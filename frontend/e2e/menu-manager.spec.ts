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

  await page.goto('/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
  await expect(page.getByText('The Home Bar')).toBeVisible()

  const categoriesSection = page
    .locator('section')
    .filter({ has: page.getByRole('heading', { name: 'Categories' }) })
  const drinksSection = page
    .locator('section')
    .filter({ has: page.getByRole('heading', { name: 'Drinks' }) })

  await expect(
    categoriesSection.getByRole('listitem').filter({ hasText: 'Classics' }),
  ).toBeVisible()
  await expect(
    categoriesSection.getByRole('listitem').filter({ hasText: 'Beer & Wine' }),
  ).toBeVisible()
  await expect(
    categoriesSection.getByRole('listitem').filter({ hasText: 'Zero Proof' }),
  ).toBeVisible()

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

  await drinksSection.getByLabel('Drink name').fill(drinkName)
  await drinksSection.getByLabel('Category').selectOption({ label: categoryName })
  await drinksSection.getByLabel('Description').fill('E2E sparkling spritz')
  await drinksSection.getByLabel('Price').fill('9.50')
  await expect(drinksSection.getByLabel('Available')).toBeChecked()
  await drinksSection.getByRole('button', { name: 'Add drink' }).click()

  let createdDrink = drinksSection.getByRole('listitem').filter({ hasText: drinkName })
  await expect(createdDrink).toBeVisible()
  await expect(createdDrink).toContainText('$9.50')
  await expect(createdDrink).toContainText('Available')
  await expect(createdDrink).toContainText(categoryName)
  await screenshot(page, 'menu-manager-drink-created.png')

  await createdDrink.getByRole('button', { name: 'Mark sold out' }).click()
  await expect(createdDrink.getByText('Sold out', { exact: true })).toBeVisible()
  await expect(
    createdDrink.getByRole('button', { name: 'Mark available' }),
  ).toBeVisible()
  await screenshot(page, 'menu-manager-soldout.png')

  await createdDrink.getByRole('button', { name: 'Edit' }).click()
  await drinksSection.getByLabel('Drink name').fill(updatedDrinkName)
  await drinksSection.getByLabel('Price').fill('11.00')
  await drinksSection.getByRole('button', { name: 'Save drink' }).click()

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
    .filter({ has: page.getByRole('heading', { name: 'Drinks' }) })

  const drinkToDelete = managerDrinks
    .getByRole('listitem')
    .filter({ hasText: updatedDrinkName })
  page.once('dialog', async (dialog) => {
    await dialog.accept()
  })
  await drinkToDelete.getByRole('button', { name: 'Delete' }).click()
  await expect(
    managerDrinks.getByRole('listitem').filter({ hasText: updatedDrinkName }),
  ).toHaveCount(0)

  const categoryToDelete = managerCategories
    .getByRole('listitem')
    .filter({ hasText: categoryName })
  page.once('dialog', async (dialog) => {
    await dialog.accept()
  })
  await categoryToDelete.getByRole('button', { name: 'Delete' }).click()
  await expect(
    managerCategories.getByRole('listitem').filter({ hasText: categoryName }),
  ).toHaveCount(0)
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
    .filter({ has: page.getByRole('heading', { name: 'Drinks' }) })

  await categoriesSection.getByLabel('Category name').fill('Cocktails')
  await categoriesSection.getByRole('button', { name: 'Add category' }).click()
  await expect(
    categoriesSection.getByRole('listitem').filter({ hasText: 'Cocktails' }),
  ).toBeVisible()

  await drinksSection.getByLabel('Drink name').fill('Paloma')
  await drinksSection.getByLabel('Category').selectOption({ label: 'Cocktails' })
  await drinksSection.getByLabel('Price').fill('8.00')
  await drinksSection.getByRole('button', { name: 'Add drink' }).click()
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
})
