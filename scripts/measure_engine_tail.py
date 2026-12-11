"""Send synthetic turns to an already running loopback engine bridge and compare receipts."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import sys
import time
import urllib.request
import uuid


def prefix(key, lines):
    return f"Measurement series {key}. Answer each question with OK.\n" + "".join(
        f"Item {i} in group {key} has value {(i * 773) % 991}.\n" for i in range(lines)
    )


def chat(url, messages):
    probe = uuid.uuid4().hex
    body = {"model": "qwen4-35b-a3b", "messages": messages, "stream": True,
            "think": False, "options": {"num_predict": 16, "temperature": 0}}
    req = urllib.request.Request(url + "/api/chat", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "X-Sonjari-Measure-Id": probe})
    first = None
    done = False
    content = []
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=180) as response:
            for raw in response:
                part = json.loads(raw)
                msg = part.get("message", {})
                if first is None and any(msg.get(k) for k in ("content", "thinking", "tool_calls")):
                    first = time.perf_counter() - start
                content.append(msg.get("content", ""))
                done = part.get("done", False)
        if done:
            messages.append({"role": "assistant", "content": "".join(content)})
    except (OSError, ValueError) as exc:
        print(f"request {probe}: {type(exc).__name__}", file=sys.stderr)
    return probe, first, done


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=11437)
    parser.add_argument("--receipts", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=10)
    parser.add_argument("--prefix-lines", type=int, default=1800)
    args = parser.parse_args()
    if args.rounds < 1 or args.prefix_lines < 1:
        parser.error("rounds and prefix-lines must be positive")
    url = f"http://127.0.0.1:{args.port}"
    offset = args.receipts.stat().st_size if args.receipts.exists() else 0
    history = {k: [{"role": "system", "content": prefix(k, args.prefix_lines)}] for k in "AB"}
    turns = dict.fromkeys("AB", 0)
    records = []
    switches = []

    def send(key):
        if key not in history:
            msgs = [{"role": "system", "content": key}, {"role": "user", "content": "Reply OK."}]
        else:
            n = turns[key]
            turns[key] += 1
            # Most turns add hundreds of tokens. Occasionally add several thousand as in receipt 77.
            count = (80, 190, 80, 740)[n % 4]
            query = " ".join(f"record {n}-{i} accepted." for i in range(count))
            msgs = history[key]
            msgs.append({"role": "user", "content": query + "\nReply OK."})
        return chat(url, msgs)

    def show(batch):
        nonlocal offset
        # The bridge writes the receipt before the final NDJSON line. An offset and a UUID
        # keep unrelated traffic out of the report, even with interleaved completions.
        try:
            with args.receipts.open("rb") as receipts:
                receipts.seek(offset)
                lines = receipts.readlines()
                complete = [line for line in lines if line.endswith(b"\n")]
                offset += sum(map(len, complete))
        except FileNotFoundError:
            complete = []
        by_id = {row["probe_id"]: row for line in complete if (row := json.loads(line)).get("probe_id")}
        fields = ("slot", "slot_hit", "queue_s", "save_s", "restore_s", "server_save_s",
                  "server_restore_s", "prefill_s", "server_queue_s", "upstream_headers_s",
                  "upstream_first_s", "first_chunk_s", "total_s", "prompt_n", "cache_n")
        for case, key, (probe, client_first, done) in batch:
            row = by_id.get(probe)
            if row is None or any(f not in row for f in fields):
                raise SystemExit("Missing W3 receipt. Check the bridge version and --receipts path.")
            companion = len(batch) > 1
            print(json.dumps(dict(case=case, key=key, concurrent=companion, status=row["status"], client_first_s=client_first,
                                  startup_restore_s=row["startup_restore_s"],
                                  startup_restored_slots=row["startup_restored_slots"],
                                  **{f: row[f] for f in fields}), ensure_ascii=True), flush=True)
            records.append((case, row, done and client_first is not None, companion))
            if case == "switch" or (case == "first" and key == "B"):
                switches.append(row["first_chunk_s"])

    with ThreadPoolExecutor(2) as pool:
        for key in "AB":
            show([("first", key, send(key))])
        for n in range(args.rounds):
            for index, key in enumerate("AB"):
                small = f"short-{key}-{n % 3}"
                for case in ("switch", "same"):
                    # Cross the interruption with both request types, reversing it next round.
                    if (case == "switch") == ((n + index) % 2 == 0):
                        big_job = pool.submit(send, key)
                        small_job = pool.submit(send, small)
                        show([(case, key, big_job.result()), ("short", small, small_job.result())])
                    else:
                        show([(case, key, send(key))])
        # Both large callers run concurrently. Dispatch order does not imply GPU order.
        jobs = [(key, pool.submit(send, key)) for key in "AB"]
        show([("overlap", key, job.result()) for key, job in jobs])

    success = all(done and row["status"] == "ok" for _, row, done, _ in records)
    for case in ("first", "same", "switch", "overlap"):
        rows = [row for label, row, _, _ in records if label == case]
        times = sorted(row["first_chunk_s"] for row in rows if row["first_chunk_s"] is not None)
        if len(times) != len(rows):
            success = False
        if times:
            p90 = times[math.ceil(.9 * len(times)) - 1]
            print(f"{case}: n={len(times)}/{len(rows)} bridge_first_p90={p90:.3f}s max={max(times):.3f}s")
            if case in ("switch", "same"):
                reused = all(row["slot_hit"] and (row["cache_n"] or 0) > 0 for row in rows)
                success &= reused and (p90 <= 5 if case == "same" else max(times) <= 3)
    if all(t is not None for t in switches):
        worst = max(switches)
        print(f"switch including first B: n={len(switches)} max={worst:.3f}s target<=3s")
        success &= worst <= 3
    else:
        success = False
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())

