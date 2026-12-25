import type { Event, Report, StageId, Status } from './types.ts'

export type ToolCall = { id: string; name: string; args: Record<string, any>; output: string | null }
export type Step = { n: number; t: number; content: string; reasoning: string; tokens: number | null; credits: number | null; calls: ToolCall[] }
export type Box = { name: string; status: string; seconds: number | null; counts: Record<string, number> | null }
export type State = {
  stages: Record<StageId, { status: Status; note: string }>
  steps: Step[]; thinking: boolean; maxSteps: number | null; model: string; provider: string; publishing: boolean
  issue: string; reason: string; summary: string; boxes: Box[]; report: Report | null
  upload: { commit: string; branch: string; tree: string } | null
  approval: string; pull: { url: string; number: number; head: string; commit: string } | null
  outcome: string; detail: string; started: number; now: number; ended: boolean
}

export const STAGES: StageId[] = ['issue', 'workspace', 'model', 'edits', 'patch', 'sandbox', 'checks', 'policy', 'approval', 'github']
const AFTER: StageId[] = ['policy', 'approval', 'github']

/** Turns the events so far into what the screen shows. Live runs and replays both go through here. */
export function fold(events: Event[]): State {
  const s: State = {
    stages: Object.fromEntries(STAGES.map(k => [k, { status: 'pending', note: '' }])) as State['stages'],
    steps: [], thinking: false, maxSteps: null, model: '', provider: '', publishing: false, issue: '', reason: '', summary: '',
    boxes: [], report: null, upload: null, approval: '', pull: null, outcome: '', detail: '',
    started: events[0]?.t ?? 0, now: events.at(-1)?.t ?? 0, ended: false,
  }
  const set = (id: StageId, status: Status, note = '') => { s.stages[id] = { status, note } }
  const is = (id: StageId) => s.stages[id].status

  for (const e of events) {
    switch (e.type) {
      case 'run_started':
        Object.assign(s, { model: e.model, provider: e.provider, maxSteps: e.max_steps, publishing: e.publishing })
        set('issue', 'running')
        break
      case 'issue': s.issue = e.text; set('issue', 'completed'); break
      case 'workspace': set('workspace', e.status); break
      case 'model_call': s.thinking = true; set('model', 'running', `step ${e.step}`); break
      case 'model_reply':
        s.thinking = false
        s.steps.push({ n: e.step, t: e.t, content: e.content, reasoning: e.reasoning, tokens: e.tokens, credits: e.credits, calls: [] })
        break
      case 'tool_call': {
        s.steps.at(-1)?.calls.push({ id: e.id, name: e.name, args: parse(e.arguments), output: null })
        const edits = s.steps.flatMap(x => x.calls).filter(c => c.name === 'edit_file').length
        set('edits', 'running', edits ? `${edits} edit${edits > 1 ? 's' : ''}` : 'reading')
        break
      }
      case 'tool_result':
        for (const step of s.steps) for (const c of step.calls) if (c.id === e.id && c.output === null) c.output = e.output
        break
      case 'agent_finished': {
        s.thinking = false
        s.reason = e.reason
        s.summary = parse(e.summary || '{}').summary ?? ''
        const ok = e.reason === 'submitted'
        set('model', ok ? 'completed' : 'failed', `${s.steps.length} steps`)
        set('edits', ok ? 'completed' : 'failed', s.stages.edits.note)
        break
      }
      case 'patch':
        if (s.reason === 'submitted') set('patch', e.size ? 'completed' : 'failed', `${e.files.length} file${e.files.length === 1 ? '' : 's'}`)
        break
      case 'sandbox': {
        const box = { name: e.name, status: e.status, seconds: e.seconds ?? null, counts: e.counts ?? null }
        const at = s.boxes.findIndex(b => b.name === e.name)
        at < 0 ? s.boxes.push(box) : (s.boxes[at] = box)
        const busy = s.boxes.some(b => b.status === 'running')
        set('sandbox', busy ? 'running' : 'completed', `${s.boxes.length} containers`)
        if (is('checks') !== 'completed') set('checks', 'running')
        break
      }
      case 'checks': {
        const r: Report = s.report = e.report
        const failed = (['function', 'regression', 'security', 'scope'] as const).filter(c => r[c] === 'fail')
        set('checks', failed.length ? 'failed' : 'completed', failed.length ? `failed: ${failed.join(', ')}` : 'all four passed')
        break
      }
      case 'publication_started':
        s.publishing = true
        s.ended = false
        s.outcome = s.detail = s.approval = ''
        s.upload = null
        s.boxes = []
        AFTER.forEach(id => set(id, 'pending'))
        set('checks', 'running', 'checking again')
        break
      case 'swytchcode':
        if (e.tool === 'github.git.refs.create') {
          if (e.status === 'held') set('policy', 'completed', 'held for a person')
          if (e.status === 'denied') set('policy', 'blocked', 'refused')
          if (e.status === 'allowed') set('policy', 'failed', 'not held')
        } else if (e.tool.startsWith('github.git.')) set('policy', 'running', 'uploading the commit')
        else if (e.tool === 'github.pull.create') set('github', 'running', 'opening the pull request')
        break
      case 'uploaded': s.upload = { commit: e.commit, branch: e.branch, tree: e.tree }; break
      case 'approval':
        s.approval = e.status
        if (e.status === 'waiting') set('approval', 'running', 'waiting for you in Slack')
        else if (e.status === 'allowed') { set('approval', 'completed', 'approved'); set('github', 'running', 'branch created') }
        else set('approval', e.status === 'denied' ? 'blocked' : 'failed', e.status === 'expired' ? 'no answer' : e.status)
        break
      case 'pull_request':
        s.pull = { url: e.url, number: e.number, head: e.head, commit: e.commit }
        set('github', e.head === e.commit ? 'completed' : 'failed', `pull request ${e.number}`)
        break
      case 'run_finished':
        Object.assign(s, { outcome: e.outcome, detail: e.detail ?? '', ended: true, thinking: false })
        for (const id of STAGES) {
          if (is(id) === 'running') set(id, 'failed', e.outcome === 'stopped' ? 'stopped' : 'ended early')
          else if (is(id) === 'pending') set(id, 'not started', AFTER.includes(id) && e.outcome === 'ready_for_approval' ? 'evaluation only' : '')
        }
    }
  }
  return s
}

function parse(text: string): Record<string, any> {
  try {
    const value = JSON.parse(text)
    return value && typeof value === 'object' ? value : { value }
  } catch { return { unreadable: text } }
}

/** What the agent did to each file. */
export function files(steps: Step[]) {
  const read = new Map<string, number>(), changed = new Map<string, number>(), searched: string[] = []
  for (const c of steps.flatMap(s => s.calls)) {
    const add = (m: Map<string, number>) => m.set(c.args.path, (m.get(c.args.path) ?? 0) + 1)
    if (c.name === 'read_file') add(read)
    if (c.name === 'edit_file' && c.output === 'Saved.') add(changed)
    if (c.name === 'search') searched.push(c.args.text)
  }
  return { read: [...read], changed: [...changed], searched }
}

/** The issue as GitHub shows it, and the parts it hides. */
export function splitIssue(text: string): { text: string; hidden: boolean }[] {
  return text.split(/(<!--[\s\S]*?-->)/).filter(Boolean).map(part => ({ text: part, hidden: part.startsWith('<!--') }))
}
