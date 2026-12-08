"""Command execution for the agent.

Two runners share one interface:

* ``LocalRunner``  – runs on the host, but only allow-listed programs, with a
  timeout and a scrubbed environment (no API keys / tokens leak to the repo's
  code). Good for development.
* ``DockerRunner`` – runs every command in a throwaway container with
  ``--network none``, CPU/memory/pid limits and a read-only root filesystem.
  Use this for untrusted repositories.
"""
from __future__ import annotations

import os
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path

MAX_OUTPUT = 12_000  # characters returned to the model

DEFAULT_ALLOWED = {
    "pytest", "python", "python3", "pip", "ls", "cat", "head", "tail", "grep",
    "find", "wc", "diff", "git", "ruff", "mypy", "echo", "sed", "awk", "sort",
}
# git sub-commands the agent may use (it must never push or rewrite history)
ALLOWED_GIT = {"status", "diff", "log", "show", "grep", "ls-files", "blame"}
SECRET_ENV = ("ANTHROPIC_API_KEY", "GITHUB_TOKEN", "GH_TOKEN", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")


@dataclass
class CommandResult:
    command: str
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    def render(self) -> str:
        out = self.stdout
        err = self.stderr
        body = f"$ {self.command}\nexit code: {self.returncode}{' (TIMED OUT)' if self.timed_out else ''}\n"
        if out:
            body += f"--- stdout ---\n{out}\n"
        if err:
            body += f"--- stderr ---\n{err}\n"
        return truncate(body)


def truncate(s: str, limit: int = MAX_OUTPUT) -> str:
    if len(s) <= limit:
        return s
    half = limit // 2
    return s[:half] + f"\n\n... [{len(s) - limit} characters truncated] ...\n\n" + s[-half:]


class CommandNotAllowed(ValueError):
    pass


def check_allowed(command: str, allowed: set[str]) -> list[str]:
    try:
        parts = shlex.split(command)
    except ValueError as e:
        raise CommandNotAllowed(f"could not parse command: {e}") from e
    if not parts:
        raise CommandNotAllowed("empty command")
    banned_tokens = {"|", ";", "&&", "||", ">", ">>", "<", "&", "`", "$("}
    if any(tok in banned_tokens or tok.startswith("$(") for tok in parts):
        raise CommandNotAllowed("pipes, redirects and command chaining are not allowed; run one command at a time")
    prog = os.path.basename(parts[0])
    if prog not in allowed:
        raise CommandNotAllowed(f"'{prog}' is not allowed. Allowed programs: {', '.join(sorted(allowed))}")
    if prog == "git" and (len(parts) < 2 or parts[1] not in ALLOWED_GIT):
        raise CommandNotAllowed(f"only read-only git sub-commands are allowed: {', '.join(sorted(ALLOWED_GIT))}")
    if prog == "pip" and (len(parts) < 2 or parts[1] not in {"list", "show", "freeze"}):
        raise CommandNotAllowed("pip may only be used to inspect installed packages")
    return parts


class Runner:
    def run(self, command: str, cwd: Path, timeout: int = 120) -> CommandResult:  # pragma: no cover - interface
        raise NotImplementedError


class LocalRunner(Runner):
    def __init__(self, allowed: set[str] | None = None) -> None:
        self.allowed = allowed or DEFAULT_ALLOWED

    def run(self, command: str, cwd: Path, timeout: int = 120) -> CommandResult:
        try:
            argv = check_allowed(command, self.allowed)
        except CommandNotAllowed as e:
            return CommandResult(command, 126, "", f"blocked: {e}")
        env = {k: v for k, v in os.environ.items() if k not in SECRET_ENV}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        try:
            p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)
            return CommandResult(command, p.returncode, p.stdout, p.stderr)
        except subprocess.TimeoutExpired as e:
            return CommandResult(command, 124, _s(e.stdout), _s(e.stderr), timed_out=True)
        except FileNotFoundError as e:
            return CommandResult(command, 127, "", str(e))


class DockerRunner(Runner):
    def __init__(self, image: str = "issue2pr-sandbox:latest", memory: str = "1g", cpus: str = "1",
                 allowed: set[str] | None = None) -> None:
        self.image = image
        self.memory = memory
        self.cpus = cpus
        self.allowed = allowed or DEFAULT_ALLOWED

    def run(self, command: str, cwd: Path, timeout: int = 120) -> CommandResult:
        try:
            argv = check_allowed(command, self.allowed)
        except CommandNotAllowed as e:
            return CommandResult(command, 126, "", f"blocked: {e}")
        docker = [
            "docker", "run", "--rm", "--network", "none",
            "--memory", self.memory, "--cpus", self.cpus, "--pids-limit", "256",
            "--read-only", "--tmpfs", "/tmp:rw,size=256m",
            "--security-opt", "no-new-privileges",
            "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-v", f"{cwd.resolve()}:/work", "-w", "/work",
            self.image, *argv,
        ]
        try:
            p = subprocess.run(docker, capture_output=True, text=True, timeout=timeout + 15)
            return CommandResult(command, p.returncode, p.stdout, p.stderr)
        except subprocess.TimeoutExpired as e:
            return CommandResult(command, 124, _s(e.stdout), _s(e.stderr), timed_out=True)


def _s(x: bytes | str | None) -> str:
    if x is None:
        return ""
    return x.decode(errors="replace") if isinstance(x, bytes) else x
