"""Runs untrusted code in a container with no network and no access to this computer's files."""
import hashlib
import io
import subprocess
import tarfile
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path


class SandboxError(RuntimeError):
    """The container itself failed, which says nothing about the code inside it."""


@dataclass(frozen=True)
class SandboxResult:
    exit_code: int
    output: str
    timed_out: bool


def build_image(python_version: str, packages: list[str], system_packages: list[str] = ()) -> str:
    dockerfile = f"FROM python:{python_version}-slim\n"
    if system_packages:
        dockerfile += ("RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends "
                       f"{' '.join(system_packages)} && rm -rf /var/lib/apt/lists/*\n")
    if packages:
        dockerfile += f"RUN pip install --no-cache-dir {' '.join(packages)}\n"
    dockerfile += "RUN useradd -u 1000 runner\nUSER 1000\n"
    tag = "patchgate:" + hashlib.sha256(dockerfile.encode()).hexdigest()[:12]
    if subprocess.run(["docker", "image", "inspect", tag], capture_output=True).returncode:
        p = subprocess.run(["docker", "build", "-q", "-t", tag, "-"], input=dockerfile, capture_output=True, text=True)
        if p.returncode:
            raise SandboxError(p.stderr)
    return tag


def run_in_sandbox(image: str, source: Path, command: list[str], timeout: int) -> SandboxResult:
    # The source is piped in as a tar file, so nothing on this computer is mounted.
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        tar.add(source, arcname=".")
    name = f"patchgate-{uuid.uuid4().hex[:12]}"
    docker = ["docker", "run", "--rm", "-i", "--name", name, "--network", "none", "--read-only",
              "--tmpfs", "/work:exec,uid=1000,size=256m", "--tmpfs", "/tmp:size=64m", "--workdir", "/work",
              "--memory", "512m", "--pids-limit", "128", "--cap-drop", "ALL",
              "--security-opt", "no-new-privileges", "-e", "PYTHONDONTWRITEBYTECODE=1", image,
              "sh", "-c", 'tar -xf - && t=$1 && shift && exec timeout -k 2 "$t" "$@" </dev/null',
              "sh", str(timeout), *command]
    try:
        # shortcut: output is held in memory, cap it if a run ever prints gigabytes
        p = subprocess.run(docker, input=buf.getvalue(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=timeout + 30)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "kill", name], capture_output=True)
        return SandboxResult(137, "", True)
    output = p.stdout.decode(errors="replace")
    if p.returncode == 125 or output.startswith("docker:"):
        raise SandboxError(output)
    return SandboxResult(p.returncode, output, p.returncode in (124, 137))


def run_tests(image: str, source: Path, args: list[str], timeout: int) -> tuple[dict[str, str], SandboxResult]:
    """Run pytest and return {test id: passed, failed or skipped}. A test that never reported is missing."""
    marker = uuid.uuid4().hex
    script = f'python -m pytest -q -p no:cacheprovider --junitxml=/tmp/r.xml "$@"; echo; echo {marker}; cat /tmp/r.xml'
    result = run_in_sandbox(image, source, ["sh", "-c", script, "sh", *args], timeout)
    try:
        cases = ET.fromstring(result.output.rpartition(marker)[2].strip()).iter("testcase")
    except ET.ParseError:
        return {}, result
    status = {}
    for case in cases:
        kinds = {child.tag for child in case}
        test_id = f"{case.get('classname')}::{case.get('name')}"
        status[test_id] = "failed" if kinds & {"failure", "error"} else "skipped" if "skipped" in kinds else "passed"
    return status, result
