import pytest

from patchgate.reference import load_reference, measure
from tests.test_tasks import TASK_IDS


@pytest.mark.parametrize("task_id", TASK_IDS)
def test_human_tests_fail_before_and_pass_after(task_id):
    base, base_with_human_tests, fixed = measure(task_id)
    ref = load_reference(task_id)
    # Every test was collected on both versions, so a failure is not an import or setup error.
    assert set(base_with_human_tests) == set(fixed)
    assert ref["fail_to_pass"]
    assert {t for t, s in base_with_human_tests.items() if s == "failed"} >= set(ref["fail_to_pass"])
    assert all(fixed[t] == "passed" for t in ref["fail_to_pass"])
    # Nothing that worked before is broken by the human fix.
    assert ref["pass_to_pass"]
    assert set(ref["pass_to_pass"]) == {t for t, s in base.items() if s == "passed"}
    assert all(fixed[t] == "passed" for t in ref["pass_to_pass"])
