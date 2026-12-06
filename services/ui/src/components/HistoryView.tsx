import { useEffect, useState } from 'react'
import { api, type CompareResult } from '../api/client'
import type { Card, IdeaSummary } from '../api/types'
import { DIMENSION_LABEL, DIMENSIONS } from '../api/types'
import { VerdictCard, VerdictPill } from './VerdictCard'

export function CompareChart({ data }: { data: CompareResult }) {
  return (
    <section className="card stack" aria-label="Comparison">
      <div className="section-head">
        <h2>Compare on all six dimensions</h2>
        <div className="legend">
          <span><i style={{ background: 'var(--series-1)' }} />{data.a.title}</span>
          <span><i style={{ background: 'var(--series-2)' }} />{data.b.title}</span>
        </div>
      </div>
      <div className="grid-2">
        {[data.a, data.b].map((s) => (
          <div key={s.idea_id} className="row">
            <b>{s.title}</b><VerdictPill verdict={s.verdict as Card['verdict']['verdict']} />
            <span className="badge">{s.score === null ? '—' : s.score.toFixed(1)}</span>
          </div>
        ))}
      </div>
      <table>
        <thead><tr><th>Dimension</th><th style={{ width: '45%' }}>Scores (0 to 5)</th><th className="num">A</th><th className="num">B</th><th className="num">A − B</th></tr></thead>
        <tbody>
          {DIMENSIONS.map((d) => {
            const a = data.a.dimensions[d]?.score ?? null
            const b = data.b.dimensions[d]?.score ?? null
            return (
              <tr key={d}>
                <td>{DIMENSION_LABEL[d]}</td>
                <td>
                  <div className="pair" title={`${data.a.title}: ${a ?? 'n/a'} · ${data.b.title}: ${b ?? 'n/a'}`}>
                    <div className="bar"><i style={{ width: `${((a ?? 0) / 5) * 100}%` }} /></div>
                    <div className="bar b"><i style={{ width: `${((b ?? 0) / 5) * 100}%` }} /></div>
                  </div>
                </td>
                <td className="num">{a === null ? '—' : a.toFixed(1)}</td>
                <td className="num">{b === null ? '—' : b.toFixed(1)}</td>
                <td className="num">{data.diff[d] === null ? '—' : (data.diff[d]! > 0 ? '+' : '') + data.diff[d]!.toFixed(1)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </section>
  )
}

export function HistoryView() {
  const [ideas, setIdeas] = useState<IdeaSummary[] | null>(null)
  const [selected, setSelected] = useState<string[]>([])
  const [compare, setCompare] = useState<CompareResult | null>(null)
  const [detail, setDetail] = useState<Card | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => { api.ideas().then(setIdeas).catch((e) => setError(e.message)) }, [])

  async function openIdea(id: string) {
    const full = await api.idea(id)
    const latest = [...full.versions].reverse().find((v) => v.verdict)
    const card = latest?.verdict?.card
    if (card) setDetail({ ...card, verdict: latest!.verdict! })
  }

  async function runCompare() {
    setError(null)
    try {
      setCompare(await api.compare(selected[0], selected[1]))
    } catch (e) {
      setError((e as Error).message)
    }
  }

  const toggle = (id: string) => setSelected((s) => s.includes(id) ? s.filter((x) => x !== id) : [...s.slice(-1), id])

  return (
    <div className="stack">
      <section className="card stack" aria-label="History">
        <div className="section-head">
          <h2>Your ideas and versions</h2>
          <button disabled={selected.length !== 2} onClick={runCompare}>Compare selected ({selected.length}/2)</button>
        </div>
        {error && <div className="error" role="alert">{error}</div>}
        {!ideas && !error && <p className="muted">Loading…</p>}
        {ideas?.length === 0 && <p className="muted">No ideas yet. Validate one or run Discover.</p>}
        {ideas && ideas.length > 0 && (
          <table>
            <thead><tr><th /><th>Idea</th><th>Source</th><th className="num">Versions</th><th>Latest verdict</th><th /></tr></thead>
            <tbody>
              {ideas.map((i) => (
                <tr key={i.id}>
                  <td><input type="checkbox" aria-label={`select ${i.title}`} checked={selected.includes(i.id)} onChange={() => toggle(i.id)} /></td>
                  <td>{i.title}</td>
                  <td className="faint">{i.source}</td>
                  <td className="num">{i.versions}</td>
                  <td>{i.latest?.verdict ? <VerdictPill verdict={i.latest.verdict.verdict} /> : <span className="faint">none yet</span>}</td>
                  <td><button className="small" onClick={() => openIdea(i.id)}>Open</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
      {compare && <CompareChart data={compare} />}
      {detail && <VerdictCard card={detail} />}
    </div>
  )
}
