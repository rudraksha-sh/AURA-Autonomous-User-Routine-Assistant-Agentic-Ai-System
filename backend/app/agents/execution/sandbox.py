"""Bounded execution in an operator-configured Linux Docker sandbox."""
import base64
import binascii
import json
import os
import re
import subprocess
import threading
from uuid import uuid4
from typing import Annotated, Literal

from pydantic import Field, model_validator

from app.agents.execution.registry import Output, Tool, ToolModel, register
from app.agents.execution.workspace_tools import PathValue
from app.integrations.google.artifacts import ArtifactReference, load

OUTPUT_LIMIT = 32768
CPU_SECONDS = 4  # Workflow reservation for a half-CPU, eight-second container.
PROCESS_CPU_SECONDS = 3
MEMORY_MIB = 128
# The script creates one fixed file in tmpfs. The runner transfers bytes without
# mounting a host directory or executing an archive extractor on the host.
FILE_RUNNER = r"""
import base64
import os
import stat
import subprocess
import sys

status = subprocess.run([sys.executable, '-I', '-B', '-'], stdin=sys.stdin).returncode
if status:
    sys.exit(status if status > 0 else 128 - status)
with os.fdopen(os.open('/tmp/aura-output', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as artifact:
    if not stat.S_ISREG(os.fstat(artifact.fileno()).st_mode):
        sys.exit('Generated artifact must be a regular file')
    data = artifact.read(8193)
if len(data) > 8192:
    sys.exit('Generated artifact exceeds 8 KiB')
sys.stdout.buffer.write(sys.argv[1].encode() + base64.b64encode(data))
"""

COMMANDS = {"python.version": ["/usr/local/bin/python", "-I", "--version"],
            "text.sort": ["/usr/bin/sort"], "text.count": ["/usr/bin/wc", "-l"]}

INPUT_RUNNER = """
import base64
import json
import sys
payload = json.load(sys.stdin)
with open('/tmp/aura-input', 'xb') as stream:
    stream.write(base64.b64decode(payload['data']))
exec(compile(payload['script'], '<aura-script>', 'exec'), {'__name__': '__main__'})
"""


class PythonInput(ToolModel):
    script: Annotated[str, Field(min_length=1, max_length=16384)]
    stdout_artifact: PathValue | None = None
    file_artifact: PathValue | None = None
    input_artifact: ArtifactReference | None = None

    @model_validator(mode="after")
    def distinct_paths(self):
        if self.file_artifact and self.file_artifact == self.stdout_artifact:
            raise ValueError("Artifact paths must be distinct.")
        if self.file_artifact and self.input_artifact:
            raise ValueError("Input and generated file transfer cannot be combined.")
        return self


class CommandInput(ToolModel):
    command: Literal["python.version", "text.sort", "text.count"]
    stdin: Annotated[str, Field(max_length=16384)] = ""
    stdout_artifact: PathValue | None = None


class SandboxOutput(Output):
    stdout: str
    stderr: str
    exit_code: int
    termination: Literal["exited", "timeout", "output_limit"]


def _collect(stream, buffer, overflow):
    with stream:
        while chunk := stream.read1(4096):
            remaining = OUTPUT_LIMIT - len(buffer)
            buffer.extend(chunk[:remaining])
            if len(chunk) > remaining:
                overflow.set()
                return


def _feed(stream, data):
    try:
        with stream:
            stream.write(data)
    except (BrokenPipeError, OSError):
        pass


def run_container(arguments, data, timeout):
    image = os.getenv("AURA_TOOL_SANDBOX_IMAGE", "")
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        raise PermissionError("A trusted local sandbox image ID is required.")
    name = "aura-tool-" + uuid4().hex
    command = [
        "docker", "run", "--pull=never", "--platform=linux", "--rm", "--name", name,
        "--interactive", "--network=none", "--ipc=private", "--read-only",
        "--user=65534:65534", "--cap-drop=ALL", "--security-opt=no-new-privileges",
        f"--memory={MEMORY_MIB}m", f"--memory-swap={MEMORY_MIB}m", "--cpus=0.5", "--pids-limit=24",
        f"--ulimit=cpu={PROCESS_CPU_SECONDS}:{PROCESS_CPU_SECONDS}", "--ulimit=nofile=64:64", "--log-driver=none",
        "--no-healthcheck", "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=8m,mode=1777",
        "--workdir=/tmp", "--entrypoint", arguments[0], image, *arguments[1:],
    ]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    stdout, stderr = bytearray(), bytearray()
    overflow = threading.Event()
    threads = [
        threading.Thread(target=_collect, args=(process.stdout, stdout, overflow), daemon=True),
        threading.Thread(target=_collect, args=(process.stderr, stderr, overflow), daemon=True),
        threading.Thread(target=_feed, args=(process.stdin, data), daemon=True),
    ]
    for thread in threads:
        thread.start()
    from time import monotonic
    deadline = monotonic() + timeout
    termination = "exited"
    try:
        while process.poll() is None:
            if overflow.wait(0.025):
                termination = "output_limit"
                break
            if monotonic() >= deadline:
                termination = "timeout"
                break
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=2)
            # Killing the CLI alone does not stop the container.
            subprocess.run(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=3, check=False)
        for thread in threads:
            thread.join(timeout=1)
    if overflow.is_set():
        termination = "output_limit"
    if termination == "exited" and process.returncode in {125, 126, 127}:
        raise PermissionError("The configured sandbox could not run the command.")
    return SandboxOutput(stdout=stdout.decode(errors="replace"), stderr=stderr.decode(errors="replace"),
                         exit_code=process.returncode, termination=termination)


def execute(workspace, request, *, python=False):
    path = request.stdout_artifact
    file_path = request.file_artifact if python else None
    marker = "AURA_ARTIFACT_" + uuid4().hex if file_path else None
    args = ["/usr/local/bin/python", "-I", "-B", "-"] if python else COMMANDS[request.command]
    if marker:
        args = ["/usr/local/bin/python", "-I", "-B", "-c", FILE_RUNNER, marker]
    data = request.script if python else request.stdin
    if python and request.input_artifact:
        content, _ = load(workspace, request.input_artifact, 16384)
        data = json.dumps({"data": base64.b64encode(content).decode(), "script": request.script})
        args = ["/usr/local/bin/python", "-I", "-B", "-c", INPUT_RUNNER]
    result = run_container(args, data.encode(), timeout=8)
    if result.termination != "exited" or result.exit_code != 0:
        return result
    artifacts = []
    if marker:
        stdout, separator, encoded = result.stdout.rpartition(marker)
        if not separator:
            raise ValueError("Generated artifact transfer is missing.")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("Generated artifact transfer is malformed.") from None
        if len(data) > 8192:
            raise ValueError("Generated artifact exceeds 8 KiB.")
        result.stdout = stdout
        artifacts.append((file_path, data, "application/octet-stream"))
    if path:
        artifacts.append((path, result.stdout.encode(), "text/plain"))
    if artifacts:
        with workspace.transaction(write=True) as db:
            for destination, content, media in artifacts:
                result.artifacts.append(workspace.put(db, destination, content, media))
    return result


def register_builtins():
    register(Tool("sandbox.python", "Run Python in a networkless Linux container.",
                  "sandbox.execute", "high", PythonInput, SandboxOutput,
                  lambda w, r: execute(w, r, python=True), timeout=16, evidence="process_result"))
    register(Tool("sandbox.command", "Run an allowlisted command in a networkless Linux container.",
                  "sandbox.execute", "high", CommandInput, SandboxOutput, execute, timeout=16,
                  evidence="process_result"))
