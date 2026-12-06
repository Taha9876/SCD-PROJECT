import { useEffect, useState } from 'react'
import { api, type OpsData } from '../api/client'

export function OpsView() {
  const [d, setD] = useState<OpsData | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    const load = () => api.ops().then(setD).catch((e) => setError(e.message))
    void load()
    const t = setInterval(load, 15000)
    return () => clearInterval(t)
  }, [])
  if (error) return <div className="error">{error}</div>
  if (!d) return <div className="card">Loading operations data…</div>
  const max = Math.max(1, ...d.per_agent.map((a) => a.mean_latency_ms))
  return (
    <div className="stack">
      <section className="tiles" aria-label="Operations summary">
        <div className="tile"><div className="l">Cost per verdict</div><div className="v">${d.cost_per_verdict.toFixed(4)}</div></div>
        <div className="tile"><div className="l">Cache hit rate</div><div className="v">{Math.round(d.cache.hit_rate * 100)}%</div></div>
        <div className="tile"><div className="l">Scorer fallbacks</div><div className="v">{d.fallbacks}</div></div>
        <div className="tile"><div className="l">Approvals (yes / no)</div><div className="v">{d.approvals.approved} / {d.approvals.declined}</div></div>
        <div className="tile"><div className="l">Blocked injections</div><div className="v">{d.blocked_injections}</div></div>
      </section>
      <section className="card stack" aria-label="Latency per agent">
        <div className="section-head"><h2>Mean latency per agent</h2><span className="faint">milliseconds per step, from traces</span></div>
        <table>
          <tbody>
            {d.per_agent.map((a) => (
              <tr key={a.agent} title={`${a.steps} steps · $${a.cost_usd.toFixed(4)}`}>
                <td style={{ width: 180 }}>{a.agent}</td>
                <td><div className="bar"><i style={{ width: `${(a.mean_latency_ms / max) * 100}%` }} /></div></td>
                <td className="num" style={{ width: 90 }}>{Math.round(a.mean_latency_ms)} ms</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <section className="card stack" aria-label="Drift">
        <h2>Drift</h2>
        {d.drift ? (
          <>
            <p><b>{d.drift.status === 'ok' ? '✓ No drift alerts' : '⚠ Needs attention'}</b> <span className="faint">{d.drift.generated_at.slice(0, 16).replace('T', ' ')}</span></p>
            <ul>{d.drift.alerts.map((a) => <li key={a}>{a}</li>)}</ul>
          </>
        ) : <p className="muted">No drift report yet; one is written after every ingestion.</p>}
        <p className="faint">Full dashboard: AgenticOps service <span className="mono">/dashboard</span></p>
      </section>
    </div>
  )
}
