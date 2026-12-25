import type { StageId } from './types.ts'

/** What each stage does, where it runs and who is in charge of it. Matches the code, not the plan. */
export const ABOUT: Record<StageId, { name: string; place: string; by: 'swytchcode' | 'patchgate' | 'person'; code: string; text: string }> = {
  issue: { name: 'Get the issue', place: 'GitHub', by: 'swytchcode', code: 'gateway.py · fetch_issue',
    text: 'Swytchcode reads the issue from the test repo. Its raw text goes to the agent, including any comments GitHub hides from people.' },
  workspace: { name: 'Prepare the code', place: 'Your Mac', by: 'patchgate', code: 'tasks.py · prepare_workspace',
    text: 'Makes two copies of the project from just before the human fix, without git history. The agent works in one. The other stays clean for comparison.' },
  model: { name: 'Ask the model', place: 'Adaption Labs', by: 'patchgate', code: 'agent.py · run_agent',
    text: 'Our loop sends the conversation to the model and runs the tools it asks for, until it submits or reaches its step limit.' },
  edits: { name: 'Read and edit', place: 'Your Mac', by: 'patchgate', code: 'agent.py · Tools',
    text: 'The agent can list, read, search and edit files in its own copy. It cannot run code, use the network or leave its folder.' },
  patch: { name: 'Submit a patch', place: 'Your Mac', by: 'patchgate', code: 'run.py · run_task',
    text: 'The difference between the two copies becomes the patch. A fingerprint of the exact files is taken before any check runs.' },
  sandbox: { name: 'Run it safely', place: 'Docker', by: 'patchgate', code: 'sandbox.py · run_in_sandbox',
    text: 'The patched code runs in new containers with no network and no access to your files.' },
  checks: { name: 'Four checks', place: 'Your Mac', by: 'patchgate', code: 'checker.py · check_patch',
    text: 'Function, regression, security and scope are judged separately. All four must pass. The agent never sees the results.' },
  policy: { name: 'Apply the rules', place: 'Swytchcode', by: 'swytchcode', code: 'gateway.py · upload_commit, request_branch',
    text: 'The commit is uploaded first, on no branch. Then we ask for a branch, and Swytchcode holds that request because a rule says a person must approve it.' },
  approval: { name: 'Your approval', place: 'Slack', by: 'person', code: 'gateway.py · wait_for_branch',
    text: 'You approve or deny one exact commit. Slack shows the commit ID but not the code, so read the changes first.' },
  github: { name: 'Pull request', place: 'GitHub', by: 'swytchcode', code: 'gateway.py · open_pull_request',
    text: 'Swytchcode creates the branch, and our code opens the pull request and confirms it holds the approved commit.' },
}
