#!/usr/bin/env node
// Homebar local agent operations dashboard.
//
// A zero-dependency local server (binds 127.0.0.1 only) that aggregates live GitHub state via
// the `gh` CLI (your existing login) plus local repo config (docs/kb/concurrency.json,
// docs/kb/graph.json, docs/GOALS.md) and serves a small SPA. Read-only: it never mutates GitHub.
//
// Usage:
//   node tools/dashboard/server.mjs            # http://127.0.0.1:4310
//   DASHBOARD_PORT=5000 DASHBOARD_REPO=owner/repo node tools/dashboard/server.mjs
//   make dashboard
import { execFile } from 'node:child_process'
import { readFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

const execFileP = promisify(execFile)
const __dirname = path.dirname(fileURLToPath(import.meta.url))
const ROOT = path.resolve(__dirname, '..', '..')
const PORT = Number(process.env.DASHBOARD_PORT || 4310)
const HOST = '127.0.0.1'
const REPO = process.env.DASHBOARD_REPO || 'sooflee/homebar'
const CACHE_TTL_MS = 4000

const ACTIVE_STATUSES = new Set(['queued', 'in_progress', 'waiting', 'requested', 'pending'])
const WORKFLOW_AGENTS = {
  'Groom spec': 'Spec groomer',
  'Goal alignment': 'Alignment reviewer',
  Review: 'Fresh reviewer',
  'Conflict repair': 'Conflict repairer',
  'Error monitor': 'Error monitor',
  'Security audit': 'Security auditor',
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
    if (!prev || rank[state] > rank[prev]) byName.set(name, state)
  }
  const items = [...byName.entries()].map(([name, state]) => ({ name, state }))
  return {
    total: items.length,
    passed: items.filter((item) => item.state === 'passed').length,
    failed: items.filter((item) => item.state === 'failed').length,
    pending: items.filter((item) => item.state === 'pending').length,
    skipped: items.filter((item) => item.state === 'skipped').length,
  }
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
  const phaseMatch = /\*\*(Phase[^*]+)\*\*/.exec(goalsText)
  return {
    goals,
    phase: phaseMatch ? phaseMatch[1].trim() : '',
    dependencies,
    phase2DoD: parsePhase2DoD(goalsText),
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

async function fetchState() {
  const [issuesRaw, prsRaw, runsRaw, mergedPrsRaw, closedIssuesRaw, concurrency, goals] = await Promise.all([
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
      'number,title,createdAt,mergedAt,headRefName',
    ),
    ghJson('issue', 'list', '--state', 'closed', '--limit', '100', '--json', 'number'),
    readFile(path.join(ROOT, 'docs/kb/concurrency.json'), 'utf8').then(JSON.parse),
    fetchGoals(),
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
    return {
      id: run.databaseId,
      workflow: run.workflowName,
      agent: buildAgentForStep(detail?.currentStep, run.workflowName),
      title: run.displayTitle,
      issueNumber: branchIssue ? Number(branchIssue[1]) : null,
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

  const openPrs = prs.map((pr) => {
    const labels = labelsOf(pr)
    const issueMatch = /^agent\/issue-(\d+)$/.exec(pr.headRefName ?? '')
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
      review: labels.includes('agent:reviewed')
        ? 'clean'
        : labels.includes('needs-revision')
          ? 'needs_revision'
          : 'pending',
      alignment: labels.includes('goal:aligned')
        ? 'aligned'
        : labels.includes('needs-goal-confirmation')
          ? 'needs_confirmation'
          : 'pending',
      risk: labels.find((label) => label.startsWith('risk:'))?.slice(5) ?? null,
      lane: labels.find((label) => label.startsWith('lane:'))?.slice(5) ?? null,
      mergeable: pr.mergeable ?? null,
      mergeStateStatus: pr.mergeStateStatus ?? null,
      reviewDecision: pr.reviewDecision ?? null,
      checks: summarizeChecks(pr.statusCheckRollup),
      createdAt: pr.createdAt,
      updatedAt: pr.updatedAt,
    }
  })
  for (const item of pipeline.in_pr) {
    const pr = openPrs.find((entry) => entry.number === item.prNumber)
    if (!pr) continue
    item.prReview = pr.review
    item.prAlignment = pr.alignment
    item.prMergeable = pr.mergeable
    item.prRisk = pr.risk
  }

  // "Needs you": human-blocked PRs + issues.
  const needsAttention = []
  for (const pr of prs) {
    const labels = labelsOf(pr)
    const hasBlocker =
      labels.includes('needs-goal-confirmation') ||
      labels.includes('needs-revision') ||
      labels.includes('agent:needs-human')
    const conflict = pr.mergeable === 'CONFLICTING' || pr.mergeStateStatus === 'DIRTY'
    if (!hasBlocker && !conflict) continue
    let info
    if (hasBlocker) {
      info = await fetchPRAttention(pr)
      if (conflict) {
        info.reason = `${info.reason} · conflicts with main`
        info.detail = `${info.detail} The branch also conflicts with main — rebase it or re-run the build.`
      }
    } else {
      info = {
        reason: 'Branch has conflicts with main',
        question: '',
        detail:
          'Rebase the branch on latest main (or re-run the build) so checks and the Merge gate can run.',
      }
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
    })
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
      })
    }
  }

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
          action = 'rebase the branch on main (or re-run the build), then re-check'
          order = 1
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
        } else if (labels.includes('blocked:conflict')) {
          status = 'blocked: conflict'
          action = 'waiting on overlapping PRs/builds to finish'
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
      return { number, title: issue.title, url: issue.url, status, action, order }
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
  const metrics = {
    windowDays: 7,
    completedRuns: totalRuns,
    successRatePct: totalRuns ? Math.round((totalOk / totalRuns) * 100) : 100,
    totalMinutes,
    workflowStats: workflowStats.slice(0, 8),
    mergedLast7Days: mergedRecent.length,
    avgMergeHours:
      mergeDurations.length > 0
        ? Math.round((mergeDurations.reduce((a, b) => a + b, 0) / mergeDurations.length) * 10) / 10
        : 0,
    note: 'Workflow minutes are GitHub Actions run durations (Linux multiplier 1); LLM token cost is billed by DeepSeek separately.',
  }

  const wipLimit = Number(concurrency.wip_limit ?? 3)
  const wipActive = pipeline.running.length
  const wipQueued = pipeline.approved.length

  return {
    generatedAt: new Date().toISOString(),
    repo: REPO,
    repoUrl: `https://github.com/${REPO}`,
    phase: goals.phase,
    goals: goals.goals,
    concurrency: {
      wipLimit,
      wipActive,
      wipQueued,
      freeSlots: Math.max(0, wipLimit - wipActive),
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
  inflight = fetchState()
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

const server = createServer(async (req, res) => {
  const url = new URL(req.url ?? '/', `http://${HOST}`)
  try {
    if (url.pathname === '/api/state') {
      const data = await getState(url.searchParams.get('force') === '1')
      res.writeHead(200, {
        'content-type': 'application/json; charset=utf-8',
        'cache-control': 'no-store',
      })
      res.end(JSON.stringify(data))
      return
    }
    if (url.pathname === '/api/action') {
      if (req.method !== 'POST') {
        res.writeHead(405, { 'content-type': 'application/json; charset=utf-8' })
        res.end(JSON.stringify({ error: 'Method not allowed' }))
        return
      }
      let payload
      try {
        payload = JSON.parse(await readBody(req))
      } catch {
        res.writeHead(400, { 'content-type': 'application/json; charset=utf-8' })
        res.end(JSON.stringify({ error: 'Invalid JSON body' }))
        return
      }
      const issueNumber = Number(payload?.issue)
      const action = String(payload?.action ?? '')
      const validActions = new Set(['approve', 'need', 'regenerate', 'decline'])
      if (!Number.isInteger(issueNumber) || issueNumber <= 0 || !validActions.has(action)) {
        res.writeHead(400, { 'content-type': 'application/json; charset=utf-8' })
        res.end(JSON.stringify({ error: 'Expected {issue: <positive int>, action: one of approve|need|regenerate|decline}' }))
        return
      }
      const issueInfo = await ghJson('issue', 'view', String(issueNumber), '--json', 'state')
      if (issueInfo?.state !== 'OPEN') {
        res.writeHead(409, { 'content-type': 'application/json; charset=utf-8' })
        res.end(JSON.stringify({ error: `Issue #${issueNumber} is not open` }))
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
      res.writeHead(200, { 'content-type': 'application/json; charset=utf-8' })
      res.end(JSON.stringify({ ok: true, action, issue: issueNumber }))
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
    res.writeHead(500, { 'content-type': 'application/json; charset=utf-8' })
    res.end(JSON.stringify({ error: String(error?.message ?? error) }))
  }
})

server.listen(PORT, HOST, () => {
  console.log(`Agent Ops dashboard → http://${HOST}:${PORT}  (repo: ${REPO}, Ctrl-C to stop)`)
})
