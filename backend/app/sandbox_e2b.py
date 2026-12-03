"""E2B cloud sandboxes.

Same interface as the Docker `Sandbox` (create / exec / write_file / destroy),
but each agent gets its own Firecracker microVM in E2B's cloud instead of a
local container. The agent loop doesn't know or care which one it has.

The VM boots from the `harness-sandbox` template, built from the same
Dockerfile as the local image (see sandbox-image/build_e2b_template.py), so the
toolchain is already installed. The repo snapshot comes from the same
in-memory tarball cache as the Docker backend, baseline git commit included.
"""
import asyncio
import posixpath

from e2b import AsyncSandbox, CommandExitException, RateLimitException, SandboxQuery, TimeoutException

from . import config
from .sandbox import WORKDIR, repo_tarball

META = {"agent-harness": "1"}
ENVS = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1"}
USER = "root"  # the template's /workspace and global git config belong to root


def _auth() -> dict:
    return {"api_key": config.E2B_API_KEY} if config.E2B_API_KEY else {}


async def _boot(attempts: int = 5) -> AsyncSandbox:
    """Create a microVM, backing off if E2B says we're at the plan's sandbox limit
    (e.g. a VM that was just killed hasn't been released yet)."""
    for i in range(attempts):
        try:
            return await AsyncSandbox.create(template=config.E2B_TEMPLATE, timeout=config.E2B_SANDBOX_TIMEOUT,
                                             metadata=META, envs=ENVS, **_auth())
        except RateLimitException:
            if i == attempts - 1:
                raise
            await asyncio.sleep(2 ** i)


class E2BSandbox:
    def __init__(self, sbx: AsyncSandbox):
        self.sbx = sbx
        self.short_id = sbx.sandbox_id[:12]
        self.workdir = WORKDIR

    @classmethod
    async def create(cls, repo: str) -> "E2BSandbox":
        # Boot the microVM and fetch the cached repo snapshot at the same time.
        tar, sbx = await asyncio.gather(repo_tarball(repo), _boot())
        sb = cls(sbx)
        try:
            await sbx.files.write("/tmp/repo.tar", tar, user=USER)
            code, out = await sb.exec(
                f"mkdir -p {WORKDIR} && tar -xf /tmp/repo.tar -C {WORKDIR} && rm /tmp/repo.tar",
                cwd="/")
            if code != 0:
                raise RuntimeError(f"repo upload failed: {out}")
        except Exception:
            await sb.destroy()
            raise
        return sb

    async def exec(self, cmd: str, timeout: int = 120, cwd: str = WORKDIR) -> tuple[int, str]:
        try:
            r = await self.sbx.commands.run(cmd, cwd=cwd, user=USER, timeout=timeout)
            return r.exit_code, r.stdout + r.stderr
        except CommandExitException as e:  # non-zero exit: still a normal result for the agent
            return e.exit_code, e.stdout + e.stderr
        except TimeoutException:
            return 124, f"command timed out after {timeout}s"

    def path(self, p: str) -> str:
        return posixpath.normpath(posixpath.join(WORKDIR, p or "."))

    async def write_file(self, p: str, content: str) -> None:
        full = self.path(p)
        await self.exec(f"mkdir -p '{posixpath.dirname(full)}'")
        await self.sbx.files.write(full, content, user=USER)

    async def destroy(self) -> None:
        try:
            await self.sbx.kill()
        except Exception:
            pass


async def cleanup_stale() -> None:
    """Kill E2B sandboxes left over from a previous (crashed) server process."""
    try:
        pages = AsyncSandbox.list(query=SandboxQuery(metadata=META), **_auth())
        while pages.has_next:
            for info in await pages.next_items():
                await AsyncSandbox.kill(info.sandbox_id, **_auth())
    except Exception:
        pass
