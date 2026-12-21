// Agent Ops local dashboard frontend (vanilla JS, no build step).
const REFRESH_MS = 10_000
const app = document.getElementById('app')

let state = null
let lastError = null
let actionError = null
let actionBusy = null
let loading = false
let timer = null

const esc = (value) =>
  String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;')

function timeAgo(iso) {
  if (!iso) return ''
  const diff = Date.now() - Date.parse(iso)
  const abs = Math.abs(diff)
  const mins = Math.floor(abs / 60_000)
  if (mins < 1) return 'just now'
  if (mins < 60) return `${mins}m ${diff >= 0 ? 'ago' : 'from now'}`
  const hours = Math.floor(mins / 60)
  if (hours < 24) return `${hours}h ${diff >= 0 ? 'ago' : 'from now'}`
  return `${Math.floor(hours / 24)}d ago`
}

function elapsed(iso) {
  const secs = Math.max(0, Math.floor((Date.now() - Date.parse(iso)) / 1000))
  const m = Math.floor(secs / 60)
  const s = secs % 60
  return m > 0 ? `${m}m ${String(s).padStart(2, '0')}s` : `${s}s`
}

function shortTitle(title) {
  return String(title ?? '').replace(/^\[(idea|feature|bug|docs|test|refactor|deps)\]\s*/i, '')
}

function sourceFromLabels(labels) {
  if (labels.includes('source:scout')) return 'scout'
  if (labels.includes('source:ux-sim')) return 'ux-sim'
  if (labels.includes('source:goal-gap')) return 'goal-gap'
  if (labels.includes('source:security')) return 'security'
  if (labels.includes('source:security-audit')) return 'security'
  if (labels.includes('source:error-monitor')) return 'error-monitor'
  return 'human'
}

const SOURCE_LABELS = {
  scout: '✦ Idea Scout',
  'ux-sim': '👤 UX simulation',
  'goal-gap': '🎯 Goal gap',
  security: '🛡 Security',
  'error-monitor': '⚠ Error monitor',
  human: 'Idea',
}

function sourceChip(source) {
  if (source === 'scout') return '<span class="chip purple">scout</span>'
  if (source === 'ux-sim') return '<span class="chip blue">ux sim</span>'
  if (source === 'goal-gap') return '<span class="chip amber">goal gap</span>'
  if (source === 'security') return '<span class="chip red">security</span>'
  if (source === 'error-monitor') return '<span class="chip red">error monitor</span>'
  return ''
}

function laneChip(lane) {
  if (!lane) return ''
  const tone = { feature: 'blue', bug: 'red', test: 'purple', docs: 'amber', refactor: 'purple', deps: 'blue' }[lane] ?? ''
  return `<span class="chip ${tone} lane">${esc(lane)}</span>`
}

function labelChip(label) {
  if (label === 'priority:p0') return '<span class="chip red">P0</span>'
  if (label === 'priority:p1') return '<span class="chip amber">P1</span>'
  if (label.startsWith('risk:')) {
    const risk = label.slice(5)
    const tone = risk === 'low' ? 'green' : risk === 'high' ? 'red' : 'amber'
    return `<span class="chip ${tone}">risk ${esc(risk)}</span>`
  }
  if (label.startsWith('lane:')) return laneChip(label.slice(5))
  return `<span class="chip">${esc(label)}</span>`
}

function statCard({ label, value, unit, foot, attention = false, meter = '' }) {
  return `
    <div class="stat ${attention ? 'attention' : ''}">
      <div class="label">${esc(label)}</div>
      <div class="value">${esc(value)}${unit ? ` <small>${esc(unit)}</small>` : ''}</div>
      ${meter}
      ${foot ? `<div class="foot">${foot}</div>` : ''}
    </div>`
}

function renderAgents(s) {
  const agents = s.agentsWorking
  const infra = s.infraActive ?? []
  const body = agents.length
    ? agents
        .map((a) => {
          const pct = a.stepsTotal ? Math.round((a.stepsCompleted / a.stepsTotal) * 100) : 0
          return `
          <div class="agent">
            <span class="spinner" aria-hidden="true"></span>
            <div class="main">
              <div class="who">${esc(a.agent)} <span class="wf" style="font-weight:500;color:var(--ink-faint)">· ${esc(a.workflow)}</span></div>
              <div class="title"><a href="${esc(a.url)}" target="_blank" rel="noreferrer">${esc(shortTitle(a.title))}</a></div>
              <div class="step">
                ${a.currentStep ? `<code>${esc(a.currentStep)}</code>` : '<span>starting up…</span>'}
                <span>${a.stepsCompleted}/${a.stepsTotal} steps</span>
                <span>${elapsed(a.createdAt)}</span>
                ${a.branch && a.branch !== 'main' ? `<span>${esc(a.branch)}</span>` : ''}
              </div>
              <div class="bar"><i style="width:${pct}%"></i></div>
            </div>
          </div>`
        })
        .join('')
    : '<div class="empty">No agents are running right now. Approve a spec (<code>spec:approved</code>) and the Scheduler will dispatch it.</div>'
  const infraNote = infra.length
    ? `<div class="empty" style="margin-top:${agents.length ? '10px' : '2px'};padding-top:${agents.length ? '9px' : '0'};border-top:${agents.length ? '1px dashed var(--line)' : 'none'}">
        Infrastructure running: ${infra
          .map(
            (r) =>
              `<a href="${esc(r.url)}" target="_blank" rel="noreferrer"><b>${esc(r.agent)}</b>${r.currentStep ? ` — ${esc(r.currentStep)}` : ''}</a>`,
          )
          .join(' · ')}
      </div>`
    : ''
  return `
    <section class="card">
      <header><h2>Agents working now</h2><span class="count">${agents.length}</span><span class="hint">${infra.length ? `+${infra.length} infra run${infra.length === 1 ? '' : 's'}` : 'live workflow runs'}</span></header>
      ${body}
      ${infraNote}
    </section>`
}

function miniIssue(item) {
  const source = sourceFromLabels(item.labels ?? [])
  const prChip = item.prNumber
    ? `<span class="chip ${item.prMergeable === 'CONFLICTING' ? 'red' : item.prReview === 'clean' && item.prAlignment === 'aligned' ? 'green' : 'blue'}" title="${item.prMergeable === 'CONFLICTING' ? 'PR has merge conflicts' : 'Linked pull request'}">PR #${item.prNumber}</span>`
    : ''
  const chips = [
    item.priority ? `<span class="chip ${item.priority === 'p0' ? 'red' : 'amber'}">${esc(item.priority.toUpperCase())}</span>` : '',
    laneChip(item.lane),
    source !== 'human' ? sourceChip(source) : '',
    prChip,
    item.blocked ? '<span class="chip red" title="Waiting on overlapping PRs/builds">conflict</span>' : '',
    item.labels.includes('agent:grooming') ? '<span class="chip purple">grooming…</span>' : '',
    item.labels.includes('needs-spec') ? '<span class="chip amber">waiting for groom</span>' : '',
    item.queue === 'queued' ? '<span class="chip blue">queued</span>' : '',
    item.labels.includes('agent:running') ? '<span class="chip amber">building…</span>' : '',
  ]
    .filter(Boolean)
    .join('')
  return `
    <a class="mini" href="${esc(item.url)}" target="_blank" rel="noreferrer">
      <div class="t">${esc(shortTitle(item.title))}</div>
      <div class="m"><span class="num">#${item.number}</span>${chips || `<span>${item.ageDays}d old</span>`}</div>
    </a>`
}

function boardColumn(title, items) {
  return `
    <div class="col-box">
      <h3><span>${esc(title)}</span><b>${items.length}</b></h3>
      ${items.length ? items.map(miniIssue).join('') : '<div class="col-empty">empty</div>'}
    </div>`
}

function renderPipeline(s) {
  const p = s.pipeline
  const specsCount = p.spec_review.length + p.approved.length + p.running.length
  return `
    <section class="card pipeline-card" id="pipeline">
      <header><h2>Work pipeline</h2><span class="count">${specsCount + p.in_pr.length + p.ideas.length}</span><span class="hint">ideas → spec → build → PR</span></header>
      <div class="board">
        ${boardColumn('Ideas & triage', p.ideas)}
        ${boardColumn('Spec review', p.spec_review)}
        ${boardColumn('Approved / queue', p.approved)}
        ${boardColumn('Building / queued', p.running)}
        ${boardColumn('In PR / review', p.in_pr)}
      </div>
    </section>`
}

function gateChip(kind, value) {
  if (kind === 'review') {
    if (value === 'clean') return '<span class="chip green">✓ review clean</span>'
    if (value === 'needs_revision') return '<span class="chip red">needs revision</span>'
    return '<span class="chip">review pending</span>'
  }
  if (kind === 'alignment') {
    if (value === 'aligned') return '<span class="chip green">✓ on goal</span>'
    if (value === 'needs_confirmation') return '<span class="chip amber">goal question</span>'
    return '<span class="chip">alignment pending</span>'
  }
  return ''
}

function renderPRs(s) {
  const prs = s.openPrs
  const body = prs.length
    ? prs
        .map((pr) => {
          const conflict = pr.mergeable === 'CONFLICTING' || pr.mergeStateStatus === 'DIRTY'
          const checks = pr.checks ?? { total: 0, passed: 0, failed: 0, pending: 0 }
          const checksChip = checks.total
            ? `<span class="chip ${checks.failed ? 'red' : checks.pending ? 'amber' : 'green'}" title="GitHub checks (${checks.passed} passed, ${checks.failed} failed, ${checks.pending} pending)">${checks.failed ? `${checks.failed} failing` : checks.pending ? `${checks.pending} pending` : 'checks green'} · ${checks.passed}/${checks.total}</span>`
            : ''
          const readyChip =
            pr.review === 'clean' && pr.alignment === 'aligned' && !conflict
              ? pr.risk === 'low'
                ? '<span class="chip green">auto-merge ready</span>'
                : '<span class="chip amber">needs your merge</span>'
              : ''
          return `
        <div class="pr ${conflict ? 'conflict' : ''}">
          <div>
            <div class="t"><span class="num">#${pr.number}</span><a href="${esc(pr.url)}" target="_blank" rel="noreferrer">${esc(pr.title)}</a></div>
            <div class="sub">
              <span>${esc(pr.branch)}${pr.linkedIssue ? ` · issue #${pr.linkedIssue}` : ''}</span>
              <span>opened ${timeAgo(pr.createdAt)}</span>
              ${pr.risk ? labelChip(`risk:${pr.risk}`) : ''}
              ${laneChip(pr.lane)}
            </div>
            <div class="gates">
              ${conflict ? `<span class="chip ${pr.labels.includes('agent:needs-human') ? 'red' : 'amber'}">${pr.labels.includes('agent:needs-human') ? '⚠ conflicts — repair needs human' : '⚠ conflicts with main — agent repair pending'}</span>` : ''}
              ${gateChip('review', pr.review)}
              ${gateChip('alignment', pr.alignment)}
              ${checksChip}
              ${readyChip}
              ${pr.labels.includes('automerge') ? '<span class="chip green">automerge</span>' : ''}
            </div>
          </div>
          <div class="side">
            <span class="diffstat"><span style="color:var(--green)">+${pr.additions}</span> <span style="color:var(--red)">−${pr.deletions}</span></span>
            <span class="chip">${pr.draft ? 'draft' : 'open'}</span>
          </div>
        </div>`
        })
        .join('')
    : '<div class="empty">No open pull requests.</div>'
  return `
    <section class="card" id="pull-requests">
      <header><h2>Open pull requests</h2><span class="count">${prs.length}</span><span class="hint">gates: review · goals · CI · merge</span></header>
      ${body}
    </section>`
}

function renderPM(s) {
  const items = s.pmPlan?.items ?? []
  const c = s.pmPlan?.counts ?? {}
  const summary = [
    c.needsYou ? `<span class="chip red">${c.needsYou} need you</span>` : '',
    c.building ? `<span class="chip amber">${c.building} building</span>` : '',
    c.ready ? `<span class="chip green">${c.ready} ready</span>` : '',
    c.blockedConflict ? `<span class="chip red">${c.blockedConflict} conflict-blocked</span>` : '',
    c.blockedDependency ? `<span class="chip amber">${c.blockedDependency} dep-blocked</span>` : '',
    c.specReview ? `<span class="chip blue">${c.specReview} spec review</span>` : '',
    c.ideas ? `<span class="chip">${c.ideas} ideas</span>` : '',
  ]
    .filter(Boolean)
    .join('')
  const rows = items.length
    ? items
        .map(
          (item) => `
        <div class="pm-row">
          <span class="pm-num">#${item.number}</span>
          <div class="pm-body">
            <div class="pm-title"><a href="${esc(item.url)}" target="_blank" rel="noreferrer">${esc(shortTitle(item.title))}</a></div>
            <div class="pm-action">${esc(item.status)} · ${esc(item.action)}</div>
          </div>
        </div>`,
        )
        .join('')
    : '<div class="empty">No open issues.</div>'
  return `
    <section class="card" id="pm-plan">
      <header><h2>PM plan — what's next</h2><span class="count">${s.pmPlan?.total ?? items.length}</span><span class="hint">ordered by approvals · deps · conflicts</span></header>
      ${summary ? `<div class="pm-summary">${summary}</div>` : ''}
      ${rows}
    </section>`
}

function renderMetrics(s) {
  const m = s.metrics
  if (!m) return ''
  const rows = (m.workflowStats ?? [])
    .map(
      (stat) => `
      <div class="metric-row">
        <div class="metric-line"><span class="metric-name">${esc(stat.workflow)}</span><span class="metric-meta">${stat.runs} runs · ${stat.minutes}m · ${stat.successRatePct}% ok</span></div>
        <div class="metric-bar"><i style="width:${Math.min(100, Math.round((stat.minutes / Math.max(1, m.totalMinutes)) * 100))}%"></i></div>
      </div>`,
    )
    .join('')
  return `
    <section class="card" id="metrics">
      <header><h2>Throughput &amp; run time</h2><span class="hint">last ${m.windowDays} days</span></header>
      <div class="metric-summary">
        <span><b>${m.completedRuns}</b> runs</span>
        <span><b>${m.successRatePct}%</b> success</span>
        <span><b>${m.totalMinutes}m</b> Actions time</span>
        <span><b>${m.mergedLast7Days}</b> merged PRs</span>
        <span><b>${m.avgMergeHours}h</b> avg PR→merge</span>
      </div>
      ${rows}
      <div class="gmeta" style="margin-top:8px;color:var(--ink-faint);font-size:11.5px">${esc(m.note)}</div>
    </section>`
}

function renderBacklog(s) {
  const items = s.backlog ?? []
  const sourceLabel = SOURCE_LABELS
  const body = items.length
    ? items
        .map((item) => {
          const busy = actionBusy === item.number
          const buttons = []
          if (item.actions.includes('approve')) {
            buttons.push(
              `<button class="btn primary small decision-btn" data-action="approve" data-issue="${item.number}" ${busy ? 'disabled' : ''}>✓ Approve spec &amp; build</button>`,
            )
          }
          if (item.actions.includes('need')) {
            buttons.push(
              `<button class="btn primary small decision-btn" data-action="need" data-issue="${item.number}" ${busy ? 'disabled' : ''}>✓ Yes — draft spec</button>`,
            )
          }
          if (item.actions.includes('regenerate')) {
            buttons.push(
              `<button class="btn small decision-btn" data-action="regenerate" data-issue="${item.number}" ${busy ? 'disabled' : ''}>↻ Regenerate</button>`,
            )
          }
          buttons.push(
            `<button class="btn small danger decision-btn" data-action="decline" data-issue="${item.number}" ${busy ? 'disabled' : ''}>✕ Not now</button>`,
          )
          return `
        <div class="backlog-item ${item.stage}">
          <div class="bl-top">
            <span class="bl-stage">${item.stage === 'spec_review' ? 'spec ready' : 'new idea'}</span>
            <span class="bl-source">${esc(sourceLabel[item.source] ?? 'Idea')}</span>
            <span class="bl-age">${item.ageDays === 0 ? 'today' : `${item.ageDays}d old`}</span>
          </div>
          <div class="bl-title"><span class="num">#${item.number}</span><a href="${esc(item.url)}" target="_blank" rel="noreferrer">${esc(shortTitle(item.title))}</a></div>
          ${item.problem ? `<p class="bl-problem">${esc(item.problem)}</p>` : ''}
          <div class="bl-meta">
            ${laneChip(item.lane)}
            ${(item.goalIds ?? []).map((g) => `<span class="chip">${esc(g)}</span>`).join('')}
          </div>
          <div class="bl-question">${esc(item.question)}</div>
          <div class="bl-actions">${buttons.join('')}</div>
        </div>`
        })
        .join('')
    : `<div class="empty">No backlog items waiting for your call. Idea Scout runs daily 13:00 UTC, UX simulation daily 15:00 UTC, and new ideas are auto-groomed into specs here. <a href="${esc(s.repoUrl)}/issues" target="_blank" rel="noreferrer">Browse issues on GitHub →</a></div>`
  return `
    <section class="card" id="backlog">
      <header><h2>Backlog — do we need it?</h2><span class="count">${items.length}</span><span class="hint">your yes / no decides</span></header>
      ${actionError ? `<div class="error-banner"><b>Action failed:</b> ${esc(actionError)}</div>` : ''}
      ${body}
    </section>`
}

function renderNeeds(s) {
  const items = s.needsAttention
  const body = items.length
    ? items
        .map(
          (item) => `
        <div class="need ${/conflict/i.test(item.reason) ? 'conflict' : ''}">
          <div class="top">⚠ ${esc(item.reason)}</div>
          <div class="t"><a href="${esc(item.url)}" target="_blank" rel="noreferrer">${item.type === 'pr' ? `PR #${item.number}` : `Issue #${item.number}`} — ${esc(shortTitle(item.title))}</a></div>
          ${item.question ? `<p class="q">${esc(item.question)}</p>` : ''}
          <div class="d">${esc(item.detail)}</div>
        </div>`,
        )
        .join('')
    : '<div class="empty">Nothing needs you right now — humans spot-check clean PRs before merge.</div>'
  return `
    <section class="card" id="needs-you">
      <header><h2>Needs you</h2><span class="count">${items.length}</span><span class="hint">human decisions</span></header>
      ${body}
    </section>`
}

function stepState(step) {
  if (step.status === 'completed' && step.conclusion === 'success') return 'ok'
  if (step.status === 'completed' && step.conclusion === 'skipped') return 'skip'
  if (step.status === 'completed') return 'fail'
  if (step.status === 'in_progress' || step.status === 'queued') return 'run'
  return ''
}

function renderLatestBuild(s) {
  const b = s.latestBuild
  if (!b) {
    return `<section class="card"><header><h2>Latest build pipeline</h2></header><div class="empty">No build runs yet.</div></section>`
  }
  const sym = { ok: '✓', fail: '✗', run: '•', skip: '–' }
  const steps = b.steps.length
    ? b.steps
        .map((step) => {
          const st = stepState(step)
          return `<li class="${st}"><span class="state">${sym[st] ?? '·'}</span><span class="name">${esc(step.name)}</span><span class="when">${step.conclusion && st !== 'run' ? esc(step.conclusion) : esc(step.status)}</span></li>`
        })
        .join('')
    : '<li><span class="state">·</span><span class="name">Run is starting — step details will appear shortly…</span></li>'
  const okCount = b.steps.filter((st) => stepState(st) === 'ok').length
  const running = b.steps.find((st) => st.status === 'in_progress')
  return `
    <section class="card">
      <header><h2>Latest build pipeline</h2><span class="count">${okCount}/${b.steps.length} ✓</span><span class="hint">${timeAgo(b.updatedAt)}</span></header>
      <div class="run-meta">
        <span class="chip ${b.conclusion === 'success' ? 'green' : b.conclusion ? 'red' : 'amber'}">${b.status === 'completed' ? esc(b.conclusion) : esc(b.status)}</span>
        <a href="${esc(b.url)}" target="_blank" rel="noreferrer"><b>${esc(shortTitle(b.title))}</b></a>
        <span>${esc(b.event)}</span>
        ${running ? `<span class="chip amber">now: ${esc(running.name)}</span>` : ''}
      </div>
      <ul class="steps">${steps}</ul>
    </section>`
}

function renderActivity(s) {
  const sym = { success: '✓', failure: '✗', cancelled: '×', timed_out: '!' }
  const body = s.activity.length
    ? s.activity
        .map((item) => {
          const st =
            item.status !== 'completed' ? 'run' : item.conclusion === 'success' ? 'ok' : 'fail'
          const icon = st === 'run' ? '•' : (sym[item.conclusion] ?? '·')
          return `
          <div class="act ${st}">
            <span class="ico">${icon}</span>
            <div class="body">
              <div class="wf">${esc(item.workflow)} · ${esc(item.event)}</div>
              <div class="title"><a href="${esc(item.url)}" target="_blank" rel="noreferrer">${esc(shortTitle(item.title))}</a></div>
            </div>
            <span class="time">${timeAgo(item.updatedAt)}</span>
          </div>`
        })
        .join('')
    : '<div class="empty">No recent runs yet.</div>'
  return `
    <section class="card">
      <header><h2>Recent activity</h2><span class="hint">workflows (skipped hidden)</span></header>
      ${body}
    </section>`
}

function goalMeta(goal) {
  const c = goal.capabilities ?? { total: 0, done: 0, active: 0, backlog: 0 }
  if (!c.total) return 'cross-cutting invariant — enforced across features'
  const parts = [`${c.done}/${c.total} capabilities shipped`]
  if (c.active) parts.push(`${c.active} active`)
  if (c.backlog) parts.push(`${c.backlog} backlog`)
  if (c.total - c.done - c.active - c.backlog > 0) {
    parts.push(`${c.total - c.done - c.active - c.backlog} later`)
  }
  return parts.join(' · ')
}

function goalTone(status) {
  if (status === 'done' || status === 'current') return 'green'
  if (status === 'ongoing') return 'blue'
  return 'amber'
}

function renderGoals(s) {
  const rows = s.goals
    .map(
      (goal) => `
      <div class="goal">
        <span class="gid">${esc(goal.id)}</span>
        <div>
          <div class="gname">${esc(goal.name)}</div>
          <div class="gmeta">${esc(goalMeta(goal))}</div>
        </div>
        <span class="gstatus chip ${goalTone(goal.status)}">${esc(String(goal.status).replace('_', ' '))}</span>
      </div>`,
    )
    .join('')
  const dod = s.phase2DoD ?? { total: 0, done: 0, items: [] }
  const dodPct = dod.total ? Math.round((dod.done / dod.total) * 100) : 0
  const dodHtml = dod.total
    ? `<div class="dod">
        <div class="dod-head"><b>Phase 2 definition of done</b><span>${dod.done}/${dod.total} complete</span></div>
        <div class="metric-bar"><i style="width:${dodPct}%"></i></div>
        <details>
          <summary>Show exit checklist</summary>
          <ul>${dod.items.map((item) => `<li class="${item.checked ? 'done' : ''}"><span>${item.checked ? '✓' : '○'}</span>${esc(item.text)}</li>`).join('')}</ul>
        </details>
      </div>`
    : ''
  return `
    <section class="card" id="goals">
      <header><h2>Goals</h2><span class="hint">${esc(s.phase ?? '')}</span></header>
      ${rows}
      ${dodHtml}
      <div class="gmeta" style="margin-top:8px;color:var(--ink-faint);font-size:11.5px">Source: docs/GOALS.md + docs/kb/graph.json · only humans change goals</div>
    </section>`
}

function render() {
  const s = state
  if (!s) {
    app.innerHTML = lastError
      ? `<div class="boot">Could not load state.<br /><small>${esc(lastError)}</small></div>`
      : '<div class="boot">Loading mission control…</div>'
    return
  }
  const wip = s.concurrency
  const meterCells = Array.from({ length: wip.wipLimit }, (_, i) => {
    const cls = i < wip.wipActive ? 'on' : i < wip.wipActive + wip.wipQueued ? 'on queued' : ''
    return `<span class="${cls}"></span>`
  }).join('')
  const conflictCount = s.openPrs.filter(
    (pr) => pr.mergeable === 'CONFLICTING' || pr.mergeStateStatus === 'DIRTY',
  ).length
  const stats = [
    statCard({
      label: 'Agents working',
      value: s.counts.agentsWorking,
      unit: 'live',
      foot: s.counts.agentsWorking ? 'building, reviewing, aligning…' : 'idle — approve a spec to dispatch',
    }),
    statCard({
      label: 'WIP slots',
      value: `${wip.wipActive}/${wip.wipLimit}`,
      unit: 'running',
      meter: `<div class="meter">${meterCells}</div>`,
      foot: `${wip.wipQueued} approved waiting · WIP limit ${wip.wipLimit}`,
    }),
    statCard({
      label: 'Open PRs',
      value: s.counts.openPrs,
      unit: 'awaiting merge',
      attention: conflictCount > 0,
      foot: conflictCount > 0
        ? `${conflictCount} branch conflict${conflictCount === 1 ? '' : 's'} — auto-repair pending`
        : s.openPrs.length
          ? `${s.openPrs.filter((pr) => pr.review === 'clean' && pr.alignment === 'aligned').length} clean + aligned`
          : 'none yet',
    }),
    statCard({
      label: 'Needs you',
      value: s.counts.needsAttention,
      unit: 'decisions',
      attention: s.counts.needsAttention > 0,
      foot: s.counts.needsAttention
        ? 'goal questions, revisions, failures'
        : 'no human blockers',
    }),
    statCard({
      label: 'Backlog calls',
      value: s.counts.backlog,
      unit: 'to decide',
      foot: `${s.pipeline.ideas.length} raw ideas · ${s.pipeline.spec_review.length} specs waiting`,
    }),
  ].join('')

  app.innerHTML = `
    <header class="topbar">
      <div class="brand">
        <h1>Agent Ops</h1>
        <span class="sub">agent mission control · <a href="${esc(s.repoUrl)}" target="_blank" rel="noreferrer">${esc(s.repo)}</a></span>
      </div>
      <span class="spacer"></span>
      <span class="live ${lastError ? 'error' : ''}" aria-live="polite"><span class="dot"></span>${lastError ? 'stale — refresh failed' : `live · updated ${timeAgo(s.generatedAt)}`}</span>
      <nav class="topnav" aria-label="Sections">
        <a class="btn" href="#needs-you">Needs you${s.counts.needsAttention ? ` (${s.counts.needsAttention})` : ''}</a>
        <a class="btn" href="#backlog">Backlog${s.counts.backlog ? ` (${s.counts.backlog})` : ''}</a>
        <a class="btn" href="#pull-requests">PRs${s.counts.openPrs ? ` (${s.counts.openPrs})` : ''}</a>
        <a class="btn" href="#pipeline">Pipeline</a>
        <a class="btn" href="#goals">Goals</a>
      </nav>
      <button class="btn" id="refresh" aria-label="Refresh dashboard" ${loading ? 'disabled' : ''}>${loading ? 'Refreshing…' : '↻ Refresh'}</button>
    </header>
    ${lastError ? `<div class="error-banner"><b>Refresh failed:</b> ${esc(lastError)} — showing the last good snapshot.</div>` : ''}
    <section class="stats">${stats}</section>
    ${renderPipeline(s)}
    <div class="grid">
      <div class="col">
        ${renderAgents(s)}
        ${renderBacklog(s)}
        ${renderPM(s)}
        ${renderPRs(s)}
      </div>
      <div class="col">
        ${renderNeeds(s)}
        ${renderLatestBuild(s)}
        ${renderGoals(s)}
        ${renderMetrics(s)}
        ${renderActivity(s)}
      </div>
    </div>
    <footer class="foot">Local only (${esc(location.host)}) · reads GitHub via your <code>gh</code> login · refreshes every ${REFRESH_MS / 1000}s · <code>make dashboard</code></footer>
  `
  document.getElementById('refresh')?.addEventListener('click', () => load(true))
  document.querySelectorAll('.decision-btn').forEach((button) => {
    button.addEventListener('click', () => {
      runAction(Number(button.dataset.issue), String(button.dataset.action))
    })
  })
}

async function runAction(issue, action) {
  if (actionBusy) return
  actionBusy = issue
  actionError = null
  render()
  try {
    const res = await fetch('/api/action', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ issue, action }),
    })
    const body = await res.json().catch(() => ({}))
    if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`)
    actionBusy = null
    await load(true)
  } catch (error) {
    actionError = String(error?.message ?? error)
    actionBusy = null
    render()
  }
}

async function load(force = false) {
  if (loading) return
  loading = true
  render()
  try {
    const res = await fetch(`/api/state${force ? '?force=1' : ''}`, { cache: 'no-store' })
    if (!res.ok) {
      const body = await res.json().catch(() => ({}))
      throw new Error(body.error ?? `HTTP ${res.status}`)
    }
    state = await res.json()
    lastError = null
  } catch (error) {
    lastError = String(error?.message ?? error)
  } finally {
    loading = false
    render()
  }
}

load()
timer = setInterval(() => {
  if (!document.hidden) load()
}, REFRESH_MS)
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) load()
})
window.addEventListener('beforeunload', () => clearInterval(timer))
