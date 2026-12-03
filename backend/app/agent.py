"""The autonomous loop: analyze repo -> edit code -> run tests -> deliver patch."""
import shlex
import time

from . import config
from .llm import make_session
from .sandbox import create_sandbox

SYSTEM_PROMPT = """You are an autonomous software engineer working in an isolated sandbox.
The repository is at {workdir} (your current directory) and is a git repo.

Workflow:
1. Explore the repo with list_files, read_file and run_command (e.g. grep -rn) to understand it.
2. Make minimal, focused changes. Use replace_in_file for edits to existing files
   (old_text must match the file exactly, including indentation); use write_file
   for new files (always the FULL content). For large files, read_file with
   start_line/end_line.
3. Run the tests with run_command.
4. Iterate until the tests pass.
5. Call finish with a short summary of what you changed and why.

Rules: never ask questions - you are fully autonomous. Keep changes minimal.
Always run the tests before calling finish."""

TOOLS = [
    {
        "name": "list_files",
        "description": "List files in a directory of the repository (recursive).",
        "parameters": {"type": "OBJECT", "properties": {
            "path": {"type": "STRING", "description": "Directory, relative to repo root. Default '.'"},
            "depth": {"type": "INTEGER", "description": "Max depth, default 3"},
        }},
    },
    {
        "name": "read_file",
        "description": "Read a text file. With start_line/end_line, returns that range with line numbers.",
        "parameters": {"type": "OBJECT", "properties": {
            "path": {"type": "STRING"},
            "start_line": {"type": "INTEGER", "description": "1-based, optional"},
            "end_line": {"type": "INTEGER", "description": "inclusive, optional"},
        }, "required": ["path"]},
    },
    {
        "name": "replace_in_file",
        "description": "Replace one exact occurrence of old_text with new_text in a file. "
                       "old_text must appear exactly once; include enough context to make it unique.",
        "parameters": {"type": "OBJECT", "properties": {
            "path": {"type": "STRING"}, "old_text": {"type": "STRING"}, "new_text": {"type": "STRING"}},
            "required": ["path", "old_text", "new_text"]},
    },
    {
        "name": "write_file",
        "description": "Create or overwrite a file with the given full content.",
        "parameters": {"type": "OBJECT", "properties": {
            "path": {"type": "STRING"}, "content": {"type": "STRING"}},
            "required": ["path", "content"]},
    },
    {
        "name": "run_command",
        "description": "Run a shell command in the repo root (e.g. tests, grep). 120s timeout.",
        "parameters": {"type": "OBJECT", "properties": {
            "command": {"type": "STRING"}}, "required": ["command"]},
    },
    {
        "name": "finish",
        "description": "Call when the task is complete and tests pass.",
        "parameters": {"type": "OBJECT", "properties": {
            "summary": {"type": "STRING"}}, "required": ["summary"]},
    },
]


def clip(s: str, n: int = 8000) -> str:
    if len(s) <= n:
        return s
    return s[: n // 2] + f"\n... [{len(s) - n} chars truncated] ...\n" + s[-n // 2:]


def preview(obj: dict, n: int = 2000) -> dict:
    return {k: clip(v, n) if isinstance(v, str) else v for k, v in obj.items()}


async def execute_tool(sb, name: str, args: dict, emit) -> dict:
    try:
        if name == "list_files":
            path = shlex.quote(sb.path(args.get("path", ".")))
            depth = int(args.get("depth", 3))
            _, out = await sb.exec(
                f"find {path} -maxdepth {depth} -not -path '*/.git*' | sort | head -300")
            return {"output": out}
        if name == "read_file":
            path = shlex.quote(sb.path(args["path"]))
            if args.get("start_line") or args.get("end_line"):
                a = max(1, int(args.get("start_line") or 1))
                b = int(args.get("end_line") or a + 199)
                code, out = await sb.exec(
                    f"test -f {path} && awk 'NR>={a} && NR<={b} {{printf \"%6d  %s\\n\", NR, $0}}' {path}")
            else:
                code, out = await sb.exec(f"cat {path}")
            if code != 0:
                return {"error": out or "file not found"}
            if len(out) > 20000:
                _, n = await sb.exec(f"wc -l < {path}")
                return {"content": clip(out, 20000),
                        "note": f"file has {n.strip()} lines; read it in ranges with start_line/end_line"}
            return {"content": out}
        if name == "replace_in_file":
            path = shlex.quote(sb.path(args["path"]))
            code, text = await sb.exec(f"cat {path}")
            if code != 0:
                return {"error": text or "file not found"}
            n = text.count(args["old_text"])
            if n != 1:
                return {"error": f"old_text found {n} times; it must match exactly once"}
            await sb.write_file(args["path"], text.replace(args["old_text"], args["new_text"]))
            return {"ok": True}
        if name == "write_file":
            await sb.write_file(args["path"], args["content"])
            return {"ok": True, "bytes": len(args["content"])}
        if name == "run_command":
            cmd = args["command"]
            code, out = await sb.exec(cmd)
            emit("terminal", {"command": cmd, "exit_code": code, "output": clip(out)})
            return {"exit_code": code, "output": clip(out)}
        if name == "finish":
            return {"ok": True}
        return {"error": f"unknown tool: {name}"}
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


async def run_agent(run, emit) -> None:
    def set_status(s):
        run.status = s
        emit("status", {"status": s})

    sb = None
    t0 = time.perf_counter()
    try:
        set_status("provisioning")
        sb = await create_sandbox(run.repo, run.image, run.workdir, run.setup)
        run.metrics["startup_ms"] = round((time.perf_counter() - t0) * 1000)
        emit("sandbox_ready", {"startup_ms": run.metrics["startup_ms"], "container": sb.short_id})

        set_status("running")
        prompt = f"Task: {run.task}\nTest command: {run.test_cmd or '(none provided)'}"
        session = make_session(SYSTEM_PROMPT.format(workdir=sb.workdir), TOOLS, prompt, run.test_cmd)

        steps = 0
        for steps in range(1, (run.max_steps or config.MAX_STEPS) + 1):
            out = await session.next()
            if out["reasoning"]:
                emit("reasoning", {"text": out["reasoning"]})
            if out["text"]:
                emit("thought", {"text": out["text"]})
            if not out["calls"]:
                session.nudge("Continue using the tools. Call finish when tests pass.")
                continue

            results, finished = [], False
            for name, args in out["calls"]:
                emit("tool_call", {"name": name, "args": preview(args)})
                result = await execute_tool(sb, name, args, emit)
                emit("tool_result", {"name": name, "result": preview(result)})
                results.append((name, result))
                if name == "finish":
                    finished = True
                    run.summary = args.get("summary", "")
            if finished:
                break
            session.add_results(results)
        run.metrics["steps"] = steps

        # Independent verification - don't trust the agent's word for it.
        set_status("verifying")
        passed = True
        if run.test_cmd:
            code, out = await sb.exec(run.test_cmd, timeout=300)
            emit("terminal", {"command": run.test_cmd, "exit_code": code,
                              "output": clip(out), "final": True})
            passed = code == 0
        run.metrics["tests_passed"] = passed

        _, diff = await sb.exec("git add -A >/dev/null 2>&1; git diff --cached")
        run.diff = diff
        run.metrics["files_changed"] = diff.count("diff --git")
        emit("diff", {"diff": diff})
        set_status("succeeded" if passed else "failed")
    except Exception as e:
        emit("error", {"message": f"{type(e).__name__}: {e}"})
        set_status("error")
    finally:
        run.metrics["total_ms"] = round((time.perf_counter() - t0) * 1000)
        if sb:
            await sb.destroy()
        emit("end", {"status": run.status, "metrics": run.metrics,
                     "summary": run.summary})
