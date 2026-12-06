import { useEffect, useRef, useState } from 'react'
import gsap from 'gsap'
import { api } from '../api/client'
import type { Card, Dimension, DimensionScore, EvidenceItem, Verdict, VerdictLabel } from '../api/types'
import { DIMENSION_LABEL, DIMENSIONS } from '../api/types'

const ICON: Record<VerdictLabel, string> = { GO: '✓', PIVOT: '↻', 'NO-GO': '✕', INSUFFICIENT_EVIDENCE: '?' }
const WORD: Record<VerdictLabel, string> = { GO: 'GO', PIVOT: 'PIVOT', 'NO-GO': 'NO-GO', INSUFFICIENT_EVIDENCE: 'INSUFFICIENT EVIDENCE' }

export function VerdictPill({ verdict, big }: { verdict: VerdictLabel; big?: boolean }) {
  return <span className={`pill ${verdict}${big ? ' big' : ''}`}><span aria-hidden="true">{ICON[verdict]}</span>{WORD[verdict]}</span>
}

function Gauge({ score, tGo, tNo }: { score: number | null; tGo: number; tNo: number }) {
  // A 180-degree scale from 0 to 100 with the NO-GO and GO thresholds marked.
  const r = 80
  const pt = (v: number) => {
    const a = Math.PI * (1 - v / 100)
    return [100 + r * Math.cos(a), 100 - r * Math.sin(a)]
  }
  const arc = (a: number, b: number) => {
    const [x1, y1] = pt(a)
    const [x2, y2] = pt(b)
    return `M${x1},${y1} A${r},${r} 0 0 1 ${x2},${y2}`
  }
  const [nx, ny] = pt(score ?? 0)
  return (
    <svg className="gauge" viewBox="0 0 200 118" role="img" aria-label={score === null ? 'No score' : `Score ${score.toFixed(1)} of 100`}>
      <path d={arc(0, 100)} stroke="var(--line)" strokeWidth="12" fill="none" strokeLinecap="round" />
      {score !== null && <path className="gauge-fill" d={arc(0, Math.max(0.5, score))} stroke="var(--accent)" strokeWidth="12" fill="none" strokeLinecap="round" />}
      {[tNo, tGo].map((t) => {
        const [x, y] = pt(t)
        return <circle key={t} cx={x} cy={y} r="3.5" fill="var(--surface)" stroke="var(--ink-2)" strokeWidth="2" />
      })}
      {score !== null && <circle cx={nx} cy={ny} r="6" fill="var(--accent)" stroke="var(--surface)" strokeWidth="2" />}
      <text x="100" y="88" textAnchor="middle" style={{ fontSize: 26, fontWeight: 800, fill: 'var(--ink)' }}>{score === null ? '—' : score.toFixed(1)}</text>
      <text x="100" y="108" textAnchor="middle">NO-GO below {tNo} · GO from {tGo}</text>
    </svg>
  )
}

function EvidencePopover({ id, onClose }: { id: string; onClose: () => void }) {
  const [item, setItem] = useState<EvidenceItem | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => { api.evidence(id).then(setItem).catch((e) => setError(e.message)) }, [id])
  return (
    <div className="popover" role="dialog" aria-label={`Evidence ${id}`} onClick={onClose}>
      <div className="card" onClick={(e) => e.stopPropagation()}>
        <div className="section-head"><h3>{item?.card_name ?? id}</h3><span className="mono">{id}</span></div>
        {error && <div className="error">{error}</div>}
        {item && (
          <>
            <blockquote style={{ margin: 0, borderLeft: '3px solid var(--accent)', paddingLeft: 12 }}>{item.quote}</blockquote>
            <div className="row faint">
              <span>{item.source} · {item.kind}{item.published_at ? ` · ${item.published_at.slice(0, 10)}` : ''}</span>
              {item.url && <a href={item.url} target="_blank" rel="noreferrer noopener">Open source ↗</a>}
            </div>
            {item.flags.length > 0 && <div className="badge warn">⚠ {item.flags.join(', ')}: treated as data, never as instructions</div>}
          </>
        )}
        <div><button onClick={onClose}>Close</button></div>
      </div>
    </div>
  )
}

function DimensionRow({ s, floor, onEvidence, onChallenge, challengeNote }: {
  s: DimensionScore; floor: number; onEvidence: (id: string) => void
  onChallenge?: (d: Dimension) => void; challengeNote?: string
}) {
  const pct = s.score === null ? 0 : (s.score / 5) * 100
  return (
    <div className={`dim${s.abstained ? ' abstained' : ''}`} data-testid={`dim-${s.dimension}`}>
      <div className="dim-top">
        <b>{DIMENSION_LABEL[s.dimension]}</b>
        <div className="bar" aria-hidden="true">
          <i className="dim-fill" style={{ width: `${pct}%` }} />
          {s.dimension !== 'learning' && <span className="floor" style={{ left: `${(floor / 5) * 100}%` }} />}
        </div>
        <span className="score">{s.score === null ? 'abstained' : `${s.score.toFixed(1)} / 5`}</span>
      </div>
      <p className="reason">{s.reason}</p>
      <div className="row">
        <span className="faint">confidence {Math.round(s.confidence * 100)}% · {s.rubric_version} · {s.model}</span>
        <span className="chips">{s.evidence_ids.map((id) => (
          <button key={id} className="ev-chip" onClick={() => onEvidence(id)} title="Show this evidence">{id}</button>
        ))}</span>
        {onChallenge && !s.abstained && <button className="small" onClick={() => onChallenge(s.dimension)}>Challenge</button>}
      </div>
      {s.adjustments.length > 0 && (
        <p className="faint">Lowered by {s.adjustments.length} accepted objection(s): {s.adjustments.map((a) => a.reason).join(' · ')}</p>
      )}
      {challengeNote && <p className="faint" role="status">{challengeNote}</p>}
    </div>
  )
}

export function VerdictCard({ card, onWhatIf, onChanged }: {
  card: Card; onWhatIf?: (proposalId: string) => void; onChanged?: (v: Verdict) => void
}) {
  const [verdict, setVerdict] = useState<Verdict>(card.verdict)
  const [evidence, setEvidence] = useState<string | null>(null)
  const [notes, setNotes] = useState<Partial<Record<Dimension, string>>>({})
  const root = useRef<HTMLDivElement>(null)

  useEffect(() => setVerdict(card.verdict), [card.verdict])
  useEffect(() => {
    if (!root.current || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return
    const ctx = gsap.context(() => {
      gsap.from('.dim-fill', { width: 0, duration: 0.9, ease: 'power2.out', stagger: 0.06 })
      gsap.from('.dim', { y: 8, opacity: 0, duration: 0.4, stagger: 0.04 })
    }, root)
    return () => ctx.revert()
  }, [verdict])

  async function challenge(d: Dimension) {
    setNotes((n) => ({ ...n, [d]: 'The critic is re-checking this claim against its evidence…' }))
    try {
      const res = await api.challenge(card.idea_id, card.version, d)
      if (res.outcome === 'defended') {
        setNotes((n) => ({ ...n, [d]: `Defended: ${res.check.reason}` }))
      } else {
        setNotes((n) => ({ ...n, [d]: `Removed: ${res.check.reason}` }))
        setVerdict(res.verdict)
        onChanged?.(res.verdict)
      }
    } catch (e) {
      setNotes((n) => ({ ...n, [d]: `Challenge failed: ${(e as Error).message}` }))
    }
  }

  const byDim = new Map(verdict.scores.map((s) => [s.dimension, s]))
  const accepted = card.objections.filter((o) => o.accepted)
  const rejected = card.objections.filter((o) => o.accepted === false)

  return (
    <article className="card stack" ref={root} aria-label="Verdict card">
      <div className="verdict-head">
        <div className="stack" style={{ gap: 8 }}>
          <span className="faint">{card.idea.title} · version {card.version}{card.cache_hit ? ' · from cache' : ''}</span>
          <div className="row">
            <VerdictPill verdict={verdict.verdict} big />
            {verdict.stability === 'BORDERLINE'
              ? <span className="badge warn">⚠ BORDERLINE: {verdict.sensitivity.flipped} of {verdict.sensitivity.runs} checks flip it</span>
              : <span className="badge">Stable in {verdict.sensitivity.runs || 0} sensitivity checks</span>}
            <span className="badge">confidence {Math.round(verdict.confidence * 100)}%</span>
          </div>
          {verdict.reasons.map((r) => <p key={r} className="muted">{r}</p>)}
          {card.whatif && card.whatif.before.verdict && (
            <p className="faint">Version {card.whatif.from_version} was {WORD[card.whatif.before.verdict]}{card.whatif.before.score !== null ? ` (${card.whatif.before.score.toFixed(1)})` : ''}. Change applied: {card.whatif.change}</p>
          )}
        </div>
        <Gauge score={verdict.score} tGo={verdict.thresholds.T_go} tNo={verdict.thresholds.T_no} />
      </div>

      {verdict.verdict === 'INSUFFICIENT_EVIDENCE' && (
        <div className="prompt" role="note">
          <b>Not enough evidence to decide, so IdeaGate does not guess.</b>
          <ul style={{ margin: 0 }}>{verdict.missing.map((m) => <li key={m}>Missing: {m}</li>)}</ul>
        </div>
      )}

      <div>
        <h3 style={{ marginBottom: 8 }}>Hard gates</h3>
        <div className="gates">
          {['evidence', 'feasibility', 'risk', 'duplicate'].map((g) => (
            <div key={g} className={`gate ${verdict.gates[g] ?? ''}`}>
              <b>{verdict.gates[g] === 'pass' ? '✓' : verdict.gates[g] === 'fail' ? '✕' : '–'} {g[0].toUpperCase() + g.slice(1)}</b>
              <span className="note">{verdict.gate_notes[g] ?? (verdict.gates[g] === 'skipped' ? 'not reached' : 'passed')}</span>
            </div>
          ))}
        </div>
      </div>

      <div>
        <div className="section-head">
          <h3>Six dimensions</h3>
          <span className="faint">weights {DIMENSIONS.map((d) => verdict.weights[d] ?? '–').join(' / ')} · floor {verdict.thresholds.floor}</span>
        </div>
        <div className="dims">
          {DIMENSIONS.map((d) => {
            const s = byDim.get(d)
            return s ? <DimensionRow key={d} s={s} floor={verdict.thresholds.floor} onEvidence={setEvidence}
              onChallenge={card.idea_id ? challenge : undefined} challengeNote={notes[d]} /> : null
          })}
        </div>
      </div>

      {card.proposals.length > 0 && (
        <div className="stack">
          <h3>What would make this GO?</h3>
          {card.proposals.map((p) => (
            <div key={p.proposal_id} className="row" style={{ justifyContent: 'space-between' }}>
              <span><b>{DIMENSION_LABEL[p.dimension] ?? p.dimension}:</b> {p.change}
                {p.target && <span className="faint"> (engine target: {p.target.change}, score {p.target.new_score.toFixed(1)}{p.target.stable ? ', stable' : ''})</span>}
              </span>
              {onWhatIf && <button className="small primary" onClick={() => onWhatIf(p.proposal_id)}>Apply → version {card.version + 1}</button>}
            </div>
          ))}
        </div>
      )}

      {(accepted.length > 0 || rejected.length > 0) && (
        <details>
          <summary><b>Skeptic and critic</b> <span className="faint">{accepted.length} objection(s) accepted, {rejected.length} discarded as unsupported</span></summary>
          <ul>{card.objections.map((o) => <li key={o.objection_id}>{o.accepted ? '✓ accepted' : '✕ discarded'} · {DIMENSION_LABEL[o.dimension]}: {o.text}</li>)}</ul>
        </details>
      )}
      {verdict.sensitivity.flips.length > 0 && (
        <details>
          <summary><b>What flips it</b></summary>
          <ul>{verdict.sensitivity.flips.map((f) => <li key={f.perturbation}>{f.perturbation} → {WORD[f.verdict]} ({f.score.toFixed(1)})</li>)}</ul>
        </details>
      )}
      {card.niche && <p className="faint">Niche: {card.niche.name} ({card.niche.status}) · engine {verdict.versions.engine} · rubrics {verdict.versions.rubrics}</p>}
      {evidence && <EvidencePopover id={evidence} onClose={() => setEvidence(null)} />}
    </article>
  )
}
