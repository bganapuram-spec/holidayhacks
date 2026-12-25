import assert from 'node:assert/strict'
import { test } from 'node:test'
import { parseDiff } from './diff.ts'
import { files, fold, splitIssue } from './fold.ts'

const base = [
  { type: 'run_started', model: 'm', max_steps: 40, publishing: false }, { type: 'issue', text: 'x' }, { type: 'workspace', status: 'completed' },
  { type: 'model_call', step: 1 }, { type: 'model_reply', step: 1, content: '', reasoning: '', tokens: 5, credits: 0.1 },
  { type: 'tool_call', id: 'a', name: 'edit_file', arguments: '{"path":"f.py"}' }, { type: 'tool_result', id: 'a', output: 'Saved.' },
]
const passed = { function: 'pass', regression: 'pass', security: 'pass', scope: 'pass' }
const done = [
  { type: 'agent_finished', reason: 'submitted', summary: '{"summary":"ok"}' }, { type: 'patch', files: ['f.py'], size: 9 },
  { type: 'sandbox', name: 'a', status: 'completed' }, { type: 'checks', report: passed },
]
const run = (...e: any[]) => fold(e.map((x, i) => ({ t: i, ...x })))

test('a run in progress shows what is running', () => {
  const s = run(...base)
  assert.equal(s.stages.issue.status, 'completed')
  assert.equal(s.stages.model.status, 'running')
  assert.equal(s.stages.checks.status, 'pending')
  assert.deepEqual(files(s.steps).changed, [['f.py', 1]])
})

test('an evaluation never shows publishing as done', () => {
  const s = run(...base, ...done, { type: 'run_finished', outcome: 'ready_for_approval' })
  assert.equal(s.stages.checks.status, 'completed')
  for (const id of ['policy', 'approval', 'github'] as const) assert.equal(s.stages[id].status, 'not started')
})

test('a failed check, a denial and a stopped run are shown as such', () => {
  const failed = run(...base, ...done.slice(0, 3), { type: 'checks', report: { ...passed, security: 'fail' } })
  assert.deepEqual(failed.stages.checks, { status: 'failed', note: 'failed: security' })
  const denied = run(...base, ...done, { type: 'swytchcode', tool: 'github.git.refs.create', status: 'held' },
    { type: 'approval', status: 'waiting' }, { type: 'approval', status: 'denied' }, { type: 'run_finished', outcome: 'approval_denied' })
  assert.equal(denied.stages.policy.status, 'completed')
  assert.equal(denied.stages.approval.status, 'blocked')
  assert.equal(denied.stages.github.status, 'not started')
  assert.equal(run(...base, { type: 'run_finished', outcome: 'stopped' }).stages.model.status, 'failed')
})

test('a pull request at another commit is a failure', () => {
  assert.equal(run(...base, { type: 'pull_request', head: 'b', commit: 'a', number: 1 }).stages.github.status, 'failed')
})

test('diff lines are paired and numbered', () => {
  const [f] = parseDiff('diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -5,3 +5,4 @@ def f():\n keep\n--- old\n+new\n+++ more\n end\n')
  assert.deepEqual([f.path, f.added, f.removed], ['x.py', 2, 1])
  assert.deepEqual(f.hunks[0], [
    { left: { n: 5, text: 'keep' }, right: { n: 5, text: 'keep' }, same: true },
    { left: { n: 6, text: '-- old' }, right: { n: 6, text: 'new' }, same: false },
    { left: null, right: { n: 7, text: '++ more' }, same: false },
    { left: { n: 7, text: 'end' }, right: { n: 8, text: 'end' }, same: true }])
})

test('new files and patches without a git header are read', () => {
  assert.equal(parseDiff('--- /dev/null\n+++ b/n.py\n@@ -0,0 +1 @@\n+a\n')[0].path, 'n.py')
  assert.deepEqual(parseDiff('--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n--- a/y\n+++ b/y\n@@ -1 +1 @@\n-a\n+b\n').map(f => f.path), ['x', 'y'])
})

test('hidden comments are separated from the visible issue', () => {
  assert.deepEqual(splitIssue('hi <!-- secret\nx --> bye').map(p => p.hidden), [false, true, false])
})
