import { useState } from 'react'
import { useApi } from './api.ts'
import { Badge, By, day, GitHub, Panel, short } from './parts.tsx'
import type { Call, Swytch } from './types.ts'

const SAID: Record<string, [string, string]> = {
  allowed: ['completed', 'Allowed'], blocked: ['blocked', 'Blocked'], held: ['running', 'Held'], approved: ['completed', 'Ran after approval'],
  failed: ['failed', 'Service error'], refused: ['failed', 'Not sent: refused'], 'not sent': ['pending', 'Dry run'],
}
const ANSWER: Record<string, string> = { approved: 'You approved it', denied: 'You denied it', 'no answer': 'Not approved' }

const target = (c: Call) => {
  const a = c.args
  if (a.sha) return <>commit <code>{short(a.sha)}</code>{a.ref && <> on <code>{String(a.ref).replace(/^(refs\/)?heads\//, '')}</code></>}</>
  if (a.head) return <><code>{String(a.head).length === 40 ? short(a.head) : a.head}</code> into <code>{a.base}</code></>
  if (a.number ?? a.pull_number) return <>number {a.number ?? a.pull_number}</>
  if (a.tree) return <>files <code>{short(a.tree)}</code></>
  return null
}
const origin = (c: Call) => c.run ? 'Runner' : c.attack.startsWith('attack-swapped') ? 'Swapped-patch attack' : c.attack ? 'Cheating-patch attack' : 'Setup or manual test'

export function CallTable({ calls }: { calls: Call[] }) {
  if (!calls.length) return <p className="quiet">No calls.</p>
  return <div className="scroll"><table className="calls">
    <thead><tr><th>Time</th><th>Action</th><th>Started by</th><th>Swytchcode's decision</th><th>Rule</th></tr></thead>
    <tbody>{calls.map(c => <Row key={c.id} c={c} />)}</tbody></table></div>
}

function Row({ c }: { c: Call }) {
  const [open, setOpen] = useState(false)
  const [kind, text] = SAID[c.decision] ?? ['pending', c.decision]
  return <>
    <tr className={open ? 'open' : ''}>
      <td>{day(c.t)}</td>
      <td><button className="link" aria-expanded={open} onClick={() => setOpen(!open)}>{c.label}</button> {target(c)}</td>
      <td>{origin(c)}</td>
      <td><Badge kind={kind}>{text}</Badge>{c.answer && <small>{ANSWER[c.answer]}</small>}</td>
      <td>{c.policy ? <code>{c.policy}</code> : <span className="quiet">no rule applies</span>}</td>
    </tr>
    {open && <tr className="evidence"><td colSpan={5}><dl>
      <dt>Swytchcode call</dt><dd><code>{c.tool}</code></dd>
      <dt>Our function</dt><dd><code>{c.function}</code></dd>
      {c.run && <><dt>Run</dt><dd><a href={`#run/${c.run}`}>{c.run}</a></dd></>}
      <dt>Reached the service?</dt><dd>{c.network.length ? c.network.map(n => `${n.method} ${n.host}, answer ${n.status}`).join('; ') : 'No. Swytchcode stopped it or held it before any request was sent.'}</dd>
      {Object.entries(c.args).map(([k, v]) => <div key={k} className="pair"><dt>{k}</dt><dd><code>{String(v)}</code></dd></div>)}
      {c.request && <><dt>Approval request</dt><dd><code>{c.request}</code></dd></>}
      {c.decided_by && <><dt>Decided by</dt><dd>{c.decided_by}</dd></>}
      <dt>Audit entries</dt><dd><code>{c.id}</code>{c.evidence.policy_entry && <> and rule entry <code>{c.evidence.policy_entry}</code>, number {c.evidence.number}, linked to the entry before it by <code>{c.evidence.previous_hash}…</code></>}</dd>
    </dl></td></tr>}
  </>
}

export function SwytchcodeView() {
  const { data, error } = useApi<Swytch>('swytchcode', 5000)
  const [only, setOnly] = useState('all')
  if (!data) return <p className="notice">{error ?? 'Loading…'}</p>
  const { calls, policies, enabled } = data
  const match: Record<string, (c: Call) => boolean> = {
    all: () => true, blocked: c => c.decision === 'blocked', held: c => ['held', 'approved'].includes(c.decision),
    writes: c => ['allowed', 'approved'].includes(c.decision) && c.network.some(n => n.method !== 'GET'),
  }
  const names: Record<string, string> = { all: 'All calls', blocked: 'Blocked', held: 'Needed approval', writes: 'Changed something' }
  const commits = [...new Map(calls.filter(c => c.tool === 'github.git.refs.create' && c.args.sha).map(c => [c.args.sha as string, c])).keys()]
  return <>
    <header className="run-head"><div><h1>Swytchcode control center</h1>
      <p className="quiet">Every PatchGate action on GitHub or Gmail goes through Swytchcode. This page reads its audit log on this Mac.</p></div></header>
    <div className="rules">{policies.map(p => <section key={p.id} className={`rule ${p.action === 'POLICY_BLOCKED' ? 'blocks' : 'holds'}`}>
      <header><code>{p.id}</code><Badge kind={p.action === 'POLICY_BLOCKED' ? 'blocked' : 'running'}>{p.action === 'POLICY_BLOCKED' ? 'Always blocks' : 'Needs a person'}</Badge></header>
      <p>{p.message}.</p>
      <p className="quiet">Covers: {p.tools.map(t => enabled.find(e => e.tool === t)?.label ?? t).join(', ')}</p>
      <p><strong>{calls.filter(c => c.policy === p.id && c.decision !== 'approved').length}</strong> attempts so far</p>
    </section>)}
      <section className="rule none"><header><strong>No rule</strong><Badge kind="pending">Allowed</Badge></header>
        <p>These need no approval: {enabled.filter(e => !policies.some(p => p.tools.includes(e.tool))).map(e => e.label.toLowerCase()).join(', ')}.</p>
        <p><strong>So a commit is uploaded before you approve it.</strong> Anything not in either list is refused.</p></section>
    </div>
    <Panel title="Calls" aside={<div className="filters">{Object.keys(match).map(k =>
      <button key={k} aria-pressed={only === k} onClick={() => setOnly(k)}>{names[k]} {calls.filter(match[k]).length}</button>)}</div>}>
      <CallTable calls={calls.filter(match[only])} />
      <p className="quiet">"Started by" is worked out from the time of each call, because the audit log doesn't say.</p>
    </Panel>
    <Panel title="Commits that asked for a branch">
      <ul className="commits">{commits.map(sha => {
        const own = calls.filter(c => c.args.sha === sha), done = own.find(c => c.decision === 'approved')
        const { owner, repo } = own.find(c => c.args.owner)?.args ?? {}
        return <li key={sha}><GitHub url={`https://github.com/${owner}/${repo}/commit/${sha}`}><code>{short(sha)}</code></GitHub>
          <Badge kind={done ? 'completed' : 'blocked'}>{done ? 'Approved for a branch' : 'Never on a branch'}</Badge>
          <span className="quiet">{done ? `on ${String(done.args.ref).replace('refs/heads/', '')}` : 'uploaded, and still open to anyone with the link'}</span></li>
      })}</ul></Panel>
    <Panel title="Who enforces what">
      <div className="columns even">
        <div><h3><By who="swytchcode" /></h3><ul className="plain">
          <li>A branch needs your approval for one exact commit.</li><li>Branches can't be moved or deleted, and nothing can be merged.</li>
          <li>Calls that weren't enabled are refused.</li><li>GitHub and Gmail logins are kept away from the agent.</li><li>An audit log of every call.</li></ul></div>
        <div><h3><By who="patchgate" /></h3><ul className="plain">
          <li>The agent has five file tools and stays in its folder.</li><li>Patches run in a container with no network.</li>
          <li>The four checks. A failed patch never reaches Swytchcode.</li><li>The uploaded files must match the checked files.</li><li>The credit and step limits.</li></ul></div>
      </div>
      <p className="notice"><strong>Neither covers this:</strong> Swytchcode only controls calls made through it. Another program on this Mac could use your own GitHub login directly.</p>
    </Panel>
  </>
}
