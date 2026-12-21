import { expect, test } from '@playwright/test'

import { axeSummary, pageDigest, personaSession } from './helpers'

// These journeys do not assert product behavior — they act as users and record what they
// see (transcripts + screenshots + axe accessibility summaries) so the LLM UX critic can
// find friction and propose ideas. Runs on Chromium and WebKit (iPhone-ish Safari engine).

test('first-time guest on mobile', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const s = personaSession(
    page,
    'first-time-guest',
    'First-time guest at a house party, on their phone, looking for the drinks menu.',
    testInfo.project.name,
  )

  await s.step('open the landing page / and look for how to see a menu or start ordering', async () => {
    await page.goto('/')
    await page.waitForSelector('.landing')
    await page.waitForTimeout(300)
    await s.shot('landing')
    return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
  })

  await s.step('enter the demo bar code on the landing form and open the menu', async () => {
    await page.getByLabel('Bar code').fill('demo-bar')
    await page.getByRole('button', { name: 'Open menu' }).click()
    await page.waitForSelector('.menu')
    await page.waitForTimeout(300)
    await s.shot('guest-menu')
    return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
  })

  await s.step('add a drink to the cart, open the cart and look at the order form', async () => {
    await page.getByRole('button', { name: 'Add Negroni' }).click()
    await page.getByRole('button', { name: 'Cart (1)' }).click()
    const dialog = page.getByRole('dialog', { name: 'Your cart' })
    await expect(dialog).toBeVisible()
    await s.shot('guest-cart')
    return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
  })

  await s.step('open an unknown bar /b/does-not-exist and inspect the error state', async () => {
    await page.goto('/b/does-not-exist')
    await page.waitForTimeout(600)
    await s.shot('bar-not-found')
    return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
  })

  s.save()
})

test('regular guest on desktop', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  const s = personaSession(
    page,
    'regular-guest-desktop',
    'A regular guest on a laptop who opens the bar link directly and scans the menu carefully.',
    testInfo.project.name,
  )

  await s.step('deep-link straight to /b/demo-bar and inspect the menu layout', async () => {
    await page.goto('/b/demo-bar')
    await page.waitForSelector('.menu')
    await page.waitForTimeout(300)
    await s.shot('guest-menu')
    return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
  })

  await s.step('tab through the page with the keyboard (first 12 focus stops)', async () => {
    const stops: string[] = []
    for (let i = 0; i < 12; i += 1) {
      await page.keyboard.press('Tab')
      stops.push(
        await page.evaluate(() => {
          const el = document.activeElement
          const tag = el?.tagName.toLowerCase() ?? '?'
          const text = (el?.textContent ?? '').replace(/\s+/g, ' ').trim().slice(0, 40)
          return `${tag}:${text || '(no text)'}`
        }),
      )
    }
    return stops.join(' | ')
  })

  await s.step('check whether the page fits the viewport without horizontal scrolling', async () => {
    const digest = await pageDigest(page)
    return `horizontalOverflow=${digest.horizontalOverflow} title=${digest.title} lang=${digest.lang}`
  })

  s.save()
})

test('confused guest with typos and dead ends', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const s = personaSession(
    page,
    'confused-guest',
    'A guest who mistypes the link, tries variations and gets lost in dead ends.',
    testInfo.project.name,
  )

  await s.step('try a mixed-case slug /b/Demo-Bar', async () => {
    await page.goto('/b/Demo-Bar')
    await page.waitForTimeout(600)
    await s.shot('mixed-case-slug')
    return JSON.stringify(await pageDigest(page))
  })

  await s.step('try the slug with a trailing slash /b/demo-bar/', async () => {
    await page.goto('/b/demo-bar/')
    await page.waitForTimeout(500)
    return JSON.stringify(await pageDigest(page))
  })

  await s.step('from the not-found page, look for any way back or to find the bar', async () => {
    await page.goto('/b/does-not-exist')
    await page.waitForTimeout(500)
    const digest = await pageDigest(page)
    return `links=${JSON.stringify(digest.links)} buttons=${JSON.stringify(digest.buttons)} ${await axeSummary(page)}`
  })

  await s.step('open a random unknown path /tables and inspect the fallback page', async () => {
    await page.goto('/tables')
    await page.waitForTimeout(300)
    await s.shot('unknown-route')
    return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
  })

  s.save()
})

test('guest orders drinks on mobile', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const s = personaSession(
    page,
    'guest-ordering',
    'A guest at the party ordering a round for themselves and checking the order status.',
    testInfo.project.name,
  )

  await s.step('open the menu, add two drinks and review the cart', async () => {
    await page.goto('/b/demo-bar')
    await page.waitForSelector('.menu')
    await page.getByRole('button', { name: 'Add Negroni' }).click()
    await page.getByRole('button', { name: 'Add Margarita' }).click()
    await page.getByRole('button', { name: 'Cart (2)' }).click()
    await expect(page.getByRole('dialog', { name: 'Your cart' })).toBeVisible()
    await s.shot('cart')
    return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
  })

  await s.step('enter a name and place the order', async () => {
    await page.getByLabel('Name (optional)').fill('Riley')
    await page.getByRole('button', { name: 'Place order' }).click()
    const success = page.getByRole('status')
    await expect(success.getByRole('heading', { name: 'Order placed' })).toBeVisible()
    await s.shot('order-placed')
    return JSON.stringify(await pageDigest(page))
  })

  await s.step('open My orders and check the live status and total', async () => {
    await page.getByRole('link', { name: 'My orders' }).click()
    await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
    await page.waitForTimeout(500)
    await s.shot('my-orders')
    return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
  })

  s.save()
})

test('staff signs in with a shift code', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 768, height: 1024 })
  const s = personaSession(
    page,
    'staff-shift-login',
    'A bartender starting a shift on a tablet: tries a wrong code first, then the real one.',
    testInfo.project.name,
  )

  await s.step('open /staff and inspect the sign-in screen', async () => {
    await page.goto('/staff')
    await expect(page.getByRole('heading', { name: 'Staff sign in' })).toBeVisible()
    await s.shot('staff-login')
    return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
  })

  await s.step('enter a wrong shift code and read the error', async () => {
    await page.getByLabel('Shift code').fill('WRONG-CODE')
    await page.getByRole('button', { name: 'Start shift' }).click()
    await expect(page.getByRole('alert')).toBeVisible()
    await s.shot('wrong-code')
    return JSON.stringify(await pageDigest(page))
  })

  await s.step('enter the demo shift code DEMO-2345-6789 and see where it lands', async () => {
    await page.getByLabel('Shift code').fill('DEMO-2345-6789')
    await page.getByRole('button', { name: 'Start shift' }).click()
    await page.waitForTimeout(1200)
    await s.shot('after-sign-in')
    return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
  })

  s.save()
})

test('host opens an admin page without a session', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  const s = personaSession(
    page,
    'host-admin',
    'A host who opens the admin shift-codes page directly (or from a bookmark) without signing in.',
    testInfo.project.name,
  )

  await s.step('go to /admin/shift-codes and see what happens without signing in', async () => {
    await page.goto('/admin/shift-codes')
    await page.waitForTimeout(1200)
    await s.shot('admin-shift-codes')
    return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
  })

  s.save()
})
