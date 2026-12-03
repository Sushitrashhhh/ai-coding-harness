"""Launch N concurrent agent runs and report real numbers for your README/resume.

    python bench/load_test.py -n 100            # (backend running with MOCK_LLM=1)
    python bench/load_test.py -n 5              # small real-Gemini run
    python bench/load_test.py --all-examples    # every repo in examples/ (n agents each)
"""
import argparse
import json
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def call(base, path, body=None):
    req = urllib.request.Request(
        base + path, method="POST" if body else "GET",
        data=json.dumps(body).encode() if body else None,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def pct(vals, p):
    s = sorted(vals)
    return s[min(len(s) - 1, round(p / 100 * (len(s) - 1)))] if s else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=100)
    ap.add_argument("--base", default="http://localhost:8000")
    ap.add_argument("--repo", default=str(ROOT.parent / "examples" / "buggy-calc"))
    ap.add_argument("--task", default="Fix the bugs in calc.py so all tests pass.")
    ap.add_argument("--test-cmd", default="python -m pytest -q")
    ap.add_argument("--all-examples", action="store_true", help="launch n agents on every example repo")
    args = ap.parse_args()

    # Let the warm pool finish booting so we measure claim time, not boot-up.
    for _ in range(180):
        pool = call(args.base, "/api/stats").get("warm_pool") or {"ready": 0, "target": 0}
        if pool["ready"] >= min(args.n, pool["target"]):
            break
        time.sleep(1)
    print(f"warm pool: {pool['ready']}/{pool['target']} ready")

    t0 = time.time()
    jobs = ([{"repo": e["repo"], "task": e["task"], "test_cmd": e["test_cmd"]}
             for e in call(args.base, "/api/examples")] if args.all_examples
            else [{"repo": args.repo, "task": args.task, "test_cmd": args.test_cmd}])
    ids = set()
    for job in jobs:
        ids |= set(call(args.base, "/api/runs", {**job, "count": args.n})["ids"])
    print(f"launched {len(ids)} runs")

    while True:
        runs = [r for r in call(args.base, "/api/runs") if r["id"] in ids]
        counts = {}
        for r in runs:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        print(f"  {time.time() - t0:6.1f}s  {json.dumps(counts)}", flush=True)
        if all(r["status"] in ("succeeded", "failed", "error") for r in runs):
            break
        time.sleep(2)

    wall = time.time() - t0
    startup = [r["metrics"]["startup_ms"] for r in runs if "startup_ms" in r["metrics"]]
    total = [r["metrics"]["total_ms"] for r in runs if "total_ms" in r["metrics"]]
    stats = call(args.base, "/api/stats")
    result = {
        "runs": len(runs),
        "mock_llm": stats["mock_llm"],
        "model": stats["model"],
        "peak_concurrent": stats["peak_active"],
        "succeeded": sum(r["status"] == "succeeded" for r in runs),
        "errors": sum(r["status"] == "error" for r in runs),
        "completed_without_error": sum(r["status"] in ("succeeded", "failed") for r in runs),
        "warm_pool": stats.get("warm_pool"),
        "startup_ms": {"p50": pct(startup, 50), "p95": pct(startup, 95), "max": max(startup, default=None)},
        "run_ms": {"p50": pct(total, 50), "p95": pct(total, 95)},
        "wall_clock_s": round(wall, 1),
        "per_repo": {},
    }
    for r in runs:
        name = Path(r["repo"]).name
        d = result["per_repo"].setdefault(name, {"runs": 0, "succeeded": 0, "steps": [], "run_s": []})
        d["runs"] += 1
        d["succeeded"] += r["status"] == "succeeded"
        d["steps"].append(r["metrics"].get("steps"))
        d["run_s"].append(round(r["metrics"].get("total_ms", 0) / 1000, 1))
    print(json.dumps(result, indent=2))
    out = ROOT / f"results-{int(t0)}.json"
    out.write_text(json.dumps(result, indent=2))
    print(f"saved -> {out}")


if __name__ == "__main__":
    main()
