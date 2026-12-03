"""Repo snapshotting, LLM rate limiting, sandbox backend selection, and (optionally) real Docker."""
import asyncio
import io
import tarfile
import time

import pytest

from app import config, llm, sandbox
from app.sandbox import _build_tar
from conftest import EXAMPLES


def test_repo_snapshot_has_baseline_commit_and_skips_junk(tmp_path):
    src = tmp_path / "repo"
    (src / "node_modules" / "pkg").mkdir(parents=True)
    (src / "node_modules" / "pkg" / "index.js").write_text("junk")
    (src / "__pycache__").mkdir()
    (src / "__pycache__" / "m.pyc").write_bytes(b"\0")
    (src / "main.py").write_text("print('hi')\n")

    tar = tarfile.open(fileobj=io.BytesIO(_build_tar(src)))
    names = tar.getnames()
    assert "./main.py" in names and "./.git/HEAD" in names
    assert not any("node_modules" in n or "__pycache__" in n for n in names)
    exclude = tar.extractfile("./.git/info/exclude").read().decode()
    assert "__pycache__/" in exclude and "*.pyc" in exclude
    assert all(m.uid == 0 for m in tar.getmembers())


def test_snapshot_does_not_touch_the_source_repo():
    before = sorted(p.name for p in (EXAMPLES / "buggy-calc").iterdir())
    _build_tar(EXAMPLES / "buggy-calc")
    assert sorted(p.name for p in (EXAMPLES / "buggy-calc").iterdir()) == before  # no .git created


def test_repo_tarball_is_built_once_for_concurrent_callers(monkeypatch):
    calls = 0

    def fake_build(src):
        nonlocal calls
        calls += 1
        time.sleep(0.05)
        return b"tar"

    monkeypatch.setattr(sandbox, "_build_tar", fake_build)
    monkeypatch.setattr(sandbox, "_tar_cache", {})
    monkeypatch.setattr(sandbox, "_repo_locks", {})

    async def main():
        return await asyncio.gather(*(sandbox.repo_tarball(str(EXAMPLES / "buggy-calc")) for _ in range(20)))

    assert asyncio.run(main()) == [b"tar"] * 20
    assert calls == 1  # 20 agents on one repo -> one snapshot


def test_rate_limiter_spaces_requests_evenly():
    limiter = llm.RateLimiter(rpm=600)  # one slot every 0.1 s

    async def main():
        t0 = time.monotonic()
        await asyncio.gather(*(limiter.wait() for _ in range(5)))
        return time.monotonic() - t0

    elapsed = asyncio.run(main())
    assert 0.35 <= elapsed < 1.0  # 5 requests -> 4 gaps of 0.1 s


def test_rate_limiter_disabled_when_rpm_is_zero():
    limiter = llm.RateLimiter(rpm=0)

    async def main():
        await asyncio.gather(*(limiter.wait() for _ in range(50)))

    t0 = time.monotonic()
    asyncio.run(main())
    assert time.monotonic() - t0 < 0.2


def test_e2b_backend_caps_concurrency_at_the_plan_limit(monkeypatch):
    monkeypatch.setattr(config, "SANDBOX_BACKEND", "e2b")
    monkeypatch.setattr(config, "MAX_CONCURRENT_RUNS", 100)
    monkeypatch.setattr(config, "E2B_MAX_SANDBOXES", 10)
    assert config.max_concurrent_runs() == 10
    monkeypatch.setattr(config, "SANDBOX_BACKEND", "docker")
    assert config.max_concurrent_runs() == 100


def test_custom_image_runs_always_use_docker(monkeypatch):
    seen = {}

    async def fake_from_image(image, repo, workdir, setup):
        seen.update(image=image, workdir=workdir, setup=setup)
        return "docker-sandbox"

    monkeypatch.setattr(config, "SANDBOX_BACKEND", "e2b")
    monkeypatch.setattr(sandbox.Sandbox, "from_image", staticmethod(fake_from_image))
    got = asyncio.run(sandbox.create_sandbox("", image="swebench/x:latest", workdir="/testbed", setup="conda"))
    assert got == "docker-sandbox"
    assert seen == {"image": "swebench/x:latest", "workdir": "/testbed", "setup": "conda"}


def _docker_ready() -> bool:
    try:
        sandbox.client().images.get(config.SANDBOX_IMAGE)
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _docker_ready(), reason="needs Docker and the harness-sandbox image")
def test_real_docker_sandbox_roundtrip():
    async def main():
        sb = await sandbox.Sandbox.create(str(EXAMPLES / "buggy-calc"))
        try:
            code, out = await sb.exec("python -m pytest -q")
            await sb.write_file("calc.py", (await sb.exec("cat calc.py"))[1].replace("a - b", "a + b"))
            _, diff = await sb.exec("git add -A >/dev/null 2>&1; git diff --cached --name-only")
            return code, out, diff
        finally:
            await sb.destroy()

    code, out, diff = asyncio.run(main())
    assert code == 1 and "5 failed" in out      # planted bugs fail before the fix
    assert diff.split() == ["calc.py"]          # only the edit is in the patch, no .pyc


def test_project_relative_repo_paths_resolve_from_any_cwd(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # not the project root
    assert sandbox._source_dir("examples/buggy-calc") == EXAMPLES / "buggy-calc"
