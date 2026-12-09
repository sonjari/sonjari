"""Private 3090 experiment. Operational ports and settings stay outside this driver."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import random
import re
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import unicodedata
import uuid

import psutil

PKG = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PKG / "src"))
from alture_jarvis import engine_bridge as eb, engine_runtime as er

LAB = Path(r"D:\models\qwen4")
REPORT = PKG.parents[1] / "generated_reports" / "astra_1204_engine"
WATCHDOG = Path(r"C:\RoboMetaFit\logs\ollama_watchdog.log")
OLLAMA_MODEL = "hf.co/ukisai/Swift-1.5-Qwen3.8-27B-GSQ-RCO-GGUF:Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp.gguf"
NATIVE = "http://127.0.0.1:8098"
WINDOW = 262144
LIMIT = 24276
LOCAL_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def matrix():
    base = dict(slots=3, unified=True, ram=24576, checkpoints=32, spacing=8192,
                ubatch=512, batch=2048, kv=("f16", "f16"), threads=16,
                idle=False, shared_short=False, serial=False, prime=False)
    axes = {"slots": [1, 2, 4], "unified": [False], "ram": [0, 4096],
            "checkpoints": [8, 64], "spacing": [2048, 4096],
            "ubatch": [256, 1024], "batch": [1024, 4096],
            "kv": [("q8_0", "q8_0"), ("q8_0", "q4_0")], "threads": [8, 12],
            "idle": [True], "shared_short": [True], "serial": [True], "prime": [True]}
    cases = {"base": base}
    for field, values in axes.items():
        for value in values:
            label = "-".join(value) if isinstance(value, tuple) else str(value).lower()
            cases[f"{field}-{label}"] = {**base, field: value}
    return cases


def argv(case, folder):
    profile = er.Profile(WINDOW, case["slots"], case["kv"][0], unified=case["unified"])
    exe = Path(r"D:\tools\llama.cpp-b12973\llama-server.exe")
    args = er.engine_argv(exe, LAB / er.MODEL_NAME, profile, folder)
    args[args.index("--port") + 1] = "8098"
    args[args.index("-ctv") + 1] = case["kv"][1]
    if "--no-cache-idle-slots" in args:
        args.remove("--no-cache-idle-slots")
    args.append("--cache-idle-slots" if case["idle"] else "--no-cache-idle-slots")
    if not case["unified"]:
        args.append("--no-kv-unified")
    for option, field in (("--cache-ram", "ram"), ("--ctx-checkpoints", "checkpoints"),
                          ("--checkpoint-min-step", "spacing"), ("-ub", "ubatch"),
                          ("-b", "batch"), ("-t", "threads")):
        args.extend([option, str(case[field])])
    return args


def account_home():
    if os.name != "nt":
        return Path.home()
    import ctypes
    profile = ctypes.create_unicode_buffer(32768)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 0x28, None, 0, profile) != 0:
        raise RuntimeError("Windows account profile unavailable")
    return Path(profile.value)


@contextmanager
def heartbeat(folder, interval=20):
    if (account_home().resolve() != Path.home().resolve() or
            folder.resolve() != (Path.home() / ".sonjari" / "heavy").resolve()):
        raise RuntimeError("run under the watchdog's user account; marker directory mismatch")
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / "astra-w4"
    marker.touch(exist_ok=False)
    stop = threading.Event()

    def pulse():
        while not stop.wait(interval):
            try:
                if time.time() - marker.stat().st_mtime >= 30:
                    break
                os.utime(marker)
            except OSError:
                break  # The resource monitor will stop the child on a missing/stale marker.

    thread = threading.Thread(target=pulse, daemon=True)
    thread.start()
    try:
        yield marker
    finally:
        stop.set()
        thread.join()
        marker.unlink(missing_ok=True)


def require_ram(free):
    if free < 6 * 1024**3:
        raise RuntimeError("RAM below 6 GiB")


def gpu_info():
    out = subprocess.check_output(
        ["nvidia-smi", "-i", "0", "--query-gpu=uuid,memory.used,name", "--format=csv,noheader,nounits"],
        text=True, timeout=5)
    uuid, used, name = out.strip().split(",", 2)
    if "3090" not in name:
        raise RuntimeError("GPU 0 is not a 3090")
    return uuid, int(used)


def clear_card(check, timeout=60):
    check()
    subprocess.run(["ollama", "stop", OLLAMA_MODEL], check=True, timeout=45,
                   env={**os.environ, "OLLAMA_HOST": "http://127.0.0.1:11434"})
    end = time.monotonic() + timeout
    while True:
        check()
        uuid, used = gpu_info()
        if used < 1024:
            return uuid
        if time.monotonic() >= end:
            raise RuntimeError(f"GPU 0 still at {used} MiB; need <1024")
        time.sleep(.5)


def watchdog_offset(log, offset):
    if log.stat().st_size < offset:
        raise RuntimeError("watchdog log rotated; orphan check incomplete")
    with log.open("rb") as src:
        src.seek(offset)
        data = src.read()
    if b"orphan" in data.replace(b"\x00", b"").lower():
        raise RuntimeError("new watchdog orphan entry")
    # Revisit an incomplete final line on the next sample.
    return offset + data.rfind(b"\n") + 1


def check_marker(marker):
    age = time.time() - marker.stat().st_mtime
    if not 0 <= age < 30:
        raise RuntimeError("heavy heartbeat expired")


def check_environment(marker):
    check_marker(marker)
    require_ram(psutil.virtual_memory().available)
    if any(p != marker and p.is_file() and time.time() - p.stat().st_mtime <= 120
           for p in marker.parent.iterdir()):
        raise RuntimeError("another heavy marker is active")
    for proc in psutil.process_iter(["name"]):
        name = (proc.info["name"] or "").lower()
        if name.startswith("pytest"):
            raise RuntimeError("regression process active")
        if name.startswith("python"):
            try:
                if any("pytest" in Path(s).name.lower() for s in proc.cmdline()[1:4]):
                    raise RuntimeError("regression process active")
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue


def http(url, body=None):
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
    req = urllib.request.Request(url, data, {"Content-Type": "application/json"})
    with LOCAL_HTTP.open(req, timeout=300) as response:
        return json.load(response)


def exact_needles(answers):
    return [a.strip() for a in answers] == ["4719", "8352", "2608"]


def correct_helper_name(answer):
    """The historical question asks for a name and permits a sentence in reply."""
    # A quoted assertion is evidence, not the model's choice. Retain quotes around individual names.
    plain = re.sub(r"(?m)^\s*>[^\n]*", "", answer)
    for left,right in [('“','”'),('‘','’'),('「','」'),('"','"'),("'","'")]:
        plain = re.sub(re.escape(left)+r"(.*?)"+re.escape(right),
                       lambda m: "" if re.search(r"\s|이름|정답",m[1]) else m[1], plain, flags=re.S)
    plain = plain.replace("**","").replace("`","").strip()
    direct=plain
    while direct and (unicodedata.category(direct[-1])[0] in "PS" or direct[-1] == "\ufe0f"):
        direct=direct[:-1].rstrip()
    if re.fullmatch(r"손자리(?:\s*(?:입니다|예요|에요|라고\s*합니다))?", direct):
        return True
    # Read the named answer, never a mention inside a quotation of the supplied passage.
    nominations = re.findall(r"(?:이름|정?답)\s*(?:은|이)\s*([가-힣A-Za-z0-9_-]+?)"
                             r"\s*(?:입니다|예요|에요|이다|(?:이?라고)\s*(?:합니다|나옵니다))(?=\W|$)", plain)
    nominations += re.findall(r"(?:이름|정?답)\s*[:：]\s*([가-힣A-Za-z0-9_-]+?)"
                              r"(?=\s*(?:[.!。\n]|[—–]|$))", plain)
    nominations += re.findall(r"([가-힣A-Za-z0-9_-]+?)(?:가|이)\s*(?:도우미의?\s*)?"
                              r"이름(?:입니다|이에요|이다)(?=\s|[.!。]|$)", plain)
    return bool(nominations) and set(nominations) == {"손자리"}


def p90(values):
    return sorted(values)[math.ceil(.9 * len(values)) - 1]


def summarize(rows):
    big = [r for r in rows if r["phase"] in ("first", "same", "switch")]
    warm = [r["first_chunk_s"] for r in big if r["phase"] != "first"]
    first = [r["first_chunk_s"] for r in big]
    switch = [r["first_chunk_s"] for r in big if r["phase"] == "switch" or
              (r["phase"] == "first" and r["key"] == "B")]
    if not first:
        return {}
    return dict(n=len(big), median=statistics.median(first), p90=p90(first), maximum=max(first),
                switch_max=max(switch, default=None), repeat_p90=p90(warm) if warm else None,
                long_both={r["key"] for r in big if r["total_tokens"] >= 60000} == {"A", "B"},
                gen_min=min(r["gen_tps"] for r in big),
                stage_p90={k:p90([r[k] for r in big]) for k in ("queue_s","save_s","restore_s","prefill_s")})


def stop_child(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(8)
        except subprocess.TimeoutExpired:
            child.kill()
    child.wait()


@contextmanager
def server(case, cache, run, marker, stats):
    check = lambda: check_environment(marker)
    offset = WATCHDOG.stat().st_size
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 8098))
    uuid = clear_card(check)
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith("LLAMA_ARG_")}
    env.update(CUDA_VISIBLE_DEVICES=uuid, CUDA_DEVICE_ORDER="PCI_BUS_ID")
    args = argv(case, cache)
    (run / "argv.json").write_text(json.dumps(args), encoding="utf8")
    child = subprocess.Popen(args, cwd=run, env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    log = threading.Thread(target=er.capture_server_log, args=(child.stdout, run / "server.log"), daemon=True)
    finished = threading.Event()
    reason = []

    def sample():
        nonlocal offset
        check()
        offset = watchdog_offset(WATCHDOG, offset)
        _, used = gpu_info()
        stats["peak_mib"] = max(stats.get("peak_mib", 0), used)
        free_gib = psutil.virtual_memory().available / 1024**3
        stats["min_free_gib"] = min(stats.get("min_free_gib", free_gib), free_gib)
        if used > LIMIT:
            raise RuntimeError(f"card over threshold: {used} MiB")
        pids = subprocess.check_output(["nvidia-smi", "-i", "0", "--query-compute-apps=pid",
                                       "--format=csv,noheader,nounits"], timeout=5, text=True)
        owned = {child.pid}
        owned.update(p.pid for p in psutil.Process(child.pid).children(recursive=True))
        if any(line.strip().isdigit() and int(line) not in owned for line in pids.splitlines()):
            raise RuntimeError("another GPU compute process is active")

    def watch():
        try:
            while not finished.is_set():
                sample()
                finished.wait(1)
        except Exception as exc:
            reason.append(str(exc))
            if child.poll() is None:
                child.terminate()

    monitor = threading.Thread(target=watch, daemon=True)
    try:
        log.start()
        monitor.start()
        end = time.monotonic() + 300
        owner = psutil.Process(child.pid)
        while child.poll() is None and time.monotonic() < end:
            if any(c.laddr.port == 8098 and c.status == psutil.CONN_LISTEN for c in owner.net_connections("tcp")):
                try:
                    if http(NATIVE + "/health").get("status") == "ok":
                        break
                except (OSError, ValueError):
                    pass
            time.sleep(.25)
        else:
            raise RuntimeError("owned 8098 server did not reach health")
        slots = http(NATIVE + "/slots")
        stats["window"] = min(s["n_ctx"] for s in slots)
        if len(slots) != case["slots"] or stats["window"] < WINDOW:
            raise RuntimeError(f"slot window {stats['window']} < {WINDOW} or slot count mismatch")
        yield
    finally:
        finished.set()
        try:
            if monitor.ident is not None:
                monitor.join()
            if child.poll() is None and not reason:
                sample()
        finally:
            stop_child(child)
            if log.ident is not None:
                log.join()
        watchdog_offset(WATCHDOG, offset)
        if reason:
            raise RuntimeError(reason[0])


def quality(run):
    # Original scripts have executable top-level code and write relative to cwd.
    for name, args in [("bench_long.py", ["trial", "230000", "8098"]), ("bench.py", ["trial", "8098"])]:
        with (run / (name + ".out")).open("wb") as out:
            subprocess.run([sys.executable, str(LAB / name), *args], cwd=run,
                           env={**os.environ, "PYTHONIOENCODING":"utf-8"}, stdout=out,
                           stderr=subprocess.STDOUT, check=True, timeout=900)
    long = json.loads((run / "long_trial.json").read_text(encoding="utf8"))
    short = json.loads((run / "bench_trial.json").read_text(encoding="utf8"))
    exact = []
    for question, target in (("12+7=? Output only the integer.", "19"),
                             ("12-7=? Output only the integer.", "5")):
        result = http(NATIVE + "/v1/chat/completions",
                      {"messages":[{"role":"user","content":question}], "temperature":0, "seed":1205,
                       "max_tokens":32, "chat_template_kwargs":{"enable_thinking":False}})
        exact.append(result["choices"][0]["message"]["content"].strip() == target)
    name = next(r["answer"] for r in short if r["tag"] == "long_warm")
    return dict(needles=exact_needles([r["answer"] for r in long]), short_exact=exact,
                name_exact=correct_helper_name(name), short_freeform="manual")


class TrialBridge(eb.EngineBridge):
    def __init__(self, case, cache, run):
        super().__init__(NATIVE, cache, "0"*16, "isolated", case["kv"][0], WINDOW, case["slots"])
        self.case = case
        self.run_dir = run
        self.results = {}

    def lease(self, key, prime, *, short=False, metrics=None):
        return super().lease(key, prime, short=short and not self.case["shared_short"], metrics=metrics)

    def receipt(self, row):
        with self.log_lock:
            self.results[row["probe_id"]] = row
            with (self.run_dir / "receipts.jsonl").open("a", encoding="utf8") as out:
                out.write(json.dumps(row) + "\n")


def workload(case, bridge, run, front, replicate):
    add = {"local_edit_spreadsheet", "local_edit_document", "local_make_slide"}
    small = [t for t in front["tools"] if t["function"]["name"] not in add]
    tools = {"A": small, "B": small + [t for t in front["tools"] if t["function"]["name"] in add]}
    histories = {k:[front["system"]] for k in tools}
    tokens = dict.fromkeys(tools, 0)
    result = []
    serial = threading.Lock()
    with ThreadingHTTPServer(("127.0.0.1", 0), bridge.handler()) as httpd:
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        stop_checkpoint = threading.Event()
        def checkpoint_idle():
            while not stop_checkpoint.wait(1):
                bridge.checkpoint()
        checkpointer = threading.Thread(target=checkpoint_idle, daemon=True)
        checkpointer.start()
        url = f"http://127.0.0.1:{httpd.server_port}/api/chat"

        def ask(key, phase, step):
            short = key not in tools
            if short:
                msgs = [{"role":"system","content":f"short {step % 3}"},{"role":"user","content":"3+4?"}]
            elif phase == "prime":
                msgs = [front["system"], {"role":"user","content":"."}]
            else:
                msgs = histories[key]
                rng = random.Random(1205 + step + replicate * 1000)
                count = 1 if phase in ("first", "resident_probe", "restore_probe") else (32, 85, 360, 40, 130)[step % 5]
                text = "\n".join(f"항목 {i} 수량 {rng.randrange(1000)} 확인 완료." for i in range(count))
                msgs.append({"role":"user","content":text + "\n확인한 항목을 짧게 정리해."})
            body = dict(model=eb.MODEL, messages=msgs, stream=False, think=False if short else front["think"],
                        options={**front["options"], "num_predict":1 if phase == "prime" else 48, "seed":1205})
            if not short:
                body["tools"] = tools[key]
            probe_id = uuid.uuid4().hex
            headers = {"Content-Type":"application/json", "X-Sonjari-Measure-Id":probe_id}
            if phase == "prime":
                headers["X-Sonjari-Prime"] = "1"
            req = urllib.request.Request(url, json.dumps(body, ensure_ascii=False).encode(), headers)
            before = time.perf_counter()
            with (serial if case["serial"] else nullcontext()):
                gate_s = time.perf_counter() - before
                with LOCAL_HTTP.open(req, timeout=360) as response:
                    reply = json.load(response)
            row = bridge.results.pop(probe_id).copy()
            required = ["first_chunk_s", "prefill_s", "prompt_n", "cache_n"]
            if not short and phase != "prime":
                required.append("gen_tps")
            if row["status"] != "ok" or any(row.get(k) is None for k in required):
                raise RuntimeError(f"incomplete {key}/{phase} receipt")
            row.update(key=key, phase=phase, total_tokens=row["cache_n"]+row["prompt_n"], policy_wait_s=gate_s)
            row["queue_s"] += gate_s
            row["first_chunk_s"] += gate_s
            if not short and phase != "prime":
                answer = reply["message"]
                msgs.append(answer)
                for call in answer.get("tool_calls", []):
                    msgs.append({"role":"tool","tool_name":call["function"]["name"],"content":"측정용 결과"})
                tokens[key] = row["total_tokens"]
            return row

        def record(row):
            result.append(row)
            with (run / "turns.jsonl").open("a", encoding="utf8") as out:
                out.write(json.dumps(row) + "\n")

        try:
            if case["prime"]:
                for key in "AB":
                    record(ask(key, "prime", 0))
            for key in "AB":
                record(ask(key, "first", 0))
            with ThreadPoolExecutor(2) as pool:
                for step in range(1, 81):
                    for key in "AB":
                        if step % 2:
                            other = pool.submit(ask, "short", "short", step)
                            record(ask(key, "switch", step))
                            record(other.result())
                        else:
                            record(ask(key, "switch", step))
                        record(ask(key, "same", step))
                    if min(tokens.values()) >= 60000:
                        break
                else:
                    raise RuntimeError("both dialogues did not reach 60000 tokens")
            if case == matrix()["base"]:
                # Paired intervention after the timed workload. Materialize a known-good
                # disk state; dropping ONLY local affinity forces the W2 recovery path.
                stop_checkpoint.set()
                checkpointer.join()
                index = next(row["slot"] for row in reversed(result) if row["key"] == "A")
                slot = bridge.slots[index]
                bridge._save(index)
                if not bridge._file(slot.key).is_file():
                    raise RuntimeError("missing snapshot for disk control")
                original = list(histories["A"])
                record(ask("A", "resident_probe", 90))
                histories["A"] = original
                slot.key = ""
                record(ask("A", "restore_probe", 90))
                if result[-1]["restored"] <= 0:
                    raise RuntimeError("disk control did not restore")
        finally:
            stop_checkpoint.set()
            checkpointer.join()
            httpd.shutdown()
            thread.join()
    return result


def format_row(label, stats):
    perf = stats.get("performance", {})
    def number(v):
        return "—" if v is None else f"{v:.2f}"
    phases = perf.get("stage_p90", {})
    cells = [label, stats["status"], str(perf.get("n", 0))]
    cells.extend(number(perf.get(k)) for k in ("median", "p90", "maximum", "switch_max", "repeat_p90"))
    cells.extend(number(phases.get(k)) for k in ("queue_s","save_s","restore_s","prefill_s"))
    quality_result = stats.get("quality", {})
    cells.extend([number(perf.get("gen_min")), str(stats.get("peak_mib", "—")), str(stats.get("window","—")),
                  str(quality_result.get("needles","—")), str(quality_result.get("short_exact","—")),
                  str(quality_result.get("name_exact","—")), stats.get("note", "").replace("|", "/").replace("\n"," ")])
    return "| " + " | ".join(cells) + " |\n"


def trial(case, run, marker, front, rep):
    run.mkdir()
    stats = {"status":"무효"}
    turns = []
    try:
        with tempfile.TemporaryDirectory(prefix="states-", dir=run) as scratch:
            bridge = TrialBridge(case, Path(scratch), run)
            started = time.perf_counter()
            with server(case, bridge.folder, run, marker, stats):
                stats["startup_s"] = time.perf_counter() - started
                turns = workload(case, bridge, run, front, rep)
                stats["performance"] = summarize(turns)
                stats["prime_total_s"] = sum(t["total_s"] for t in turns if t["phase"] == "prime")
                stats["quality"] = quality(run)
        q = stats["quality"]
        m = stats["performance"]
        passed = (m["long_both"] and m["median"] <= 1 and m["p90"] <= 3 and m["switch_max"] <= 3
                  and m["gen_min"] >= 70 and stats["peak_mib"] <= LIMIT and q["needles"]
                  and all(q["short_exact"]) and q["name_exact"])
        stats["status"] = "자유응답 검토 대기" if passed else "목표 미달"
    except Exception as exc:
        stats["note"] = f"{type(exc).__name__}: {exc}"
        # A losing or interrupted trial still keeps every completed turn and the server log.
        raw = run / "turns.jsonl"
        if raw.exists():
            turns = [json.loads(line) for line in raw.read_text(encoding="utf8").splitlines()]
            stats["performance"] = summarize(turns)
    (run / "result.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf8")
    return stats, turns


def main():
    configs = matrix()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--heavy-dir", required=True, type=Path, help="actual watchdog account's .sonjari/heavy")
    parser.add_argument("--case", choices=list(configs), action="append", help="default: all, three runs each")
    args = parser.parse_args()
    labels = list(dict.fromkeys(args.case or configs))
    front = json.loads((LAB / "warm1/fronts.json").read_text(encoding="utf8"))["fronts"][0]
    if len(front["tools"]) != 80:
        parser.error("expected the captured 80-tool front")
    start = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    destination = REPORT / ("w4_" + start)
    report = REPORT / "w4_measure.md"
    header = ("| 판 | 판정 | 큰 호출 수 | 중앙 초 | p90 초 | 최대 초 | 교대 최대 초 | 첫 A·B 이후 p90 초 |"
              " 대기 p90 | 저장 p90 | 복원 p90 | 읽기 p90 | 최소 t/s | 최고 MiB | 슬롯 창 | 바늘 | 산술 쌍 | 이름 | 비고 |\n")
    # No daemon or watchdog state is changed before the measurement-wide marker exists.
    with heartbeat(args.heavy_dir) as marker:
        check_environment(marker)
        destination.mkdir(parents=True)
        with report.open("a", encoding="utf8") as out:
            out.write(f"\n## 8098 실측 {start}\n\n원기록 폴더 \u0060{destination.name}\u0060\n\n"
                      + header + "|" + "---|" * 19 + "\n")
            pooled = {label: [] for label in labels}
            results = {label: [] for label in labels}
            for rep in range(1, 4):
                order = labels.copy()
                random.Random(1205 + rep).shuffle(order)
                for label in order:
                    stats, turns = trial(configs[label], destination / f"{label}-{rep}", marker, front, rep)
                    line = format_row(f"{label}-{rep}", stats)
                    print(line.strip(), flush=True)
                    out.write(line)
                    out.flush()
                    results[label].append(stats)
                    if stats["status"] != "무효":
                        pooled[label].extend(turns)
                    check_marker(marker)
            for label in labels:
                records = results[label]
                complete = all(r["status"] != "무효" for r in records)
                stats = dict(status="3판 집계" if complete else "유효 3판 미달",
                             performance=summarize(pooled[label]),
                             peak_mib=max((r["peak_mib"] for r in records if "peak_mib" in r), default="—"),
                             note="자유응답 비교는 판별 파일 bench_trial.json과 bench.py.out 참조")
                out.write(format_row(label, stats))
    return 0 if any(all(r["status"] == "자유응답 검토 대기" for r in records)
                    for records in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())


