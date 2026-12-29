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
    await page.getByLabel('Restaurant link or slug').fill('demo-bar')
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
    const success = page.getByRole('status', { name: 'Order confirmation' })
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

test('host sets up a bar 10 minutes before a party', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  const s = personaSession(
    page,
    'host-party-setup',
    'A host ten minutes before guests arrive: logs in, checks the guest link/QR, creates a shift code, and skims settings and order history.',
    testInfo.project.name,
  )

  await s.step('log in as the demo host and inspect the admin dashboard', async () => {
    await page.goto('/login')
    await page.getByLabel('Email').fill('demo@example.com')
    await page.getByLabel('Password').fill('demo-password')
    await page.getByRole('button', { name: 'Log in' }).click()
    await page.waitForURL('**/admin')
    await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
    await page.waitForTimeout(300)
    await s.shot('admin-dashboard')
    return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
  })

  await s.step('create a fresh shift code for tonight’s bartender', async () => {
    await page.getByRole('link', { name: 'Shift codes' }).click()
    await expect(page.getByRole('heading', { name: 'Shift codes' })).toBeVisible()
    await page.getByLabel('Label').fill(`Party ${testInfo.project.name} ${Date.now()}`)
    await page.getByRole('button', { name: 'Create code' }).click()
    await expect(page.getByRole('region', { name: 'New shift code' })).toBeVisible()
    await s.shot('shift-code-created')
    return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
  })

  await s.step('check bar settings and order history before the party', async () => {
    await page.goto('/admin/settings')
    await expect(page.getByRole('heading', { name: 'Restaurant settings' })).toBeVisible()
    await page.waitForTimeout(300)
    await s.shot('admin-settings')
    const settings = `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
    await page.goto('/admin/orders')
    await expect(page.getByRole('heading', { name: 'Order history' })).toBeVisible()
    await page.waitForTimeout(300)
    await s.shot('admin-orders')
    return `${settings} || orders: ${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
  })

  s.save()
})

test('bartender works the queue during a rush', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 768, height: 1024 })
  const s = personaSession(
    page,
    'bartender-rush',
    'A bartender mid-party on a tablet: signs in with a shift code, takes a walk-up order, and pushes it through the queue.',
    testInfo.project.name,
  )
  const rushGuest = `Rush Guest ${testInfo.project.name} ${Date.now()}`

  await s.step('sign in to /staff with the demo shift code and see the live queue', async () => {
    await page.goto('/staff')
    await page.getByLabel('Shift code').fill('DEMO-2345-6789')
    await page.getByRole('button', { name: 'Start shift' }).click()
    await page.waitForURL('**/staff/queue')
    await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
    await page.waitForTimeout(400)
    await s.shot('queue')
    return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
  })

  await s.step('open the walk-up form and submit an order for a guest at the bar', async () => {
    await page.getByRole('button', { name: 'New walk-up order' }).click()
    const form = page.locator('#walkup-panel')
    await expect(form.getByRole('heading', { name: 'New walk-up order' })).toBeVisible()
    await form.getByLabel('Quantity for Negroni').fill('1')
    await form.getByLabel('Guest name (optional)').fill(rushGuest)
    await form.getByRole('button', { name: 'Submit order' }).click()
    const card = page.locator('.queue-card').filter({ hasText: rushGuest }).first()
    await expect(card).toBeVisible()
    await page.waitForTimeout(200)
    await s.shot('walkup-order-in-queue')
    return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
  })

  await s.step('advance the walk-up order from pending through served', async () => {
    const card = page.locator('.queue-card').filter({ hasText: rushGuest }).first()
    const steps: [string, string][] = [
      ['Accept', 'accepted'],
      ['Start preparing', 'preparing'],
      ['Mark ready', 'ready'],
      ['Mark served', 'served'],
    ]
    const seen: string[] = []
    for (const [button, status] of steps) {
      await card.getByRole('button', { name: button }).click()
      if (status === 'served') {
        await expect(page.locator('.queue-card').filter({ hasText: rushGuest })).toHaveCount(0)
      } else {
        await expect(card.locator('.queue-status')).toHaveText(status)
      }
      seen.push(status)
    }
    await s.shot('queue-after-served')
    return `statuses=${seen.join(' → ')} || ${await axeSummary(page)}`
  })

  s.save()
})

test('guest orders a round for friends', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const s = personaSession(
    page,
    'guest-group-order',
    'A guest at a party ordering a round of three different drinks for friends, with a note, on their phone.',
    testInfo.project.name,
  )

  await s.step('open the demo menu and build a three-drink round', async () => {
    await page.goto('/b/demo-bar')
    await page.waitForSelector('.menu')
    await page.getByRole('button', { name: 'Add Negroni' }).click()
    await page.getByRole('button', { name: 'Add Margarita' }).click()
    await page.getByRole('button', { name: 'Add Old Fashioned' }).click()
    await page.getByRole('button', { name: 'Cart (3)' }).click()
    await expect(page.getByRole('dialog', { name: 'Your cart' })).toBeVisible()
    await s.shot('round-cart')
    return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
  })

  await s.step('add a name and note, then place the group order', async () => {
    await page.getByLabel('Name (optional)').fill("Riley's crew")
    await page.getByLabel('Order note (optional)').fill('No ice on the Negroni')
    await page.getByRole('button', { name: 'Place order' }).click()
    await expect(
      page.getByRole('status', { name: 'Order confirmation' }).getByRole('heading', { name: 'Order placed' }),
    ).toBeVisible()
    await s.shot('round-placed')
    return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
  })

  await s.step('open My orders to confirm the round and its status', async () => {
    await page.getByRole('link', { name: 'My orders' }).click()
    await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
    await expect(page.locator('.order-card').filter({ hasText: 'Negroni' }).first()).toBeVisible()
    await page.waitForTimeout(300)
    await s.shot('round-my-orders')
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
