// Agent Ops local dashboard frontend (vanilla JS, no build step).
const REFRESH_MS = 10_000
const app = document.getElementById('app')

let state = null
let lastError = null
let actionError = null
let actionNotice = null
let actionBusyKey = null
let loading = false
let timer = null
let refreshDeadline = Date.now() + REFRESH_MS
let lastInteraction = 0
let lastNeedsCount = null
let launching = false
let launchTimer = null
let syncStatus = null
let syncChecking = false
const SNAPSHOT_KEY = 'homebar-agent-ops-snapshot-v1'
const ROCKET_SVG = `
  <svg class="rocket" viewBox="0 0 64 104" aria-hidden="true">
    <path class="rocket-flame" d="M24 74h16l-3.2 10.5L32 100l-4.8-15.5z" />
    <path class="rocket-fin" d="M14 50 4 68v13l10-8zM50 50l10 18v13l-10-8z" />
    <path class="rocket-body" d="M32 3c-11 10-17 26-17 45v22h34V48C49 29 43 13 32 3z" />
    <path class="rocket-nose" d="M32 3c5.4 5 9.3 12.2 11.6 21H20.4C22.7 15.2 26.6 8 32 3z" />
    <circle class="rocket-window" cx="32" cy="39" r="7.5" />
    <path class="rocket-band" d="M16 62h32v7H16z" />
  </svg>`

function renderBoot() {
  if (lastError && !state) {
    return `<div class="boot boot-error" role="alert">
      <div class="boot-card">
        <div class="boot-badge error" aria-hidden="true">!</div>
        <h1 class="boot-title">Mission control offline</h1>
        <p class="boot-sub">Could not load Agent Ops state.</p>
        <small>${esc(lastError)}</small>
        <button class="btn" id="boot-retry" type="button">Try again</button>
      </div>
    </div>`
  }
  return `<div class="boot boot-launch ${launching ? 'launching' : ''}" role="status" aria-live="polite">
    <div class="boot-card">
      <div class="launch-scene" aria-hidden="true">
        <span class="launch-stars"></span>
        <span class="launch-orbit"></span>
        <span class="rocket-wrap">${ROCKET_SVG}</span>
        <span class="launch-pad"></span>
      </div>
      <h1 class="boot-title">Agent Ops</h1>
      <p class="boot-sub">${launching ? 'Liftoff — mission control ready' : 'Loading mission control…'}</p>
      <small>${launching ? 'Engaging dashboard…' : 'Fetching GitHub state, production health, scheduler plan…'}</small>
      <div class="boot-progress" aria-hidden="true"><i></i></div>
    </div>
  </div>`
}

function renderSyncNotice() {
  if (!syncStatus) return ''
  if (syncChecking) return '<div class="notice-banner">Checking local main vs origin/main…</div>'
  if (syncStatus.behind == null) {
    return syncStatus.fetchError
      ? `<div class="error-banner"><b>Local sync check failed:</b> ${esc(syncStatus.fetchError)}</div>`
      : ''
  }
  const dirty = syncStatus.dirtyCount
    ? ` Working tree has ${syncStatus.dirtyCount} uncommitted path${syncStatus.dirtyCount === 1 ? '' : 's'}.`
    : ''
  if (syncStatus.warning) {
    return `<div class="error-banner sync-warning"><b>Local main is ${syncStatus.behind} commits behind origin/main</b> (warn threshold ${syncStatus.threshold}).${dirty} Snapshot/merge before trusting local Agent Ops files. <code>git fetch origin && git merge --ff-only origin/main</code></div>`
  }
  if (syncStatus.behind > 0) {
    return `<div class="notice-banner sync-behind">Local main is ${syncStatus.behind} commit${syncStatus.behind === 1 ? '' : 's'} behind origin/main (warn threshold ${syncStatus.threshold}).${esc(dirty)}</div>`
  }
  if (syncStatus.ahead > 0) {
    return `<div class="notice-banner sync-behind">Local ${esc(syncStatus.branch || 'branch')} is ${syncStatus.ahead} commit${syncStatus.ahead === 1 ? '' : 's'} ahead of origin/main.${esc(dirty)}</div>`
  }
  if (syncStatus.fetchError) {
    return `<div class="notice-banner sync-behind">Could not fetch origin/main (${esc(syncStatus.fetchError)}); compared against the last fetched origin/main.</div>`
  }
  return ''
}

function phaseStatusLabel(status) {
  if (status === 'completed') return 'completed'
  if (status === 'current') return 'current'
  return 'upcoming'
}

function renderPhaseTrack(phases) {
  if (!phases?.length) return ''
  return `<div class="phase-track" aria-label="Phase roadmap">
    ${phases
      .map((phase) => {
        const status = phase.status || 'upcoming'
        return `<div class="phase-item ${status}">
          <span class="phase-num" aria-hidden="true">${status === 'completed' ? '✓' : phase.number}</span>
          <div class="phase-text">
            <div class="phase-kicker">Phase ${phase.number}</div>
            <div class="phase-name">${esc(phase.title)}</div>
          </div>
          <span class="chip ${status === 'completed' ? 'green' : status === 'current' ? 'amber' : ''}">${phaseStatusLabel(status)}</span>
        </div>`
      })
      .join('')}
  </div>`
}

function captureUi() {
  const openDetails = [...document.querySelectorAll('details[data-key]')]
    .filter((details) => details.open)
    .map((details) => details.dataset.key)
  const active = document.activeElement
  const activeId = active && typeof active.id === 'string' && active.id ? active.id : null
  return { openDetails, activeId, scrollY: window.scrollY }
}

function restoreUi(ui) {
  for (const key of ui.openDetails ?? []) {
    const details = document.querySelector(`details[data-key="${key}"]`)
    if (details) details.open = true
  }
  if (ui.activeId) {
    const target = document.getElementById(ui.activeId)
    if (target && typeof target.focus === 'function') target.focus({ preventScroll: true })
  }
  if (Math.abs(window.scrollY - (ui.scrollY ?? 0)) > 2) window.scrollTo(0, ui.scrollY)
}

function opsButton(label, action, pr = null, extra = '') {
  const key = `${action}:${pr ?? ''}`
  const busy = actionBusyKey === key
  const disabled = actionBusyKey ? 'disabled' : ''
  return `<button type="button" class="btn small ops-btn ${extra}" data-ops-action="${esc(action)}" ${pr ? `data-pr="${pr}"` : ''} ${disabled}>${esc(busy ? 'Working…' : label)}</button>`
}

function notifyIfNeeded(count) {
  if (typeof Notification === 'undefined' || Notification.permission !== 'granted') return
  if (lastNeedsCount !== null && count > lastNeedsCount) {
    new Notification('Agent Ops — needs you', {
      body: `${count} item${count === 1 ? '' : 's'} waiting for a human decision`,
    })
  }
}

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
  const duplicates = s.concurrency?.duplicateBuilds ?? []
  const body = agents.length
    ? agents
        .map((a) => {
          const pct = a.stepsTotal ? Math.round((a.stepsCompleted / a.stepsTotal) * 100) : 0
          return `
          <div class="agent ${a.duplicate ? 'duplicate' : ''}">
            <span class="spinner" aria-hidden="true"></span>
            <div class="main">
              <div class="who">${esc(a.agent)} <span class="wf" style="font-weight:500;color:var(--ink-faint)">· ${esc(a.workflow)}</span> ${a.duplicate ? '<span class="chip red" title="More than one active Build spec run targets this issue">duplicate run</span>' : ''}</div>
              <div class="title"><a href="${esc(a.url)}" target="_blank" rel="noreferrer">${esc(shortTitle(a.title))}</a></div>
              <div class="step">
                ${a.currentStep ? `<code>${esc(a.currentStep)}</code>` : '<span>starting up…</span>'}
                <span>${a.stepsCompleted}/${a.stepsTotal} steps</span>
                <span>${elapsed(a.createdAt)}</span>
                ${a.branch && a.branch !== 'main' ? `<span>${esc(a.branch)}</span>` : ''}
                <span title="workflow run id">run ${esc(a.id)}</span>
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
  const dupHint = duplicates.length
    ? `<span class="chip red">${duplicates.length} duplicate build${duplicates.length === 1 ? '' : 's'}</span>`
    : ''
  return `
    <section class="card">
      <header><h2>Agents working now</h2><span class="count">${agents.length}</span><span class="hint">${dupHint}${infra.length ? `+${infra.length} infra run${infra.length === 1 ? '' : 's'}` : 'live workflow runs'}</span></header>
      ${duplicates.length ? `<div class="ops-callout">Duplicate Build runs detected: ${duplicates.map((d) => `#${d.issue} ×${d.count}`).join(', ')} — scheduler now dedupes by active run; consider cancelling extras.</div>` : ''}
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

function checkChip(check) {
  const symbol = { passed: '✓', failed: '✗', pending: '•', skipped: '–' }[check.state] ?? '·'
  const tone = check.state === 'failed' ? 'red' : check.state === 'pending' ? 'amber' : check.state === 'passed' ? 'green' : ''
  const chip = `<span class="chip ${tone} check-chip">${symbol} ${esc(check.name)}</span>`
  return check.url
    ? `<a class="check-link" href="${esc(check.url)}" target="_blank" rel="noreferrer" title="Open check job">${chip}</a>`
    : chip
}

function automationChips(pr) {
  const chips = []
  if (pr.activeFixer) chips.push('<span class="chip amber">fixer running</span>')
  if (pr.activeConflictRepair) chips.push('<span class="chip amber">conflict repair running</span>')
  if (pr.fixAttempts) {
    chips.push(`<span class="chip ${pr.fixExhausted ? 'red' : ''}">fix attempts ${pr.fixAttempts}/2${pr.fixExhausted ? ' exhausted' : ''}</span>`)
  }
  if (pr.conflictFailedAttempts) {
    chips.push(`<span class="chip red">conflict repair failed ${pr.conflictFailedAttempts}/2</span>`)
  }
  if (pr.conflictExhausted) chips.push('<span class="chip red">conflict repair exhausted</span>')
  if (pr.lastAutomation) {
    chips.push(`<span class="chip ${pr.lastAutomation.ok ? 'green' : 'red'}" title="${esc(pr.lastAutomation.summary || '')}">${esc(pr.lastAutomation.kind)} ${pr.lastAutomation.ok ? 'ok' : 'failed'} · ${timeAgo(pr.lastAutomation.at)}</span>`)
  }
  return chips.join('')
}

function renderPRs(s) {
  const prs = s.openPrs
  const body = prs.length
    ? prs
        .map((pr) => {
          const conflict = pr.mergeable === 'CONFLICTING' || pr.mergeStateStatus === 'DIRTY'
          const checks = pr.checks ?? { total: 0, passed: 0, failed: 0, pending: 0, items: [] }
          const checkItems = (checks.items ?? []).filter(
            (check) => check.state !== 'skipped' || ['review', 'alignment', 'api', 'web', 'e2e'].includes(check.name),
          )
          const checksChip = checks.total
            ? `<span class="chip ${checks.failed ? 'red' : checks.pending ? 'amber' : 'green'}" title="GitHub checks (${checks.passed} passed, ${checks.failed} failed, ${checks.pending} pending)">${checks.failed ? `${checks.failed} failing` : checks.pending ? `${checks.pending} pending` : 'checks green'} · ${checks.passed}/${checks.total}</span>`
            : ''
          const readyChip = pr.readyForHumanMerge
            ? '<span class="chip amber">needs your merge</span>'
            : pr.readyForAutoMerge
              ? '<span class="chip green">auto-merge ready</span>'
              : ''
          const automation = automationChips(pr)
          const actions = [
            `<a class="btn small" href="${esc(pr.url)}" target="_blank" rel="noreferrer">Open PR ↗</a>`,
            opsButton('Re-run review', 'rerun_review', pr.number),
            opsButton('Re-run alignment', 'rerun_alignment', pr.number),
            checks.failed > 0 ? opsButton('Retry fix', 'retry_fix', pr.number) : '',
            conflict ? opsButton('Repair conflicts', 'repair_conflict_pr', pr.number) : '',
          ]
            .filter(Boolean)
            .join('')
          const lastAuto = pr.lastAutomation?.summary
            ? `<div class="pr-auto" title="${esc(pr.lastAutomation.summary)}">Last ${esc(pr.lastAutomation.kind)}: ${esc(pr.lastAutomation.summary)}</div>`
            : ''
          return `
        <div class="pr ${conflict ? 'conflict' : ''} ${checks.failed ? 'failing' : ''} ${pr.readyForHumanMerge ? 'ready-merge' : ''}">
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
              ${automation}
            </div>
            ${checkItems.length ? `<div class="check-chips">${checkItems.map(checkChip).join('')}</div>` : ''}
            ${lastAuto}
            <div class="pr-actions">${actions}</div>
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
      <header><h2>Open pull requests</h2><span class="count">${prs.length}</span><span class="hint">gates · per-check status · automation</span></header>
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
  const pmRow = (item) => `
    <div class="pm-row ${item.order === 0 ? 'needs-row' : ''}">
      <span class="pm-num">#${item.number}</span>
      <div class="pm-body">
        <div class="pm-title"><a href="${esc(item.url)}" target="_blank" rel="noreferrer">${esc(shortTitle(item.title))}</a></div>
        <div class="pm-action">${esc(item.status)} · ${esc(item.action)}</div>
        ${item.blocker && !item.action.includes(item.blocker) ? `<div class="pm-blocker">⛔ ${esc(item.blocker)}</div>` : ''}
      </div>
    </div>`
  const groups = [
    { key: 'needs', title: 'Needs you', items: items.filter((item) => item.order === 0), open: true },
    { key: 'active', title: 'Active / ready', items: items.filter((item) => item.order >= 1 && item.order <= 3), open: true },
    { key: 'waiting', title: 'Waiting / backlog', items: items.filter((item) => item.order >= 4), open: true },
  ].filter((group) => group.items.length)
  const rows = items.length
    ? groups
        .map(
          (group) => `
      <details class="pm-group" data-key="pm-${group.key}" ${group.open ? 'open' : ''}>
        <summary>${esc(group.title)} <b>${group.items.length}</b></summary>
        ${group.items.map(pmRow).join('')}
      </details>`,
        )
        .join('')
    : '<div class="empty">No open issues.</div>'
  return `
    <section class="card" id="pm-plan">
      <header><h2>PM plan — what's next</h2><span class="count">${s.pmPlan?.total ?? items.length}</span><span class="hint">grouped · blockers from Scheduler dry-run</span></header>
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
  const month = m.actionsMonth
  const monthPct = month ? Math.min(100, Math.round((month.minutes / Math.max(1, month.cap)) * 100)) : 0
  const daily = m.daily ?? []
  const maxDaily = Math.max(1, ...daily.map((day) => day.minutes))
  const spark = daily
    .map(
      (day) =>
        `<span class="spark-bar" title="${day.date}: ${day.runs} runs, ${day.ok} ok, ${day.minutes}m" style="height:${Math.max(3, Math.round((day.minutes / maxDaily) * 100))}%"></span>`,
    )
    .join('')
  const sparkLabels = daily.map((day) => `<span>${esc(day.date.slice(3))}</span>`).join('')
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
      ${month ? `<div class="metric-budget">
        <div class="metric-line"><span class="metric-name">Actions minutes · ${esc(month.month)}</span><span class="metric-meta">${month.minutes}m / ${month.cap}m (${monthPct}%)</span></div>
        <div class="metric-bar ${monthPct > 85 ? 'danger' : monthPct > 60 ? 'warn' : ''}"><i style="width:${monthPct}%"></i></div>
      </div>` : ''}
      ${daily.length ? `<div class="spark-wrap"><div class="spark">${spark}</div><div class="spark-labels">${sparkLabels}</div></div>` : ''}
      <div class="metric-summary metric-extra">
        <span><b>${m.automergeMerged}</b> auto-merged · <b>${m.humanMerged}</b> human (${m.humanMergePct}%)</span>
        <span><b>${m.fixAttemptRuns}</b> fix runs · <b>${m.conflictRepairRuns}</b> conflict repairs</span>
      </div>
      ${rows}
      <div class="gmeta" style="margin-top:8px;color:var(--ink-faint);font-size:11.5px">${esc(m.note)}</div>
    </section>`
}

function renderBacklog(s) {
  const items = s.backlog ?? []
  const specCount = items.filter((item) => item.stage === 'spec_review').length
  const approvingAll = actionBusyKey === 'approve_all_specs'
  const sourceLabel = SOURCE_LABELS
  const body = items.length
    ? items
        .map((item) => {
          const busy = actionBusyKey === `issue-${item.number}:${item.actions[0]}` || Boolean(actionBusyKey && actionBusyKey.startsWith(`issue-${item.number}:`))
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
      <header class="backlog-head">
        <h2>Backlog — do we need it?</h2>
        <span class="count">${items.length}</span>
        <span class="hint">your yes / no decides</span>
        <button class="btn primary small approve-all-btn" id="approve-all-specs" ${specCount && !actionBusyKey ? '' : 'disabled'} title="${specCount ? `Approve all ${specCount} specs waiting for review` : 'No specs are waiting for review'}">${approvingAll ? 'Approving…' : `✓ Approve spec &amp; build all (${specCount})`}</button>
      </header>
      ${body}
    </section>`
}

function renderNeeds(s) {
  const items = s.needsAttention
  const body = items.length
    ? items
        .map((item) => {
          const target =
            item.type === 'pr' && item.number
              ? `PR #${item.number}`
              : item.type === 'issue' && item.number
                ? `Issue #${item.number}`
                : ''
          const name = `${target ? `${target} — ` : ''}${shortTitle(item.title)}`
          const link = item.url
            ? item.url.startsWith('#')
              ? `<a href="${esc(item.url)}">${esc(name)}</a>`
              : `<a href="${esc(item.url)}" target="_blank" rel="noreferrer">${esc(name)}</a>`
            : esc(name)
          let actions = ''
          if (item.type === 'pr' && item.number) {
            if (item.derived === 'checks' || /failing check/i.test(item.reason)) {
              actions = [
                opsButton('Retry fix', 'retry_fix', item.number),
                opsButton('Re-run review', 'rerun_review', item.number),
                opsButton('Re-run alignment', 'rerun_alignment', item.number),
              ].join('')
            } else if (item.derived === 'merge') {
              actions = `<a class="btn small" href="${esc(item.url)}" target="_blank" rel="noreferrer">Open PR ↗</a>${opsButton('Re-run alignment', 'rerun_alignment', item.number)}`
            } else if (item.derived === 'blocker') {
              actions = `<a class="btn small" href="${esc(item.url)}" target="_blank" rel="noreferrer">Open PR ↗</a>`
            }
          } else if (item.type === 'deploy') {
            actions = `${opsButton('Run Live smoke', 'run_live_smoke')}<a class="btn small" href="${esc(item.url)}" target="_blank" rel="noreferrer">Deploy workflow ↗</a>`
          } else if (item.type === 'backlog') {
            actions = '<a class="btn small" href="#backlog">Open Backlog</a>'
          }
          return `
        <div class="need ${/conflict/i.test(item.reason) ? 'conflict' : ''} ${item.derived === 'deploy' ? 'deploy' : ''}">
          <div class="top">⚠ ${esc(item.reason)}${item.derived ? ` <span class="derived">${esc(item.derived)}</span>` : ''}</div>
          <div class="t">${link}</div>
          ${item.question ? `<p class="q">${esc(item.question)}</p>` : ''}
          <div class="d">${esc(item.detail)}</div>
          ${actions ? `<div class="need-actions">${actions}</div>` : ''}
        </div>`
        })
        .join('')
    : '<div class="empty">Nothing needs you right now — plain conflicts are handled by the Conflict repair agent; only failed repairs or policy decisions land here.</div>'
  return `
    <section class="card" id="needs-you">
      <header><h2>Needs you</h2><span class="count">${items.length}</span><span class="hint">human decisions${items.some((item) => item.derived === 'merge') ? ' · ready merges' : ''}</span></header>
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
        <details data-key="phase2-dod">
          <summary>Show exit checklist</summary>
          <ul>${dod.items.map((item) => `<li class="${item.checked ? 'done' : ''}"><span>${item.checked ? '✓' : '○'}</span>${esc(item.text)}</li>`).join('')}</ul>
        </details>
      </div>`
    : ''
  const gm = s.goalsMeta
  const stale = gm?.stale
    ? `<div class="ops-callout stale-warning">⚠ <code>docs/GOALS.md</code> last changed ${gm.commitsSince} commits ago (${timeAgo(gm.lastChanged)}) — goals/DoD may be stale. <a href="${esc(s.repoUrl)}/blob/main/docs/GOALS.md" target="_blank" rel="noreferrer">Review GOALS.md ↗</a></div>`
    : gm?.lastChanged
      ? `<div class="ops-muted">GOALS.md last changed ${gm.commitsSince} commit${gm.commitsSince === 1 ? '' : 's'} ago (${timeAgo(gm.lastChanged)}).</div>`
      : ''
  return `
    <section class="card" id="goals">
      <header><h2>Goals</h2><span class="phase-now">${esc(s.phase ?? '')}</span></header>
      ${renderPhaseTrack(s.phases)}
      ${stale}
      ${rows}
      ${dodHtml}
      <div class="gmeta" style="margin-top:8px;color:var(--ink-faint);font-size:11.5px">Source: docs/GOALS.md + docs/kb/graph.json · only humans change goals</div>
    </section>`
}

function runTone(run) {
  if (!run) return ''
  if (run.status !== 'completed') return 'amber'
  if (run.conclusion === 'success') return 'green'
  if (run.conclusion === 'skipped') return ''
  return 'red'
}

function runStatusText(run) {
  if (!run) return ''
  return run.status !== 'completed' ? run.status : run.conclusion || 'completed'
}

function runLine(label, run, empty = 'no recent run') {
  if (!run) {
    return `<div class="run-line"><span>${esc(label)}</span><span class="muted">${esc(empty)}</span></div>`
  }
  return `<div class="run-line">
    <span>${esc(label)}</span>
    <a href="${esc(run.url)}" target="_blank" rel="noreferrer"><span class="chip ${runTone(run)}">${esc(runStatusText(run))}</span> ${timeAgo(run.updatedAt || run.createdAt)}</a>
  </div>`
}

function renderProdCard(s) {
  const d = s.deploy ?? {}
  const prod = d.production
  const healthy = Boolean(prod?.ok)
  const matches = Boolean(d.releaseMatches)
  const statusTone = !healthy ? 'red' : matches ? 'green' : 'red'
  const statusText = !healthy ? 'health check failed' : matches ? 'in sync' : 'stale deploy'
  const d1 = d.d1
  const d1Text =
    !d1 || d1.pending == null ? 'unknown' : d1.pending === 0 ? 'up to date' : `${d1.pending} pending`
  const liveUrl = d.liveUrl || 'https://homebar-8d5.pages.dev'
  return `<section class="card ops-card" id="prod-deploy">
    <header><h2>Production &amp; deploy</h2><span class="chip ${statusTone}">${statusText}</span><span class="hint"><a href="${esc(liveUrl)}" target="_blank" rel="noreferrer">live site ↗</a></span></header>
    <div class="ops-kv">
      <div><span>Production release</span><b>${esc(prod?.release ?? '—')}</b></div>
      <div><span>main HEAD</span><b>${esc(d.mainSha ?? '—')}</b></div>
      <div><span>API health</span><b>${healthy ? `ok · ${prod.latencyMs}ms` : `failed${prod?.status ? ` · HTTP ${prod.status}` : ''}`}</b></div>
      <div><span>D1 migrations</span><b>${esc(d1Text)}${d1?.localCount != null ? ` <small>(local ${d1.localCount})</small>` : ''}</b></div>
    </div>
    ${!healthy ? `<div class="ops-callout danger">Health check failed: ${esc(prod?.error ?? `HTTP ${prod?.status ?? '?'}`)}</div>` : !matches ? `<div class="ops-callout danger">Stale deploy: production is <code>${esc(prod?.release ?? '?')}</code>, main is <code>${esc(d.mainSha ?? '?')}</code>. Run <code>make db-migrate-remote &amp;&amp; make deploy</code> or enable CI deploy.</div>` : ''}
    ${d1 && d1.pending > 0 ? `<div class="ops-callout">Pending migrations: ${(d1.pendingNames ?? []).map((name) => `<code>${esc(name)}</code>`).join(' ')}</div>` : ''}
    ${d1 && !d1.ok ? `<div class="ops-muted">${esc(d1.note ?? 'D1 migration status unavailable')}</div>` : ''}
    <div class="ops-runs">
      ${runLine('Last deploy workflow', d.lastDeploy, 'none recorded (manual wrangler deploy?)')}
      ${runLine('Last live smoke', d.lastLiveSmoke)}
    </div>
    <div class="ops-actions">
      ${opsButton('Run Live smoke', 'run_live_smoke')}
      ${opsButton('Run Scheduler', 'run_scheduler')}
      <a class="btn small" href="${esc(s.repoUrl)}/actions/workflows/deploy.yml" target="_blank" rel="noreferrer">Deploy workflow ↗</a>
    </div>
  </section>`
}

function renderSecurityCard(s) {
  const sec = s.security ?? {}
  const findings = sec.findings ?? []
  const errIssues = sec.errorMonitorIssues ?? []
  const sevTone = { high: 'red', med: 'amber', low: '' }
  return `<section class="card ops-card" id="sec-ops">
    <header><h2>Security &amp; errors</h2><span class="count">${findings.length}</span><span class="hint">open findings</span></header>
    <div class="ops-runs">
      ${runLine('Security scan', sec.lastSecurityScan)}
      ${runLine('Security audit', sec.lastSecurityAudit)}
      ${runLine('Error monitor', sec.lastErrorMonitor)}
    </div>
    <div class="ops-actions">
      ${opsButton('Run Security audit', 'run_security_audit')}
      ${opsButton('Run Error monitor', 'run_error_monitor')}
    </div>
    ${findings.length
      ? `<div class="ops-subhead">Open security findings</div><ul class="ops-list">${findings
          .map(
            (finding) =>
              `<li><span class="chip ${sevTone[finding.severity] ?? ''}">${esc(finding.severity)}</span> <a href="${esc(finding.url)}" target="_blank" rel="noreferrer">#${finding.number} ${esc(shortTitle(finding.title))}</a> <span class="muted">${finding.ageDays}d</span></li>`,
          )
          .join('')}</ul>`
      : '<div class="empty">No open security findings.</div>'}
    ${errIssues.length
      ? `<div class="ops-subhead">Open error-monitor issues</div><ul class="ops-list">${errIssues
          .map(
            (issue) =>
              `<li><a href="${esc(issue.url)}" target="_blank" rel="noreferrer">#${issue.number} ${esc(shortTitle(issue.title))}</a> <span class="muted">${issue.ageDays}d</span></li>`,
          )
          .join('')}</ul>`
      : ''}
  </section>`
}

function renderOps(s) {
  return `<section class="ops-grid" id="ops">${renderProdCard(s)}${renderSecurityCard(s)}</section>`
}

function render() {
  const s = state
  if (!s || launching) {
    app.innerHTML = renderBoot()
    document.getElementById('boot-retry')?.addEventListener('click', () => load(true))
    return
  }
  const ui = captureUi()
  const wip = s.concurrency
  const meterCells = Array.from({ length: wip.wipLimit }, (_, i) => {
    const cls = i < wip.wipActive ? 'on' : i < wip.wipActive + wip.wipQueued ? 'on queued' : ''
    return `<span class="${cls}"></span>`
  }).join('')
  const conflictCount = s.openPrs.filter(
    (pr) => pr.mergeable === 'CONFLICTING' || pr.mergeStateStatus === 'DIRTY',
  ).length
  const readyMergeCount = s.openPrs.filter((pr) => pr.readyForHumanMerge).length
  const failingCount = s.openPrs.filter((pr) => (pr.checks?.failed ?? 0) > 0).length
  const duplicates = wip.duplicateBuilds ?? []
  const needs = s.needsAttention ?? []
  const needBreakdown = needs.reduce((acc, item) => {
    const key = item.derived || item.type
    acc[key] = (acc[key] ?? 0) + 1
    return acc
  }, {})
  const needLabels = { merge: 'ready merge', checks: 'failing check', deploy: 'deploy', blocker: 'blocked', backlog: 'specs' }
  const needsFoot = needs.length
    ? Object.entries(needBreakdown)
        .map(([key, count]) => `${count} ${needLabels[key] ?? key}`)
        .join(' · ')
    : 'no human blockers'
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
      attention: duplicates.length > 0,
      foot: `${wip.wipQueued} approved waiting · ${wip.activeBuildRuns ?? wip.wipActive} build run${(wip.activeBuildRuns ?? 1) === 1 ? '' : 's'}${duplicates.length ? ` · ${duplicates.length} duplicate!` : ''}`,
    }),
    statCard({
      label: 'Open PRs',
      value: s.counts.openPrs,
      unit: 'awaiting merge',
      attention: conflictCount > 0 || failingCount > 0 || readyMergeCount > 0,
      foot: conflictCount > 0
        ? `${conflictCount} conflict${conflictCount === 1 ? '' : 's'} repairing · ${readyMergeCount} ready for you`
        : failingCount > 0
          ? `${failingCount} failing check${failingCount === 1 ? '' : 's'} · ${readyMergeCount} ready for you`
          : s.openPrs.length
            ? `${readyMergeCount} ready for you · ${s.openPrs.filter((pr) => pr.review === 'clean' && pr.alignment === 'aligned').length} clean + aligned`
            : 'none yet',
    }),
    statCard({
      label: 'Needs you',
      value: s.counts.needsAttention,
      unit: 'decisions',
      attention: s.counts.needsAttention > 0,
      foot: needsFoot,
    }),
    statCard({
      label: 'Backlog calls',
      value: s.counts.backlog,
      unit: 'to decide',
      foot: `${s.pipeline.ideas.length} raw ideas · ${s.pipeline.spec_review.length} specs waiting`,
    }),
  ].join('')
  const alertButton =
    typeof Notification !== 'undefined' && Notification.permission === 'default'
      ? '<button class="btn" id="enable-alerts" title="Browser notifications for new Needs you items">🔔 Alerts</button>'
      : ''
  const countdown = Math.max(0, Math.ceil((refreshDeadline - Date.now()) / 1000))

  app.innerHTML = `
    <header class="topbar">
      <div class="brand">
        <h1>Agent Ops</h1>
        <span class="sub">agent mission control · <a href="${esc(s.repoUrl)}" target="_blank" rel="noreferrer">${esc(s.repo)}</a></span>
      </div>
      ${s.phase ? `<span class="phase-badge" title="Current phase from docs/GOALS.md">${esc(s.phase)}</span>` : ''}
      <span class="spacer"></span>
      <span class="live ${lastError ? 'error' : ''}" aria-live="polite"><span class="dot"></span>${lastError ? 'stale — refresh failed' : `live · updated ${timeAgo(s.generatedAt)} · <span id="refresh-countdown">next ${countdown}s</span>`}</span>
      <nav class="topnav" aria-label="Sections">
        <a class="btn" href="#needs-you">Needs you${s.counts.needsAttention ? ` (${s.counts.needsAttention})` : ''}</a>
        <a class="btn" href="#ops">Ops</a>
        <a class="btn" href="#pull-requests">PRs${s.counts.openPrs ? ` (${s.counts.openPrs})` : ''}</a>
        <a class="btn" href="#backlog">Backlog${s.counts.backlog ? ` (${s.counts.backlog})` : ''}</a>
        <a class="btn" href="#pipeline">Pipeline</a>
        <a class="btn" href="#goals">Goals</a>
      </nav>
      ${alertButton}
      <button class="btn ${syncStatus?.warning ? 'sync-btn-warn' : ''}" id="check-sync" title="Fetch origin/main and compare local main" ${syncChecking ? 'disabled' : ''}>${syncChecking ? 'Checking local…' : syncStatus?.warning ? `⚠ Behind ${syncStatus.behind}` : syncStatus?.behind > 0 ? `Behind ${syncStatus.behind}` : syncStatus && syncStatus.behind === 0 ? '✓ Local up to date' : 'Local sync'}</button>
      <button class="btn" id="refresh" aria-label="Refresh dashboard" ${loading ? 'disabled' : ''}>${loading ? 'Refreshing…' : '↻ Refresh'}</button>
    </header>
    ${renderSyncNotice()}
    ${lastError ? `<div class="error-banner"><b>Refresh failed:</b> ${esc(lastError)} — showing the last good snapshot.</div>` : ''}
    ${actionError ? `<div class="error-banner"><b>Action failed:</b> ${esc(actionError)} <button class="btn small" id="dismiss-action-error">Dismiss</button></div>` : ''}
    ${actionNotice ? `<div class="notice-banner">✓ ${esc(actionNotice)} <button class="btn small" id="dismiss-action-notice">Dismiss</button></div>` : ''}
    <section class="stats">${stats}</section>
    ${renderOps(s)}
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
    <footer class="foot">Local only (${esc(location.host)}) · reads GitHub via your <code>gh</code> login · refreshes every ${REFRESH_MS / 1000}s (pauses while interacting) · <code>make dashboard</code></footer>
  `
  restoreUi(ui)
  document.getElementById('refresh')?.addEventListener('click', () => load(true))
  document.getElementById('check-sync')?.addEventListener('click', () => checkLocalSync())
  document.getElementById('dismiss-action-error')?.addEventListener('click', () => {
    actionError = null
    render()
  })
  document.getElementById('dismiss-action-notice')?.addEventListener('click', () => {
    actionNotice = null
    render()
  })
  document.getElementById('enable-alerts')?.addEventListener('click', () => {
    if (typeof Notification === 'undefined') return
    void Notification.requestPermission().then(() => render())
  })
  document.querySelectorAll('.decision-btn').forEach((button) => {
    button.addEventListener('click', () => {
      const issue = Number(button.dataset.issue)
      const action = String(button.dataset.action)
      runAction({ issue, action }, `issue-${issue}:${action}`)
    })
  })
  document.getElementById('approve-all-specs')?.addEventListener('click', () => {
    const count = (state?.backlog ?? []).filter((item) => item.stage === 'spec_review').length
    if (!count) return
    const confirmed = window.confirm(
      `Approve all ${count} specs waiting for review and start builds?\n\nEach issue gets spec:approved. The Scheduler builds up to the WIP limit and queues the rest.`,
    )
    if (!confirmed) return
    runAction({ action: 'approve_all_specs' }, 'approve_all_specs')
  })
  document.querySelectorAll('.ops-btn').forEach((button) => {
    button.addEventListener('click', () => {
      const action = String(button.dataset.opsAction)
      const pr = button.dataset.pr ? Number(button.dataset.pr) : null
      runAction(pr ? { action, pr } : { action }, `${action}:${pr ?? ''}`)
    })
  })
}

async function runAction(payload, key) {
  if (actionBusyKey) return
  actionBusyKey = key
  actionError = null
  actionNotice = null
  render()
  try {
    const res = await fetch('/api/action', {
      method: 'POST',
      headers: { 'content-type': 'application/json', 'x-dashboard-token': state?.csrfToken ?? '' },
      body: JSON.stringify(payload),
    })
    const body = await res.json().catch(() => ({}))
    if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`)
    actionNotice = body.message ?? `Triggered ${payload.action}`
    actionBusyKey = null
    await load(true)
  } catch (error) {
    actionError = String(error?.message ?? error)
    actionBusyKey = null
    render()
  }
}

async function checkLocalSync() {
  if (syncChecking) return
  syncChecking = true
  render()
  try {
    const res = await fetch('/api/sync-status', { cache: 'no-store' })
    const body = await res.json().catch(() => ({}))
    if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`)
    syncStatus = body
  } catch (error) {
    syncStatus = { behind: null, threshold: 10, warning: true, fetchError: String(error?.message ?? error) }
  } finally {
    syncChecking = false
    render()
  }
}

async function load(force = false) {
  if (loading) return
  const firstLoad = state === null
  loading = true
  if (!launching) render()
  try {
    const res = await fetch(`/api/state${force ? '?force=1' : ''}`, { cache: 'no-store' })
    if (!res.ok) {
      const body = await res.json().catch(() => ({}))
      throw new Error(body.error ?? `HTTP ${res.status}`)
    }
    state = await res.json()
    lastError = null
    refreshDeadline = Date.now() + REFRESH_MS
    notifyIfNeeded(state.counts?.needsAttention ?? 0)
    lastNeedsCount = state.counts?.needsAttention ?? 0
    try {
      localStorage.setItem(SNAPSHOT_KEY, JSON.stringify(state))
    } catch {
      // Storage may be unavailable/full; rendering still works.
    }
    if (firstLoad) {
      const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches
      launching = true
      clearTimeout(launchTimer)
      launchTimer = setTimeout(() => {
        launching = false
        render()
      }, reduced ? 150 : 950)
    }
  } catch (error) {
    lastError = String(error?.message ?? error)
  } finally {
    loading = false
    render()
  }
}

try {
  const cached = localStorage.getItem(SNAPSHOT_KEY)
  if (cached) {
    const parsed = JSON.parse(cached)
    if (parsed && parsed.generatedAt) {
      state = parsed
      lastNeedsCount = parsed.counts?.needsAttention ?? null
      render()
    }
  }
} catch {
  // Ignore corrupt/missing snapshot.
}

for (const eventName of ['pointerdown', 'keydown', 'input']) {
  document.addEventListener(
    eventName,
    () => {
      lastInteraction = Date.now()
    },
    { capture: true, passive: true },
  )
}

load()
checkLocalSync()
timer = setInterval(() => {
  if (document.hidden) return
  if (Date.now() - lastInteraction < 5000 || actionBusyKey) return
  load()
}, REFRESH_MS)
setInterval(() => {
  const el = document.getElementById('refresh-countdown')
  if (el) el.textContent = `next ${Math.max(0, Math.ceil((refreshDeadline - Date.now()) / 1000))}s`
}, 1000)
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) load()
})
window.addEventListener('beforeunload', () => clearInterval(timer))
