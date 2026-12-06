"""Stands in for `claude -p` in scheduler tests. Driven by the brief and env:
FAKE_LOG (append start/end lines), FAKE_SLEEP (seconds). A brief containing
FAIL reports a failed acceptance; CRASH exits 1 with no output; a brief whose
allowed paths include `out/**` gets a file written there."""
import json, os, sys, time

args = sys.argv[1:]
model = args[args.index("--model") + 1]
brief = sys.stdin.read()
node = os.environ["DREAMSCOPE_NODE"]
log = os.environ.get("FAKE_LOG")

def mark(ev):
    if log:
        with open(log, "a") as fh:
            fh.write(json.dumps({"t": time.time(), "ev": ev, "model": model, "node": node}) + "\n")

mark("start")
time.sleep(float(os.environ.get("FAKE_SLEEP", "0.2")))
if "CRASH" in brief:
    mark("end"); sys.exit(1)
if "`out/**`" in brief:
    os.makedirs("out", exist_ok=True)
    open(f"out/{node}.txt", "w").write(f"made by {model}\n")
if "STRAY" in brief:
    open("stray.txt", "w").write("outside the allowlist\n")
    os.makedirs("__pycache__", exist_ok=True)
    open("__pycache__/x.pyc", "w").write("junk")
passed = "FAIL" not in brief
print(json.dumps({
    "result": "ok", "session_id": "fake", "total_cost_usd": 0.01,
    "usage": {"input_tokens": 100, "cache_read_input_tokens": 50, "output_tokens": 20},
    "structured_output": {"summary": f"did {node}", "acceptance": {"command": "true", "passed": passed, "output": "ok" if passed else "boom"},
                          "followups": [], "blockers": [] if passed else ["it failed"]},
}))
mark("end")
