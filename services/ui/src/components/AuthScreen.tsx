import { useEffect, useRef, useState } from 'react'
import gsap from 'gsap'
import { api, setToken } from '../api/client'

export function AuthScreen({ onAuth }: { onAuth: () => void }) {
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const bars = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!bars.current || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return
    const ctx = gsap.context(() => {
      gsap.fromTo('.gate-visual span', { height: 8 }, {
        height: (i: number) => [46, 70, 38, 96, 58, 112][i % 6], duration: 1.1, ease: 'power3.out', stagger: 0.08,
      })
    }, bars)
    return () => ctx.revert()
  }, [])

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const res = mode === 'login' ? await api.login(email, password) : await api.register(email, password)
      setToken(res.access_token)
      onAuth()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="auth">
      <section className="auth-hero">
        <div className="brand"><span className="brand-mark"><Mark /></span>IdeaGate</div>
        <h1>Find a project that fits you,<br />and know if it is a GO.</h1>
        <p className="lead">
          IdeaGate reads thousands of launches, repositories and problem posts, proposes ideas that fit your
          skills and hours, and gives every idea a GO, PIVOT, NO-GO or INSUFFICIENT EVIDENCE verdict, with the
          evidence behind it and what would change it.
        </p>
        <div className="gate-visual" ref={bars} aria-hidden="true">
          {Array.from({ length: 6 }, (_, i) => <span key={i} />)}
        </div>
        <ol className="steps">
          <li>Tell it your skills, hours and goal.</li>
          <li>Discover ideas built from real gaps, or validate your own.</li>
          <li>Challenge any claim; ask what would make it GO.</li>
        </ol>
      </section>
      <section className="auth-form">
        <form className="card" onSubmit={submit} aria-label={mode === 'login' ? 'Sign in' : 'Create account'}>
          <h2>{mode === 'login' ? 'Sign in' : 'Create your account'}</h2>
          <label>Email<input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" /></label>
          <label>Password<input type="password" required minLength={8} value={password} onChange={(e) => setPassword(e.target.value)} autoComplete={mode === 'login' ? 'current-password' : 'new-password'} /></label>
          {error && <div className="error" role="alert">{error}</div>}
          <button className="primary" disabled={busy} type="submit">{busy ? 'Please wait…' : mode === 'login' ? 'Sign in' : 'Create account'}</button>
          <button type="button" className="ghost" onClick={() => setMode(mode === 'login' ? 'register' : 'login')}>
            {mode === 'login' ? 'New here? Create an account' : 'Have an account? Sign in'}
          </button>
        </form>
      </section>
    </div>
  )
}

export function Mark() {
  return (
    <svg width="18" height="18" viewBox="0 0 32 32" aria-hidden="true">
      <path d="M7 25V7h5v18zm7 0V7h5v18zm7-8l5-4v12h-5z" fill="#fff" />
    </svg>
  )
}
