import { useEffect, useState } from 'react'
import { getToken, setToken } from './api/client'
import { AuthScreen, Mark } from './components/AuthScreen'
import { DiscoverView } from './components/DiscoverView'
import { HistoryView } from './components/HistoryView'
import { OpsView } from './components/OpsView'
import { ProfilePanel } from './components/ProfilePanel'
import { ValidateView } from './components/ValidateView'

type Tab = 'discover' | 'validate' | 'history' | 'profile' | 'ops'
const TABS: { id: Tab; label: string }[] = [
  { id: 'discover', label: 'Discover' },
  { id: 'validate', label: 'Validate' },
  { id: 'history', label: 'History & compare' },
  { id: 'profile', label: 'Profile' },
  { id: 'ops', label: 'Ops' },
]

export function App() {
  const [authed, setAuthed] = useState(Boolean(getToken()))
  const [tab, setTab] = useState<Tab>('discover')
  const [theme, setTheme] = useState<'light' | 'dark'>(() => (localStorage.getItem('ideagate.theme') as 'light' | 'dark') ?? 'light')

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    localStorage.setItem('ideagate.theme', theme)
  }, [theme])

  if (!authed) return <AuthScreen onAuth={() => { setAuthed(true); setTab('profile') }} />

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand"><span className="brand-mark"><Mark /></span>IdeaGate</div>
        <nav className="nav" aria-label="Main">
          {TABS.map((t) => (
            <button key={t.id} aria-current={tab === t.id ? 'page' : undefined} onClick={() => setTab(t.id)}>{t.label}</button>
          ))}
        </nav>
        <button className="ghost small" onClick={() => setTheme(theme === 'light' ? 'dark' : 'light')} aria-label="Toggle theme">
          {theme === 'light' ? 'Dark' : 'Light'}
        </button>
        <button className="small" onClick={() => { setToken(null); setAuthed(false) }}>Sign out</button>
      </header>
      <main className="main">
        {tab === 'discover' && <DiscoverView />}
        {tab === 'validate' && <ValidateView />}
        {tab === 'history' && <HistoryView />}
        {tab === 'profile' && <ProfilePanel />}
        {tab === 'ops' && <OpsView />}
      </main>
    </div>
  )
}
