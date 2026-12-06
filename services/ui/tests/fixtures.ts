import type { Card, DimensionScore, Verdict } from '../src/api/types'
import { DIMENSIONS } from '../src/api/types'

export function score(dimension: DimensionScore['dimension'], value: number | null, ids = [`card_${dimension}#c0`]): DimensionScore {
  return {
    dimension, score: value, confidence: 0.8, evidence_ids: value === null ? [] : ids, features: {},
    reason: value === null ? 'No evidence was found for this dimension, so the scorer abstains.' : `Reason for ${dimension} citing [${ids[0]}].`,
    rubric_version: `${dimension}@v1`, model: 'rubric-engine@v1', abstained: value === null, adjustments: [],
  }
}

export function verdict(overrides: Partial<Verdict> = {}): Verdict {
  const values = [3.5, 2.0, 3.0, 4.0, 3.5, 4.5]
  return {
    idea_id: 'idea_1', version: 1, run_id: 'run_1', verdict: 'GO', stability: 'BORDERLINE', score: 70.5, confidence: 0.84,
    gates: { evidence: 'pass', feasibility: 'pass', risk: 'pass', duplicate: 'pass' }, gate_notes: {},
    weights: { demand_pain: 15, competition: 15, differentiation: 15, feasibility: 25, risk: 10, learning: 20 },
    thresholds: { T_go: 70, T_no: 50, floor: 1.5 },
    scores: DIMENSIONS.map((d, i) => score(d, values[i])),
    weakest_dimension: 'competition',
    what_would_make_go: [{ change: 'Raise competition from 2.0 to 3.0', dimension: 'competition', from_score: 2, to_score: 3, new_score: 73.5, new_verdict: 'GO', stable: true }],
    sensitivity: { runs: 14, flipped: 1, flips: [{ perturbation: 'weight feasibility -20%', score: 69.87, verdict: 'PIVOT' }] },
    reasons: ['Weighted score 70.5 (GO needs 70, NO-GO below 50)'], missing: [],
    versions: { engine: 'm11@v1', rubrics: 'r-1234' },
    ...overrides,
  }
}

export function card(overrides: Partial<Card> = {}): Card {
  return {
    idea_id: 'idea_1', version: 1,
    idea: { title: 'Offline invoice tracker', one_liner: 'Track unpaid invoices', problem: '', customer: 'freelancers', core_features: [] },
    verdict: verdict(), objections: [], questions: [], evidence: {}, cache_hit: false,
    proposals: [{ proposal_id: 'prop_1', dimension: 'competition', change: 'Narrow to a less crowded segment: designers who invoice clients.' }],
    ...overrides,
  }
}

export function mockFetch(routes: Record<string, unknown>) {
  const calls: { url: string; method: string; body: unknown }[] = []
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined })
    const key = Object.keys(routes).find((k) => {
      const [m, path] = k.split(' ')
      return m === method && url.includes(path)
    })
    if (!key) return new Response(JSON.stringify({ detail: 'not found' }), { status: 404 })
    const value = routes[key]
    if (value instanceof Response) return value
    return new Response(JSON.stringify(value), { status: 200, headers: { 'Content-Type': 'application/json' } })
  })
  vi.stubGlobal('fetch', fn)
  return calls
}
