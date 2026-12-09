"""Measure desktop mode transitions against a loopback app and vision engine.

plan prints counterbalanced cells. trial runs one cell with a fresh Chromium context.
The local Vite build must target the given lab API and token. Fixtures are UTF-8 JSON
objects with code and cowork prompt strings, plus code_workspace and project_folder
paths to disposable fixtures. Use the same fixed initial filesystem for each arm.
A/B need compact mode off, C on. Reinitialize the lab engine before each cold cell.
score requires separate independent quality verdicts keyed by job_id. Client render
receipts are optional for diagnostics and mandatory for latency qualification.
--allow-live uses the operational API only for the two generated read-only tasks, and
refuses to start if another job is active. It does not change engine configuration.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import itertools
import json
import math
import mimetypes
from pathlib import Path
import re
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socket
import statistics
import subprocess
import threading
import time
import urllib.request
from urllib.parse import urlsplit
from uuid import UUID

MODES = ("code", "cowork")
ARMS = ("A", "B", "C")
PAIRS = (("code", "cowork"), ("cowork", "code"), ("cowork", "cowork"))
LEADS = (0, 2, 10, 30)
LIVE_PORTS = {8091, 8099, 11434, 11437}
CLIENT_KINDS = {"tool", "answer"}
PROD_DATA = Path("C:/RoboMetaFit/tools/alture-jarvis/data")
LIVE_FIXTURE_ROOT = Path.home() / "Documents" / "Sonjari-Evals"
ENGINE_FIELDS = ("at", "engine_call_id", "slot", "slot_hit", "prime", "front_key", "lane",
                 "prompt_n", "cache_n", "first_chunk_s", "prefill_s", "queue_s", "save_s",
                 "restore_s", "status", "requested_ctx", "resident_ctx", "workspace_mode",
                 "tools", "tools_prefix", "tools_prefix_hit", "first_content_s", "first_tool_delta_s")


def plan(blocks, leads):
    for block in range(blocks):
        for cell, (pair, lead) in enumerate(itertools.product(PAIRS, leads)):
            shift = (block + cell) % 3
            for arm in ARMS[shift:] + ARMS[:shift]:
                yield dict(arm=arm, block=block, source=pair[0], target=pair[1], lead=lead)


def distribution(samples):
    vals = sorted(samples)
    if not vals:
        return None
    return {"n": len(vals), "p50": statistics.median(vals),
            "p95": vals[math.ceil(len(vals) * .95) - 1], "max": vals[-1],
            "over_30s": sum(v > 30 for v in vals)}

def fixture_spec(root):
    return {"code_workspace": str(root / "repo"), "project_folder": str(root / "documents"),
            "code": "Read marker.txt in the selected repository. Reply only with its exact label. Do not edit files.",
            "cowork": "지정한 프로젝트 폴더의 marker.txt를 읽어서 표식만 그대로 답해 줘. 파일을 변경하지 마."}


def make_fixture(root):
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=False)
    spec = fixture_spec(root)
    for key, label in [("code_workspace", "MICA-7284"), ("project_folder", "MAPLE-6417")]:
        folder = Path(spec[key])
        folder.mkdir()
        (folder / "marker.txt").write_text(label + "\n", encoding="utf8")
    subprocess.run(["git", "init", "-q", spec["code_workspace"]], check=True)
    subprocess.run(["git", "-C", spec["code_workspace"], "add", "marker.txt"], check=True)
    subprocess.run(["git", "-C", spec["code_workspace"], "-c", "user.name=Fixture",
                    "-c", "user.email=fixture@localhost.invalid", "-c", "commit.gpgsign=false",
                    "commit", "-qm", "Fixed read-only task input"], check=True)
    path = root / "fixture.json"
    path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf8")
    return path


def validate_live_fixture(path, fixture):
    root = path.resolve().parent
    if not root.is_relative_to(LIVE_FIXTURE_ROOT.resolve()) or fixture != fixture_spec(root):
        raise ValueError("live runs require the generated, fixed read-only eval fixture")
    for key, label in (("code_workspace", "MICA-7284"), ("project_folder", "MAPLE-6417")):
        folder = Path(fixture[key])
        files = {x.name for x in folder.iterdir()}
        marker = folder / "marker.txt"
        if (not marker.resolve().is_relative_to(root) or
                files != ({"marker.txt", ".git"} if key == "code_workspace" else {"marker.txt"}) or
                marker.read_text(encoding="utf8").strip() != label):
            raise ValueError("live fixture was modified")


def matches_fixture_submission(body, fixture):
    mode = body.get("workspace_mode")
    # WorkspaceApp sends the chosen folder as code_workspace for both modes.
    field = "project_folder" if mode == "cowork" else "code_workspace"
    sent = body.get("code_workspace")
    return bool(mode in MODES and body.get("prompt") == fixture[mode] and sent and
                Path(sent).resolve() == Path(fixture[field]).resolve())


def first_visible(rows, job, mode):
    result = {}
    for row in rows:
        if row.get("job_id") != job or row.get("mode") != mode or row.get("kind") not in CLIENT_KINDS:
            continue
        ms = row.get("elapsed_ms")
        if type(ms) not in (int, float) or not math.isfinite(ms) or ms < 0:
            continue
        key = row["kind"]
        result[key] = min(result.get(key, math.inf), ms / 1000)
    return result


def ledger(path, offset=0):
    if not path.exists():
        return
    with path.open("rb") as stream:
        stream.seek(offset)
        for line in stream:
            if line.endswith(b"\n"):
                yield json.loads(line)


def pins():
    req = urllib.request.Request("http://127.0.0.1:11437/bridge/pins")
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=4) as res:
        data = json.load(res)
    if data.get("resident_ctx") != 204800:
        raise ValueError("unexpected native bridge profile")
    return sorted(data["warm_keys"])


def production_online():
    with socket.socket() as sock:
        return sock.connect_ex(("127.0.0.1", 8091)) == 0


def report(rows, quality):
    grouped = defaultdict(dict)
    seen = set()
    for row in rows:
        job = row.get("job_id")
        if job and job in seen:
            raise ValueError("same job in multiple measurements")
        if job:
            seen.add(job)
        key = (row["source"], row["target"], row["lead"], row["fixture_sha256"], row["initial"], row.get("build") or "")
        cell = grouped[key].setdefault(row["arm"], {})
        if row["block"] in cell:
            raise ValueError(f"duplicate block {row['block']} in {key}/{row['arm']}")
        cell[row["block"]] = row
    cells = []
    for key, arms in sorted(grouped.items()):
        item = dict(source=key[0], target=key[1], lead=key[2], fixture_sha256=key[3], initial=key[4], build=key[5], arms={})
        for arm, blocks in arms.items():
            batch = list(blocks.values())
            visible = [min(r["visible_s"].values()) for r in batch if r.get("visible_s")]
            elapsed = [r["complete_s"] for r in batch if r.get("complete_s") is not None]
            item["arms"][arm] = {"attempted": len(batch), "visible_s": distribution(visible),
                                 "first_tool_s": distribution([r["visible_s"]["tool"] for r in batch
                                                              if "tool" in r.get("visible_s", {})]),
                                 "first_answer_s": distribution([r["visible_s"]["answer"] for r in batch
                                                                if "answer" in r.get("visible_s", {})]),
                                 "complete_s": distribution(elapsed),
                                 "missing_render": len(batch) - len(visible),
                                 "quality_pass": sum(quality.get(r.get("job_id")) is True for r in batch)}
        results = {}
        for arm in ("B", "C"):
            reasons = []
            baseline, candidate = arms.get("A", {}), arms.get(arm, {})
            if not candidate or set(baseline) != set(candidate) or len(candidate) < 30:
                reasons.append("need_30_matched_blocks")
            for block in set(baseline) & set(candidate):
                a, b = baseline[block], candidate[block]
                if a.get("initial_pins") is None or a.get("initial_pins") != b.get("initial_pins"):
                    reasons.append("initial_cache_not_matched")
            for r in [*baseline.values(), *candidate.values()]:
                if (r.get("status") != "completed" or r.get("fixture_answer_exact") is False
                        or quality.get(r.get("job_id")) is not True):
                    reasons.append("completion_or_independent_quality")
                if not r.get("visible_s") or r.get("complete_s") is None:
                    reasons.append("missing_client_render_or_completion")
                if not r.get("engine_calls"):
                    reasons.append("missing_job_attribution")
                if r.get("arm_verified") is not True:
                    reasons.append("unverified_variant")
            if not reasons:
                a, b = item["arms"]["A"], item["arms"][arm]
                base = a["visible_s"]["p95"]
                got = b["visible_s"]["p95"]
                if key[0] == key[1]:
                    if got > base * 1.1:
                        reasons.append("same_mode_regression")
                elif key[2] == 0:
                    if got > base * .5:
                        reasons.append("immediate_target_missed")
                else:
                    # Time budget alone never proves that preparation finished.
                    if not all(r.get("ready_before_send") is True for r in candidate.values()):
                        reasons.append("warm_readiness_unproven")
                    elif got > 5:
                        reasons.append("prepared_target_missed")
                if b["complete_s"]["p95"] > a["complete_s"]["p95"] * 1.1:
                    reasons.append("completion_regression")
            results[arm] = sorted(set(reasons)) or ["passed_this_cell"]
        item["gates"] = results
        cells.append(item)
    return cells


def get_json(base, path, token, payload=None):
    req = urllib.request.Request(base + path, None if payload is None else json.dumps(payload).encode(),
                                 {"X-Jarvis-Token": token, "Content-Type": "application/json"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=15) as res:
        return json.load(res)


class WindowsGpuCounters:
    """Keep WDDM counters open while the same engine process is alive."""
    def __init__(self):
        self.pid = self.query = None
        self.counters = []

    def close(self):
        if self.query is not None:
            import win32pdh
            win32pdh.CloseQuery(self.query)
        self.query = self.pid = None
        self.counters = []

    def read(self, pid):
        import win32pdh as pdh
        if self.pid != pid:
            self.close()
            self.query = pdh.OpenQuery()
            for group, names in [("GPU Process Memory", ("Dedicated Usage", "Shared Usage")),
                                 ("GPU Engine", ("Utilization Percentage",))]:
                _, instances = pdh.EnumObjectItems(None, None, group, pdh.PERF_DETAIL_WIZARD)
                for instance in set(instances):
                    if not instance.lower().startswith(f"pid_{pid}_"):
                        continue
                    if group == "GPU Engine" and "_engtype_copy" not in instance.lower():
                        continue
                    for name in names:
                        path = pdh.MakeCounterPath((None, group, instance, None, 0, name))
                        self.counters.append((name, pdh.AddCounter(self.query, path)))
            self.pid = pid
        pdh.CollectQueryData(self.query)
        totals = defaultdict(float)
        for name, counter in self.counters:
            try:
                _, value = pdh.GetFormattedCounterValue(counter, pdh.PDH_FMT_DOUBLE)
            except pdh.error:
                continue  # The first sample of a rate counter may only set the baseline.
            totals[name] += value
        return dict(totals)


@contextmanager
def sample_gpu(path, data):
    quit_event = threading.Event()

    def capture():
        import psutil
        wddm = WindowsGpuCounters()
        with path.open("x", encoding="utf8") as sink:
            while not quit_event.is_set():
                sample = {"utc": datetime.now(timezone.utc).isoformat(), "monotonic": time.monotonic()}
                try:
                    values = subprocess.check_output(
                        ["nvidia-smi", "-i", "0", "--query-gpu=memory.used,utilization.gpu,clocks.sm,power.draw,pstate",
                         "--format=csv,noheader,nounits"], text=True, timeout=4).strip().split(",")
                    sample.update(zip(("used_mib", "gpu_pct", "clock_mhz", "watts", "pstate"),
                                      (v.strip() for v in values)))
                    child = json.loads((data / "engine_card_lease.json").read_text(encoding="utf8"))["child"]
                    proc = psutil.Process(child["pid"])
                    if proc.name().lower() == "llama-server.exe":
                        cpu = proc.cpu_times()
                        sample.update(pid=proc.pid, cpu_s=cpu.user + cpu.system,
                                      page_faults=getattr(proc.memory_info(), "num_page_faults", None))
                        try:
                            sample["wddm_process_all_adapters"] = wddm.read(proc.pid)
                        except Exception as exc:
                            sample["wddm_error"] = type(exc).__name__
                except (OSError, ValueError, KeyError, psutil.Error, subprocess.SubprocessError) as exc:
                    sample["sample_error"] = type(exc).__name__
                sink.write(json.dumps(sample) + "\n")
                sink.flush()
                quit_event.wait(1)
        wddm.close()
    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(capture)
        try:
            yield
        finally:
            quit_event.set()
            task.result()


@contextmanager
def authenticated_proxy(base, token):
    """Only Python sees the backend credential, including when browser dispatch fails."""
    prefix = "/" + secrets.token_urlsafe(24)
    from http.client import HTTPConnection, HTTPException
    upstream = urlsplit(base)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def forward(self):
            if not self.path.startswith(prefix + "/"):
                self.send_error(404)
                return
            path = self.path[len(prefix):]
            size = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(size) if size else None
            conn = HTTPConnection(upstream.hostname, upstream.port, timeout=35)
            try:
                conn.request(self.command, path, body=body, headers={"X-Jarvis-Token": token,
                             "Content-Type": self.headers.get("Content-Type", "application/json")})
                response = conn.getresponse()
                payload = response.read()
                self.send_response(response.status)
                self.send_header("Content-Type", response.getheader("Content-Type", "application/octet-stream"))
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            except (OSError, HTTPException):
                pass
            finally:
                conn.close()

        do_GET = do_POST = forward

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as proxy:
        thread = threading.Thread(target=proxy.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{proxy.server_port}{prefix}"
        finally:
            proxy.shutdown()
            thread.join(2)


@contextmanager
def desktop_transport(a, base, url, token):
    """Provide the installed bundle's bootstrap and relay its authenticated event stream."""
    if not (a.allow_live and getattr(a, "ui_dist", None)):
        yield None
        return
    from websockets.sync.client import connect
    from websockets.sync.server import serve
    from websockets.exceptions import ConnectionClosed

    origin = f"http://127.0.0.1:{url.port}"
    route = "/" + secrets.token_urlsafe(24)
    socket_url = base.replace("http:", "ws:") + "/v1/ws"

    def relay(client):
        if client.request.path != route:
            return client.close(1008)
        try:
            with connect(socket_url, subprotocols=["jarvis", token], proxy=None) as upstream:
                for event in upstream:
                    client.send(event)
        except ConnectionClosed:
            pass

    with serve(relay, "127.0.0.1", 0, origins=[origin]) as server:
        endpoint = f"ws://127.0.0.1:{server.socket.getsockname()[1]}{route}"
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        bridge = """
            let handlerId = 0;
            window.__TAURI_INTERNALS__ = {
                metadata: {currentWindow:{label:'workspace'}, currentWebview:{label:'workspace'}},
                invoke: async (cmd) => {
                    (window.fixtureBridgeCalls ||= []).push(cmd);
                    if (cmd === 'backend_bootstrap') return {base_url:BASE,control_token:'fixture',mode:'server'};
                    if (cmd === 'window_in_front') {
                        const foreground = document.hasFocus() && document.visibilityState === 'visible';
                        (window.fixtureFocusChecks ||= []).push(foreground);
                        return foreground;
                    }
                    if (cmd === 'plugin:event|listen') return ++handlerId;
                    return null;
                },
                transformCallback: () => ++handlerId, unregisterCallback: () => {},
                convertFileSrc: () => ''
            };
            window.__TAURI_EVENT_PLUGIN_INTERNALS__ = {unregisterListener: () => {}};
            const NativeSocket = window.WebSocket;
            window.WebSocket = class extends NativeSocket {
                constructor(url, protocols) {
                    if (url !== EXPECTED) throw Error('unrecognized fixture websocket');
                    super(RELAY);
                    this.addEventListener('message', event => {
                        if (JSON.parse(event.data).event === 'connected') window.fixtureEventsConnected=true;
                    });
                }
            };
        """
        try:
            yield bridge.replace("BASE", json.dumps(base)).replace("EXPECTED", json.dumps(socket_url)).replace(
                "RELAY", json.dumps(endpoint))
        finally:
            server.shutdown()
            worker.join(3)


def trial(a, row):
    from playwright.sync_api import sync_playwright, TimeoutError as BrowserTimeout

    url = urlsplit(a.ui_url)
    if (url.scheme != "http" or url.hostname != "127.0.0.1" or not url.port or url.port in LIVE_PORTS
            or url.port == a.api_port or url.username or url.password):
        raise ValueError("use explicit distinct isolated loopback UI and API ports")
    live = a.api_port == 8091 and a.data.resolve() == PROD_DATA.resolve()
    if not (live and a.allow_live or not a.allow_live and a.api_port not in LIVE_PORTS and
            a.data.resolve() != PROD_DATA.resolve()):
        raise ValueError("operational backend needs explicit --allow-live and matching data")
    # The managed engine itself has fixed local ports even when the app's API port differs.
    if not live and production_online():
        raise ValueError("production backend is online; use a separate lab host or idle maintenance window")
    token = (a.data / "control.token").read_text(encoding="utf-8-sig").strip()
    base = f"http://127.0.0.1:{a.api_port}"
    api = lambda path, body=None: get_json(base, path, token, body)
    status = api("/v1/engine")
    if not (status.get("running") and status.get("window") == 204800 and status.get("slots") == 3 and
            (status.get("eyes") or {}).get("reads_pictures") and "3090" in str(status.get("card"))):
        raise ValueError("expected isolated RTX 3090, 204800 vision profile and three slots")
    if api("/health").get("state") != "idle":
        raise ValueError("lab has a foreground job")
    fixture = json.loads(a.fixture.read_text(encoding="utf8"))
    if live:
        validate_live_fixture(a.fixture, fixture)
        if a.initial != "source-job":
            raise ValueError("live operation never resets the engine or existing caches")
    repo = Path(fixture["code_workspace"]).resolve()
    folder = Path(fixture["project_folder"]).resolve()
    if not (repo.is_dir() and folder.is_dir() and all(isinstance(fixture[m], str)
            and fixture[m].strip() for m in MODES)):
        raise ValueError("fixture needs two existing folders and two fixed prompts")
    row.update(build=api("/health").get("build"), visible_s={}, engine_calls=[],
               compact=status.get("compact_cowork"), initial_pins=pins(), arm_verified=False, live=live)
    dist = getattr(a, "ui_dist", None)
    if dist:
        root = dist.resolve()
        entry = (root / "index.html").read_bytes()
        match = re.search(rb'<script\s+[^>]*src=["\']([^"\']+)["\']', entry)
        if not match:
            raise ValueError("workspace distribution has no entry script")
        bundle = (root / match[1].decode().lstrip("/")).resolve()
        if not bundle.is_relative_to(root):
            raise ValueError("workspace script points outside distribution")
        row["ui_bundle_sha256"] = hashlib.sha256(bundle.read_bytes()).hexdigest()
    if a.initial == "fresh-process" and row["initial_pins"]:
        raise ValueError("requested fresh-process but large slots already hold warm keys")
    offsets = {}
    for name in ("first_visible", "engine_calls", "front_primes", "model_calls"):
        path = a.data / (name + ".jsonl")
        offsets[name] = path.stat().st_size if path.exists() else 0
    accepted = []
    receipts = []
    with sync_playwright() as pw, sample_gpu(a.out.with_suffix(".gpu.jsonl"), a.data), desktop_transport(
            a, base, url, token) as bootstrap, authenticated_proxy(base, token) as proxy:
        browser = pw.chromium.launch(channel=a.channel, headless=True,
                                     args=["--disable-features=LocalNetworkAccessChecks,LocalNetworkAccessChecksWebSockets"]
                                     if bootstrap else [])
        page = browser.new_page(service_workers="block")
        if bootstrap:
            page.add_init_script(bootstrap)
            page.on("pageerror", lambda exc: row.setdefault("ui_error_types", []).append(type(exc).__name__))
        page.add_init_script("localStorage.setItem('jarvis.workspace.mode'," + json.dumps(a.source) +
                             ");localStorage.setItem('jarvis.code.workspace'," + json.dumps(str(repo)) +
                             ");localStorage.setItem('jarvis.cowork.folder'," + json.dumps(str(folder)) + ");")

        def intercept(route):
            req = route.request
            dest = urlsplit(req.url)
            if dest.hostname != "127.0.0.1" or dest.port not in (url.port, a.api_port):
                return route.abort()
            if dest.path.startswith("/v1/") and dest.port != a.api_port:
                return route.abort()
            if dest.port != a.api_port:
                dist = getattr(a, "ui_dist", None)
                if dist:
                    from urllib.parse import unquote
                    root = dist.resolve()
                    target = (root / (unquote(dest.path).lstrip("/") or "index.html")).resolve()
                    if req.method != "GET" or not target.is_relative_to(root) or not target.is_file():
                        return route.fulfill(status=404)
                    return route.fulfill(path=str(target), content_type=mimetypes.guess_type(target)[0]
                                         or "application/octet-stream")
                return route.continue_()
            cors = {"access-control-allow-origin": f"http://127.0.0.1:{url.port}",
                    "access-control-allow-methods": "GET,POST,OPTIONS",
                    "access-control-allow-headers": req.headers.get("access-control-request-headers",
                                                                   "x-jarvis-token,content-type")}
            if req.method == "OPTIONS":
                return route.fulfill(status=204, headers=cors)
            if live and req.method == "POST" and dest.path == "/v1/ui-language":
                return route.fulfill(status=200, headers=cors, json={"ok": True})
            if live and req.method == "POST" and dest.path == "/v1/ui/presence":
                return route.fulfill(status=200, headers=cors, json={"ok": True, "ttl_sec": 0})
            if live and dest.path == "/v1/conversations" and req.method == "GET":
                return route.fulfill(status=200, headers=cors, json=[])
            if req.method == "POST" and dest.path == "/v1/engine/prepare-mode" and a.arm == "A":
                return route.fulfill(status=202, headers=cors, json={"state": "benchmark_baseline"})
            forwarded = {"url": proxy + dest.path + (("?" + dest.query) if dest.query else ""),
                         "headers": {"content-type": req.headers.get("content-type", "application/json")},
                         "max_redirects": 0}
            if req.method == "POST" and dest.path == "/v1/chat":
                body = req.post_data_json
                if not matches_fixture_submission(body, fixture):
                    row["blocked_submission"] = {"mode": body.get("workspace_mode"),
                                                 "known_prompt": body.get("prompt") in (fixture["code"], fixture["cowork"]),
                                                 "has_folder": bool(body.get("code_workspace"))}
                    return route.abort()
                body.update(measurement=True, open_results=False)
                forwarded["post_data"] = json.dumps(body, ensure_ascii=False)
            # The app permits the desktop origin. Permit only this private driver page too,
            # without changing installed CORS settings or baking its token into a UI build.
            response = route.fetch(**forwarded)
            try:
                return route.fulfill(response=response, headers={**response.headers, **cors})
            finally:
                response.dispose()

        def observe(response):
            if (response.request.method == "POST" and urlsplit(response.url).path == "/v1/engine/prepare-mode"
                    and response.status == 202):
                body = response.request.post_data_json or {}
                result = response.json()
                accepted.append({"mode": body.get("mode"), "scope": body.get("scope"),
                                 "sequence": body.get("sequence"), "received": time.monotonic(),
                                 "client_id": body.get("client_id"),
                                 "state": result.get("state"), "ticket": result.get("ticket"),
                                 "front_key": result.get("front_key")})

        page.route("**/*", intercept)
        page.on("response", observe)
        from urllib.parse import parse_qsl, urlencode
        query = dict(parse_qsl(url.query))
        query["mode"] = "workspace"
        page.goto(url._replace(query=urlencode(query)).geturl(), wait_until="domcontentloaded")
        field = page.locator("main.jarvis-workspace form textarea")

        def submit(which, seed):
            button = page.locator("main.jarvis-workspace form button.send-button")
            if live and (api("/health").get("state") != "idle" or
                         any(api("/v1/jobs?view=summary&limit=1&status=" + s)
                             for s in ("queued", "running"))):
                raise RuntimeError("another job is active; no benchmark job submitted")
            with page.expect_response(lambda r: r.request.method == "POST" and
                                      r.url == base + "/v1/chat", timeout=30000) as response:
                start = time.monotonic()
                if not seed:
                    row["send_monotonic"] = start
                    row["send_wall"] = time.time()
                button.click()
            post = response.value
            body = post.request.post_data_json
            if not post.ok or body.get("workspace_mode") != which:
                raise RuntimeError("unexpected submission mode or failed job creation")
            job_id = str(UUID(post.json()["id"]))
            row["seed_job_id" if seed else "job_id"] = job_id
            if not seed:
                row["session_id"] = body.get("session_id")
            while True:
                detail = api("/v1/jobs/" + job_id)
                state = detail["status"]
                if live and any(v.get("id") != job_id for s in ("queued", "running")
                                for v in api("/v1/jobs?view=summary&limit=5&status=" + s)):
                    if state not in ("completed", "cancelled", "failed"):
                        api(f"/v1/jobs/{job_id}/cancel", {})
                    raise RuntimeError("competing foreground job; stopping this benchmark")
                if state in ("completed", "failed", "cancelled"):
                    elapsed = time.monotonic() - start
                    break
                if state in ("waiting_approval", "waiting_continuation") or time.monotonic() - start > a.timeout:
                    api(f"/v1/jobs/{job_id}/cancel", {})
                    raise RuntimeError(f"{'seed' if seed else 'target'} blocked or deadline reached")
                page.wait_for_timeout(250)
            if seed and state != "completed":
                raise RuntimeError("source conditioning job failed")
            if live:
                validate_live_fixture(a.fixture, fixture)
            if not seed and fixture == fixture_spec(a.fixture.resolve().parent):
                answer = str((detail.get("result") or {}).get("answer") or "").strip()
                wanted_label = "MICA-7284" if which == "code" else "MAPLE-6417"
                row["fixture_answer_exact"] = answer == wanted_label
                row["fixture_answer_has_label"] = wanted_label in answer
            return state, elapsed

        try:
            field.wait_for(timeout=30000)
            if bootstrap:
                try:
                    page.wait_for_function("window.fixtureEventsConnected === true", timeout=12000)
                finally:
                    row["bridge_calls"] = page.evaluate("Array.from(new Set(window.fixtureBridgeCalls || []))")
            page.locator("button.new-chat").click(timeout=30000)
            if a.initial == "source-job":
                field.fill(fixture[a.source])
                submit(a.source, True)
                page.locator("button.new-chat").click(timeout=30000)
            offset_prepare = len(accepted)
            transition = time.monotonic()
            transition_wall = time.time()
            page.get_by_role("tab", name=a.target.title(), exact=True).click()
            field.fill(fixture[a.target])
            if getattr(a, "proof_image", False) and a.arm in ("B", "C") and a.lead >= 10:
                try:
                    badge = page.locator(".composer-actions .mode-preparation")
                    badge.wait_for(timeout=2200)
                    row["composer_status"] = badge.inner_text()
                    page.locator(".composer-actions").screenshot(path=str(a.out.with_suffix(".composer.png")),
                                                               timeout=2000)
                except BrowserTimeout:
                    row["composer_status"] = None
            page.wait_for_timeout(max(0, (a.lead - (time.monotonic() - transition)) * 1000))
            row["status"], row["complete_s"] = submit(a.target, False)
            row["actual_lead_s"] = row["send_monotonic"] - transition
            page.wait_for_timeout(700)
            receipts = [r for r in accepted[offset_prepare:] if r["mode"] == a.target and
                        r["scope"] == row["session_id"]]
            row["prepare_responses"] = receipts
            signaled = any(x["mode"] == a.target and x["state"] in ("queued", "accepted", "preparing", "ready")
                           for x in receipts)
            row["arm_verified"] = (row["compact"] is (a.arm == "C")) and (
                a.arm == "A" or signaled or a.source == a.target)
            row["visible_s"] = first_visible(ledger(a.data / "first_visible.jsonl", offsets["first_visible"]),
                                             row["job_id"], a.target)
            if getattr(a, "proof_image", False) and row.get("fixture_answer_has_label"):
                # Crop only the exact public fixture label, never the user's other messages.
                label = "MICA-7284" if a.target == "code" else "MAPLE-6417"
                match = page.get_by_text(label, exact=True).last
                if match.is_visible():
                    match.screenshot(path=str(a.out.with_suffix(".label.png")))
            engine_events = list(ledger(a.data / "engine_calls.jsonl", offsets["engine_calls"]))
            engine = [v for v in engine_events if v.get("job_id") == row["job_id"] and not v.get("prime")]
            row["engine_calls"] = [{k: v.get(k) for k in ENGINE_FIELDS} for v in sorted(engine, key=lambda x:x["at"])]
            models = {m["engine_call_id"]: m for m in ledger(a.data / "model_calls.jsonl", offsets["model_calls"])
                      if m.get("engine_call_id")}
            for call in row["engine_calls"]:
                call["purpose"] = models.get(call.get("engine_call_id"), {}).get("purpose")
            tickets = {r["ticket"] for r in receipts if r.get("ticket")}
            events = list(ledger(a.data / "front_primes.jsonl", offsets["front_primes"]))
            primes = [v for v in events if v.get("ticket") in tickets]
            selections = {(r["client_id"], r["sequence"]) for r in receipts}
            candidates = [v for v in events if v.get("reason") == "mode_selected" and
                          v.get("mode") == a.target and v.get("sequence") in {n for _, n in selections} and
                          v.get("at") and datetime.fromisoformat(v["at"]).timestamp()+1 > transition_wall]
            for v in candidates:
                if v.get("client_id") and (v["client_id"], v.get("sequence")) in selections and v not in primes:
                    primes.append(v)
            row["time_window_prime_candidates"] = [{k: v.get(k) for k in (
                "at", "ticket", "state", "front_key", "sequence", "ok", "total_ms")} for v in candidates]
            row["scoped_primes"] = []
            for v in primes:
                selection = next((r for r in receipts if (r.get("ticket") and r["ticket"] == v.get("ticket"))
                                  or (v.get("client_id") and (r["client_id"], r["sequence"]) ==
                                      (v["client_id"], v.get("sequence")))), {})
                receipt = {k: v.get(k) for k in ("at", "ticket", "state", "front_key", "ok")}
                receipt.update(client_id=selection.get("client_id"), sequence=selection.get("sequence"),
                               scope=selection.get("scope"))
                receipt["engine"] = [{k: e.get(k) for k in ("engine_call_id", "slot", "tools_prefix",
                                      "cache_n", "prompt_n", "first_chunk_s", "skip_reason",
                                      "recent_front_key", "retry_after_s", "status")}
                                     for e in engine_events if e.get("prime") and
                                     e.get("mode_ticket") and e["mode_ticket"] == v.get("ticket")]
                row["scoped_primes"].append(receipt)
            def matched(call):
                return any(v.get("ok") and v.get("at") and v.get("front_key") and
                           v["front_key"] in (call.get("front_key"), call.get("tools_prefix")) and
                           datetime.fromisoformat(v["at"]).timestamp() + 1 <= row["send_wall"] for v in primes)
            for call in row["engine_calls"]:
                call["matched_prime_before_send"] = matched(call)
            # Local front_primes timestamps are recorded with one-second precision.
            row["ready_before_send"] = any(r["state"] == "ready" and r["received"] <= row["send_monotonic"]
                                           for r in receipts)
            row["prime_matched_first_call"] = any(matched(v) for v in row["engine_calls"][:1])
        finally:
            if bootstrap and not page.is_closed():
                row["bridge_calls"] = page.evaluate("Array.from(new Set(window.fixtureBridgeCalls || []))")
                row["document_focus_checks"] = page.evaluate("window.fixtureFocusChecks || []")
            page.unroute_all(behavior="ignoreErrors")
            browser.close()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = p.add_subparsers(dest="command", required=True)
    design = commands.add_parser("plan")
    design.add_argument("--blocks", type=int, default=3)
    design.add_argument("--leads", type=int, nargs="+", choices=LEADS, default=LEADS)
    prepare = commands.add_parser("fixture")
    prepare.add_argument("directory", type=Path)
    run = commands.add_parser("trial")
    run.add_argument("--arm", choices=ARMS, required=True)
    run.add_argument("--block", type=int, required=True)
    run.add_argument("--source", choices=MODES, required=True)
    run.add_argument("--target", choices=MODES, required=True)
    run.add_argument("--lead", type=int, choices=LEADS, required=True)
    run.add_argument("--initial", choices=("source-job", "fresh-process"), default="source-job")
    run.add_argument("--data", type=Path, required=True)
    run.add_argument("--ui-url", required=True)
    run.add_argument("--ui-dist", type=Path, help="serve a packaged workspace dist directly to the test tab")
    run.add_argument("--api-port", type=int, required=True)
    run.add_argument("--fixture", type=Path, required=True)
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--channel", default="msedge")
    run.add_argument("--allow-live", action="store_true", help="idle operational PC; fixed read-only eval fixture only")
    run.add_argument("--proof-image", action="store_true", help="capture exact generated fixture answer element only")
    run.add_argument("--timeout", type=float, default=600)
    scoring = commands.add_parser("score")
    scoring.add_argument("rows", nargs="+", type=Path)
    scoring.add_argument("--quality", type=Path, help='JSONL with job_id and independent_pass boolean')
    a = p.parse_args()
    if a.command == "fixture":
        print(make_fixture(a.directory))
    elif a.command == "plan":
        if a.blocks < 1:
            p.error("blocks must be positive")
        for cell in plan(a.blocks, a.leads):
            print(json.dumps(cell))
    elif a.command == "score":
        verdicts = {r["job_id"]: r["independent_pass"] for r in ledger(a.quality)} if a.quality else {}
        print(json.dumps(report([json.loads(f.read_text(encoding="utf8")) for f in a.rows], verdicts), indent=2))
    else:
        if a.timeout <= 0 or a.block < 0:
            p.error("invalid timeout or block")
        row = {k: getattr(a, k) for k in ("source", "target", "lead", "arm", "block", "initial")}
        row["fixture_sha256"] = hashlib.sha256(a.fixture.read_bytes()).hexdigest()
        a.out.parent.mkdir(parents=True, exist_ok=True)
        with a.out.open("x", encoding="utf8") as sink:
            try:
                trial(a, row)
            except Exception as exc:
                row["status"] = "invalid"
                row["error"] = type(exc).__name__ + ": " + str(exc)[:300]
                raise
            finally:
                json.dump(row, sink, indent=2)


if __name__ == "__main__":
    main()

