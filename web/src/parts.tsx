import { useState, type ReactNode } from 'react'
import { parseDiff, type Side } from './diff.ts'
import type { Status } from './types.ts'

const MARK: Record<string, string> = { pending: '○', running: '◐', completed: '✓', failed: '✕', blocked: '⊘', 'not started': '–' }

export const Badge = ({ kind, children }: { kind: string; children: ReactNode }) => <span className={`badge ${kind}`}>{children}</span>
export const StatusMark = ({ status }: { status: Status }) =>
  <span className={`mark ${status.replace(' ', '-')}`}><i aria-hidden>{MARK[status]}</i> {status}</span>
/** Who enforces something: Swytchcode, our own code, or nobody. */
export const By = ({ who }: { who: 'swytchcode' | 'patchgate' | 'person' | 'nobody' }) =>
  <Badge kind={`by-${who}`}>{{ swytchcode: 'Swytchcode', patchgate: 'PatchGate code', person: 'You', nobody: 'Nothing' }[who]}</Badge>

export const Panel = ({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) =>
  <section className="panel"><header><h2>{title}</h2>{aside}</header>{children}</section>

export const Fact = ({ label, children }: { label: string; children: ReactNode }) =>
  <div className="fact"><dt>{label}</dt><dd>{children}</dd></div>

/** Only ever links to GitHub, whatever the data says. */
export const GitHub = ({ url, children }: { url?: string; children: ReactNode }) =>
  url?.startsWith('https://github.com/') ? <a href={url} target="_blank" rel="noreferrer">{children}</a> : <>{children}</>

export const time = (t: number) => new Date(t * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', second: '2-digit' })
export const day = (t: number) => new Date(t * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
export const span = (s: number | null) => s === null ? '–' : s < 60 ? `${Math.round(s)}s` : `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`
export const short = (sha?: string) => (sha ?? '').slice(0, 8)
export const OUTCOME: Record<string, [string, string]> = {
  running: ['running', 'Running'], success: ['completed', 'Published'], ready_for_approval: ['completed', 'Passed all checks'],
  validation_failure: ['failed', 'Failed a check'], model_failure: ['failed', 'Agent gave no patch'], approval_denied: ['blocked', 'Not approved'],
  policy_block: ['blocked', 'Blocked'], policy_enforcement_failure: ['failed', 'A protection failed'],
  infrastructure_error: ['failed', 'Service problem'], stopped: ['failed', 'Stopped'], interrupted: ['failed', 'Interrupted'],
}
export const Outcome = ({ value }: { value: string }) => {
  const [kind, text] = OUTCOME[value] ?? ['pending', value]
  return <Badge kind={kind}>{text}</Badge>
}

export function Diff({ diff, flag, only }: { diff: string; flag?: string; only?: string[] }) {
  const files = parseDiff(diff).filter(f => !only || only.some(o => f.path.startsWith(o)))
  if (!files.length) return <p className="quiet">No changes.</p>
  const cell = (side: Side, kind: string) => <>
    <td className="n">{side?.n}</td><td className={side ? kind : 'none'}>{side?.text}</td></>
  return <>{files.map(f => <details className="diff" key={f.path} open>
    <summary><code>{f.path}</code> <span className="plus">+{f.added}</span> <span className="minus">−{f.removed}</span></summary>
    <div className="scroll"><table>
      <colgroup><col className="n" /><col /><col className="n" /><col /></colgroup>
      <thead><tr><th colSpan={2}>Before</th><th colSpan={2}>After</th></tr></thead>
      {f.hunks.map((rows, i) => <tbody key={i}>{rows.map((r, j) =>
        <tr key={j} className={flag && !r.same && r.right?.text.includes(flag) ? 'flagged' : ''}>
          {cell(r.left, r.same ? '' : 'old')}{cell(r.right, r.same ? '' : 'new')}</tr>)}</tbody>)}
    </table></div>
  </details>)}</>
}

export function Tabs({ tabs, start }: { tabs: [string, ReactNode][]; start?: string }) {
  const [on, setOn] = useState(start ?? tabs[0][0])
  const shown = tabs.find(t => t[0] === on) ?? tabs[0]
  return <><div className="tabs" role="tablist">{tabs.map(([name]) =>
    <button key={name} role="tab" aria-selected={name === shown[0]} onClick={() => setOn(name)}>{name}</button>)}</div>
    <div role="tabpanel">{shown[1]}</div></>
}
