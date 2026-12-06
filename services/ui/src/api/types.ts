// Mirrors ideagate_common/schemas.py (guide Section 2). Kept by hand and small:
// the UI reads these records, it never computes a verdict.

export type Dimension = 'demand_pain' | 'competition' | 'differentiation' | 'feasibility' | 'risk' | 'learning'
export type VerdictLabel = 'GO' | 'PIVOT' | 'NO-GO' | 'INSUFFICIENT_EVIDENCE'
export type Stability = 'STABLE' | 'BORDERLINE'
export type Goal = 'startup' | 'portfolio' | 'course_project'
export type Compute = 'laptop' | 'free_gpu' | 'paid'

export const DIMENSIONS: Dimension[] = ['demand_pain', 'competition', 'differentiation', 'feasibility', 'risk', 'learning']
export const DIMENSION_LABEL: Record<Dimension, string> = {
  demand_pain: 'Demand and pain',
  competition: 'Competition',
  differentiation: 'Differentiation',
  feasibility: 'Feasibility for you',
  risk: 'Risk',
  learning: 'Learning and portfolio',
}

export interface Profile {
  user_id?: string
  skills: string[]
  hours_per_week: number
  weeks_available: number
  team_size: number
  compute: Compute
  goal: Goal
  interests: string[]
  learning_goals: string[]
  version?: number
}

export interface Idea {
  id?: string | null
  version?: number
  title: string
  one_liner: string
  problem: string
  customer: string
  core_features: string[]
  niche?: string | null
  assumptions?: Record<string, string>
  gap_evidence_ids?: string[]
  source?: 'own' | 'generated'
}

export interface DimensionScore {
  dimension: Dimension
  score: number | null
  confidence: number
  evidence_ids: string[]
  features: Record<string, unknown>
  reason: string
  rubric_version: string
  model: string
  abstained: boolean
  adjustments: { reason: string; delta_score: number; delta_confidence: number }[]
}

export interface WhatIfChange {
  change: string
  dimension: Dimension | null
  from_score: number | null
  to_score: number | null
  new_score: number
  new_verdict: VerdictLabel
  stable: boolean
}

export interface Verdict {
  idea_id: string | null
  version: number
  run_id: string | null
  verdict: VerdictLabel
  stability: Stability
  score: number | null
  confidence: number
  gates: Record<string, 'pass' | 'fail' | 'skipped'>
  gate_notes: Record<string, string>
  weights: Record<string, number>
  thresholds: { T_go: number; T_no: number; floor: number }
  scores: DimensionScore[]
  weakest_dimension: Dimension | null
  what_would_make_go: WhatIfChange[]
  sensitivity: { runs: number; flipped: number; flips: { perturbation: string; score: number; verdict: VerdictLabel }[] }
  reasons: string[]
  missing: string[]
  versions: Record<string, string>
}

export interface EvidenceItem {
  evidence_id: string
  card_id: string
  quote: string
  source: string
  url: string
  card_name: string
  kind: string
  published_at?: string | null
  score: number
  flags: string[]
}

export interface Objection {
  objection_id: string
  dimension: Dimension
  text: string
  evidence_ids: string[]
  severity: 'minor' | 'major' | 'fatal'
  accepted: boolean | null
}

export interface Proposal {
  proposal_id: string
  dimension: Dimension
  change: string
  target?: WhatIfChange
}

export interface Card {
  idea_id: string
  version: number
  idea: Idea
  verdict: Verdict
  initial?: { verdict: VerdictLabel; score: number | null }
  objections: Objection[]
  proposals: Proposal[]
  questions: { key: string; question: string; answer: string }[]
  evidence: Partial<Record<Dimension, EvidenceItem[]>>
  niche?: { name: string; status: string; growth?: number } | null
  gaps?: { title: string; statement: string }[]
  nearest_products?: { name: string; summary: string; similarity: number; url: string }[]
  cache_hit: boolean
  whatif?: { from_version: number; change: string; before: { verdict: VerdictLabel | null; score: number | null } }
}

export interface PendingQuestion {
  kind: 'question'
  key: string
  question: string
  idea: string
  options: { value: string; label: string; leads_to: VerdictLabel }[]
}

export interface PendingApproval {
  kind: 'approval'
  action: string
  estimate_usd: number
  reason: string
  detail: string
}

export interface RunStatus {
  run_id: string
  kind: 'validate' | 'discover' | 'whatif'
  status: 'queued' | 'running' | 'awaiting_answer' | 'awaiting_approval' | 'done' | 'failed'
  state: string
  budget: { spent_usd: number; limit_usd: number; tokens: number; pages: number; steps: number }
  result: (Card & { ranked?: RankedIdea[]; cards?: Card[] }) | null
  error: string | null
  pending: PendingQuestion | PendingApproval | null
}

export interface RunEvent {
  seq: number
  ts: string
  type: 'run' | 'state' | 'substate' | 'tool_call' | 'decision' | 'pause' | 'cache'
  state: string
  spend: { spent_usd: number; limit_usd: number }
  [key: string]: unknown
}

export interface RankedIdea {
  rank: number
  idea_id: string
  title: string
  one_liner: string
  niche: string | null
  verdict: VerdictLabel
  stability: Stability
  score: number | null
  reason: string
  gap_evidence_ids: string[]
}

export interface IdeaSummary {
  id: string
  title: string
  source: 'own' | 'generated'
  versions: number
  latest: { version: number; verdict: (Verdict & { card?: Card }) | null } | null
}
