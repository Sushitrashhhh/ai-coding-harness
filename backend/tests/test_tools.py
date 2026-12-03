"""The agent's tools: what the LLM can actually do inside a sandbox."""
import asyncio

from app.agent import clip, execute_tool


def run(sb, name, args, emit=lambda *a: None):
    return asyncio.run(execute_tool(sb, name, args, emit))


def test_list_files_skips_git(calc_sandbox):
    out = run(calc_sandbox, "list_files", {})["output"]
    assert "calc.py" in out and "test_calc.py" in out
    assert "/.git" not in out


def test_read_file_whole(calc_sandbox):
    assert "def add(a, b):" in run(calc_sandbox, "read_file", {"path": "calc.py"})["content"]


def test_read_file_range_has_line_numbers(calc_sandbox):
    content = run(calc_sandbox, "read_file", {"path": "calc.py", "start_line": 4, "end_line": 5})["content"]
    lines = content.rstrip("\n").splitlines()
    assert len(lines) == 2
    assert lines[0].split()[0] == "4" and "def add" in lines[0]


def test_read_missing_file_is_an_error_not_a_crash(calc_sandbox):
    assert "error" in run(calc_sandbox, "read_file", {"path": "nope.py"})
    assert "error" in run(calc_sandbox, "read_file", {"path": "nope.py", "start_line": 1})


def test_read_large_file_suggests_ranges(calc_sandbox):
    run(calc_sandbox, "write_file", {"path": "big.txt", "content": "x" * 50 + "\n" * 0 + ("line\n" * 9000)})
    res = run(calc_sandbox, "read_file", {"path": "big.txt"})
    assert "truncated" in res["content"] and "start_line" in res["note"]


def test_replace_in_file_exact_single_match(calc_sandbox):
    assert run(calc_sandbox, "replace_in_file",
               {"path": "calc.py", "old_text": "return a - b", "new_text": "return a + b"}) == {"ok": True}
    assert "return a + b" in (calc_sandbox.root / "calc.py").read_text()


def test_replace_in_file_rejects_ambiguous_and_missing(calc_sandbox):
    before = (calc_sandbox.root / "calc.py").read_text()
    many = run(calc_sandbox, "replace_in_file", {"path": "calc.py", "old_text": "return", "new_text": "x"})
    none = run(calc_sandbox, "replace_in_file", {"path": "calc.py", "old_text": "not here", "new_text": "x"})
    assert "found" in many["error"] and "found 0" in none["error"]
    assert (calc_sandbox.root / "calc.py").read_text() == before  # nothing changed


def test_write_file_creates_nested_dirs(calc_sandbox):
    assert run(calc_sandbox, "write_file", {"path": "a/b/c.txt", "content": "hi"})["ok"]
    assert (calc_sandbox.root / "a" / "b" / "c.txt").read_text() == "hi"


def test_run_command_reports_exit_code_and_streams_to_terminal(calc_sandbox, events):
    log, emit = events
    res = run(calc_sandbox, "run_command", {"command": "echo hello; exit 3"}, emit)
    assert res["exit_code"] == 3 and "hello" in res["output"]
    assert log == [("terminal", {"command": "echo hello; exit 3", "exit_code": 3, "output": "hello\n"})]


def test_unknown_tool_and_bad_args_return_errors(calc_sandbox):
    assert "unknown tool" in run(calc_sandbox, "rm_rf", {})["error"]
    assert "KeyError" in run(calc_sandbox, "read_file", {})["error"]  # missing required arg


def test_clip_keeps_head_and_tail():
    s = "A" * 100 + "B" * 100
    out = clip(s, 50)
    assert out.startswith("A" * 25) and out.endswith("B" * 25) and "truncated" in out
    assert clip("short", 50) == "short"
