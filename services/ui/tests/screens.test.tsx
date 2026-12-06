import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AuthScreen } from '../src/components/AuthScreen'
import { CompareChart } from '../src/components/HistoryView'
import { ProfilePanel } from '../src/components/ProfilePanel'
import { mockFetch } from './fixtures'

describe('AuthScreen (U1)', () => {
  it('logs in, stores the token and reports success', async () => {
    mockFetch({ 'POST /auth/login': { access_token: 'tok-123' } })
    const onAuth = vi.fn()
    render(<AuthScreen onAuth={onAuth} />)
    await userEvent.type(screen.getByLabelText('Email'), 'a@example.com')
    await userEvent.type(screen.getByLabelText('Password'), 'long-password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(onAuth).toHaveBeenCalled()
    expect(localStorage.getItem('ideagate.token')).toBe('tok-123')
  })

  it('shows the error from a failed login', async () => {
    mockFetch({ 'POST /auth/login': new Response(JSON.stringify({ detail: 'wrong email or password' }), { status: 401 }) })
    render(<AuthScreen onAuth={() => {}} />)
    await userEvent.type(screen.getByLabelText('Email'), 'a@example.com')
    await userEvent.type(screen.getByLabelText('Password'), 'long-password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('wrong email or password')
  })
})

describe('ProfilePanel (U1)', () => {
  it('loads, edits and saves the profile as a new version', async () => {
    const profile = { skills: ['python'], hours_per_week: 10, weeks_available: 12, team_size: 2, compute: 'laptop',
      goal: 'portfolio', interests: [], learning_goals: [], version: 3 }
    const calls = mockFetch({ 'GET /profile': profile, 'PUT /profile': { ...profile, skills: ['python', 'react'], version: 4 } })
    render(<ProfilePanel />)
    expect(await screen.findByText(/version 3 · 240 hours available/)).toBeInTheDocument()
    const input = screen.getByPlaceholderText(/python, react/)
    await userEvent.type(input, 'React{enter}')
    await userEvent.click(screen.getByRole('button', { name: 'Save profile' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Saved as version 4')
    const put = calls.find((c) => c.method === 'PUT')
    expect(put?.body).toMatchObject({ skills: ['python', 'react'] })
  })
})

describe('CompareChart (U9)', () => {
  it('compares two ideas on all six dimensions with a legend', () => {
    const dims = (v: number) => Object.fromEntries(['demand_pain', 'competition', 'differentiation', 'feasibility', 'risk', 'learning']
      .map((d) => [d, { score: v, confidence: 0.7, evidence_ids: [] }]))
    render(<CompareChart data={{
      a: { idea_id: 'a', title: 'Idea A', version: 1, verdict: 'GO', stability: 'STABLE', score: 72, confidence: 0.8, dimensions: dims(4) },
      b: { idea_id: 'b', title: 'Idea B', version: 2, verdict: 'PIVOT', stability: 'STABLE', score: 60, confidence: 0.7, dimensions: dims(3) },
      diff: { demand_pain: 1, competition: 1, differentiation: 1, feasibility: 1, risk: 1, learning: 1 },
    }} />)
    expect(screen.getAllByText('+1.0')).toHaveLength(6)
    expect(screen.getAllByText('Idea A').length).toBeGreaterThanOrEqual(2)
    expect(screen.getByText('Learning and portfolio')).toBeInTheDocument()
  })
})
