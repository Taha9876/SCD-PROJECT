import { useState } from 'react'
import { api } from '../api/client'
import type { PendingApproval, PendingQuestion, RunEvent, RunStatus } from '../api/types'
import { VerdictPill } from './VerdictCard'

const STATES: Record<string, string[]> = {
  validate: ['intake', 'evidence', 'scorers', 'features', 'clarify', 'verdict', 'challenge', 'stability', 'card'],
  whatif: ['intake', 'evidence', 'scorers', 'features', 'verdict', 'challenge', 'stability', 'card'],
  discover: ['request', 'niches', 'ideator', 'gap_analyst', 'skeptic', 'critic', 'validate', 'result'],
}

function describe(e: RunEvent): string {
  switch (e.type) {
    case 'state': return `State → ${String(e.state)}`
    case 'substate': return `${String(e.idea)}: ${String(e.state)}`
    case 'tool_call': return `${String(e.agent)} calls ${String(e.tool)} · ${String(e.status)}${e.cost_usd ? ` · $${Number(e.cost_usd).toFixed(4)}` : ''}`
    case 'decision': return `Decision: ${String(e.name)} ${JSON.stringify(e.detail).slice(0, 140)}`
    case 'pause': return e.kind === 'approval' ? 'Waiting for your approval' : 'Waiting for your answer'
    case 'cache': return `Cache ${e.hit ? 'hit' : 'miss'} (${String(e.step)})`
    case 'run': return `Run ${String(e.status)}${e.error ? `: ${String(e.error)}` : ''}`
    default: return e.type
  }
}

export function QuestionPrompt({ runId, q }: { runId: string; q: PendingQuestion }) {
  const [busy, setBusy] = useState(false)
  return (
    <div className="prompt" role="dialog" aria-label="Clarifying question">
      <b>{q.question}</b>
      <span className="faint">Asked because the answer changes the verdict for “{q.idea}”.</span>
      <div className="options">
        {q.options.map((o) => (
          <button key={o.value} className="option" disabled={busy}
            onClick={async () => { setBusy(true); await api.answer(runId, o.value) }}>
            <span>{o.label}</span><VerdictPill verdict={o.leads_to} />
          </button>
        ))}
      </div>
    </div>
  )
}

export function ApprovalPrompt({ runId, a }: { runId: string; a: PendingApproval }) {
  const [busy, setBusy] = useState(false)
  return (
    <div className="prompt" role="dialog" aria-label="Approve expensive step">
      <b>Approve a deep search? About ${a.estimate_usd.toFixed(3)}</b>
      <span>{a.detail}</span>
      <span className="faint">{a.reason}</span>
      <div className="row">
        <button className="primary" disabled={busy} onClick={async () => { setBusy(true); await api.approve(runId, true) }}>Approve</button>
        <button disabled={busy} onClick={async () => { setBusy(true); await api.approve(runId, false) }}>Decline, use what you have</button>
      </div>
    </div>
  )
}

export function RunView({ run, events }: { run: RunStatus | null; events: RunEvent[] }) {
  if (!run) return <div className="card">Starting…</div>
  const steps = STATES[run.kind] ?? []
  const idx = steps.indexOf(run.state)
  const spend = run.budget
  const pct = Math.min(100, (spend.spent_usd / Math.max(spend.limit_usd, 1e-9)) * 100)
  const tools = events.filter((e) => e.type === 'tool_call' && e.status === 'done').length
  const running = [...events].reverse().find((e) => e.type === 'tool_call' && e.status === 'started')
  return (
    <section className="card stack" aria-label="Live run">
      <div className="section-head">
        <h2>{run.kind === 'discover' ? 'Discovering ideas' : run.kind === 'whatif' ? 'Building version 2' : 'Validating your idea'}</h2>
        <span className="faint">{run.run_id} · {run.status.replace('_', ' ')}</span>
      </div>
      <div className="stepper" aria-label="Workflow states">
        {steps.map((s, i) => <span key={s} className={i < idx || run.state === 'finished' ? 'done' : i === idx ? 'now' : ''}>{s.replace('_', ' ')}</span>)}
      </div>
      <div className="row faint">
        <span>Agent now: <b>{run.state === 'finished' ? '—' : String(running?.agent ?? run.state)}</b></span>
        <span>{tools} tool calls</span>
        <span>{spend.steps} steps · {spend.pages} pages</span>
        <span>spend ${spend.spent_usd.toFixed(4)} of ${spend.limit_usd.toFixed(3)}</span>
      </div>
      <div className="spend" aria-label="Budget used"><i style={{ width: `${pct}%` }} /></div>
      {run.pending?.kind === 'question' && <QuestionPrompt runId={run.run_id} q={run.pending} />}
      {run.pending?.kind === 'approval' && <ApprovalPrompt runId={run.run_id} a={run.pending} />}
      {run.error && <div className="error" role="alert">{run.error}</div>}
      <details open={run.status !== 'done'}>
        <summary className="faint">Live trace ({events.length} events)</summary>
        <div className="timeline">
          {events.slice(-120).map((e) => (
            <div key={e.seq} className={`tl ${e.type}${e.status === 'error' || e.status === 'timeout' ? ' error' : ''}`}>
              <span className="dot" />
              <span>{describe(e)}</span>
              <span className="faint mono">{e.ts.slice(11, 19)}</span>
            </div>
          ))}
        </div>
      </details>
    </section>
  )
}
