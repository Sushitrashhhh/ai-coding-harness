"""LLM sessions. `GeminiSession` talks to the Gemini API with function calling;
`MockSession` is a scripted stand-in for load-testing the infrastructure."""
import asyncio
import random
import time

from . import config

# ------------------------------------------------------------ rate limiting
class RateLimiter:
    """Spaces requests evenly so all agents share the free-tier RPM budget."""

    def __init__(self, rpm: int):
        self.interval = 60.0 / rpm if rpm > 0 else 0.0
        self._next = 0.0
        self._lock = asyncio.Lock()

    async def wait(self):
        async with self._lock:
            now = time.monotonic()
            slot = max(now, self._next)
            self._next = slot + self.interval
        await asyncio.sleep(max(0.0, slot - now))


_limiter = RateLimiter(config.GEMINI_RPM)
_client = None


def _gemini():
    global _client
    if _client is None:
        from google import genai

        if not config.GEMINI_API_KEY:
            raise RuntimeError("GEMINI_API_KEY is not set (or use MOCK_LLM=1)")
        _client = genai.Client(api_key=config.GEMINI_API_KEY)
    return _client


# ------------------------------------------------------------------ sessions
class GeminiSession:
    def __init__(self, system: str, tools: list[dict], prompt: str):
        from google.genai import types

        self.types = types
        cfg = dict(
            system_instruction=system,
            tools=[types.Tool(function_declarations=tools)],
            temperature=0.2,
        )
        if config.GEMINI_THOUGHTS:
            cfg["thinking_config"] = types.ThinkingConfig(include_thoughts=True)
        self.config = types.GenerateContentConfig(**cfg)
        self.contents = [types.Content(role="user", parts=[types.Part.from_text(text=prompt)])]

    async def _generate(self):
        for attempt in range(6):
            await _limiter.wait()
            try:
                return await _gemini().aio.models.generate_content(
                    model=config.GEMINI_MODEL, contents=self.contents, config=self.config
                )
            except Exception as e:  # retry quota / overload errors with backoff
                msg = str(e)
                retryable = any(s in msg for s in ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE"))
                if not retryable or attempt == 5:
                    raise
                await asyncio.sleep(min(60, 2 ** (attempt + 1)) + random.random())

    async def next(self) -> dict:
        """Returns {"reasoning": str, "text": str, "calls": [(name, args)]}."""
        resp = await self._generate()
        cand = resp.candidates[0] if resp.candidates else None
        if not cand or not cand.content or not cand.content.parts:
            return {"reasoning": "", "text": "", "calls": []}
        self.contents.append(cand.content)  # keeps thought signatures intact
        parts = cand.content.parts
        return {
            "reasoning": "\n".join(p.text for p in parts if p.text and p.thought),
            "text": "\n".join(p.text for p in parts if p.text and not p.thought),
            "calls": [(p.function_call.name, dict(p.function_call.args or {}))
                      for p in parts if p.function_call],
        }

    def add_results(self, results: list[tuple[str, dict]]):
        t = self.types
        self.contents.append(t.Content(role="user", parts=[
            t.Part.from_function_response(name=n, response=r) for n, r in results
        ]))

    def nudge(self, text: str):
        t = self.types
        self.contents.append(t.Content(role="user", parts=[t.Part.from_text(text=text)]))


class MockSession:
    """Deterministic fake agent: explore -> run tests -> finish. No API calls."""

    def __init__(self, test_cmd: str):
        self.step = 0
        self.script = [
            ("Need to understand the repo layout first.", "Exploring the repository.",
             [("list_files", {"path": "."})]),
            ("Run the tests to see the current state.", "Running the test suite.",
             [("run_command", {"command": test_cmd or "ls -la"})]),
            ("Mock mode - stop here.", "Done.",
             [("finish", {"summary": "Mock run: explored repo and ran tests."})]),
        ]

    async def next(self) -> dict:
        await asyncio.sleep(random.uniform(0.3, 1.0))  # simulated model latency
        reasoning, text, calls = self.script[min(self.step, len(self.script) - 1)]
        self.step += 1
        return {"reasoning": reasoning, "text": text, "calls": calls}

    def add_results(self, results):
        pass

    def nudge(self, text):
        pass


def make_session(system: str, tools: list[dict], prompt: str, test_cmd: str):
    if config.MOCK_LLM:
        return MockSession(test_cmd)
    return GeminiSession(system, tools, prompt)
