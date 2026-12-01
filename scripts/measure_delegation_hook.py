"""Score recorded independent tasks. Does not launch a host or run a model.

Input JSON: {"restored": true, "pairs": [...]}. One row per unique task:
{"task":"r1","kind":"research","order":"AB","on":{...},"off":{...},"muted":{...}}.
A = enabled, B = disabled. For muted, launch a fresh enabled host with
SONJARI_DELEGATE_MUTE=1 (only stdout is suppressed). Use a fresh session for every run.
Use identical prompt, starting material, host/local model versions, cache conditions and
timeout across each triple. Alternate AB/BA for research tasks. Include localhost and
single-document controls. Count a completion only after receiving the delegated result.
Score success against the task's predeclared answer, source and output-file checks.
Keep failed and timed-out runs with success=false and their observed costs and duration.

Each run: {"hints":1,"completed":1,"completed_after_hint":1,"input_tokens":200,"cache_creation_input_tokens":30,
"cache_read_input_tokens":80,"success":true,"seconds":8.5}. Token fields are disjoint
Claude usage counters summed across the entire task. Count completed_after_hint only if
the trace shows hint < delegation start < matching result. Missing order is unproven. Output is Markdown, exit 0 on pass,
1 on a failed gate, 2 on invalid input.

For an isolated measurement profile, take --count-skips DATA_DIR/delegate-sessions/skips
before and after the run. Enter the difference in total counts as hook_skips for that run.
"""

import argparse
import json
import math
import statistics
import sys
from pathlib import Path

COUNTS = ("hints", "completed", "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


def count_skips(directory):
    counts = {}
    for path in directory.glob("*.json"):
        event = json.loads(path.read_bytes())
        reason = event["reason"]
        if (event["status"] != "skipped" or reason not in ("timeout", "output_timeout", "launch_error", "child_exit")
                or type(event["elapsed_ms"]) is not int or event["elapsed_ms"] < 0):
            raise ValueError("invalid hook skip record")
        counts[reason] = counts.get(reason, 0) + 1
    return counts


def validate(run):
    if any(type(run.get(key)) is not int or run[key] < 0 for key in COUNTS):
        raise ValueError("counts must be nonnegative integers")
    after = run.get("completed_after_hint", 0)
    if type(after) is not int or not 0 <= after <= run["completed"] or (after and not run["hints"]):
        raise ValueError("invalid count of completions started after a hint")
    if type(run.get("success")) is not bool:
        raise ValueError("each run needs a boolean success")
    if "hook_skips" in run and (type(run["hook_skips"]) is not int or run["hook_skips"] < 0):
        raise ValueError("invalid hook skip count")
    seconds = run.get("seconds")
    if type(seconds) not in (float, int) or not math.isfinite(seconds) or seconds < 0:
        raise ValueError("each run needs observed elapsed seconds")


def functional(run):
    return run["hints"] > 0 and run.get("completed_after_hint", 0) > 0 and run["success"]


def report(data):
    rows = data["pairs"]
    seen, research, controls = set(), [], set()
    diffs, total_diffs, seconds = [], [], []
    regressed = negative = muted_function = off_hints = muted_hints = 0
    gains = [0, 0]
    same_task_gain = False
    lines = ["A/B/M = enabled / disabled / enabled with output removed.",
             "| task | kind | order | hints A/B/M | completions A/B/M | after hint A/B/M | input A/B/M | cache creation A/B/M "
             "| cache read A/B/M | success A/B/M | seconds A/B/M | hook skips A/B/M |",
             "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for row in rows:
        task, kind, order = row["task"], row["kind"], row["order"]
        if not isinstance(task, str) or not task.strip() or task in seen:
            raise ValueError("each task needs a unique ID")
        if kind not in ("research", "localhost", "single") or order not in ("AB", "BA"):
            raise ValueError("invalid task kind or order")
        seen.add(task)
        on, off, muted = runs = [row[key] for key in ("on", "off", "muted")]
        for run in runs:
            validate(run)
        cells = [" / ".join(str(r[key]) for r in runs) for key in (*COUNTS, "success", "seconds")]
        cells.insert(2, " / ".join(str(r.get("completed_after_hint", 0)) for r in runs))
        cells.append(" / ".join(str(r.get("hook_skips", "?")) for r in runs))
        label = task.replace("|", r"\|").replace("\n", " ").replace("\r", " ")
        lines.append("| " + " | ".join([label, kind, order, *cells]) + " |")
        regressed += int(off["success"] and not on["success"])
        off_hints += off["hints"]
        muted_hints += muted["hints"]
        if kind == "research":
            after = on.get("completed_after_hint", 0) if on["success"] else 0
            for i, control in enumerate((off, muted)):
                gains[i] += after - control["completed"]
            same_task_gain |= after > max(off["completed"], muted["completed"])
            research.append((order, functional(on)))
            muted_function += int(functional(muted))
            diffs.append(off["input_tokens"] - on["input_tokens"])
            total_diffs.append(sum(off[k] - on[k] for k in COUNTS[2:]))
            seconds.append(off["seconds"] - on["seconds"])
        else:
            controls.add(kind)
            negative += on["hints"]
    real = sum(passed for _, passed in research)
    alternating = all(a[0] != b[0] for a, b in zip(research, research[1:]))
    saved = statistics.median(diffs) if diffs else 0
    gates = {"five independent research tasks with alternating order": len(research) >= 5 and alternating,
             "both negative controls, zero hints": len(controls) == 2 and negative == 0,
             "functional enabled run (hint, completed delegation, correct result)": real > 0 and same_task_gain and min(gains) > 0,
             "muted control fails functional gate": muted_function == 0 and muted_hints == 0,
             "zero hints when disabled": off_hints == 0, "zero enabled-only failures": regressed == 0,
             "original settings restored": data.get("restored") is True, "paired median input saving": saved > 0}
    lines += ["", f"Research runs passing the functional gate: {real}/{len(research)} (muted: {muted_function})."]
    lines.append(f"Paired net completions after hint versus off / muted: {gains[0]} / {gains[1]}.")
    if research:
        for key in ("on", "off", "muted"):
            completed = sum(r[key]["completed"] > 0 for r in rows if r["kind"] == "research")
            lines.append(f"{key} research tasks with a completed delegation: {completed}/{len(research)}.")
        lines.append(f"Paired median savings (disabled minus enabled): input {saved}, "
                     f"input including cache {statistics.median(total_diffs)}, seconds {statistics.median(seconds)}.")
    lines += ["", *[f"- {'PASS' if ok else 'FAIL'} — {gate}" for gate, ok in gates.items()]]
    return all(gates.values()), "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("results", type=Path, nargs="?")
    inputs.add_argument("--count-skips", type=Path, metavar="DIRECTORY")
    args = parser.parse_args()
    try:
        if args.count_skips is not None:
            print(json.dumps(count_skips(args.count_skips), sort_keys=True))
            raise SystemExit(0)
        ok, table = report(json.loads(args.results.read_text(encoding="utf-8-sig")))
    except (OSError, KeyError, ValueError, TypeError, AttributeError) as exc:
        parser.error(str(exc))
    sys.stdout.buffer.write((table + "\n").encode("utf-8"))
    raise SystemExit(0 if ok else 1)

