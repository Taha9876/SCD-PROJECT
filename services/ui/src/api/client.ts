import type { Card, Idea, IdeaSummary, Profile, RunEvent, RunStatus } from './types'

declare global {
  interface Window {
    __IDEAGATE_CONFIG__?: { apiBaseUrl?: string }
  }
}

const TOKEN_KEY = 'ideagate.token'

export function apiBase(): string {
  return (window.__IDEAGATE_CONFIG__?.apiBaseUrl ?? '/api').replace(/\/$/, '')
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
  }
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY)
}

export function setToken(token: string | null): void {
  if (token) localStorage.setItem(TOKEN_KEY, token)
  else localStorage.removeItem(TOKEN_KEY)
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  const token = getToken()
  if (token) headers.Authorization = `Bearer ${token}`
  const resp = await fetch(`${apiBase()}${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) })
  if (resp.status === 401 && token) setToken(null)
  if (!resp.ok) {
    let detail = resp.statusText
    try {
      const data = await resp.json()
      detail = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail)
    } catch {
      /* not JSON */
    }
    throw new ApiError(resp.status, detail)
  }
  return (resp.status === 204 ? undefined : await resp.json()) as T
}

export const api = {
  register: (email: string, password: string) =>
    request<{ access_token: string }>('POST', '/auth/register', { email, password }),
  login: (email: string, password: string) =>
    request<{ access_token: string }>('POST', '/auth/login', { email, password }),
  profile: () => request<Profile>('GET', '/profile'),
  saveProfile: (p: Profile) => request<Profile>('PUT', '/profile', p),
  discover: (wish: string, n: number) => request<{ run_id: string }>('POST', '/discover', { wish: wish || null, n }),
  validate: (idea: Idea, askQuestions: boolean, deepSearch: boolean) =>
    request<{ run_id: string }>('POST', '/validate', { idea, ask_questions: askQuestions, deep_search: deepSearch }),
  run: (id: string) => request<RunStatus>('GET', `/runs/${id}`),
  events: (id: string, after: number) => request<RunEvent[]>('GET', `/runs/${id}/events/list?after=${after}`),
  answer: (id: string, answer: string) => request('POST', `/runs/${id}/answer`, { answer }),
  approve: (id: string, approve: boolean) => request('POST', `/runs/${id}/approve`, { approve }),
  ideas: () => request<IdeaSummary[]>('GET', '/ideas'),
  idea: (id: string) => request<{ id: string; title: string; versions: { version: number; idea: Idea; change_note: string; verdict: (Card['verdict'] & { card?: Card }) | null }[] }>('GET', `/ideas/${id}`),
  challenge: (ideaId: string, version: number, dimension: string, claim?: string) =>
    request<{ outcome: 'defended' | 'removed'; check: { reason: string; support: number }; verdict: Card['verdict'] }>(
      'POST', `/ideas/${ideaId}/challenge`, { version, dimension, claim: claim || null }),
  whatif: (ideaId: string, version: number, proposalId: string) =>
    request<{ run_id: string }>('POST', `/ideas/${ideaId}/whatif`, { version, proposal_id: proposalId }),
  compare: (a: string, b: string) => request<CompareResult>('GET', `/compare?a=${a}&b=${b}`),
  evidence: (id: string) => request<import('./types').EvidenceItem>('GET', `/evidence/${encodeURIComponent(id)}`),
  ops: () => request<OpsData>('GET', '/ops/dashboard'),
}

export function eventStream(runId: string, after: number, onEvent: (e: RunEvent) => void, onEnd: () => void): () => void {
  const token = getToken() ?? ''
  const source = new EventSource(`${apiBase()}/runs/${runId}/events?after=${after}&token=${encodeURIComponent(token)}`)
  const types = ['run', 'state', 'substate', 'tool_call', 'decision', 'pause', 'cache']
  const handler = (msg: MessageEvent) => onEvent(JSON.parse(msg.data) as RunEvent)
  types.forEach((t) => source.addEventListener(t, handler as EventListener))
  source.addEventListener('end', () => {
    source.close()
    onEnd()
  })
  source.onerror = () => {
    source.close()
    onEnd()
  }
  return () => source.close()
}

export interface CompareSide {
  idea_id: string
  title: string
  version: number
  verdict: string
  stability: string
  score: number | null
  confidence: number
  dimensions: Record<string, { score: number | null; confidence: number; evidence_ids: string[] }>
}

export interface CompareResult {
  a: CompareSide
  b: CompareSide
  diff: Record<string, number | null>
}

export interface OpsData {
  runs: { run_id: string; kind: string | null; cost_usd: number; steps: number; errors: number; ts: string }[]
  cost_per_verdict: number
  per_agent: { agent: string; steps: number; mean_latency_ms: number; cost_usd: number }[]
  cache: { hits: number; misses: number; hit_rate: number }
  fallbacks: number
  approvals: { approved: number; declined: number }
  blocked_injections: number
  verdicts: Record<string, number>
  drift: { status: string; alerts: string[]; generated_at: string } | null
}
