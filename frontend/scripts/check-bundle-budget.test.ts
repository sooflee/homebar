import { spawnSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { afterEach, describe, expect, it } from 'vitest'

import { measureAssets } from './check-bundle-budget.mjs'

const SCRIPT = path.join(path.dirname(fileURLToPath(import.meta.url)), 'check-bundle-budget.mjs')
const tmpDirs: string[] = []

function makeDist(files: Record<string, string>): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'homebar-budget-'))
  tmpDirs.push(dir)
  for (const [name, content] of Object.entries(files)) {
    const full = path.join(dir, name)
    fs.mkdirSync(path.dirname(full), { recursive: true })
    fs.writeFileSync(full, content)
  }
  return dir
}

function runCli(args: string[]) {
  return spawnSync(process.execPath, [SCRIPT, ...args], { encoding: 'utf8' })
}

afterEach(() => {
  for (const dir of tmpDirs.splice(0)) {
    fs.rmSync(dir, { recursive: true, force: true })
  }
})

describe('check-bundle-budget', () => {
  it('measureAssets sums gzip JS and CSS and ignores other assets', () => {
    const dist = makeDist({
      'assets/app.js': 'console.log("homebar")'.repeat(100),
      'assets/app.css': 'body { color: red; }'.repeat(100),
      'index.html': '<script src="/assets/app.js"></script>'.repeat(100),
      'favicon.svg': '<svg></svg>'.repeat(100),
    })
    const result = measureAssets(dist)
    expect(result.files.map((f: { file: string }) => f.file).sort()).toEqual([
      'assets/app.css',
      'assets/app.js',
    ])
    expect(result.gzipTotal).toBeGreaterThan(0)
    expect(result.gzipTotal).toBeLessThan(result.rawTotal)
    const expectedGzip = result.files.reduce((sum: number, f: { gzip: number }) => sum + f.gzip, 0)
    expect(result.gzipTotal).toBe(expectedGzip)
  })

  it('CLI exits zero when under budget', () => {
    const dist = makeDist({ 'assets/app.js': 'console.log(1)' })
    const res = runCli(['--dist', dist, '--budget-kb', '250'])
    expect(res.status).toBe(0)
    expect(res.stdout).toContain('PASS')
  })

  it('CLI exits non-zero when over budget', () => {
    const dist = makeDist({ 'assets/app.js': 'console.log(1)' })
    const res = runCli(['--dist', dist, '--budget-kb', '0'])
    expect(res.status).toBe(1)
    expect(res.stderr).toContain('FAIL')
  })

  it('CLI exits non-zero when dist is missing', () => {
    const missing = path.join(os.tmpdir(), 'homebar-budget-does-not-exist')
    const res = runCli(['--dist', missing])
    expect(res.status).toBe(1)
    expect(res.stderr).toContain('npm run build')
  })
})
