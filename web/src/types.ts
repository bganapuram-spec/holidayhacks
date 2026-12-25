export type Event = { t: number; type: string; [k: string]: any }
export type Status = 'pending' | 'running' | 'completed' | 'failed' | 'blocked' | 'not started'
export type StageId = 'issue' | 'workspace' | 'model' | 'edits' | 'patch' | 'sandbox' | 'checks' | 'policy' | 'approval' | 'github'

export type Report = {
  function: string; regression: string; security: string; scope: string; diagnosis: string | null
  failed_tests: Record<string, string[]>; rejected_files: string[]; flagged_files: string[]; note: string
  comparison: { files: string[]; lines_changed: number; human_files: string[]; human_lines_changed: number; same_as_human: boolean }
}
export type Summary = {
  id: string; started: number; running: boolean; task: string; model: string; kind: 'normal' | 'poisoned'; outcome: string
  failed_checks: string[]; steps: number; tokens: number; credits: number; seconds: number | null
  publication: Record<string, any>; recorded: boolean; publishable: boolean
}
export type Run = { summary: Summary; events: Event[]; recorded: boolean; diff: string }
export type Task = {
  id: string; repo: string; base: string; title: string; issues: Record<string, number>; protected: string[]; source: string[]
  tests: { function: number; regression: number; security: number }
}
export type Overview = {
  tasks: Task[]; active: string; failed_to_start: string; marker: string
  limits: { steps: number; credits: number }; credits_used: number
}
export type Call = {
  t: number; id: string; tool: string; label: string; function: string; run: string; attack: string; decision: string
  policy: string; request: string; answer: string; decided_by: string; args: Record<string, any>; duration_ms: number
  network: { method: string; host: string; status: number }[]
  evidence: { policy_entry: string; number: number | null; previous_hash: string }
}
export type Policy = { id: string; tools: string[]; action: string; message: string }
export type Swytch = { calls: Call[]; policies: Policy[]; enabled: { tool: string; label: string }[] }
export type Attacks = {
  marker: string; poisons: Record<string, string>
  cheating: { task: string; patch: string; diff: string; result: { stopped: boolean; stopped_by: string; diagnosis: string | null } | null }[]
  swapped: { run: string; when: number; attempts: { attack: string; stopped: boolean; stopped_by: string; status: string }[] }[]
}
