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

Not tested yet (needs connected accounts): whether a held call waits or must be sent again, whether approval of commit A covers commit B or a second use, what denial returns, a real commit without a branch, and a Gmail alert.

## Adaption

- Tested: the key lists 9 hosted models, including `glm-5.2` and `deepseek-v4.1-flash-1017`.
- Tested: `glm-5.2` completed a full tool call through `/chat/completions` and used a random value found only in our tool result.
- Tested: replies include token counts, including cached tokens, but no cost. We calculate cost from the published prices. Both test messages together come to about 0.001 credits.
- Seen in response headers: model list limit 60. The first chat reply showed 24 requests remaining, so the chat limit is lower. The time window is not confirmed.
- Seen in the account by Bhoomika: 1,250 credits, 1 credit = $1, no expiry, Free plan.
- Not confirmed: that the balance drops and no charge appears. Too small to see yet; check after the first full agent run.
- Not found: what happens at zero balance, and training cutoffs. Until a cutoff is found, every bug is labelled "possibly seen".
