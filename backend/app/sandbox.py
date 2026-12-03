"""Isolated execution sandboxes.

Each agent run gets its own container from a prebuilt image (toolchain already
installed). Repositories are cloned once on the host and packed into an
in-memory tarball, so every later sandbox for the same repo starts with a
single `put_archive` call instead of a network clone.
"""
import asyncio
import hashlib
import io
import posixpath
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

import docker

from . import config

WORKDIR = "/workspace"
LABEL = {"agent-harness": "1"}
_SKIP_DIRS = {"node_modules", ".venv", "venv", "__pycache__", ".pytest_cache"}

_client = None
_tar_cache: dict[str, bytes] = {}
_repo_locks: dict[str, asyncio.Lock] = {}


def client() -> docker.DockerClient:
    global _client
    if _client is None:
        _client = docker.from_env()
    return _client


def cleanup_stale() -> None:
    """Remove sandboxes left over from a previous (crashed) server process."""
    try:
        for c in client().containers.list(all=True, filters={"label": "agent-harness=1"}):
            c.remove(force=True)
    except Exception:
        pass


# ---------------------------------------------------------------- repo cache
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _source_dir(repo: str) -> Path:
    local = Path(repo).expanduser()
    if local.is_dir():
        return local
    if not local.is_absolute() and (PROJECT_ROOT / local).is_dir():
        return PROJECT_ROOT / local  # e.g. "examples/buggy-calc", whatever the server's cwd
    dest = config.CACHE_DIR / hashlib.sha1(repo.encode()).hexdigest()[:16]
    if not (dest / ".git").exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--depth", "1", "-q", repo, str(dest)], check=True)
    return dest


_GIT = ["git", "-c", "core.autocrlf=false", "-c", "user.name=harness", "-c", "user.email=harness@local",
        "-c", "commit.gpgsign=false"]


def _build_tar(src: Path) -> bytes:
    """Snapshot the repo *with* a baseline git commit, built once on the host.

    Doing the `git init/commit` here (instead of inside every sandbox) means a
    new sandbox needs exactly one put_archive call and zero exec round-trips.
    """
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "repo"
        shutil.copytree(src, work, ignore=shutil.ignore_patterns(*_SKIP_DIRS))
        run = lambda *a: subprocess.run([*_GIT, *a], cwd=work, check=True, capture_output=True)
        if not (work / ".git").exists():
            run("init", "-q")
        exclude = work / ".git" / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a", encoding="utf-8") as f:  # keep pyc/caches out of the patch
            f.write("\n__pycache__/\n*.pyc\n.pytest_cache/\nnode_modules/\n")
        if subprocess.run([*_GIT, "rev-parse", "-q", "--verify", "HEAD"], cwd=work,
                          capture_output=True).returncode != 0:
            run("add", "-A")
            run("commit", "-qm", "baseline")

        def keep(ti: tarfile.TarInfo):
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = "root"
            return ti

        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            tar.add(str(work), arcname=".", filter=keep)
        return buf.getvalue()


async def repo_tarball(repo: str) -> bytes:
    lock = _repo_locks.setdefault(repo, asyncio.Lock())
    async with lock:  # 100 agents on the same repo -> exactly one clone
        if repo not in _tar_cache:
            _tar_cache[repo] = await asyncio.to_thread(lambda: _build_tar(_source_dir(repo)))
        return _tar_cache[repo]


# ----------------------------------------------------------------- warm pool
def _start_container():
    return client().containers.run(
        config.SANDBOX_IMAGE,
        command="sleep infinity",
        detach=True,
        working_dir=WORKDIR,
        mem_limit="1g",
        nano_cpus=1_000_000_000,  # 1 CPU per agent
        labels=LABEL,
        environment={"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1"},
    )


class WarmPool:
    """Containers booted ahead of time, so claiming a sandbox is instant.

    Booting a container is the slow part (and Docker serialises it), so it
    happens in the background, before any agent asks. Every claim triggers a
    refill. If the pool is empty the agent falls back to a cold start.
    """

    def __init__(self):
        self.ready: asyncio.Queue = asyncio.Queue()
        self.pending = 0
        self._boot = asyncio.Semaphore(8)  # don't stampede the Docker daemon
        self._tasks: set[asyncio.Task] = set()

    @property
    def size(self) -> int:
        return self.ready.qsize()

    def refill(self) -> None:
        for _ in range(config.WARM_POOL_SIZE - self.ready.qsize() - self.pending):
            self.pending += 1
            t = asyncio.create_task(self._boot_one())
            self._tasks.add(t)
            t.add_done_callback(self._tasks.discard)

    async def _boot_one(self) -> None:
        try:
            async with self._boot:
                self.ready.put_nowait(await asyncio.to_thread(_start_container))
        except Exception:
            pass
        finally:
            self.pending -= 1

    async def take(self):
        try:
            c = self.ready.get_nowait()
        except asyncio.QueueEmpty:
            c = None
        self.refill()
        return c if c is not None else await asyncio.to_thread(_start_container)


POOL = WarmPool()


async def create_sandbox(repo: str, image: str = "", workdir: str = "", setup: str = ""):
    """Pick the sandbox backend from config. Both expose the same interface.

    A run that brings its own image (e.g. a SWE-bench instance) always uses local
    Docker: those images are pulled from a registry, not built as E2B templates.
    """
    if image:
        return await Sandbox.from_image(image, repo, workdir or WORKDIR, setup)
    if config.SANDBOX_BACKEND == "e2b":
        from .sandbox_e2b import E2BSandbox
        return await E2BSandbox.create(repo)
    return await Sandbox.create(repo)


# ------------------------------------------------------------------- sandbox
class Sandbox:
    def __init__(self, container, workdir: str = WORKDIR, setup: str = ""):
        self.c = container
        self.short_id = container.short_id
        self.workdir = workdir
        self.setup = setup  # runs before every command, e.g. activating a conda env

    @classmethod
    async def create(cls, repo: str) -> "Sandbox":
        tar, c = await asyncio.gather(repo_tarball(repo), POOL.take())
        try:
            # repo + baseline commit land in one call; nothing to install or init
            await asyncio.to_thread(c.put_archive, WORKDIR, tar)
        except Exception:
            await asyncio.to_thread(c.remove, force=True)
            raise
        return cls(c)

    @classmethod
    async def from_image(cls, image: str, repo: str, workdir: str, setup: str) -> "Sandbox":
        """Sandbox from a custom image whose repo is already inside (at `workdir`).

        No warm pool here: every image is different. The image is pulled on first use.
        """
        def start():
            try:
                client().images.get(image)
            except docker.errors.ImageNotFound:
                client().images.pull(image)
            return client().containers.run(
                image, command="sleep infinity", detach=True, working_dir=workdir,
                mem_limit="4g", nano_cpus=2_000_000_000, labels=LABEL,
                environment={"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1"},
            )

        sb = cls(await asyncio.to_thread(start), workdir, setup)
        try:
            if repo:
                await asyncio.to_thread(sb.c.put_archive, workdir, await repo_tarball(repo))
            # The image's repo is already at its base commit. Keep test/bytecode
            # artifacts out of the final patch, and anything untracked that the
            # image shipped with (e.g. a build/ dir left by `pip install -e .`):
            # the patch must contain only the agent's changes.
            await sb.exec("git rev-parse --git-dir >/dev/null 2>&1 && "
                          "printf '\\n__pycache__/\\n*.pyc\\n.pytest_cache/\\n' >> .git/info/exclude && "
                          "git ls-files --others --exclude-standard --directory | sed 's|^|/|' "
                          ">> .git/info/exclude")
        except Exception:
            await sb.destroy()
            raise
        return sb

    async def exec(self, cmd: str, timeout: int = 120) -> tuple[int, str]:
        shell, script = ("bash", f"{self.setup}\n{cmd}") if self.setup else ("sh", cmd)

        def run():
            r = self.c.exec_run(["timeout", str(timeout), shell, "-c", script], workdir=self.workdir)
            return r.exit_code, (r.output or b"").decode("utf-8", "replace")

        return await asyncio.to_thread(run)

    def path(self, p: str) -> str:
        return posixpath.normpath(posixpath.join(self.workdir, p or "."))

    async def write_file(self, p: str, content: str) -> None:
        full = self.path(p)
        data = content.encode()
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            info = tarfile.TarInfo(posixpath.basename(full))
            info.size, info.mode = len(data), 0o644
            tar.addfile(info, io.BytesIO(data))
        parent = posixpath.dirname(full)
        # keep an existing file's permissions (else a rewrite shows up as a mode change)
        _, mode = await self.exec(f"mkdir -p '{parent}'; stat -c %a '{full}' 2>/dev/null")
        if mode.strip().isdigit():
            info.mode = int(mode.strip(), 8)
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w") as tar:
                tar.addfile(info, io.BytesIO(data))
        await asyncio.to_thread(self.c.put_archive, parent, buf.getvalue())

    async def destroy(self) -> None:
        try:
            await asyncio.to_thread(self.c.remove, force=True)
        except Exception:
            pass
