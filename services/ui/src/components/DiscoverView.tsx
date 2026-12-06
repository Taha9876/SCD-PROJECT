import { useState } from 'react'
import { api } from '../api/client'
import type { Card } from '../api/types'
import { useRun } from '../hooks/useRun'
import { RunView } from './RunView'
import { VerdictCard, VerdictPill } from './VerdictCard'

export function DiscoverView() {
  const [wish, setWish] = useState('')
  const [n, setN] = useState(3)
  const [runId, setRunId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [open, setOpen] = useState<string | null>(null)
  const { run, events } = useRun(runId)
  const result = run?.status === 'done' ? run.result : null
  const cards: Card[] = result?.cards ?? []

  async function start(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    setOpen(null)
    try {
      setRunId((await api.discover(wish, n)).run_id)
    } catch (err) {
      setError((err as Error).message)
    }
  }

  return (
    <div className="stack">
      <form className="card stack" onSubmit={start} aria-label="Discover ideas">
        <div className="section-head"><h2>Discover ideas that fit you</h2><span className="faint">built from real gaps, then debated and validated</span></div>
        <div className="row" style={{ alignItems: 'end' }}>
          <label style={{ flex: 1, minWidth: 240 }}>A niche or wish (optional)
            <input value={wish} maxLength={400} onChange={(e) => setWish(e.target.value)} placeholder="tools for students, developer productivity, fintech…" />
          </label>
          <label style={{ width: 120 }}>Ideas<input type="number" min={1} max={6} value={n} onChange={(e) => setN(Number(e.target.value))} /></label>
          <button className="primary" type="submit">Discover</button>
        </div>
        {error && <div className="error" role="alert">{error}</div>}
      </form>
      {runId && <RunView run={run} events={events} />}
      {result?.ranked && (
        <section className="card stack" aria-label="Ranked ideas">
          <h2>Ranked ideas</h2>
          {result.ranked.length === 0 && <p className="muted">No idea survived the debate. Try a broader wish.</p>}
          {result.ranked.map((r) => (
            <div key={r.idea_id} className="dim">
              <div className="row" style={{ justifyContent: 'space-between' }}>
                <div className="stack" style={{ gap: 2 }}>
                  <b>{r.rank}. {r.title}</b>
                  <span className="muted">{r.one_liner}</span>
                  <span className="faint">{r.niche} · {r.reason}</span>
                </div>
                <div className="row">
                  <VerdictPill verdict={r.verdict} />
                  {r.score !== null && <span className="badge">{r.score.toFixed(1)}</span>}
                  {r.stability === 'BORDERLINE' && <span className="badge warn">borderline</span>}
                  <button className="small" onClick={() => setOpen(open === r.idea_id ? null : r.idea_id)}>{open === r.idea_id ? 'Hide' : 'Verdict card'}</button>
                </div>
              </div>
              {open === r.idea_id && cards.find((c) => c.idea_id === r.idea_id) && (
                <VerdictCard card={cards.find((c) => c.idea_id === r.idea_id)!} />
              )}
            </div>
          ))}
        </section>
      )}
    </div>
  )
}
