"""Shared fixtures. Tests run without Docker, E2B or an LLM key:
the LLM is the scripted mock, and `LocalSandbox` runs commands in a temp dir."""
import asyncio
import os
import posixpath
import shutil
import subprocess
import sys
from pathlib import Path

# must be set before `app.config` is imported anywhere
os.environ.update(MOCK_LLM="1", WARM_POOL_SIZE="0", SANDBOX_BACKEND="docker", GEMINI_RPM="0")

import pytest  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
EXAMPLES = BACKEND.parent / "examples"
sys.path.insert(0, str(BACKEND))

BASH = shutil.which("bash") or "bash"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false"]


class LocalSandbox:
    """Same interface as the real sandboxes, backed by a local directory + bash."""

    def __init__(self, root: Path):
        self.root = root
        self.workdir = root.as_posix()
        self.short_id = "local"
        self.destroyed = False

    @classmethod
    def from_dir(cls, src: Path, dest: Path) -> "LocalSandbox":
        shutil.copytree(src, dest)
        subprocess.run([*GIT, "init", "-q"], cwd=dest, check=True)
        (dest / ".git" / "info" / "exclude").write_text("__pycache__/\n*.pyc\n.pytest_cache/\n")
        subprocess.run([*GIT, "add", "-A"], cwd=dest, check=True)
        subprocess.run([*GIT, "commit", "-qm", "baseline"], cwd=dest, check=True)
        return cls(dest)

    async def exec(self, cmd: str, timeout: int = 120) -> tuple[int, str]:
        def run():
            r = subprocess.run([BASH, "-c", cmd], cwd=self.root, capture_output=True, timeout=timeout,
                               env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
            return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")
        return await asyncio.to_thread(run)

    def path(self, p: str) -> str:
        return posixpath.normpath(posixpath.join(self.workdir, p or "."))

    async def write_file(self, p: str, content: str) -> None:
        full = Path(self.path(p))
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(content.encode())

    async def destroy(self) -> None:
        self.destroyed = True


@pytest.fixture
def calc_sandbox(tmp_path) -> LocalSandbox:
    return LocalSandbox.from_dir(EXAMPLES / "buggy-calc", tmp_path / "repo")


@pytest.fixture
def events():
    """Collects (type, data) emitted by the agent."""
    log = []
    emit = lambda t, d: log.append((t, d))  # noqa: E731
    return log, emit
