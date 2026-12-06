import { useState } from 'react'
import { api } from '../api/client'
import type { Card, Idea } from '../api/types'
import { useRun } from '../hooks/useRun'
import { RunView } from './RunView'
import { VerdictCard } from './VerdictCard'

const EMPTY: Idea = { title: '', one_liner: '', problem: '', customer: '', core_features: [] }

export function IdeaForm({ onSubmit, busy }: { onSubmit: (idea: Idea, ask: boolean, deep: boolean) => void; busy: boolean }) {
  const [idea, setIdea] = useState<Idea>(EMPTY)
  const [features, setFeatures] = useState('')
  const [ask, setAsk] = useState(true)
  const [deep, setDeep] = useState(true)
  return (
    <form className="card stack" aria-label="Validate an idea" onSubmit={(e) => {
      e.preventDefault()
      onSubmit({ ...idea, core_features: features.split('\n').map((f) => f.trim()).filter(Boolean) }, ask, deep)
    }}>
      <div className="section-head"><h2>Validate your idea</h2><span className="faint">only questions that change the result are asked</span></div>
      <label>Title<input required minLength={3} maxLength={140} value={idea.title} onChange={(e) => setIdea({ ...idea, title: e.target.value })} placeholder="Offline invoice tracker for freelancers" /></label>
      <label>One line<input maxLength={400} value={idea.one_liner} onChange={(e) => setIdea({ ...idea, one_liner: e.target.value })} placeholder="Track unpaid invoices and send payment reminders" /></label>
      <label>Problem it solves<textarea maxLength={1500} value={idea.problem} onChange={(e) => setIdea({ ...idea, problem: e.target.value })} /></label>
      <div className="grid-2">
        <label>First customer<input maxLength={200} value={idea.customer} onChange={(e) => setIdea({ ...idea, customer: e.target.value })} placeholder="freelancers" /></label>
        <label>Core features (one per line)<textarea value={features} onChange={(e) => setFeatures(e.target.value)} /></label>
      </div>
      <div className="row">
        <label className="check"><input type="checkbox" checked={ask} onChange={(e) => setAsk(e.target.checked)} />Ask me clarifying questions</label>
        <label className="check"><input type="checkbox" checked={deep} onChange={(e) => setDeep(e.target.checked)} />Allow a deep search (asks before spending)</label>
      </div>
      <div><button className="primary" type="submit" disabled={busy || idea.title.trim().length < 3}>Get a verdict</button></div>
    </form>
  )
}

export function RunResult({ runId, onWhatIf }: { runId: string; onWhatIf: (card: Card, proposalId: string) => void }) {
  const { run, events } = useRun(runId)
  const card = run?.result && run.result.verdict ? (run.result as Card) : null
  return (
    <div className="stack">
      <RunView run={run} events={events} />
      {card && run?.kind !== 'discover' && <VerdictCard card={card} onWhatIf={(pid) => onWhatIf(card, pid)} />}
    </div>
  )
}

export function ValidateView() {
  const [runId, setRunId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function start(idea: Idea, ask: boolean, deep: boolean) {
    setBusy(true)
    setError(null)
    try {
      setRunId((await api.validate(idea, ask, deep)).run_id)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function whatif(card: Card, proposalId: string) {
    try {
      setRunId((await api.whatif(card.idea_id, card.version, proposalId)).run_id)
    } catch (e) {
      setError((e as Error).message)
    }
  }

  const { run, events } = useRun(runId)
  const card = run?.result && run.result.verdict ? (run.result as Card) : null
  return (
    <div className="stack">
      <div className="split">
        <IdeaForm onSubmit={start} busy={busy} />
        <div className="stack">
          {error && <div className="error" role="alert">{error}</div>}
          {runId ? <RunView run={run} events={events} /> : (
            <div className="card flat stack">
              <h3>What you get</h3>
              <p className="muted">A verdict from fixed, tested rules, not from a language model: four hard gates, six scores with
                the evidence behind each, how stable the verdict is, and the smallest change that would make it GO.</p>
            </div>
          )}
        </div>
      </div>
      {card && <VerdictCard key={`${card.idea_id}-${card.version}`} card={card} onWhatIf={(pid) => whatif(card, pid)} />}
    </div>
  )
}
