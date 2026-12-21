import { test } from '@playwright/test'

import { pageDigest, personaSession } from './helpers'

// These journeys do not assert product behavior — they act as users and record what they
// see (transcripts + screenshots) so the LLM UX critic can find friction and propose ideas.

test('first-time guest on mobile', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const s = personaSession(
    page,
    'first-time-guest',
    'First-time guest at a house party, on their phone, looking for the drinks menu.',
  )

  await s.step('open the landing page / and look for how to see a menu or start ordering', async () => {
    await page.goto('/')
    await page.waitForSelector('.landing')
    await page.waitForTimeout(300)
    await s.shot('landing')
    return JSON.stringify(await pageDigest(page))
  })

  await s.step('open the seeded demo bar menu at /b/demo-bar and read what is on offer', async () => {
    await page.goto('/b/demo-bar')
    await page.waitForSelector('.menu')
    await page.waitForTimeout(300)
    await s.shot('guest-menu')
    return JSON.stringify(await pageDigest(page))
  })

  await s.step('try to order a drink (look for an add-to-cart or order affordance)', async () => {
    const digest = await pageDigest(page)
    return `buttons=${JSON.stringify(digest.buttons)}`
  })

  await s.step('open an unknown bar /b/does-not-exist and inspect the error state', async () => {
    await page.goto('/b/does-not-exist')
    await page.waitForTimeout(600)
    await s.shot('bar-not-found')
    return JSON.stringify(await pageDigest(page))
  })

  await s.step('open a guessed path /menu to see if there is a site menu', async () => {
    await page.goto('/menu')
    await page.waitForTimeout(300)
    await s.shot('unknown-route')
    return JSON.stringify(await pageDigest(page))
  })

  s.save()
})

test('regular guest on desktop', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  const s = personaSession(
    page,
    'regular-guest-desktop',
    'A regular guest on a laptop who opens the bar link directly and scans the menu carefully.',
  )

  await s.step('deep-link straight to /b/demo-bar and inspect the menu layout', async () => {
    await page.goto('/b/demo-bar')
    await page.waitForSelector('.menu')
    await page.waitForTimeout(300)
    await s.shot('guest-menu')
    return JSON.stringify(await pageDigest(page))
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

test('confused guest with typos and dead ends', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const s = personaSession(
    page,
    'confused-guest',
    'A guest who mistypes the link, tries variations and gets lost in dead ends.',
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
    return `links=${JSON.stringify(digest.links)} buttons=${JSON.stringify(digest.buttons)}`
  })

  await s.step('open a random unknown path /tables and inspect the fallback page', async () => {
    await page.goto('/tables')
    await page.waitForTimeout(300)
    await s.shot('unknown-route')
    return JSON.stringify(await pageDigest(page))
  })

  s.save()
})
