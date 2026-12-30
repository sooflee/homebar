import fs from 'node:fs'
import path from 'node:path'

import { expect, type Page } from '@playwright/test'

/**
 * Save a full-page screenshot when SHOT_DIR is set (the agent build workflow sets it and
 * publishes the images to the PR). Without SHOT_DIR this is a no-op, so normal e2e runs and
 * local runs leave no files behind.
 */
export async function screenshot(page: Page, name: string): Promise<void> {
  const dir = process.env.SHOT_DIR
  if (!dir) {
    return
  }
  fs.mkdirSync(dir, { recursive: true })
  await page.screenshot({ path: path.join(dir, name), fullPage: true })
}

export async function loginHistoryHost(page: Page): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Email').fill('history-host@example.com')
  await page.getByLabel('Password').fill('history-password-123')
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/admin$/)
}
