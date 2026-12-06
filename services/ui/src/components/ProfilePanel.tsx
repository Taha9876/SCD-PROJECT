import { useEffect, useState } from 'react'
import { api } from '../api/client'
import type { Profile } from '../api/types'

export function ChipInput({ label, values, onChange, placeholder }: {
  label: string; values: string[]; onChange: (v: string[]) => void; placeholder?: string
}) {
  const [draft, setDraft] = useState('')
  const add = () => {
    const v = draft.trim().toLowerCase()
    if (v && !values.includes(v)) onChange([...values, v])
    setDraft('')
  }
  return (
    <label>
      {label}
      <div className="chips">
        {values.map((v) => (
          <span className="chip" key={v}>{v}<button type="button" aria-label={`remove ${v}`} onClick={() => onChange(values.filter((x) => x !== v))}>×</button></span>
        ))}
      </div>
      <input value={draft} placeholder={placeholder} onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ',') { e.preventDefault(); add() } }} onBlur={add} />
    </label>
  )
}

export function ProfilePanel({ onSaved }: { onSaved?: (p: Profile) => void }) {
  const [p, setP] = useState<Profile | null>(null)
  const [saved, setSaved] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => { api.profile().then(setP).catch((e) => setError(e.message)) }, [])
  if (!p) return <div className="card">{error ? <div className="error">{error}</div> : 'Loading profile…'}</div>

  const set = <K extends keyof Profile>(k: K, v: Profile[K]) => setP({ ...p, [k]: v })
  const hours = p.hours_per_week * p.weeks_available * p.team_size

  async function save(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    try {
      const out = await api.saveProfile(p!)
      setP(out)
      setSaved(`Saved as version ${out.version}. New verdicts use it; older ones keep theirs.`)
      onSaved?.(out)
    } catch (err) {
      setError((err as Error).message)
    }
  }

  return (
    <form className="card stack" onSubmit={save} aria-label="Profile">
      <div className="section-head">
        <h2>Your profile</h2>
        <span className="faint">version {p.version} · {hours.toFixed(0)} hours available in total</span>
      </div>
      <div className="grid-2">
        <ChipInput label="Skills you have" values={p.skills} onChange={(v) => set('skills', v)} placeholder="python, react… (Enter to add)" />
        <ChipInput label="Skills you want to learn" values={p.learning_goals} onChange={(v) => set('learning_goals', v)} placeholder="kubernetes, llm…" />
        <ChipInput label="Interests" values={p.interests} onChange={(v) => set('interests', v)} placeholder="education, fintech…" />
        <div className="grid-2" style={{ gap: 10 }}>
          <label>Hours per week<input type="number" min={1} max={100} value={p.hours_per_week} onChange={(e) => set('hours_per_week', Number(e.target.value))} /></label>
          <label>Weeks<input type="number" min={1} max={104} value={p.weeks_available} onChange={(e) => set('weeks_available', Number(e.target.value))} /></label>
          <label>Team size<input type="number" min={1} max={10} value={p.team_size} onChange={(e) => set('team_size', Number(e.target.value))} /></label>
          <label>Compute
            <select value={p.compute} onChange={(e) => set('compute', e.target.value as Profile['compute'])}>
              <option value="laptop">Laptop only</option><option value="free_gpu">Free GPU (Colab/Kaggle)</option><option value="paid">Paid cloud</option>
            </select>
          </label>
        </div>
      </div>
      <label>Goal
        <select value={p.goal} onChange={(e) => set('goal', e.target.value as Profile['goal'])}>
          <option value="startup">Startup</option><option value="portfolio">Portfolio</option><option value="course_project">Course project</option>
        </select>
      </label>
      {error && <div className="error" role="alert">{error}</div>}
      {saved && <div className="faint" role="status">{saved}</div>}
      <div><button className="primary" type="submit">Save profile</button></div>
    </form>
  )
}
