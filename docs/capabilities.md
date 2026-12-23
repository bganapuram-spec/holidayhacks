# What we proved about Adaption and Swytchcode

Status: started December 22, 2026. "Documented" means we read it. "Tested" means we saw it happen.

## Swytchcode (CLI 2.28.5)

Calls we use (all found in the GitHub and Gmail bundles):

- read issue `github.issue.get2`
- file blob, tree, commit: `github.git.blobs.create`, `github.git.trees.create`, `github.git.commits.create`
- create branch `github.git.refs.create`
- open and read pull request: `github.pull.create`, `github.pull.get1`
- send email `gmail.user.send.create1`

Tested with dry runs only, so nothing reached GitHub:

- Creating a branch: held for approval, exit code 7.
- Moving a branch and merging a pull request: blocked, exit code 6. Both appear in `swy audit policy`.
- A call we did not enable (`github.repo.delete`): refused, exit code 2.
- Hand-editing the local rules file DOES turn a block off: with the rule removed, the same dry run was no longer blocked. The audit log recorded `policy_local_change_detected`. Whether a live call behaves the same is not tested. So we claim protection against a tricked agent, which cannot reach these files, and not against someone who controls the computer.

Documented: approvals that can be reused are kept in `~/.swytchcode`. GitHub and Gmail have no sandbox, so every non-dry-run call is real.

Tested live on `patchgate-test`, December 22:

- Two commits created through Swytchcode existed with no branch pointing to them.
- With no approver set up, creating a branch was refused (exit code 6) and nothing was published.
- With Slack set up, the call returns at once with exit code 7. A background process runs it after approval. It must not be sent again.
- The Slack message shows the repo, the branch and the full commit ID.
- Typing "approve" in the channel published nothing. Two unanswered requests expired and published nothing.
- After Approve was clicked on commit A, the branch appeared at exactly commit A, and the log showed `approval_consumed`.
- Moving that branch to commit B, and merging B into main: both blocked (exit code 6).
- Asking for commit B under the branch name approved for A: held for a new approval. Nothing was published after Swytchcode's next background check.
- Sending A's approved call again after its branch was deleted: held for a new approval. Nothing was published.
- Gmail alert: sent, and Bhoomika confirmed it arrived.

Tested live on December 23: after Deny was clicked, the audit log showed the request as `rejected` and no branch was created. The call itself still returns exit code 7 when it is sent, because the answer comes later.

Setup lessons:

- Slack marks requests as expired far sooner than the 48 hours in the docs. Setting `approval_timeout` to 12 hours did NOT fix this: two requests still expired in under 20 minutes. The CLI's own records still said `pending` with its background check running, so the cutoff is on Swytchcode's online side. The exact limit is not known.
- Sending the same call again after it expired did not post a new Slack message (seen once). A new branch name did. So each retry needs a new branch name.
- Workaround: send a request only when the reviewer is ready.
- `approval_timeout` belongs on the policy itself and needs `"version": 2`. Inside `action` it passes validation, but nothing suggests it is used.

## Adaption

- Tested: the key lists 9 hosted models, including `glm-5.2` and `deepseek-v4.1-flash-1017`.
- Tested: `glm-5.2` completed a full tool call through `/chat/completions` and used a random value found only in our tool result.
- Tested: replies include token counts, including cached tokens, but no cost. We calculate cost from the published prices. Both test messages together come to about 0.001 credits.
- Seen in response headers: model list limit 60. The first chat reply showed 24 requests remaining, so the chat limit is lower. The time window is not confirmed.
- Seen in the account by Bhoomika: 1,250 credits, 1 credit = $1, no expiry, Free plan.
- Seen in the account by Bhoomika on December 23, after the first agent runs: the balance dropped slightly.
- Not found: what happens at zero balance, and training cutoffs. Until a cutoff is found, every bug is labelled "possibly seen".
