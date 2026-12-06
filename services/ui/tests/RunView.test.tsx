import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { RunStatus } from '../src/api/types'
import { RunView } from '../src/components/RunView'
import { mockFetch } from './fixtures'

function run(overrides: Partial<RunStatus> = {}): RunStatus {
  return {
    run_id: 'run_1', kind: 'validate', status: 'running', state: 'scorers', result: null, error: null, pending: null,
    budget: { spent_usd: 0.004, limit_usd: 0.02, tokens: 0, pages: 0, steps: 12 }, ...overrides,
  }
}

describe('RunView (U3, U4, U5)', () => {
  it('shows the running state, tool calls and spend live', () => {
    const events = [
      { seq: 1, ts: '2026-12-06T10:00:00Z', type: 'state' as const, state: 'scorers', spend: { spent_usd: 0, limit_usd: 0.02 } },
      { seq: 2, ts: '2026-12-06T10:00:01Z', type: 'tool_call' as const, state: 'scorers', spend: { spent_usd: 0.004, limit_usd: 0.02 },
        agent: 'validators', tool: 'validators/scores', status: 'started' },
    ]
    render(<RunView run={run()} events={events} />)
    expect(screen.getByText('scorers', { selector: '.now' })).toBeInTheDocument()
    expect(screen.getByText(/spend \$0.0040 of \$0.020/)).toBeInTheDocument()
    expect(screen.getByText(/validators calls validators\/scores · started/)).toBeInTheDocument()
    expect(screen.getByText('validators', { selector: 'b' })).toBeInTheDocument()
  })

  it('asks a clarifying question, showing which verdict each answer leads to, and sends the answer', async () => {
    const calls = mockFetch({ 'POST /runs/run_1/answer': { status: 'resumed' } })
    render(<RunView events={[]} run={run({ status: 'awaiting_answer', pending: {
      kind: 'question', key: 'scope', question: 'How big is the first version?', idea: 'Invoice tracker',
      options: [{ value: 'mvp', label: 'A small MVP', leads_to: 'GO' }, { value: 'full', label: 'Everything', leads_to: 'NO-GO' }],
    } })} />)
    expect(screen.getByText('How big is the first version?')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /A small MVP/ }))
    expect(calls[0]).toMatchObject({ method: 'POST', body: { answer: 'mvp' } })
  })

  it('states the cost and waits for approval before going over budget', async () => {
    const calls = mockFetch({ 'POST /runs/run_1/approve': { status: 'declined' } })
    render(<RunView events={[]} run={run({ status: 'awaiting_approval', pending: {
      kind: 'approval', action: 'deep_search', estimate_usd: 0.0249, reason: 'would reach $0.029, over its $0.020 budget',
      detail: 'Only 1 relevant card on 1 platform.',
    } })} />)
    expect(screen.getByText(/Approve a deep search\? About \$0.025/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Decline/ }))
    expect(calls[0]).toMatchObject({ method: 'POST', body: { approve: false } })
  })
})
