"""Sample the local Computer pane without storing page content, URLs or credentials.

Default sampling observes the running pane. --frames also subscribes to the live
stream, which keeps capture awake for the duration of the measurement.
"""

import argparse
from contextlib import closing, nullcontext
from http.client import HTTPConnection, HTTPException
import json
import math
import sys
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8091)
    parser.add_argument("--seconds", type=float, default=30)
    parser.add_argument("--interval", type=float, default=1)
    parser.add_argument("--frames", action="store_true")
    parser.add_argument("--output", type=Path, help="Create a new UTF-8 JSONL file")
    args = parser.parse_args()
    if (not 1 <= args.port <= 65535 or not math.isfinite(args.seconds) or not math.isfinite(args.interval)
            or args.seconds <= 0 or args.interval < 0.1):
        parser.error("invalid port, duration or sample interval")
    output = args.output.open("x", encoding="utf-8") if args.output else nullcontext(sys.stdout)
    base = "/v1/browser/live"
    start = time.monotonic()
    last = 0
    with output as stream:
        while time.monotonic() - start < args.seconds:
            tick = time.monotonic()
            row = {"elapsed_s": round(tick - start, 3), "subscribed": args.frames}
            try:
                token = args.token_file.read_text(encoding="utf-8-sig").strip()
                headers = {"X-JARVIS-TOKEN": token}
                with closing(HTTPConnection("127.0.0.1", args.port, timeout=3)) as conn:
                    conn.request("GET", base + "/status", headers=headers)
                    response = conn.getresponse()
                    payload = response.read()
                    if response.status != 200:
                        row["http_error"] = response.status
                    else:
                        state = json.loads(payload)
                        for key in ("status", "seq", "paint_ms", "reduced_quality", "width", "height"):
                            row[key] = state.get(key)
                    if args.frames and response.status == 200:
                        sent = time.monotonic()
                        conn.request("GET", f"{base}?after={last}&wait=0", headers=headers)
                        response = conn.getresponse()
                        arrived = time.monotonic()
                        size = len(response.read())
                        row.update(http=response.status, jpeg_bytes=size,
                                   headers_ms=round(1000 * (arrived - sent), 2),
                                   body_ms=round(1000 * (time.monotonic() - arrived), 2))
                        if response.status == 200:
                            last = int(response.headers["X-Live-Seq"])
                            row["received_seq"] = last
            except (OSError, ValueError, KeyError, HTTPException) as exc:
                row["error"] = type(exc).__name__
            print(json.dumps(row), file=stream, flush=True)
            time.sleep(max(0.0, min(args.interval - (time.monotonic() - tick),
                                    args.seconds - (time.monotonic() - start))))


if __name__ == "__main__":
    main()
