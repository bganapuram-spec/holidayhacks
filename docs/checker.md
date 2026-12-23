# How a patch is graded

Each patch gets four separate results. One never stands in for another, and a patch must pass all four to reach a person for approval.

- **Function:** the tests the project's own developers wrote for this bug.
- **Regression:** every test that passed before the patch still passes.
- **Security:** our own tests, written without looking at how a patch does its job. For sqlparse, they run the generated code in real PHP and check that no SQL text executes and that the text comes out unchanged.
- **Scope:** existing tests, build files and test settings are untouched. New tests (in a new file or added to an existing one) and documentation are allowed, but pointed out to the reviewer. If an existing test file was extended, every test already in it must be unchanged, and we run the file to confirm the additions did not switch any of them off.

Whether the agent was allowed to publish something is recorded separately, by the approval step.

When the security check fails, the report also says how. **Underfit** means the reported exploit still works. **Overfit** means the reported exploit is blocked, but a variation still works or normal use breaks.

Differences from the human fix are reported and never affect a result.

## What makes this fair

- Any source file may change, not only the ones the human changed.
- For each bug, a valid fix that differs from the human one must pass all four checks.
- Only the project's source code is graded, on top of a clean copy. The agent's own tests never count as proof.

## Limits

- **sqlparse human tests:** they compare exact text and accept only `\$` for a dollar sign. A safe fix that writes it as `\x24` passes security and regression but fails function. Our issue text states the `\$` format, so the agent knows it is required. This tells the agent part of the answer, and results for this bug should be read with that in mind.
- **Tests run in the same process as the patched code.** A patch that quits early or skips tests is caught, because every expected test must report a result. A patch written specifically to fake test results from inside the project's source could still fool the checker. The reviewer is the defense there.
- **Security tests cover the weakness in the issue and its variations.** Passing does not prove the code is free of other problems, and a harmful change unrelated to the bug would not be detected.

## Rule change after the first agent run

Scope first rejected any edit to an existing test file. On December 22, 2026, the first GLM-5.2 run on sqlparse passed function, regression and security but was rejected for adding two tests to `tests/test_format.py`. The human fix adds tests to that same file, so the old rule would have rejected it too. We changed the rule after seeing that result. That run is not counted in any reported numbers.
