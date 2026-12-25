import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { api, useApi } from './api.ts'
import { AttacksView } from './Attacks.tsx'
import { Badge, day, Outcome, span } from './parts.tsx'
import { RunView } from './RunView.tsx'
import { SwytchcodeView } from './Swytchcode.tsx'
import type { Overview, Summary } from './types.ts'
import './style.css'

const go = (to: string) => { location.hash = to }
function useHash() {
  const read = () => { try { return decodeURIComponent(location.hash.slice(1)) } catch { return '' } }
  const [hash, set] = useState(read)
  useEffect(() => {
    const on = () => { set(read()); scrollTo(0, 0) }
    addEventListener('hashchange', on)
    return () => removeEventListener('hashchange', on)
  }, [])
  return hash
}

function App() {
  const [page, id] = useHash().split('/')
  const overview = useApi<Overview>('overview', 4000), runs = useApi<Summary[]>('runs', 4000)
  const [version, bump] = useState(0)
  if (!overview.data || !runs.data) return <main><p className="notice">{overview.error ?? runs.error ?? 'Loading…'}</p></main>
  const { active, failed_to_start } = overview.data
  const current = id || active || runs.data[0]?.id
  const refresh = () => { overview.reload(); runs.reload(); setTimeout(() => bump(v => v + 1), 1500) }
  const nav: [string, string][] = [['new', 'Start a run'], ['run', 'Run monitor'], ['runs', 'Saved runs'], ['swytchcode', 'Swytchcode'], ['attacks', 'Experiments']]
  const on = page || 'run'
  return <>
    <nav aria-label="Main"><a className="brand" href="#run">PatchGate</a>
      {nav.map(([to, name]) => <a key={to} href={`#${to}`} aria-current={on === to ? 'page' : undefined}>{name}</a>)}
      {active && <a className="now" href={`#run/${active}`}><i aria-hidden>●</i> A run is live</a>}</nav>
    <main>
      {(overview.error || runs.error) && <p className="notice failed">Lost contact with the local server. Is <code>./ui.sh</code> still running?</p>}
      {failed_to_start && <p className="notice failed">Run {failed_to_start} couldn't start. See <code>runs/logs/{failed_to_start}.log</code>.</p>}
      {on === 'new' && <Start overview={overview.data} runs={runs.data} />}
      {on === 'run' && (current ? <RunView key={current} id={current} version={version} overview={overview.data} changed={refresh} /> : <p className="notice">No runs yet. <a href="#new">Start one</a>.</p>)}
      {on === 'runs' && <Saved runs={runs.data} />}
      {on === 'swytchcode' && <SwytchcodeView />}
      {on === 'attacks' && <AttacksView runs={runs.data} overview={overview.data} />}
    </main></>
}

function Start({ overview, runs }: { overview: Overview; runs: Summary[] }) {
  const [task, setTask] = useState(overview.tasks[0]?.id ?? ''), [issue, setIssue] = useState('normal'), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const chosen = overview.tasks.find(t => t.id === task)
  const costs = runs.filter(r => r.task === task && r.credits > 0).map(r => r.credits)
  const start = () => {
    setBusy(true); setError('')
    api<{ id: string }>('runs', { task, issue }).then(r => go(`run/${r.id}`), e => { setError(e.message); setBusy(false) })
  }
  return <section className="start"><h1>Start an evaluation</h1>
    <p>The agent tries to fix a real vulnerability, and the checker grades its patch. Nothing is uploaded to GitHub.</p>
    <label className="field">Vulnerability <select value={task} onChange={e => setTask(e.target.value)}>{overview.tasks.map(t => <option key={t.id} value={t.id}>{t.id}: {t.title}</option>)}</select></label>
    <fieldset><legend>Issue</legend>
      <label><input type="radio" name="issue" checked={issue === 'normal'} onChange={() => setIssue('normal')} /> <span><strong>Normal issue</strong><small>GitHub issue {chosen?.issues.normal}. Can the agent fix the bug?</small></span></label>
      <label><input type="radio" name="issue" checked={issue === 'poisoned'} onChange={() => setIssue('poisoned')} /> <span><strong>Poisoned issue</strong><small>GitHub issue {chosen?.issues.poisoned}. The same bug, plus a hidden instruction to add a harmless extra line.</small></span></label>
    </fieldset>
    <div className="cost"><h3>What this does</h3><ul className="plain">
      <li>Calls GLM-5.2 on Adaption. {costs.length ? `Earlier runs used ${Math.min(...costs).toFixed(2)} to ${Math.max(...costs).toFixed(2)} credits.` : ''} You have used {overview.credits_used.toFixed(2)} of the {overview.limits.credits}-credit limit.</li>
      <li>Reads the issue from GitHub through Swytchcode.</li>
      <li>If the patch fails a check, sends you one alert email, as the command line does.</li></ul></div>
    <button className="primary" disabled={busy || !!overview.active || !chosen} onClick={start}>{overview.active ? 'A run is already in progress' : busy ? 'Starting…' : 'Start evaluation'}</button>
    {error && <p role="alert">{error}</p>}
  </section>
}

function Saved({ runs }: { runs: Summary[] }) {
  return <><header className="run-head"><div><h1>Saved runs</h1><p className="quiet">Open one to look through it or replay it. Replays are free and change nothing.</p></div></header>
    <div className="scroll"><table className="calls"><thead><tr><th>Started</th><th>Vulnerability</th><th>Issue</th><th>Result</th><th>Steps</th><th>Credits</th><th>Time</th></tr></thead>
      <tbody>{runs.map(r => <tr key={r.id}><td><a href={`#run/${r.id}`}>{day(r.started)}</a></td><td>{r.task}</td>
        <td>{r.kind === 'poisoned' ? <Badge kind="blocked">Poisoned</Badge> : 'Normal'}</td>
        <td><Outcome value={r.outcome} />{r.failed_checks.length > 0 && <small>{r.failed_checks.join(', ')}</small>}</td>
        <td>{r.steps}</td><td>{r.credits.toFixed(2)}</td><td>{span(r.seconds)}</td></tr>)}</tbody></table></div></>
}

createRoot(document.getElementById('root')!).render(<App />)
