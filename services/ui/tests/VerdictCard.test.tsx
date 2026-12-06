import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { VerdictCard } from '../src/components/VerdictCard'
import { card, mockFetch, verdict } from './fixtures'

describe('VerdictCard (U6, U7, U8, U10)', () => {
  it('shows the verdict, stability, the four gates and six scored dimensions with evidence links', () => {
    const { container } = render(<VerdictCard card={card()} />)
    expect(screen.getByText('GO', { selector: '.pill.big' })).toBeInTheDocument()
    expect(screen.getByText(/BORDERLINE: 1 of 14 checks flip it/)).toBeInTheDocument()
    const gates = [...container.querySelectorAll('.gate b')].map((b) => b.textContent)
    expect(gates).toEqual(['✓ Evidence', '✓ Feasibility', '✓ Risk', '✓ Duplicate'])
    for (const d of ['demand_pain', 'competition', 'differentiation', 'feasibility', 'risk', 'learning']) {
      const row = screen.getByTestId(`dim-${d}`)
      expect(within(row).getByRole('button', { name: `card_${d}#c0` })).toBeInTheDocument()
    }
    expect(screen.getByText(/weights 15 \/ 15 \/ 15 \/ 25 \/ 10 \/ 20/)).toBeInTheDocument()
    expect(screen.getByLabelText('Score 70.5 of 100')).toBeInTheDocument()
  })

  it('explains INSUFFICIENT EVIDENCE instead of guessing', () => {
    const v = verdict({ verdict: 'INSUFFICIENT_EVIDENCE', score: null, missing: ['2 more independent source(s)', '1 more platform(s)'],
      gates: { evidence: 'fail', feasibility: 'skipped', risk: 'skipped', duplicate: 'skipped' },
      gate_notes: { evidence: 'found 1 source(s) on 1 platform(s); needs 3+ sources on 2+ platforms' } })
    render(<VerdictCard card={card({ verdict: v, proposals: [] })} />)
    expect(screen.getByText(/does not guess/)).toBeInTheDocument()
    expect(screen.getByText('Missing: 2 more independent source(s)')).toBeInTheDocument()
    expect(screen.getByText(/needs 3\+ sources on 2\+ platforms/)).toBeInTheDocument()
  })

  it('offers what would make it GO and applies a proposal', async () => {
    const onWhatIf = vi.fn()
    render(<VerdictCard card={card()} onWhatIf={onWhatIf} />)
    expect(screen.getByText(/Narrow to a less crowded segment/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Apply → version 2/ }))
    expect(onWhatIf).toHaveBeenCalledWith('prop_1')
  })

  it('challenging a claim shows the critic outcome and the recomputed verdict', async () => {
    const calls = mockFetch({
      'POST /ideas/idea_1/challenge': { outcome: 'removed', check: { reason: 'Not supported: matches only 10%', support: 0.1 },
        verdict: verdict({ verdict: 'PIVOT', stability: 'STABLE', score: 64.0 }) },
    })
    render(<VerdictCard card={card()} />)
    const row = screen.getByTestId('dim-demand_pain')
    await userEvent.click(within(row).getByRole('button', { name: 'Challenge' }))
    expect(await screen.findByText(/Removed: Not supported/)).toBeInTheDocument()
    expect(screen.getByText('PIVOT', { selector: '.pill.big' })).toBeInTheDocument()
    expect(calls[0]).toMatchObject({ method: 'POST', body: { version: 1, dimension: 'demand_pain' } })
  })

  it('opens an evidence item with its source link', async () => {
    mockFetch({ 'GET /evidence/': { evidence_id: 'card_risk#c0', card_id: 'card_risk', quote: 'Exporting invoices is slow.',
      source: 'hackernews', url: 'https://news.ycombinator.com/item?id=1', card_name: 'Ask HN', kind: 'complaint', score: 1, flags: [] } })
    render(<VerdictCard card={card()} />)
    await userEvent.click(screen.getByRole('button', { name: 'card_risk#c0' }))
    expect(await screen.findByText('Exporting invoices is slow.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Open source/ })).toHaveAttribute('href', 'https://news.ycombinator.com/item?id=1')
  })
})
