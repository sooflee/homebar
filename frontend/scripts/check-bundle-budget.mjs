#!/usr/bin/env node
// Bundle-size gate: sums raw and gzipped bytes of every .js/.css file in frontend/dist and
// fails when the total gzipped size exceeds the budget. Stdlib only (fs/path/zlib/url).
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import zlib from 'node:zlib'

export const BUDGET_GZIP_KB = 250
export const BUDGET_GZIP_BYTES = BUDGET_GZIP_KB * 1024

const DEFAULT_DIST = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'dist')

function walk(dir) {
  const entries = []
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) {
      entries.push(...walk(full))
    } else if (entry.isFile() && /\.(js|css)$/.test(entry.name)) {
      entries.push(full)
    }
  }
  return entries
}

/**
 * Measure raw and gzipped bytes (level 9) of all .js/.css files under distDir.
 * Throws when distDir is missing or contains no .js/.css files.
 */
export function measureAssets(distDir) {
  if (!fs.existsSync(distDir) || !fs.statSync(distDir).isDirectory()) {
    throw new Error(`dist directory not found: ${distDir} (run \`npm run build\` first)`)
  }
  const files = walk(distDir)
    .sort()
    .map((file) => {
      const buf = fs.readFileSync(file)
      return {
        file: path.relative(distDir, file),
        raw: buf.length,
        gzip: zlib.gzipSync(buf, { level: 9 }).length,
      }
    })
  if (files.length === 0) {
    throw new Error(`no .js/.css files in ${distDir} (run \`npm run build\` first)`)
  }
  return {
    files,
    rawTotal: files.reduce((sum, f) => sum + f.raw, 0),
    gzipTotal: files.reduce((sum, f) => sum + f.gzip, 0),
  }
}

/** Evaluate the measured gzip total against budgetBytes. */
export function evaluateBudget(distDir, budgetBytes = BUDGET_GZIP_BYTES) {
  const measurement = measureAssets(distDir)
  return {
    ...measurement,
    budgetBytes,
    ok: measurement.gzipTotal <= budgetBytes,
  }
}

function parseArgs(argv) {
  let dist = DEFAULT_DIST
  let budgetKb = BUDGET_GZIP_KB
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--dist') {
      dist = path.resolve(argv[++i])
    } else if (argv[i] === '--budget-kb') {
      budgetKb = Number(argv[++i])
    }
  }
  return { dist, budgetBytes: budgetKb * 1024, budgetKb }
}

function main() {
  const { dist, budgetBytes, budgetKb } = parseArgs(process.argv.slice(2))
  let result
  try {
    result = evaluateBudget(dist, budgetBytes)
  } catch (err) {
    console.error(`FAIL: ${err.message}`)
    process.exit(1)
  }
  for (const f of result.files) {
    console.log(`${f.file}: raw ${f.raw} B, gzip ${f.gzip} B`)
  }
  console.log(
    `Total JS+CSS: raw ${result.rawTotal} B, gzip ${result.gzipTotal} B ` +
      `(budget ${budgetBytes} B / ${budgetKb} KB)`,
  )
  if (result.ok) {
    console.log('PASS: bundle size within budget')
    process.exit(0)
  }
  console.error(
    `FAIL: bundle size ${result.gzipTotal} B exceeds budget ${budgetBytes} B ` +
      `by ${result.gzipTotal - budgetBytes} B`,
  )
  process.exit(1)
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  main()
}
