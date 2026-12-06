"""Stands in for `claude -p` in scheduler tests. Driven by the brief and env:
FAKE_LOG (append start/end lines), FAKE_SLEEP (seconds). A brief containing
FAIL reports a failed acceptance; CRASH exits 1 with no output; a brief whose
allowed paths include `out/**` gets a file written there."""
import json, os, sys, time

args = sys.argv[1:]
model = args[args.index("--model") + 1]
brief = sys.stdin.read()
role = os.environ.get("DREAMSCOPE_ROLE", "worker")
if os.environ.get("FAKE_CALLS"):  # every invocation, for "was the model ever called?" checks
    with open(os.environ["FAKE_CALLS"], "a") as fh:
        fh.write(json.dumps({"role": role, "model": model}) + "\n")

if role != "worker":  # dreamscope's own helpers: answer from the prompt, deterministically
    if role == "ctx-file":
        import re
        hint = re.search(r'suggests the topic: "([^"]+)"', brief)
        ids = re.findall(r"^- (B\d+) ", brief, re.M)
        side = "SIDE TASK" in brief
        pick = "" if (side or not ids or hint) else ids[0]
        data = {"block_id": pick, "new_label": hint.group(1) if hint else "Worker results",
                "digest": f"digest after {len(brief)} chars", "reason": "fake"}
    elif role == "ctx-summarize":
        data = {"digest": f"summary of {len(brief)} chars"}
    elif role == "advisor" and os.environ.get("FAKE_ADVISOR_FAIL"):
        print(json.dumps({"result": "Fable requires usage credits.", "is_error": True, "total_cost_usd": 0}))
        sys.exit(1)
    elif role == "advisor":
        data = {"advice": "Prefer the smaller change.", "confidence": "medium"}
    else:
        data = {}
    print(json.dumps({"result": "ok", "total_cost_usd": 0.002, "structured_output": data,
                      "usage": {"input_tokens": 300, "output_tokens": 40}}))
    sys.exit(0)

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
