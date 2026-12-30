#!/usr/bin/env node
// Opentap local agent operations dashboard.
//
// A zero-dependency local server (binds 127.0.0.1 only) that aggregates live GitHub state via
// the `gh` CLI (your existing login), production health, and local repo config
// (docs/kb/concurrency.json, docs/kb/graph.json, docs/GOALS.md) and serves a small SPA.
// Reads are read-only; POST /api/action performs reviewed backlog edits and workflow dispatches.
//
// Usage:
//   node tools/dashboard/server.mjs            # http://127.0.0.1:4310
//   DASHBOARD_PORT=5000 DASHBOARD_REPO=owner/repo node tools/dashboard/server.mjs
//   make dashboard
import { execFile } from 'node:child_process'
import { randomBytes, timingSafeEqual } from 'node:crypto'
import { readdir, readFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { promisify } from 'node:util'

const execFileP = promisify(execFile)
const __dirname = path.dirname(fileURLToPath(import.meta.url))
const ROOT = path.resolve(__dirname, '..', '..')
const PORT = Number(process.env.DASHBOARD_PORT || 4310)
const HOST = '127.0.0.1'
const REPO = process.env.DASHBOARD_REPO || 'sooflee/opentap'
const CACHE_TTL_MS = 4000
const AUX_TTL_MS = 30_000
const LIVE_BASE_URL = process.env.LIVE_BASE_URL || 'https://homebar-8d5.pages.dev'

const ACTIVE_STATUSES = new Set(['queued', 'in_progress', 'waiting', 'requested', 'pending'])
const WORKFLOW_AGENTS = {
  'Groom spec': 'Spec groomer',
  'Goal alignment': 'Alignment reviewer',
  Review: 'Fresh reviewer',
  'Conflict repair': 'Conflict repairer',
  'Error monitor': 'Error monitor',
  'Security audit': 'Security auditor',
  'Fix checks': 'Fixer agent',
  'Auto-assign issues': 'Issue assigner',
  Scheduler: 'Scheduler',
  CI: 'CI runner',
  Deploy: 'Deploy',
}
const AGENT_WORKFLOWS = new Set([
  'Groom spec',
  'Build spec',
  'Goal alignment',
  'Review',
  'Conflict repair',
])

async function gh(...args) {
  const { stdout } = await execFileP('gh', [...args], {
    env: { ...process.env, GH_REPO: REPO },
    maxBuffer: 32 * 1024 * 1024,
    timeout: 30_000,
  })
  return stdout.trim()
}

async function ghJson(...args) {
  const out = await gh(...args)
  return out ? JSON.parse(out) : null
}

function labelsOf(item) {
  return (item.labels ?? []).map((label) => (typeof label === 'string' ? label : label.name))
}

function simplifyRun(run) {
  if (!run) return null
  return {
    id: run.databaseId ?? run.id ?? null,
    workflow: run.workflowName ?? null,
    status: run.status ?? null,
    conclusion: run.conclusion ?? null,
    event: run.event ?? null,
    title: run.displayTitle ?? '',
    createdAt: run.createdAt ?? null,
    updatedAt: run.updatedAt ?? null,
    url: run.url ?? null,
    branch: run.headBranch ?? null,
  }
}

async function fetchProductionHealth() {
  const started = Date.now()
  const url = `${LIVE_BASE_URL}/api/health`
  try {
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), 6000)
    const response = await fetch(url, {
      signal: controller.signal,
      headers: { 'User-Agent': 'Opentap-Agent-Ops/1.0 (+https://github.com/sooflee/opentap)' },
    })
    clearTimeout(timer)
    const body = await response.json().catch(() => null)
    return {
      ok: response.ok && body?.status === 'ok',
      status: response.status,
      release: body?.release ?? null,
      database: body?.database ?? null,
      latencyMs: Date.now() - started,
      url,
      checkedAt: new Date().toISOString(),
    }
  } catch (error) {
    return {
      ok: false,
      status: null,
      release: null,
      database: null,
      latencyMs: Date.now() - started,
      error: String(error?.message ?? error).slice(0, 160),
      url,
      checkedAt: new Date().toISOString(),
    }
  }
}

async function fetchLatestWorkflowRun(workflow) {
  try {
    const list = await ghJson(
      'run',
      'list',
      '--workflow',
      workflow,
      '--limit',
      '10',
      '--json',
      'databaseId,workflowName,status,conclusion,event,displayTitle,createdAt,updatedAt,url,headBranch',
    )
    const rows = Array.isArray(list) ? list : []
    const picked = rows.find((run) => run.conclusion !== 'skipped') ?? rows[0] ?? null
    return simplifyRun(picked)
  } catch {
    return null
  }
}

let d1Cache = { at: 0, data: null }
async function fetchD1MigrationStatus() {
  if (Date.now() - d1Cache.at < 5 * 60_000 && d1Cache.data) return d1Cache.data
  let localCount = null
  try {
    localCount = (await readdir(path.join(ROOT, 'migrations'))).filter((f) => f.endsWith('.sql')).length
  } catch {}
  try {
    const { stdout, stderr } = await execFileP(
      'npx',
      ['--yes', 'wrangler', 'd1', 'migrations', 'list', 'homebar-db', '--remote'],
      {
        cwd: ROOT,
        env: { ...process.env, WRANGLER_HIDE_BANNER: 'true' },
        timeout: 15_000,
        maxBuffer: 4 * 1024 * 1024,
      },
    )
    const cleaned = `${stdout}\n${stderr}`.replace(/\x1b\[[0-9;]*m/g, '')
    if (/No migrations to apply/i.test(cleaned)) {
      d1Cache = { at: Date.now(), data: { ok: true, pending: 0, pendingNames: [], localCount, note: 'All remote D1 migrations applied' } }
      return d1Cache.data
    }
    const names = [...new Set([...cleaned.matchAll(/│\s*([A-Za-z0-9_.-]+\.sql)\s*│/g)].map((m) => m[1]))]
    d1Cache = {
      at: Date.now(),
      data: {
        ok: true,
        pending: names.length,
        pendingNames: names.slice(0, 8),
        localCount,
        note: names.length ? 'Pending remote migrations' : 'No pending remote migrations',
      },
    }
  } catch (error) {
    d1Cache = {
      at: Date.now(),
      data: {
        ok: false,
        pending: null,
        pendingNames: [],
        localCount,
        note: `Unavailable: ${String(error?.message ?? error).split('\n')[0].slice(0, 100)}`,
      },
    }
  }
  return d1Cache.data
}

async function fetchMonthlyActions() {
  const now = new Date()
  const monthStart = `${now.getUTCFullYear()}-${String(now.getUTCMonth() + 1).padStart(2, '0')}-01`
  try {
    const list = await ghJson(
      'run',
      'list',
      '--created',
      `>=${monthStart}`,
      '--limit',
      '300',
      '--json',
      'status,conclusion,createdAt,updatedAt',
    )
    const rows = Array.isArray(list) ? list : []
    const completed = rows.filter((run) => run.conclusion && run.conclusion !== 'skipped')
    const minutes = completed.reduce(
      (sum, run) => sum + Math.max(0, (Date.parse(run.updatedAt) - Date.parse(run.createdAt)) / 60_000),
      0,
    )
    return {
      month: monthStart.slice(0, 7),
      runs: completed.length,
      minutes: Math.round(minutes * 10) / 10,
      sampled: rows.length,
      cap: 2000,
      approximate: true,
    }
  } catch {
    return null
  }
}

async function fetchAux() {
  const [
    mainSha,
    health,
    deploy,
    liveSmoke,
    securityAudit,
    errorMonitor,
    securityScan,
    d1,
    monthlyActions,
  ] = await Promise.all([
    gh('api', `repos/${REPO}/commits/main`, '--jq', '.sha')
      .then((sha) => sha.slice(0, 7))
      .catch(() => null),
    fetchProductionHealth(),
    fetchLatestWorkflowRun('Deploy'),
    fetchLatestWorkflowRun('Live smoke'),
    fetchLatestWorkflowRun('Security audit'),
    fetchLatestWorkflowRun('Error monitor'),
    fetchLatestWorkflowRun('Security scan'),
    fetchD1MigrationStatus(),
    fetchMonthlyActions(),
  ])
  return {
    mainSha,
    health,
    deploy,
    liveSmoke,
    securityAudit,
    errorMonitor,
    securityScan,
    d1,
    monthlyActions,
  }
}

let auxCache = { at: 0, data: null }
let auxInflight = null
async function getAux(force = false) {
  const fresh = Date.now() - auxCache.at < AUX_TTL_MS
  if (!force && fresh && auxCache.data) return auxCache.data
  if (auxInflight) return auxInflight
  auxInflight = fetchAux()
    .then((data) => {
      auxCache = { at: Date.now(), data }
      return data
    })
    .finally(() => {
      auxInflight = null
    })
  return auxInflight
}

async function fetchSchedulerPlan() {
  try {
    const { stdout } = await execFileP(
      'python3',
      [path.join(ROOT, '.github/scripts/scheduler.py'), '--dry-run'],
      {
        cwd: ROOT,
        env: { ...process.env, GITHUB_REPOSITORY: REPO, GH_REPO: REPO },
        timeout: 30_000,
        maxBuffer: 16 * 1024 * 1024,
      },
    )
    const blockers = {}
    for (const line of stdout.split('\n')) {
      const match = /^\s*#(\d+):\s+(BLOCKED|WAIT)\s+\(([^)]+)\):\s*(.*)$/.exec(line)
      if (match) {
        blockers[Number(match[1])] = {
          kind: match[2],
          reason: match[3],
          detail: match[4].trim(),
        }
      }
    }
    return { blockers }
  } catch {
    return { blockers: {} }
  }
}

function extractAutomationSummary(body) {
  const lines = String(body ?? '')
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
  const heading = lines.findIndex((line) => line.startsWith('### '))
  const line = lines.slice(heading + 1).find((entry) => !entry.startsWith('- ') && !entry.startsWith('<!--')) ?? ''
  return line.replace(/[*`]/g, '').slice(0, 140)
}

function summarizeAutomation(comments, activeFixer, activeConflictRepair) {
  const list = Array.isArray(comments) ? comments : []
  const bodies = list.map((comment) => String(comment?.body ?? ''))
  const fixBodies = bodies.filter((body) => body.includes('<!-- homebar-agent:fix -->'))
  const fixFailed = fixBodies.filter(
    (body) => body.includes('⚠️') || body.includes('agent error') || body.includes('Auto-fix stopped'),
  )
  const conflictBodies = bodies.filter((body) => body.includes('<!-- homebar-agent:conflict-repair -->'))
  const conflictFailedBodies = bodies.filter((body) =>
    body.includes('<!-- homebar-agent:conflict-repair-failed -->'),
  )
  const automationComments = list
    .filter((comment) => /homebar-agent:(fix|conflict-repair) -->/.test(String(comment?.body ?? '')))
    .sort((a, b) => String(a.createdAt ?? '').localeCompare(String(b.createdAt ?? '')))
  const last = automationComments[automationComments.length - 1] ?? null
  const lastKind = last ? (String(last.body ?? '').includes('conflict-repair') ? 'conflict-repair' : 'fix') : null
  const lastFailed = last
    ? String(last.body ?? '').includes('conflict-repair-failed') ||
      String(last.body ?? '').includes('⚠️') ||
      String(last.body ?? '').includes('agent error')
    : false
  return {
    fixAttempts: fixBodies.length,
    fixFailedAttempts: fixFailed.length,
    fixExhausted: bodies.some((body) => body.includes('homebar-agent:fix-exhausted')),
    conflictRepairAttempts: conflictBodies.length,
    conflictFailedAttempts: conflictFailedBodies.length,
    conflictExhausted: bodies.some((body) => body.includes('homebar-agent:conflict-exhausted')),
    activeFixer,
    activeConflictRepair,
    lastAutomation: last
      ? {
          kind: lastKind,
          ok: !lastFailed,
          at: last.createdAt ?? null,
          summary: extractAutomationSummary(last.body),
        }
      : null,
  }
}

function hasLabel(item, name) {
  return labelsOf(item).includes(name)
}

function buildAgentForStep(stepName, workflowName) {
  if (workflowName !== 'Build spec') {
    return WORKFLOW_AGENTS[workflowName] ?? workflowName
  }
  const step = stepName ?? ''
  if (/Implement spec/i.test(step)) return 'Builder agent'
  if (/Review loop/i.test(step)) return 'Reviewer + revision agent'
  if (/Goal alignment/i.test(step)) return 'Alignment reviewer'
  if (/Playwright user/i.test(step)) return 'Playwright user validation'
  if (/Verify build|Repro gate/i.test(step)) return 'Verification gates'
  if (/Open pull request/i.test(step)) return 'PR publisher'
  return 'Builder pipeline'
}

const KEY_STEP_RE =
  /Implement spec|Verify build|Repro gate|Playwright user|Open pull request|Review loop|Goal alignment|Mark issue/

function summarizeRunDetail(detail) {
  const jobs = detail?.jobs ?? []
  const steps = jobs.flatMap((job) =>
    (job.steps ?? []).map((step) => ({
      name: step.name,
      status: step.status,
      conclusion: step.conclusion ?? null,
      job: job.name,
      number: step.number,
    })),
  )
  const current =
    steps.find((s) => s.status === 'in_progress') ?? steps.find((s) => s.status === 'queued') ?? null
  const completed = steps.filter((s) => s.status === 'completed').length
  return {
    steps: steps.filter((s) => KEY_STEP_RE.test(s.name)),
    total: steps.length,
    completed,
    currentStep: current?.name ?? null,
  }
}

function extractQuotedQuestion(body) {
  const lines = String(body ?? '').split('\n')
  for (const line of lines) {
    if (line.startsWith('> ')) {
      return line.slice(2).trim()
    }
  }
  return ''
}

function extractReviewSummary(body) {
  const match = /\*\*Summary:\*\*\s*(.+)/.exec(String(body ?? ''))
  return match ? match[1].trim() : ''
}

function extractSpecMeta(body) {
  const text = String(body ?? '')
  const goalsLine = /^-\s*Goals:\s*(.+)$/m.exec(text)
  const goalIds = [...new Set((goalsLine?.[1] ?? '').match(/G\d+/g) ?? [])]
  const problemMatch = /(?:^|\n)##\s+Problem\s*\n([\s\S]*?)(?=\n##\s|$)/.exec(text)
  const problem = (problemMatch?.[1] ?? '').replace(/\s+/g, ' ').trim().slice(0, 300)
  return { goalIds, problem }
}

function summarizeChecks(rollup) {
  const rank = { failed: 4, pending: 3, passed: 2, skipped: 1 }
  const byName = new Map()
  for (const item of rollup ?? []) {
    const name = item?.name || item?.context
    if (!name) continue
    const conclusion = String(item.conclusion ?? '').toUpperCase()
    const status = String(item.status ?? item.state ?? '').toUpperCase()
    let state = 'pending'
    if (['FAILURE', 'TIMED_OUT', 'CANCELLED', 'ACTION_REQUIRED', 'STARTUP_FAILURE'].includes(conclusion)) {
      state = 'failed'
    } else if (['IN_PROGRESS', 'QUEUED', 'PENDING', 'WAITING', 'REQUESTED'].includes(status)) {
      state = 'pending'
    } else if (conclusion === 'SUCCESS' || status === 'SUCCESS') {
      state = 'passed'
    } else if (conclusion === 'SKIPPED' || conclusion === 'NEUTRAL' || status === 'SKIPPED') {
      state = 'skipped'
    }
    const prev = byName.get(name)
    if (!prev || rank[state] > rank[prev.state]) {
      byName.set(name, {
        name,
        state,
        url: item.detailsUrl || item.targetUrl || item.url || null,
      })
    }
  }
  const items = [...byName.values()]
  return {
    total: items.length,
    passed: items.filter((item) => item.state === 'passed').length,
    failed: items.filter((item) => item.state === 'failed').length,
    pending: items.filter((item) => item.state === 'pending').length,
    skipped: items.filter((item) => item.state === 'skipped').length,
    items,
  }
}

function parsePhaseStatus(note) {
  const text = String(note ?? '').toLowerCase()
  if (/\b(complete|completed|done|shipped)\b/.test(text)) return 'completed'
  if (/\b(current|active|in progress)\b/.test(text)) return 'current'
  return 'upcoming'
}

function parsePhaseLine(raw) {
  const text = String(raw ?? '')
    .replace(/^Phase\s+/i, '')
    .replace(/[.:\s]+$/, '')
  const dash = /^(\d+)\s*[—–-]\s*(.+)$/.exec(text)
  if (!dash) return null
  const number = Number(dash[1])
  const rest = dash[2].trim()
  const noteMatch = /^(.*?)\s*\(([^()]*)\)$/.exec(rest)
  const title = (noteMatch ? noteMatch[1] : rest).trim().replace(/[:.\s]+$/, '')
  const note = noteMatch ? noteMatch[2].trim() : ''
  if (!title) return null
  return { number, title, note, status: parsePhaseStatus(note) }
}

function sectionLines(goalsText, headingRe) {
  const lines = String(goalsText ?? '').split('\n')
  const start = lines.findIndex((line) => headingRe.test(line))
  if (start === -1) return []
  const out = []
  for (const line of lines.slice(start + 1)) {
    if (/^##\s+/.test(line)) break
    out.push(line)
  }
  return out
}

export function parsePhases(goalsText) {
  const byNumber = new Map()
  for (const line of sectionLines(goalsText, /^##\s+Current phase/i)) {
    const bold = /^\s*\*\*(.+?)\*\*/.exec(line)
    if (!bold) continue
    const phase = parsePhaseLine(bold[1])
    if (!phase) continue
    const prior = byNumber.get(phase.number)
    if (!prior || prior.status !== 'completed') byNumber.set(phase.number, phase)
  }
  for (const line of sectionLines(goalsText, /^##\s+Phases\s*\/\s*roadmap/i)) {
    const item = /^\s*\d+\.\s*\*\*(.+?)\*\*/.exec(line)
    if (!item) continue
    const phase = parsePhaseLine(item[1])
    if (!phase) continue
    const prior = byNumber.get(phase.number)
    if (!prior) {
      byNumber.set(phase.number, phase)
    } else if (prior.status === 'upcoming' && phase.status !== 'upcoming') {
      byNumber.set(phase.number, { ...prior, status: phase.status, note: phase.note || prior.note })
    }
  }
  return [...byNumber.values()].sort((a, b) => a.number - b.number)
}

function parsePhase2DoD(goalsText) {
  const lines = String(goalsText ?? '').split('\n')
  const start = lines.findIndex((line) => /^##\s+Phase 2 definition of done/i.test(line))
  if (start === -1) return { total: 0, done: 0, items: [] }
  const items = []
  let current = null
  const flush = () => {
    if (current) {
      items.push(current)
      current = null
    }
  }
  for (const line of lines.slice(start + 1)) {
    if (/^##\s+/.test(line)) break
    const match = /^\s*-\s*\[([ xX])\]\s*(.+)$/.exec(line)
    if (match) {
      flush()
      current = { checked: match[1].toLowerCase() === 'x', text: match[2].trim() }
      continue
    }
    if (!line.trim()) {
      flush()
      continue
    }
    if (current && /^\s+/.test(line)) current.text += ` ${line.trim()}`
  }
  flush()
  return {
    total: items.length,
    done: items.filter((item) => item.checked).length,
    items: items.map((item) => ({
      checked: item.checked,
      text: item.text.replace(/[*`]/g, '').replace(/\s+/g, ' ').trim().slice(0, 300),
    })),
  }
}

function extractIdeaMeta(body) {
  const text = String(body ?? '')
  const goalIds = [...new Set(text.match(/\bG\d+\b/g) ?? [])]
  const paragraph =
    text
      .split('\n')
      .map((line) => line.trim())
      .find(
        (line) =>
          line &&
          !line.startsWith('#') &&
          !line.startsWith('**') &&
          !line.startsWith('-') &&
          !line.startsWith('_') &&
          !line.startsWith('>'),
      ) ?? ''
  return { goalIds, problem: paragraph.replace(/\s+/g, ' ').slice(0, 300) }
}

async function readBody(req) {
  const chunks = []
  let size = 0
  for await (const chunk of req) {
    size += chunk.length
    if (size > 10_000) throw new Error('request body too large')
    chunks.push(chunk)
  }
  return Buffer.concat(chunks).toString('utf8')
}

async function fetchGoals() {
  const [graph, goalsText] = await Promise.all([
    readFile(path.join(ROOT, 'docs/kb/graph.json'), 'utf8').then(JSON.parse),
    readFile(path.join(ROOT, 'docs/GOALS.md'), 'utf8'),
  ])
  const nodes = new Map((graph.nodes ?? []).map((node) => [node.id, node]))
  const goals = (graph.nodes ?? [])
    .filter((node) => node.type === 'goal')
    .sort((a, b) => String(a.goal_id).localeCompare(String(b.goal_id)))
    .map((goal) => {
      const caps = (graph.edges ?? [])
        .filter((edge) => edge.rel === 'requires' && edge.from === goal.id)
        .map((edge) => nodes.get(edge.to))
        .filter((node) => node && node.type === 'capability')
      return {
        id: goal.goal_id,
        name: goal.label,
        status: goal.status,
        capabilities: {
          total: caps.length,
          done: caps.filter((cap) => cap.status === 'done').length,
          active: caps.filter((cap) =>
            ['current', 'in_progress', 'in_review', 'ongoing'].includes(cap.status),
          ).length,
          backlog: caps.filter((cap) => cap.status === 'backlog').length,
        },
      }
    })
  const dependencies = {}
  for (const edge of graph.edges ?? []) {
    if (edge.rel !== 'depends_on') continue
    const from = /^issue:(\d+)$/.exec(edge.from)
    const to = /^issue:(\d+)$/.exec(edge.to)
    if (from && to) {
      ;(dependencies[Number(from[1])] ??= []).push(Number(to[1]))
    }
  }
  const phases = parsePhases(goalsText)
  const currentPhase = phases.find((phase) => phase.status === 'current')
  const phaseMatch = /\*\*(Phase[^*]+)\*\*/.exec(goalsText)
  const phaseLabel = currentPhase
    ? `Phase ${currentPhase.number} — ${currentPhase.title}`
    : phaseMatch
      ? phaseMatch[1].trim()
      : ''
  let goalsMeta = { stale: false, commitsSince: 0, lastChanged: null, lastCommit: null, lastMessage: null }
  try {
    const last = await execFileP(
      'git',
      ['log', '-1', '--format=%H%x09%h%x09%cI%x09%s', '--', 'docs/GOALS.md'],
      { cwd: ROOT, timeout: 5000 },
    )
    const [fullSha, shortSha, when, subject] = last.stdout.trim().split('\t')
    if (fullSha) {
      const count = await execFileP('git', ['rev-list', '--count', `${fullSha}..HEAD`], {
        cwd: ROOT,
        timeout: 5000,
      })
      const commitsSince = Number(count.stdout.trim()) || 0
      goalsMeta = {
        stale: commitsSince >= 5,
        commitsSince,
        lastChanged: when || null,
        lastCommit: shortSha || null,
        lastMessage: (subject || '').slice(0, 120),
      }
    }
  } catch {}
  return {
    goals,
    phase: phaseLabel,
    phases,
    dependencies,
    phase2DoD: parsePhase2DoD(goalsText),
    goalsMeta,
  }
}

async function fetchPRAttention(pr) {
  const labels = labelsOf(pr)
  const out = { reason: '', question: '', detail: '' }
  try {
    if (labels.includes('needs-goal-confirmation')) {
      const data = await ghJson('pr', 'view', String(pr.number), '--json', 'comments')
      const comment = (data.comments ?? [])
        .filter((item) => String(item.body).includes('homebar-agent:alignment'))
        .pop()
      out.reason = 'Goal confirmation needed'
      out.question = extractQuotedQuestion(comment?.body)
      out.detail = 'Answer the goal question on the PR, then re-run the Goal alignment workflow.'
    } else if (labels.includes('needs-revision')) {
      const data = await ghJson('pr', 'view', String(pr.number), '--json', 'reviews')
      const review = (data.reviews ?? [])
        .filter((item) => String(item.body).includes('homebar-agent:review'))
        .pop()
      out.reason = 'Reviewer requested revisions'
      out.detail =
        extractReviewSummary(review?.body) ||
        'Review loop ended with must-fix findings — see the inline review comments.'
    } else if (labels.includes('agent:needs-human')) {
      out.reason = 'Agent needs a human'
      out.detail = 'Reviewer could not complete or another agent step failed — check the PR.'
    }
  } catch (error) {
    out.detail = `Could not load details: ${error.message}`
  }
  return out
}

async function fetchState(force = false) {
  const [issuesRaw, prsRaw, runsRaw, mergedPrsRaw, closedIssuesRaw, concurrency, goals, aux, schedulerPlan] = await Promise.all([
    ghJson(
      'issue',
      'list',
      '--state',
      'open',
      '--limit',
      '100',
      '--json',
      'number,title,labels,createdAt,updatedAt,url,body',
    ),
    ghJson(
      'pr',
      'list',
      '--state',
      'open',
      '--limit',
      '50',
      '--json',
      'number,title,labels,headRefName,baseRefName,additions,deletions,isDraft,createdAt,updatedAt,url,body,mergeable,mergeStateStatus,reviewDecision,statusCheckRollup',
    ),
    ghJson(
      'run',
      'list',
      '--limit',
      '100',
      '--json',
      'databaseId,workflowName,status,conclusion,displayTitle,event,createdAt,updatedAt,url,headBranch',
    ),
    ghJson(
      'pr',
      'list',
      '--state',
      'merged',
      '--limit',
      '20',
      '--json',
      'number,title,createdAt,mergedAt,headRefName,labels',
    ),
    ghJson('issue', 'list', '--state', 'closed', '--limit', '100', '--json', 'number'),
    readFile(path.join(ROOT, 'docs/kb/concurrency.json'), 'utf8').then(JSON.parse),
    fetchGoals(),
    getAux(force),
    fetchSchedulerPlan(),
  ])

  const issues = issuesRaw ?? []
  const prs = prsRaw ?? []
  // `gh pr list` can return mergeable=UNKNOWN right after main moves; fall back to a
  // per-PR view so branch conflicts are surfaced reliably on the dashboard.
  await Promise.all(
    prs.map(async (pr) => {
      if (pr.mergeable && pr.mergeable !== 'UNKNOWN' && pr.mergeStateStatus !== 'UNKNOWN') return
      try {
        const extra = await ghJson(
          'pr',
          'view',
          String(pr.number),
          '--json',
          'mergeable,mergeStateStatus,statusCheckRollup,reviewDecision',
        )
        if (!extra) return
        if (!pr.mergeable || pr.mergeable === 'UNKNOWN') pr.mergeable = extra.mergeable
        if (!pr.mergeStateStatus || pr.mergeStateStatus === 'UNKNOWN') {
          pr.mergeStateStatus = extra.mergeStateStatus
        }
        if (!Array.isArray(pr.statusCheckRollup) || pr.statusCheckRollup.length === 0) {
          pr.statusCheckRollup = extra.statusCheckRollup
        }
        if (!pr.reviewDecision) pr.reviewDecision = extra.reviewDecision
      } catch {
        // Leave UNKNOWN if the detail lookup fails; other panels still render.
      }
    }),
  )
  const runs = (runsRaw ?? []).filter(Boolean)
  const mergedPrs = mergedPrsRaw ?? []
  const closedIssues = new Set((closedIssuesRaw ?? []).map((item) => Number(item.number)))

  // Fetch job/step detail for active runs + the latest non-skipped build.
  const activeRuns = runs.filter((run) => ACTIVE_STATUSES.has(run.status))
  const latestBuild = runs
    .filter((run) => run.workflowName === 'Build spec' && run.conclusion !== 'skipped')
    .sort((a, b) => String(b.createdAt).localeCompare(String(a.createdAt)))[0]
  const detailIds = new Set(activeRuns.map((run) => run.databaseId))
  if (latestBuild) detailIds.add(latestBuild.databaseId)
  // Agent-branch PRs created by GITHUB_TOKEN can leave zero-job failed pull_request run
  // stubs; check them so we can hide that noise from activity.
  const suspicious = runs.filter(
    (run) =>
      run.event === 'pull_request' &&
      run.conclusion === 'failure' &&
      String(run.headBranch ?? '').startsWith('agent/'),
  )
  for (const run of suspicious) detailIds.add(run.databaseId)
  const details = new Map()
  await Promise.all(
    [...detailIds].map(async (id) => {
      try {
        const detail = await ghJson('run', 'view', String(id), '--json', 'jobs')
        details.set(String(id), summarizeRunDetail(detail))
      } catch {
        details.set(String(id), summarizeRunDetail(null))
      }
    }),
  )

  const runToAgent = (run) => {
    const detail = details.get(String(run.databaseId))
    const branchIssue = /^agent\/issue-(\d+)$/.exec(run.headBranch ?? '')
    const titleIssue = /^Build\s+#(\d+)\b/i.exec(run.displayTitle ?? '')
    return {
      id: run.databaseId,
      workflow: run.workflowName,
      agent: buildAgentForStep(detail?.currentStep, run.workflowName),
      title: run.displayTitle,
      issueNumber: branchIssue
        ? Number(branchIssue[1])
        : titleIssue
          ? Number(titleIssue[1])
          : null,
      event: run.event,
      status: run.status,
      branch: run.headBranch,
      currentStep: detail?.currentStep,
      stepsCompleted: detail?.completed ?? 0,
      stepsTotal: detail?.total ?? 0,
      createdAt: run.createdAt,
      url: run.url,
    }
  }
  const sortedActive = [...activeRuns].sort((a, b) =>
    String(a.createdAt).localeCompare(String(b.createdAt)),
  )
  const agentsWorking = sortedActive
    .filter((run) => AGENT_WORKFLOWS.has(run.workflowName))
    .map(runToAgent)
  const infraActive = sortedActive
    .filter((run) => !AGENT_WORKFLOWS.has(run.workflowName))
    .map(runToAgent)
  const activeBuildRuns = sortedActive.filter((run) => run.workflowName === 'Build spec')
  const buildIssueCounts = new Map()
  for (const run of activeBuildRuns) {
    const titleIssue = /^Build\s+#(\d+)\b/i.exec(run.displayTitle ?? '')
    const number = titleIssue ? Number(titleIssue[1]) : null
    if (number) buildIssueCounts.set(number, (buildIssueCounts.get(number) ?? 0) + 1)
  }
  const duplicateBuilds = [...buildIssueCounts.entries()]
    .filter(([, count]) => count > 1)
    .map(([issue, count]) => ({ issue, count }))
  const duplicateBuildIssues = new Set(duplicateBuilds.map((item) => item.issue))
  for (const agent of agentsWorking) {
    agent.duplicate = duplicateBuildIssues.has(agent.issueNumber)
  }
  agentsWorking.sort((a, b) => {
    if (Boolean(a.duplicate) !== Boolean(b.duplicate)) return a.duplicate ? -1 : 1
    return String(a.createdAt).localeCompare(String(b.createdAt))
  })

  const openPrBranches = new Set(prs.map((pr) => pr.headRefName))
  const prForIssue = new Map()
  for (const pr of prs) {
    const match = /^agent\/issue-(\d+)$/.exec(pr.headRefName ?? '')
    if (match) prForIssue.set(Number(match[1]), pr.number)
  }

  const withMeta = (item) => {
    const labels = labelsOf(item)
    return {
      number: item.number,
      title: item.title,
      url: item.url,
      labels,
      lane: labels.find((label) => label.startsWith('lane:'))?.slice(5) ?? null,
      priority: labels.find((label) => label.startsWith('priority:'))?.slice(9) ?? null,
      risk: labels.find((label) => label.startsWith('risk:'))?.slice(5) ?? null,
      ageDays: Math.max(0, Math.floor((Date.now() - Date.parse(item.createdAt)) / 86_400_000)),
      updatedAt: item.updatedAt,
    }
  }

  const pipeline = {
    ideas: [],
    spec_review: [],
    approved: [],
    running: [],
    in_pr: [],
    done: [],
  }
  for (const issue of issues) {
    const item = withMeta(issue)
    const labels = item.labels
    if (prForIssue.has(item.number)) {
      item.prNumber = prForIssue.get(item.number)
      pipeline.in_pr.push(item)
    } else if (labels.includes('agent:running') || labels.includes('agent:queued')) {
      item.queue = labels.includes('agent:queued') ? 'queued' : 'running'
      pipeline.running.push(item)
    } else if (labels.includes('spec:approved')) {
      item.blocked = labels.includes('blocked:conflict')
      pipeline.approved.push(item)
    } else if (labels.includes('spec:ready-for-review')) {
      pipeline.spec_review.push(item)
    } else {
      pipeline.ideas.push(item)
    }
  }
  for (const key of Object.keys(pipeline)) {
    pipeline[key].sort((a, b) => {
      const pr = (a.priority ?? 'p9').localeCompare(b.priority ?? 'p9')
      return pr !== 0 ? pr : a.number - b.number
    })
  }

  const pipelineSteps = latestBuild
    ? (details.get(String(latestBuild.databaseId))?.steps ?? []).map((step) => ({
        name: step.name,
        status: step.status,
        conclusion: step.conclusion,
        job: step.job,
      }))
    : []

  // Backlog decisions: specs awaiting human approval, and raw ideas waiting for yes/no.
  const backlog = []
  const specReviewIssues = issues.filter(
    (issue) => hasLabel(issue, 'spec:ready-for-review') && !hasLabel(issue, 'spec:approved'),
  )
  const specMeta = new Map()
  await Promise.all(
    specReviewIssues.map(async (issue) => {
      try {
        const data = await ghJson('issue', 'view', String(issue.number), '--json', 'comments')
        const specComment = (data.comments ?? [])
          .filter((item) => String(item.body).includes('homebar-agent:spec'))
          .pop()
        specMeta.set(issue.number, extractSpecMeta(specComment?.body))
      } catch {
        specMeta.set(issue.number, { goalIds: [], problem: '' })
      }
    }),
  )
  const EXCLUDED_FOR_RAW_IDEA = [
    'spec:ready-for-review',
    'spec:approved',
    'agent:grooming',
    'agent:running',
    'agent:queued',
    'agent:needs-human',
    'blocked:dependency',
  ]
  const rawIdeaIssues = issues.filter((issue) => {
    const labels = labelsOf(issue)
    return (
      labels.includes('idea') &&
      !EXCLUDED_FOR_RAW_IDEA.some((label) => labels.includes(label)) &&
      !prForIssue.has(Number(issue.number))
    )
  })
  const sourceOf = (labels) =>
    labels.includes('source:scout')
      ? 'scout'
      : labels.includes('source:ux-sim')
        ? 'ux-sim'
        : labels.includes('source:goal-gap')
          ? 'goal-gap'
          : labels.includes('source:security') || labels.includes('source:security-audit')
            ? 'security'
            : labels.includes('source:error-monitor')
              ? 'error-monitor'
              : 'human'

  for (const issue of specReviewIssues) {
    const meta = specMeta.get(issue.number) ?? { goalIds: [], problem: '' }
    const labels = labelsOf(issue)
    backlog.push({
      stage: 'spec_review',
      question: 'Do we need this feature? Approve its spec to start the build.',
      actions: ['approve', 'regenerate', 'decline'],
      number: issue.number,
      title: issue.title,
      url: issue.url,
      labels,
      lane: labels.find((label) => label.startsWith('lane:'))?.slice(5) ?? null,
      source: sourceOf(labels),
      goalIds: meta.goalIds,
      problem: meta.problem,
      ageDays: Math.max(0, Math.floor((Date.now() - Date.parse(issue.createdAt)) / 86_400_000)),
    })
  }
  for (const issue of rawIdeaIssues) {
    const labels = labelsOf(issue)
    const meta = extractIdeaMeta(issue.body)
    backlog.push({
      stage: 'idea',
      question: 'Do we need this feature?',
      actions: ['need', 'decline'],
      number: issue.number,
      title: issue.title,
      url: issue.url,
      labels,
      lane: labels.find((label) => label.startsWith('lane:'))?.slice(5) ?? null,
      source: sourceOf(labels),
      goalIds: meta.goalIds,
      problem: meta.problem,
      ageDays: Math.max(0, Math.floor((Date.now() - Date.parse(issue.createdAt)) / 86_400_000)),
    })
  }
  backlog.sort((a, b) => {
    if (a.stage !== b.stage) return a.stage === 'spec_review' ? -1 : 1
    return a.stage === 'spec_review' ? a.number - b.number : b.number - a.number
  })

  const anyConflictRepairActive = activeRuns.some((run) => run.workflowName === 'Conflict repair')
  const prAutomation = new Map()
  await Promise.all(
    prs.map(async (pr) => {
      const conflict = pr.mergeable === 'CONFLICTING' || pr.mergeStateStatus === 'DIRTY'
      const activeFixer = activeRuns.some(
        (run) => run.workflowName === 'Fix checks' && run.headBranch === pr.headRefName,
      )
      const activeConflictRepair =
        anyConflictRepairActive &&
        (conflict ||
          activeRuns.some(
            (run) =>
              run.workflowName === 'Conflict repair' && run.headBranch === pr.headRefName,
          ))
      try {
        const data = await ghJson('pr', 'view', String(pr.number), '--json', 'comments')
        prAutomation.set(
          pr.number,
          summarizeAutomation(data?.comments ?? [], activeFixer, activeConflictRepair),
        )
      } catch {
        prAutomation.set(pr.number, summarizeAutomation([], activeFixer, activeConflictRepair))
      }
    }),
  )
  const openPrs = prs.map((pr) => {
    const labels = labelsOf(pr)
    const issueMatch = /^agent\/issue-(\d+)$/.exec(pr.headRefName ?? '')
    const checks = summarizeChecks(pr.statusCheckRollup)
    const conflict = pr.mergeable === 'CONFLICTING' || pr.mergeStateStatus === 'DIRTY'
    const review = labels.includes('agent:reviewed')
      ? 'clean'
      : labels.includes('needs-revision')
        ? 'needs_revision'
        : 'pending'
    const alignment = labels.includes('goal:aligned')
      ? 'aligned'
      : labels.includes('needs-goal-confirmation')
        ? 'needs_confirmation'
        : 'pending'
    const risk = labels.find((label) => label.startsWith('risk:'))?.slice(5) ?? null
    const checksGreen = checks.total > 0 && checks.failed === 0 && checks.pending === 0
    return {
      number: pr.number,
      title: pr.title,
      url: pr.url,
      branch: pr.headRefName,
      base: pr.baseRefName,
      draft: pr.isDraft,
      additions: pr.additions,
      deletions: pr.deletions,
      labels,
      linkedIssue: issueMatch ? Number(issueMatch[1]) : null,
      review,
      alignment,
      risk,
      lane: labels.find((label) => label.startsWith('lane:'))?.slice(5) ?? null,
      mergeable: pr.mergeable ?? null,
      mergeStateStatus: pr.mergeStateStatus ?? null,
      reviewDecision: pr.reviewDecision ?? null,
      checks,
      failedCheckNames: checks.items
        .filter((item) => item.state === 'failed')
        .map((item) => item.name),
      readyForHumanMerge:
        review === 'clean' && alignment === 'aligned' && checksGreen && !conflict && risk !== 'low',
      readyForAutoMerge:
        review === 'clean' && alignment === 'aligned' && checksGreen && !conflict && risk === 'low',
      ...prAutomation.get(pr.number),
      createdAt: pr.createdAt,
      updatedAt: pr.updatedAt,
    }
  })
  const prUrgency = (pr) => {
    if (pr.labels.includes('agent:needs-human')) return 0
    if (pr.readyForHumanMerge) return 1
    if (pr.checks.failed > 0) return 2
    if (pr.mergeable === 'CONFLICTING' || pr.mergeStateStatus === 'DIRTY') return 3
    if (pr.checks.pending > 0) return 4
    return 5
  }
  openPrs.sort(
    (a, b) =>
      prUrgency(a) - prUrgency(b) ||
      (Date.parse(b.updatedAt ?? 0) || 0) - (Date.parse(a.updatedAt ?? 0) || 0),
  )
  for (const item of pipeline.in_pr) {
    const pr = openPrs.find((entry) => entry.number === item.prNumber)
    if (!pr) continue
    item.prReview = pr.review
    item.prAlignment = pr.alignment
    item.prMergeable = pr.mergeable
    item.prRisk = pr.risk
    item.prFailedChecks = pr.checks.failed
  }

  // "Needs you": human-blocked PRs/issues + derived human tasks.
  const needsAttention = []
  const needsPrNumbers = new Set()
  for (const pr of prs) {
    const labels = labelsOf(pr)
    const hasBlocker =
      labels.includes('needs-goal-confirmation') ||
      labels.includes('needs-revision') ||
      labels.includes('agent:needs-human')
    const conflict = pr.mergeable === 'CONFLICTING' || pr.mergeStateStatus === 'DIRTY'
    // Plain conflicts are handled by the Conflict repair agent; only flag PRs already
    // needing a human (including when conflict repair gives up and adds agent:needs-human).
    if (!hasBlocker) continue
    let info = await fetchPRAttention(pr)
    if (conflict) {
      info.reason = `${info.reason} · conflicts with main`
      info.detail = `${info.detail} Conflict repair will keep trying automatically unless the cap is exhausted.`
    }
    needsAttention.push({
      type: 'pr',
      number: pr.number,
      title: pr.title,
      url: pr.url,
      reason: info.reason,
      question: info.question,
      detail: info.detail,
      createdAt: pr.createdAt,
      order: 0,
      derived: 'blocker',
    })
    needsPrNumbers.add(pr.number)
  }
  for (const issue of issues) {
    if (hasLabel(issue, 'agent:needs-human')) {
      needsAttention.push({
        type: 'issue',
        number: issue.number,
        title: issue.title,
        url: issue.url,
        reason: 'Agent build needs a human',
        question: '',
        detail:
          'A build, check, review, or alignment step failed. Check the issue labels/comments and the latest workflow run, fix the cause, then remove agent:needs-human.',
        createdAt: issue.createdAt,
        order: 0,
        derived: 'blocker',
      })
    }
  }
  for (const pr of openPrs) {
    if (needsPrNumbers.has(pr.number)) continue
    if (pr.readyForHumanMerge) {
      needsAttention.push({
        type: 'pr',
        number: pr.number,
        title: pr.title,
        url: pr.url,
        reason: 'Ready for your merge',
        question: '',
        detail: `risk:${pr.risk} PR is clean, on goal, and all checks are green — review the diff and merge.`,
        createdAt: pr.createdAt,
        order: 1,
        derived: 'merge',
      })
      needsPrNumbers.add(pr.number)
      continue
    }
    if (pr.checks.failed > 0 && !pr.activeFixer && !pr.activeConflictRepair) {
      const names = pr.failedCheckNames.length ? pr.failedCheckNames.join(', ') : 'CI'
      needsAttention.push({
        type: 'pr',
        number: pr.number,
        title: pr.title,
        url: pr.url,
        reason: `Failing check: ${names}`,
        question: '',
        detail: pr.fixExhausted
          ? 'Auto-fix attempts are exhausted — retry the fixer or fix manually.'
          : 'No Fix checks run is active — open the failed job log, retry the fixer, or fix manually.',
        createdAt: pr.createdAt,
        order: 2,
        derived: 'checks',
      })
      needsPrNumbers.add(pr.number)
    }
  }
  const prodHealth = aux?.health
  const mainSha = aux?.mainSha
  if (prodHealth && (!prodHealth.ok || (mainSha && prodHealth.release && mainSha !== prodHealth.release))) {
    const stale = prodHealth.ok && mainSha && prodHealth.release && mainSha !== prodHealth.release
    needsAttention.push({
      type: 'deploy',
      number: null,
      title: stale ? 'Production release is stale' : 'Production health check failing',
      url: `https://github.com/${REPO}/actions/workflows/deploy.yml`,
      reason: stale ? 'Production deploy is stale' : 'Production health check failing',
      question: '',
      detail: stale
        ? `Production is on ${prodHealth.release}; main is ${mainSha}. Run make db-migrate-remote && make deploy (or enable CI deploy).`
        : `Production health check failed: ${prodHealth.error ?? `HTTP ${prodHealth.status}`}.`,
      createdAt: new Date().toISOString(),
      order: 2,
      derived: 'deploy',
    })
  }
  const readySpecs = backlog.filter((item) => item.stage === 'spec_review')
  if (readySpecs.length) {
    needsAttention.push({
      type: 'backlog',
      number: null,
      title: `${readySpecs.length} spec${readySpecs.length === 1 ? '' : 's'} waiting for review`,
      url: '#backlog',
      reason: 'Specs awaiting approval',
      question: '',
      detail: 'Review the specs in Backlog and approve, regenerate, or decline them.',
      createdAt: new Date().toISOString(),
      order: 5,
      derived: 'backlog',
    })
  }
  needsAttention.sort(
    (a, b) =>
      (a.order ?? 9) - (b.order ?? 9) ||
      String(b.createdAt ?? '').localeCompare(String(a.createdAt ?? '')),
  )

  const activity = runs
    .filter((run) => run.conclusion !== 'skipped')
    .filter((run) => {
      if (!suspicious.includes(run)) return true
      const detail = details.get(String(run.databaseId))
      return Boolean(detail && detail.total > 0) // drop zero-job GITHUB_TOKEN run stubs
    })
    .sort((a, b) => String(b.updatedAt).localeCompare(String(a.updatedAt)))
    .slice(0, 12)
    .map((run) => ({
      id: run.databaseId,
      workflow: run.workflowName,
      title: run.displayTitle,
      event: run.event,
      status: run.status,
      conclusion: run.conclusion,
      updatedAt: run.updatedAt,
      url: run.url,
    }))

  // ---- PM plan: human-owned order made explicit (deps + approvals + conflicts + PR state).
  const prForIssueObj = new Map(openPrs.map((pr) => [pr.number, pr]))
  const openIssueNumbers = new Set(issues.map((issue) => Number(issue.number)))
  const allPmItems = issues
    .map((issue) => {
      const number = Number(issue.number)
      const labels = labelsOf(issue)
      const prNumber = prForIssue.get(number)
      const blocker = schedulerPlan.blockers?.[number] ?? null
      const unmetDeps = (goals.dependencies[number] ?? []).filter(
        (dep) => !closedIssues.has(dep) && openIssueNumbers.has(dep),
      )
      let status
      let action
      let order
      if (labels.includes('agent:needs-human')) {
        status = 'needs you'
        action = 'read the ⚠️ failure comment, fix cause, remove agent:needs-human'
        order = 0
      } else if (labels.includes('needs-goal-confirmation')) {
        status = 'needs you'
        action = 'answer the goal question on the PR'
        order = 0
      } else if (prNumber) {
        const pr = prForIssueObj.get(prNumber)
        if (pr?.mergeable === 'CONFLICTING') {
          status = `PR #${prNumber} conflicts with main`
          action = 'Conflict repair agent auto-merges main + resolves; checks re-run'
          order = 2
        } else if (pr?.review === 'needs_revision') {
          status = `PR #${prNumber} needs revision`
          action = 'fixer or human resolves review findings'
          order = 3
        } else if (pr?.review === 'clean' && pr?.alignment === 'aligned' && pr?.risk !== 'low') {
          status = `PR #${prNumber} ready (risk ${pr?.risk ?? '?'})`
          action = 'your review + merge'
          order = 2
        } else {
          status = `PR #${prNumber} open`
          action = 'waiting on gates (review / alignment / checks)'
          order = 4
        }
      } else if (labels.includes('agent:running')) {
        status = 'building'
        action = 'agent working — no action'
        order = 1
      } else if (labels.includes('agent:queued')) {
        status = 'queued'
        action = 'waiting for runner slot'
        order = 2
      } else if (labels.includes('spec:approved')) {
        if (unmetDeps.length) {
          status = 'blocked: dependency'
          action = `waiting on ${unmetDeps.map((dep) => `#${dep}`).join(', ')}`
          order = 8
        } else if (labels.includes('blocked:conflict') || blocker?.reason === 'conflict') {
          status = 'blocked: conflict'
          action = blocker?.detail || 'waiting on overlapping PRs/builds to finish'
          order = 7
        } else {
          status = 'ready to build'
          action = 'Scheduler will dispatch at next WIP slot'
          order = 2
        }
      } else if (labels.includes('spec:ready-for-review') && labels.includes('spec:approved')) {
        status = 'approved spec'
        action = 'waiting for Scheduler (deps/conflicts/slots)'
        order = 4
      } else if (labels.includes('spec:ready-for-review')) {
        status = 'spec review'
        action = 'approve / regenerate / decline in Backlog'
        order = 5
      } else {
        status = 'idea'
        action = 'yes / not now in Backlog'
        order = 6
      }
      return {
        number,
        title: issue.title,
        url: issue.url,
        status,
        action,
        order,
        blocker: blocker?.detail ?? null,
      }
    })
    .sort((a, b) => a.order - b.order || a.number - b.number)
  const pmItems = allPmItems.slice(0, 14)
  const pmCounts = {
    total: allPmItems.length,
    needsYou: allPmItems.filter((item) => item.status === 'needs you').length,
    building: issues.filter((issue) => hasLabel(issue, 'agent:running')).length,
    ready: allPmItems.filter((item) => item.status === 'ready to build').length,
    blockedConflict: allPmItems.filter((item) => item.status === 'blocked: conflict').length,
    blockedDependency: allPmItems.filter((item) => item.status === 'blocked: dependency').length,
    specReview: allPmItems.filter((item) => item.status === 'spec review').length,
    ideas: allPmItems.filter((item) => item.status === 'idea').length,
  }

  // ---- Cost / duration telemetry derived from workflow runs + merged PRs (no new secrets).
  const weekAgo = Date.now() - 7 * 86_400_000
  const completedRecent = runs.filter(
    (run) =>
      run.conclusion &&
      run.conclusion !== 'skipped' &&
      Date.parse(run.createdAt) >= weekAgo,
  )
  const byWorkflow = new Map()
  for (const run of completedRecent) {
    const entry = byWorkflow.get(run.workflowName) ?? { runs: 0, ok: 0, minutes: 0 }
    entry.runs += 1
    if (run.conclusion === 'success') entry.ok += 1
    entry.minutes += Math.max(0, (Date.parse(run.updatedAt) - Date.parse(run.createdAt)) / 60_000)
    byWorkflow.set(run.workflowName, entry)
  }
  const workflowStats = [...byWorkflow.entries()]
    .map(([workflow, stat]) => ({
      workflow,
      runs: stat.runs,
      successRatePct: Math.round((stat.ok / stat.runs) * 100),
      minutes: Math.round(stat.minutes * 10) / 10,
    }))
    .sort((a, b) => b.minutes - a.minutes)
  const totalMinutes = Math.round(workflowStats.reduce((sum, stat) => sum + stat.minutes, 0) * 10) / 10
  const totalRuns = workflowStats.reduce((sum, stat) => sum + stat.runs, 0)
  const totalOk = completedRecent.filter((run) => run.conclusion === 'success').length
  const mergedRecent = mergedPrs.filter((pr) => pr.mergedAt && Date.parse(pr.mergedAt) >= weekAgo)
  const mergeDurations = mergedPrs
    .filter((pr) => pr.mergedAt && pr.createdAt)
    .slice(0, 10)
    .map((pr) => (Date.parse(pr.mergedAt) - Date.parse(pr.createdAt)) / 3_600_000)
  const daily = []
  for (let offset = 6; offset >= 0; offset -= 1) {
    const start = new Date()
    start.setUTCHours(0, 0, 0, 0)
    start.setUTCDate(start.getUTCDate() - offset)
    const end = new Date(start.getTime() + 86_400_000)
    const dayRuns = completedRecent.filter((run) => {
      const at = Date.parse(run.createdAt)
      return at >= start.getTime() && at < end.getTime()
    })
    const dayMinutes = dayRuns.reduce(
      (sum, run) => sum + Math.max(0, (Date.parse(run.updatedAt) - Date.parse(run.createdAt)) / 60_000),
      0,
    )
    daily.push({
      date: start.toISOString().slice(5, 10),
      runs: dayRuns.length,
      ok: dayRuns.filter((run) => run.conclusion === 'success').length,
      minutes: Math.round(dayMinutes * 10) / 10,
    })
  }
  const automergeMerged = mergedRecent.filter((pr) => labelsOf(pr).includes('automerge')).length
  const humanMerged = Math.max(0, mergedRecent.length - automergeMerged)
  const fixAttemptRuns = completedRecent.filter(
    (run) => run.workflowName === 'Fix checks' && run.event === 'workflow_run',
  ).length
  const conflictRepairRuns = completedRecent.filter((run) => run.workflowName === 'Conflict repair').length
  const metrics = {
    windowDays: 7,
    completedRuns: totalRuns,
    successRatePct: totalRuns ? Math.round((totalOk / totalRuns) * 100) : 100,
    totalMinutes,
    workflowStats: workflowStats.slice(0, 8),
    mergedLast7Days: mergedRecent.length,
    automergeMerged,
    humanMerged,
    humanMergePct: mergedRecent.length ? Math.round((humanMerged / mergedRecent.length) * 100) : 0,
    fixAttemptRuns,
    conflictRepairRuns,
    daily,
    actionsMonth: aux?.monthlyActions ?? null,
    avgMergeHours:
      mergeDurations.length > 0
        ? Math.round((mergeDurations.reduce((a, b) => a + b, 0) / mergeDurations.length) * 10) / 10
        : 0,
    note: 'Workflow minutes are GitHub Actions run durations (Linux multiplier 1); monthly total is approximate from recent runs; LLM token/cost is not instrumented (billed separately by DeepSeek).',
  }

  const wipLimit = Number(concurrency.wip_limit ?? 5)
  const activeBuildIssues = new Set(
    activeBuildRuns
      .map((run) => {
        const match = /^Build\s+#(\d+)\b/i.exec(run.displayTitle ?? '')
        return match ? Number(match[1]) : null
      })
      .filter(Boolean),
  )
  const wipActive = new Set([...pipeline.running.map((item) => item.number), ...activeBuildIssues]).size
  const wipQueued = pipeline.approved.length
  const securityFindings = issues
    .filter((issue) => {
      const labels = labelsOf(issue)
      return labels.includes('security') || labels.includes('source:security-audit')
    })
    .map((issue) => ({
      number: issue.number,
      title: issue.title,
      url: issue.url,
      labels: labelsOf(issue),
      ageDays: Math.max(0, Math.floor((Date.now() - Date.parse(issue.createdAt)) / 86_400_000)),
      severity:
        (/\*\*Severity:\*\*\s*(high|med|low)/i.exec(String(issue.body ?? ''))?.[1] ?? 'med').toLowerCase(),
    }))
  const errorMonitorIssues = issues
    .filter((issue) => hasLabel(issue, 'source:error-monitor'))
    .map((issue) => ({
      number: issue.number,
      title: issue.title,
      url: issue.url,
      ageDays: Math.max(0, Math.floor((Date.now() - Date.parse(issue.createdAt)) / 86_400_000)),
    }))

  return {
    generatedAt: new Date().toISOString(),
    repo: REPO,
    repoUrl: `https://github.com/${REPO}`,
    phase: goals.phase,
    phases: goals.phases,
    goals: goals.goals,
    concurrency: {
      wipLimit,
      wipActive,
      wipQueued,
      freeSlots: Math.max(0, wipLimit - wipActive),
      activeBuildRuns: activeBuildRuns.length,
      duplicateBuilds,
      serializePaths: concurrency.serialize_paths ?? [],
    },
    counts: {
      agentsWorking: agentsWorking.length,
      infraActive: infraActive.length,
      openPrs: openPrs.length,
      needsAttention: needsAttention.length,
      backlog: backlog.length,
      sessions: pipeline.ideas.length + pipeline.spec_review.length,
    },
    agentsWorking,
    infraActive,
    backlog,
    pmPlan: { items: pmItems, counts: pmCounts, total: allPmItems.length },
    phase2DoD: goals.phase2DoD,
    goalsMeta: goals.goalsMeta,
    deploy: {
      liveUrl: LIVE_BASE_URL,
      production: aux?.health ?? null,
      mainSha: aux?.mainSha ?? null,
      releaseMatches: Boolean(
        aux?.health?.ok &&
          aux?.mainSha &&
          aux?.health?.release &&
          aux.health.release === aux.mainSha,
      ),
      lastDeploy: aux?.deploy ?? null,
      lastLiveSmoke: aux?.liveSmoke ?? null,
      d1: aux?.d1 ?? null,
    },
    security: {
      findings: securityFindings,
      errorMonitorIssues,
      lastSecurityAudit: aux?.securityAudit ?? null,
      lastErrorMonitor: aux?.errorMonitor ?? null,
      lastSecurityScan: aux?.securityScan ?? null,
    },
    metrics,
    needsAttention,
    pipeline,
    openPrs,
    latestBuild: latestBuild
      ? {
          id: latestBuild.databaseId,
          title: latestBuild.displayTitle,
          status: latestBuild.status,
          conclusion: latestBuild.conclusion,
          event: latestBuild.event,
          createdAt: latestBuild.createdAt,
          updatedAt: latestBuild.updatedAt,
          url: latestBuild.url,
          steps: pipelineSteps,
        }
      : null,
    activity,
    hint: `gh CLI as ${REPO}; open PR branches: ${openPrBranches.size} tracked`,
  }
}

let cache = { at: 0, data: null }
let inflight = null

async function getState(force) {
  const fresh = Date.now() - cache.at < CACHE_TTL_MS
  if (!force && fresh && cache.data) return cache.data
  if (inflight) return inflight
  inflight = fetchState(force)
    .then((data) => {
      cache = { at: Date.now(), data }
      return data
    })
    .finally(() => {
      inflight = null
    })
  return inflight
}

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
}

function sendJson(res, status, payload) {
  res.writeHead(status, { 'content-type': 'application/json; charset=utf-8' })
  res.end(JSON.stringify(payload))
}

function hasValidToken(provided, expected) {
  const a = Buffer.from(String(provided ?? ''))
  const b = Buffer.from(String(expected))
  return a.length === b.length && timingSafeEqual(a, b)
}

const SYNC_BEHIND_WARN = Math.max(1, Number(process.env.DASHBOARD_BEHIND_WARN || 10))

async function gitText(args, timeout = 15_000) {
  const { stdout } = await execFileP('git', args, { cwd: ROOT, timeout, maxBuffer: 1024 * 1024 })
  return stdout.trim()
}

export function classifySyncStatus(raw, threshold = SYNC_BEHIND_WARN) {
  const behind = Number(raw?.behind ?? 0)
  const ahead = Number(raw?.ahead ?? 0)
  return {
    ...raw,
    behind,
    ahead,
    threshold,
    warning: behind >= threshold,
    behindSome: behind > 0,
  }
}

export async function getLocalSyncStatus({ fetchRemote = true, threshold = SYNC_BEHIND_WARN } = {}) {
  const result = {
    branch: '',
    head: '',
    behind: null,
    ahead: null,
    dirtyCount: 0,
    threshold,
    warning: false,
    behindSome: false,
    fetched: false,
    fetchError: '',
    checkedAt: new Date().toISOString(),
  }
  try {
    result.branch = await gitText(['rev-parse', '--abbrev-ref', 'HEAD'], 5000)
    result.head = await gitText(['rev-parse', '--short', 'HEAD'], 5000)
    const dirty = await gitText(['status', '--porcelain'], 5000)
    result.dirtyCount = dirty ? dirty.split('\n').filter(Boolean).length : 0
  } catch (error) {
    result.fetchError = `local git unavailable: ${error?.message ?? error}`
    return classifySyncStatus(result, threshold)
  }
  if (fetchRemote) {
    try {
      await gitText(['fetch', '--quiet', 'origin', 'main'], 15_000)
      result.fetched = true
    } catch (error) {
      result.fetchError = String(error?.message ?? error).slice(0, 200)
    }
  }
  try {
    // left = commits unique to HEAD (ahead), right = unique to origin/main (behind)
    const counts = await gitText(['rev-list', '--left-right', '--count', 'HEAD...origin/main'], 5000)
    const [aheadRaw, behindRaw] = counts.split(/\s+/)
    result.ahead = Number(aheadRaw) || 0
    result.behind = Number(behindRaw) || 0
  } catch (error) {
    result.fetchError = `${result.fetchError ? `${result.fetchError}; ` : ''}${String(error?.message ?? error)}`.slice(0, 240)
  }
  return classifySyncStatus(result, threshold)
}

export function createDashboardServer({
  csrfToken,
  getState: loadState,
  getSyncStatus: loadSyncStatus,
} = {}) {
  const token = csrfToken ?? randomBytes(16).toString('hex')
  const readState = loadState ?? getState
  const readSync = loadSyncStatus ?? (() => getLocalSyncStatus())
  return createServer(async (req, res) => {
  const url = new URL(req.url ?? '/', `http://${HOST}`)
  try {
    const localPort = req.socket.localPort
    const allowedHosts = new Set([`127.0.0.1:${localPort}`, `localhost:${localPort}`])
    const host = String(req.headers.host ?? '').toLowerCase()
    if (!allowedHosts.has(host)) {
      sendJson(res, 403, { error: 'Invalid Host header' })
      return
    }
    if (req.headers.origin !== undefined) {
      const origin = String(req.headers.origin).toLowerCase()
      const allowedOrigins = new Set([`http://127.0.0.1:${localPort}`, `http://localhost:${localPort}`])
      if (!allowedOrigins.has(origin)) {
        sendJson(res, 403, { error: 'Cross-origin request rejected' })
        return
      }
    }
    if (url.pathname === '/api/state') {
      const data = await readState(url.searchParams.get('force') === '1')
      res.writeHead(200, {
        'content-type': 'application/json; charset=utf-8',
        'cache-control': 'no-store',
      })
      res.end(JSON.stringify({ ...data, csrfToken: token }))
      return
    }
    if (url.pathname === '/api/sync-status') {
      if (req.method !== 'GET') {
        sendJson(res, 405, { error: 'Method not allowed' })
        return
      }
      const data = await readSync()
      res.writeHead(200, {
        'content-type': 'application/json; charset=utf-8',
        'cache-control': 'no-store',
      })
      res.end(JSON.stringify(data))
      return
    }
    if (url.pathname === '/api/action') {
      if (req.method !== 'POST') {
        sendJson(res, 405, { error: 'Method not allowed' })
        return
      }
      const mediaType = String(req.headers['content-type'] ?? '').split(';')[0].trim().toLowerCase()
      if (mediaType !== 'application/json') {
        sendJson(res, 415, { error: 'Content-Type must be application/json' })
        return
      }
      if (!hasValidToken(req.headers['x-dashboard-token'], token)) {
        sendJson(res, 403, { error: 'Invalid or missing CSRF token' })
        return
      }
      let payload
      try {
        payload = JSON.parse(await readBody(req))
      } catch {
        sendJson(res, 400, { error: 'Invalid JSON body' })
        return
      }
      const action = String(payload?.action ?? '')
      const backlogActions = new Set(['approve', 'need', 'regenerate', 'decline'])
      const workflowActions = {
        run_scheduler: { workflow: 'scheduler.yml', args: () => [] },
        run_live_smoke: { workflow: 'live-smoke.yml', args: () => [] },
        run_security_audit: { workflow: 'security-audit.yml', args: () => [] },
        run_error_monitor: { workflow: 'error-monitor.yml', args: () => [] },
        run_conflict_repair: { workflow: 'conflict-repair.yml', args: () => [] },
        retry_fix: {
          workflow: 'fix.yml',
          args: (pr) => ['-f', `pr_number=${pr}`, '-f', 'force=true'],
          needsPr: true,
        },
        rerun_review: {
          workflow: 'review.yml',
          args: (pr) => ['-f', `pr_number=${pr}`],
          needsPr: true,
        },
        rerun_alignment: {
          workflow: 'alignment.yml',
          args: (pr) => ['-f', `pr_number=${pr}`],
          needsPr: true,
        },
        repair_conflict_pr: {
          workflow: 'conflict-repair.yml',
          args: (pr) => ['-f', `pr_number=${pr}`],
          needsPr: true,
        },
      }

      if (action === 'approve_all_specs') {
        const ready = await ghJson(
          'issue',
          'list',
          '--state',
          'open',
          '--label',
          'spec:ready-for-review',
          '--limit',
          '100',
          '--json',
          'number,title,labels',
        )
        const pending = (Array.isArray(ready) ? ready : [])
          .filter((issue) => !labelsOf(issue).includes('spec:approved'))
          .map((issue) => Number(issue.number))
          .filter((number) => Number.isInteger(number) && number > 0)
        if (!pending.length) {
          res.writeHead(409, { 'content-type': 'application/json; charset=utf-8' })
          res.end(JSON.stringify({ error: 'No specs are waiting for approval' }))
          return
        }
        const approved = []
        for (const issueNumber of pending) {
          await gh('issue', 'edit', String(issueNumber), '--add-label', 'spec:approved')
          approved.push(issueNumber)
        }
        cache = { at: 0, data: null }
        auxCache = { at: 0, data: null }
        res.writeHead(200, { 'content-type': 'application/json; charset=utf-8' })
        res.end(
          JSON.stringify({
            ok: true,
            action,
            count: approved.length,
            issues: approved,
            message: `Approved ${approved.length} spec${approved.length === 1 ? '' : 's'} — Scheduler will build them (${approved.map((number) => `#${number}`).join(', ')})`,
          }),
        )
        return
      }

      if (backlogActions.has(action)) {
        const issueNumber = Number(payload?.issue)
        if (!Number.isInteger(issueNumber) || issueNumber <= 0) {
          sendJson(res, 400, {
            error: 'Expected {issue: <positive int>, action: one of approve|need|regenerate|decline}',
          })
          return
        }
        const issueInfo = await ghJson('issue', 'view', String(issueNumber), '--json', 'state')
        if (issueInfo?.state !== 'OPEN') {
          sendJson(res, 409, { error: `Issue #${issueNumber} is not open` })
          return
        }
        if (action === 'approve') {
          await gh('issue', 'edit', String(issueNumber), '--add-label', 'spec:approved')
        } else if (action === 'need' || action === 'regenerate') {
          await gh('issue', 'edit', String(issueNumber), '--add-label', 'groom')
        } else if (action === 'decline') {
          await gh('issue', 'edit', String(issueNumber), '--add-label', 'idea:declined')
          await gh('issue', 'comment', String(issueNumber), '--body', 'Not now — declined via Agent Ops.')
          await gh('issue', 'close', String(issueNumber), '--reason', 'not planned')
        }
        cache = { at: 0, data: null }
        sendJson(res, 200, { ok: true, action, issue: issueNumber, message: `Issue #${issueNumber}: ${action}` })
        return
      }

      const workflowCfg = workflowActions[action]
      if (!workflowCfg) {
        sendJson(res, 400, {
          error: `Unknown action '${action}'. Use approve_all_specs, a per-issue backlog action, or one of: ${Object.keys(workflowActions).join(', ')}`,
        })
        return
      }
      let prNumber = null
      if (workflowCfg.needsPr) {
        prNumber = Number(payload?.pr)
        if (!Number.isInteger(prNumber) || prNumber <= 0) {
          sendJson(res, 400, { error: 'Expected {pr: <positive int>, action}' })
          return
        }
        const prInfo = await ghJson('pr', 'view', String(prNumber), '--json', 'state')
        if (prInfo?.state !== 'OPEN') {
          sendJson(res, 409, { error: `PR #${prNumber} is not open` })
          return
        }
      }
      await gh('workflow', 'run', workflowCfg.workflow, ...workflowCfg.args(prNumber))
      cache = { at: 0, data: null }
      auxCache = { at: 0, data: null }
      sendJson(res, 200, {
        ok: true,
        action,
        pr: prNumber,
        message: `Triggered ${workflowCfg.workflow}${prNumber ? ` for PR #${prNumber}` : ''}`,
      })
      return
    }
    if (req.method !== 'GET') {
      res.writeHead(405, { 'content-type': 'text/plain' })
      res.end('Method not allowed')
      return
    }
    const staticMap = { '/': 'index.html', '/app.js': 'app.js', '/styles.css': 'styles.css' }
    const relative = staticMap[url.pathname]
    if (!relative) {
      res.writeHead(404, { 'content-type': 'text/plain' })
      res.end('Not found')
      return
    }
    const body = await readFile(path.join(__dirname, relative))
    res.writeHead(200, {
      'content-type': MIME[path.extname(relative)] ?? 'application/octet-stream',
      'cache-control': 'no-store',
    })
    res.end(body)
  } catch (error) {
    console.error('Dashboard request failed:', error)
    if (res.headersSent) {
      res.end()
      return
    }
    sendJson(res, 500, { error: 'Internal dashboard error' })
  }
  })
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const server = createDashboardServer()
  server.listen(PORT, HOST, () => {
    console.log(`Agent Ops dashboard → http://${HOST}:${PORT}  (repo: ${REPO}, Ctrl-C to stop)`)
  })
}
