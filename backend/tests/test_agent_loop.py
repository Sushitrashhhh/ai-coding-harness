"""The autonomous loop end to end: provision -> act -> verify independently -> deliver a patch."""
import asyncio

import pytest

from app import agent, config
from app.orchestrator import Run

FIX = [
    ("replace_in_file", {"path": "calc.py", "old_text": "return a - b", "new_text": "return a + b"}),
    ("replace_in_file", {"path": "calc.py", "old_text": "    return a // b",
                         "new_text": "    if b == 0:\n        raise ValueError\n    return a / b"}),
    ("replace_in_file", {"path": "calc.py", "old_text": "(len(nums) - 1)", "new_text": "len(nums)"}),
    ("replace_in_file", {"path": "calc.py", "old_text": "in s if", "new_text": "in s.lower() if"}),
]


class ScriptedSession:
    """Plays back a fixed list of turns; each turn is a list of (tool, args)."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.results = []

    async def next(self):
        calls = self.turns.pop(0) if self.turns else [("finish", {"summary": "out of script"})]
        return {"reasoning": "thinking...", "text": "", "calls": calls}

    def add_results(self, results):
        self.results.append(results)

    def nudge(self, text):
        pass


def go(monkeypatch, sandbox, turns, test_cmd="python -m pytest -q", max_steps=0):
    monkeypatch.setattr(agent, "create_sandbox", lambda *a, **k: asyncio.sleep(0, sandbox))
    session = ScriptedSession(turns)
    monkeypatch.setattr(agent, "make_session", lambda *a, **k: session)
    run = Run(repo="x", task="fix it", test_cmd=test_cmd, max_steps=max_steps)
    log = []
    asyncio.run(agent.run_agent(run, lambda t, d: log.append((t, d))))
    return run, log, session


def statuses(log):
    return [d["status"] for t, d in log if t == "status"]


def test_successful_fix_is_verified_and_delivered_as_patch(monkeypatch, calc_sandbox):
    turns = [[("list_files", {})], FIX, [("run_command", {"command": "python -m pytest -q"})],
             [("finish", {"summary": "fixed 4 bugs"})]]
    run, log, _ = go(monkeypatch, calc_sandbox, turns)

    assert statuses(log) == ["provisioning", "running", "verifying", "succeeded"]
    assert run.status == "succeeded" and run.summary == "fixed 4 bugs"
    assert run.metrics["tests_passed"] is True and run.metrics["steps"] == 4
    # the patch is a real git diff of only the edited file
    assert run.diff.count("diff --git") == 1 and "+    return a + b" in run.diff
    assert run.metrics["files_changed"] == 1
    # final verification was run by the harness itself, flagged as such
    final = [d for t, d in log if t == "terminal" and d.get("final")]
    assert len(final) == 1 and final[0]["exit_code"] == 0
    assert log[-1][0] == "end" and calc_sandbox.destroyed


def test_agent_claiming_success_is_not_trusted(monkeypatch, calc_sandbox):
    # finishes immediately without fixing anything -> harness re-runs tests -> failed
    run, log, _ = go(monkeypatch, calc_sandbox, [[("finish", {"summary": "all tests pass!"})]])
    assert run.status == "failed" and run.metrics["tests_passed"] is False
    assert run.diff == ""


def test_step_limit_stops_a_looping_agent(monkeypatch, calc_sandbox):
    turns = [[("list_files", {})]] * 50
    run, log, _ = go(monkeypatch, calc_sandbox, turns, max_steps=3)
    assert run.metrics["steps"] == 3 and run.status == "failed"


def test_default_step_limit_comes_from_config(monkeypatch, calc_sandbox):
    monkeypatch.setattr(config, "MAX_STEPS", 2)
    run, _, _ = go(monkeypatch, calc_sandbox, [[("list_files", {})]] * 10)
    assert run.metrics["steps"] == 2


def test_tool_results_are_fed_back_to_the_model(monkeypatch, calc_sandbox):
    _, _, session = go(monkeypatch, calc_sandbox, [[("read_file", {"path": "calc.py"})]], max_steps=1)
    (name, result), = session.results[0]
    assert name == "read_file" and "def add" in result["content"]


def test_sandbox_failure_becomes_error_status_and_still_ends(monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("docker daemon not running")
    monkeypatch.setattr(agent, "create_sandbox", boom)
    run = Run(repo="x", task="t", test_cmd="")
    log = []
    asyncio.run(agent.run_agent(run, lambda t, d: log.append((t, d))))
    assert run.status == "error"
    assert any(t == "error" and "docker daemon" in d["message"] for t, d in log)
    assert log[-1][0] == "end" and log[-1][1]["status"] == "error"


@pytest.mark.parametrize("test_cmd,expected", [("", "succeeded"), ("true", "succeeded"), ("false", "failed")])
def test_verification_uses_the_test_command(monkeypatch, calc_sandbox, test_cmd, expected):
    run, _, _ = go(monkeypatch, calc_sandbox, [[("finish", {"summary": "done"})]], test_cmd=test_cmd)
    assert run.status == expected
