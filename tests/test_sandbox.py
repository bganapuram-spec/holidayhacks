import pytest

from patchgate.sandbox import build_image, run_in_sandbox, run_tests

NET = "import socket; socket.create_connection(('1.1.1.1', 53), 3)"


@pytest.fixture(scope="session")
def image():
    return build_image("3.12", ["pytest==8.4.2"])


def test_sandbox_runs_the_given_source(image, tmp_path):
    (tmp_path / "hi.txt").write_text("hello")
    r = run_in_sandbox(image, tmp_path, ["cat", "hi.txt"], 20)
    assert (r.exit_code, r.output, r.timed_out) == (0, "hello", False)


def test_sandbox_has_no_network(image, tmp_path):
    r = run_in_sandbox(image, tmp_path, ["python", "-c", NET], 20)
    assert r.exit_code != 0
    assert "unreachable" in r.output


def test_sandbox_timeout(image, tmp_path):
    r = run_in_sandbox(image, tmp_path, ["python", "-c", "while True: pass"], 2)
    assert r.timed_out is True


def test_sandbox_is_not_root_and_cannot_change_the_original(image, tmp_path):
    (tmp_path / "f").write_text("original")
    r = run_in_sandbox(image, tmp_path, ["sh", "-c", "id -u; echo changed > f; cat f"], 20)
    assert r.output.split() == ["1000", "changed"]
    assert (tmp_path / "f").read_text() == "original"


def test_run_tests_reports_each_test(image, tmp_path):
    (tmp_path / "test_x.py").write_text(
        "import pytest\ndef test_ok(): pass\ndef test_bad(): assert 0\n@pytest.mark.skip\ndef test_skip(): pass\n")
    results, _ = run_tests(image, tmp_path, ["test_x.py"], 30)
    assert results == {"test_x::test_ok": "passed", "test_x::test_bad": "failed", "test_x::test_skip": "skipped"}


def test_run_tests_early_exit_reports_nothing(image, tmp_path):
    (tmp_path / "test_x.py").write_text("import os\ndef test_ok(): os._exit(0)\n")
    results, _ = run_tests(image, tmp_path, ["test_x.py"], 30)
    assert results == {}
