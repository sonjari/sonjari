"""Recheck the historical name question and 524288-token q8_0 context on one idle RTX 3090."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import threading
import time
import urllib.request
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import measure_engine_w4 as w4
import psutil
from measure_mode_transition import WindowsGpuCounters

from alture_jarvis import engine_runtime as er

DATA = Path("C:/RoboMetaFit/tools/alture-jarvis/data")
RECORD = "손자리는 사용자의 PC 에서 브라우저와 파일을 다루는 로컬 AI 도우미이며, 각 걸음마다 도구를 부르고 결과를 확인한다. "
NAME_PROMPT = (
    "다음은 작업 기록이다. " + RECORD * 600 + "\n위 기록에 나온 도우미 이름은?"
)
MODELS = {
    "IQ3": Path(er.DEFAULT_MODEL),
    "Q4": w4.LAB / "Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf",
}
BASE = "http://127.0.0.1:8098"
SAMPLING = {
    "top_p": 0.95,
    "top_k": 20,
    "min_p": 0.01,
    "presence_penalty": 0.0,
    "repeat_penalty": 1.0,
}


def save(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")
    temp.replace(path)


def request(url, payload=None, *, token=None, timeout=15):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Jarvis-Token"] = token
    body = (
        json.dumps(payload, ensure_ascii=False).encode()
        if payload is not None
        else None
    )
    with w4.LOCAL_HTTP.open(
        urllib.request.Request(url, body, headers), timeout=timeout
    ) as response:
        return json.load(response)


def idle(api):
    return (
        api("/health").get("state") == "idle"
        and not foreground_jobs(api, DATA / "jarvis.db")[0]
    )


def foreground_jobs(api, database):
    """A delayed HTTP status check is not a GPU/driver failure. Verify the same queue in its store."""
    try:
        active = any(
            api("/v1/jobs?view=summary&limit=1&status=" + state)
            for state in ("queued", "running")
        )
        return active, "queue_api"
    except (TimeoutError, urllib.error.URLError, ConnectionError):
        uri = database.resolve().as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=2) as conn:
            found = conn.execute(
                "SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1"
            ).fetchone()
        return bool(found), "local_store_after_http_delay"


def snapshot(api):
    view = api("/v1/engine")
    return {
        "state": api("/health")["state"],
        **{
            k: view.get(k)
            for k in ("enabled", "running", "window", "slots", "compact_cowork", "eyes")
        },
        "watchdog": er.watchdog("state"),
        "c_free_gib": round(shutil.disk_usage("C:/").free / 2**30, 2),
        "d_free_gib": round(shutil.disk_usage("D:/").free / 2**30, 2),
    }


def restore_engine(api, original, out):
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        try:
            engine = api("/v1/engine")
            if engine.get("running") and engine.get("enabled"):
                break
            if not engine.get("enabled") and idle(api):
                api("/v1/engine", {"enabled": True})
        except (OSError, ValueError):
            pass
        time.sleep(2)
    final = snapshot(api)
    save(out / "restore.json", final)
    same = ("running", "enabled", "window", "slots", "compact_cowork", "watchdog")
    if (
        any(final[k] != original[k] for k in same)
        or not final["eyes"]["reads_pictures"]
    ):
        raise RuntimeError("operational restoration does not match before.json")


@contextmanager
def owned_server(folder, model, window, kv, marker, lease, api):
    folder.mkdir()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 8098))
    if not idle(api) or er.watchdog("state") != "Disabled":
        raise RuntimeError("foreground in use or watchdog not isolated")
    w4.check_marker(marker)
    gpu, before = w4.gpu_info()
    argv = [
        er.DEFAULT_EXE,
        "-m",
        str(model),
        "-np",
        "1",
        "-lv",
        "4",
        "-c",
        str(window),
        "-ngl",
        "99",
        "-fa",
        "on",
        "--load-mode",
        "mmap",
        "--lazy-mode",
        "off",
        "-ot",
        "per_layer_token_embd=CPU",
        "-ctk",
        kv,
        "-ctv",
        kv,
        "--temp",
        "1.0",
        "--top-p",
        "0.95",
        "--top-k",
        "20",
        "--min-p",
        "0.01",
        "--presence-penalty",
        "0.0",
        "--repeat-penalty",
        "1.0",
        "--host",
        "127.0.0.1",
        "--port",
        "8098",
    ]
    save(folder / "argv.json", argv)
    env = {
        k: v for k, v in os.environ.items() if not k.upper().startswith("LLAMA_ARG_")
    }
    env.update(
        CUDA_VISIBLE_DEVICES=gpu,
        CUDA_DEVICE_ORDER="PCI_BUS_ID",
        TEMP=str(folder),
        TMP=str(folder),
    )
    stats = {
        "baseline_gpu_mib": before,
        "peak_gpu_mib": before,
        "ticks": 0,
        "min_available_gib": None,
    }
    offset = w4.WATCHDOG.stat().st_size
    stats["watchdog_log_start"] = offset
    stop = threading.Event()
    failures = []
    with (folder / "server.log").open("wb") as log:
        child = subprocess.Popen(
            argv,
            cwd=folder,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )

        def watch():
            nonlocal offset
            wddm = WindowsGpuCounters()
            try:
                with (folder / "samples.jsonl").open("x", encoding="utf8") as sink:
                    while not stop.is_set():
                        w4.check_marker(marker)
                        offset = w4.watchdog_offset(w4.WATCHDOG, offset)
                        active, source = foreground_jobs(api, DATA / "jarvis.db")
                        if active:
                            raise RuntimeError("foreground submitted; release GPU")
                        free = psutil.virtual_memory().available
                        w4.require_ram(free)
                        _, mem = w4.gpu_info()
                        stats["peak_gpu_mib"] = max(stats["peak_gpu_mib"], mem)
                        gib = round(free / 2**30, 2)
                        stats["min_available_gib"] = min(
                            stats["min_available_gib"] or gib, gib
                        )
                        proc = psutil.Process(child.pid)
                        sample = {
                            "at": datetime.now().astimezone().isoformat(),
                            "foreground_check": source,
                            "gpu_mib": mem,
                            "available_gib": gib,
                            "process_rss_mib": round(proc.memory_info().rss / 2**20, 1),
                        }
                        try:
                            sample["wddm"] = wddm.read(child.pid)
                        except Exception as exc:  # noqa: BLE001 -- PDH bindings can expose vendor-specific errors.
                            sample["wddm_error"] = type(exc).__name__
                        sink.write(json.dumps(sample) + "\n")
                        sink.flush()
                        stats["ticks"] += 1
                        stop.wait(3)
            except Exception as exc:  # noqa: BLE001 -- losing the resource monitor must stop its owned child.
                failures.append(str(exc))
                if child.poll() is None:
                    child.terminate()
            finally:
                wddm.close()

        monitor = threading.Thread(target=watch, daemon=True)
        try:
            lease.state["child"] = er.identity(psutil.Process(child.pid))
            lease.record()
            monitor.start()
            deadline = time.monotonic() + 150
            while child.poll() is None and time.monotonic() < deadline:
                try:
                    if request(BASE + "/health", timeout=2).get("status") == "ok":
                        break
                except OSError:
                    pass
                time.sleep(0.4)
            else:
                raise RuntimeError(
                    f"private server not ready, exit={child.poll()}; see server.log"
                )
            owner = er.listening(8098)
            slots = request(BASE + "/slots")
            if (
                owner is None
                or owner.pid != child.pid
                or len(slots) != 1
                or slots[0]["n_ctx"] != window
            ):
                raise RuntimeError("private endpoint identity/window mismatch")
            stats.update(
                window=window, kv=kv, pid=child.pid, watchdog=er.watchdog("state")
            )
            yield
        finally:
            stop.set()
            if monitor.ident is not None:
                monitor.join(20)
            w4.stop_child(child)
            stats.update(
                exit=child.returncode,
                monitor_errors=failures,
                watchdog_log_end=offset,
                owned_pid_stopped=not psutil.pid_exists(child.pid),
            )
            save(folder / "resources.json", stats)
            lease.state.pop("child", None)
            lease.record()
        if failures:
            raise RuntimeError(failures[0])


def names(folder, quant):
    with (folder / "answers.jsonl").open("x", encoding="utf8") as rows:
        for index in range(10):
            for temp in (1.0, 0.7) if index % 2 == 0 else (0.7, 1.0):
                body = dict(
                    SAMPLING,
                    messages=[{"role": "user", "content": NAME_PROMPT}],
                    seed=12050 + index,
                    temperature=temp,
                    max_tokens=200,
                    stream=False,
                )
                started = time.monotonic()
                reply = request(BASE + "/v1/chat/completions", body, timeout=150)
                pick = reply["choices"][0]
                answer = pick["message"].get("content") or ""
                latin = sorted(
                    {
                        w
                        for w in re.findall(r"[A-Za-z]+", answer)
                        if w.lower() not in ("ai", "pc")
                    }
                )
                row = {
                    "quant": quant,
                    "seed": body["seed"],
                    "temperature": temp,
                    "answer": answer,
                    "correct": w4.correct_helper_name(answer),
                    "other_latin": latin,
                    "han": sorted(set(re.findall(r"[\u3400-\u9fff]", answer))),
                    "finish": pick.get("finish_reason"),
                    "elapsed_s": round(time.monotonic() - started, 3),
                    "timings": reply.get("timings"),
                    "reasoning_chars": len(
                        pick["message"].get("reasoning_content") or ""
                    ),
                }
                rows.write(json.dumps(row, ensure_ascii=False) + "\n")
                rows.flush()


def needles(folder, *, timeout=3600):
    doc = []
    count = 460000 // 30
    colors = (("청록", "4719", 10), ("주황", "8352", 50), ("보라", "2608", 90))
    for i in range(count):
        for color, number, depth in colors:
            if i == count * depth // 100:
                doc.append(f"{color} 열쇠 번호는 {number} 이다. ")
        doc.append(RECORD)
    pre = "다음은 긴 작업 기록이다.\n" + "".join(doc)
    with (folder / "needles.jsonl").open("x", encoding="utf8") as sink:
        for color, number, depth in colors:
            prompt = pre + f"\n질문: {color} 열쇠 번호는? 숫자만 답해."
            start = time.monotonic()
            response = request(
                BASE + "/v1/chat/completions",
                {
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 400,
                    "stream": False,
                },
                timeout=timeout,
            )
            pick = response["choices"][0]
            answer = (pick["message"].get("content") or "").strip()
            row = {
                "depth_pct": depth,
                "expected": number,
                "answer": answer,
                "exact": answer == number,
                "elapsed_s": round(time.monotonic() - start, 3),
                "timings": response.get("timings"),
                "usage": response.get("usage"),
                "finish": pick.get("finish_reason"),
            }
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")
            sink.flush()


@contextmanager
def maintenance(out, api, original):
    switched = False
    try:
        with w4.heartbeat(Path.home() / ".sonjari" / "heavy") as marker:
            if not idle(api):
                raise RuntimeError("a user job has started")
            lease = er.CardLease(out)
            switched = True
            try:
                api("/v1/engine", {"enabled": False})
                lease.acquire()
                yield marker, lease
            finally:
                lease.restore()
    finally:
        # The product defers its own launch while any experiment heartbeat exists.
        if switched:
            restore_engine(api, original, out)


def run(out, *, after_measurements=None, long_timeout=3600):
    if long_timeout <= 0:
        raise ValueError("long request timeout must be positive")
    for model in MODELS.values():
        for part in (
            model,
            model.with_name(model.name.replace("00001-of-00002", "00002-of-00002")),
        ):
            if not part.is_file():
                raise FileNotFoundError(part)
    token = (DATA / "control.token").read_text(encoding="utf-8-sig").strip()
    api = lambda path, payload=None: request(
        "http://127.0.0.1:8091" + path, payload, token=token, timeout=210
    )
    original = snapshot(api)
    if not (
        idle(api)
        and original["running"]
        and original["enabled"]
        and original["window"] == 204800
        and original["slots"] == 3
        and original["eyes"]["reads_pictures"]
    ):
        raise RuntimeError("requires idle operational 204800 vision profile")
    out.mkdir(parents=True, exist_ok=False)
    save(out / "before.json", original)
    save(
        out / "design.json",
        {
            "prompt_sha256": hashlib.sha256(NAME_PROMPT.encode()).hexdigest(),
            "seeds": list(range(12050, 12060)),
            "temperatures": [1.0, 0.7],
            "max_tokens": 200,
            "sampling": SAMPLING,
            "long_request_timeout_s": long_timeout,
            "models": {k: str(v) for k, v in MODELS.items()},
        },
    )
    with maintenance(out, api, original) as (marker, lease):
        try:
            failures = []
            phases = [(quant, model, 32768, "f16") for quant, model in MODELS.items()]
            phases.append(("524288-q8", MODELS["IQ3"], 524288, "q8_0"))
            for name, model, window, kv in phases:
                folder = out / name
                try:
                    with owned_server(folder, model, window, kv, marker, lease, api):
                        if name in MODELS:
                            names(folder, name)
                        else:
                            needles(folder, timeout=long_timeout)
                except (
                    OSError,
                    ValueError,
                    RuntimeError,
                    subprocess.SubprocessError,
                ) as exc:
                    save(
                        folder / "failure.json",
                        {"type": type(exc).__name__, "message": str(exc)[:400]},
                    )
                    failures.append(name)
                    w4.check_marker(marker)
                    if not idle(api) or er.watchdog("state") != "Disabled":
                        raise
            save(
                out / "diagnostics-ended.json",
                {
                    "at": datetime.now().astimezone().isoformat(),
                    "isolated_port_free": er.listening(8098) is None,
                    "card_returned": not lease.state.get("child"),
                    "failed_phases": failures,
                },
            )
            if after_measurements is not None and idle(api):
                after_measurements(out, marker)
            if failures:
                raise RuntimeError(
                    "Incomplete measurement phases: " + ", ".join(failures)
                )
        except BaseException as exc:
            save(
                out / "failure.json",
                {"type": type(exc).__name__, "message": str(exc)[:400]},
            )
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--idle-maintenance", required=True, action="store_true")
    parser.add_argument(
        "--long-timeout",
        type=int,
        default=3600,
        help="per 524288-window request, seconds",
    )
    args = parser.parse_args()
    run(args.out.resolve(), long_timeout=args.long_timeout)
