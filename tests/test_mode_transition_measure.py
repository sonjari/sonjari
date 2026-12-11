"""Independent score gates for the mode-transition replay."""
import importlib.util
import json
from pathlib import Path

import pytest


def module():
    path = Path(__file__).parents[1] / "scripts" / "measure_mode_transition.py"
    spec = importlib.util.spec_from_file_location("measure_transition_driver", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_plan_rotates_all_arms_and_directions():
    m = module()
    cases = list(m.plan(3, [0, 2, 10, 30]))
    assert len(cases) == 3 * 3 * 3 * 4
    first = [r["arm"] for r in cases if (r["source"], r["target"], r["lead"]) == ("code", "cowork", 0)]
    assert first == list("ABCBCACAB")


def test_visible_join_filters_unrelated_jobs_and_nonvisible_deltas():
    m = module()
    events = [dict(job_id="x", mode="cowork", kind=k, elapsed_ms=v) for k, v in
              [("thinking", 0), ("tool", 700), ("answer", 1900), ("tool", float("nan")),
               ("tool", 1200), ("answer", -1)]]
    events.extend([{**events[1], "mode": "code", "elapsed_ms": 10}, {**events[2], "job_id": "older"}])
    assert m.first_visible(events, "x", "cowork") == {"tool": .7, "answer": 1.9}


def test_percentile_and_promotion_require_comparable_samples():
    m = module()
    assert m.distribution([1, 1, 1, 2, 100]) == {
        "n": 5, "p50": 1, "p95": 100, "max": 100, "over_30s": 1}
    rows = [dict(source="code", target="cowork", arm=arm, lead=0, block=n,
                 fixture_sha256="fixed", initial="source-job", initial_pins=["previous"],
                 status="completed", job_id=f"{arm}{n}", engine_calls=[{}], complete_s=10,
                 arm_verified=True, visible_s={"tool": 4.0 if arm == "A" else 1.0})
            for n in range(30) for arm in "AB"]
    scores = {r["job_id"]: True for r in rows}
    gates = lambda: m.report(rows, scores)[0]["gates"]["B"]
    assert gates() == ["passed_this_cell"]
    rows[1]["visible_s"] = {}
    rows[1]["initial_pins"] = ["other"]
    scores["B0"] = False
    assert set(gates()) == {"completion_or_independent_quality", "initial_cache_not_matched",
                            "missing_client_render_or_completion"}
    with pytest.raises(ValueError, match="same job"):
        m.report([rows[0], rows[0]], scores)


def test_ledger_will_not_consume_partial_final_record(tmp_path):
    m = module()
    p = tmp_path / "calls.jsonl"
    p.write_bytes(b'{"k":2}\n{"k":3')
    assert list(m.ledger(p)) == [{"k": 2}]
    assert list(m.ledger(p, 8)) == []


def test_live_fixture_is_restricted_to_the_two_readonly_tasks(tmp_path, monkeypatch):
    m = module()
    monkeypatch.setattr(m, "LIVE_FIXTURE_ROOT", tmp_path)
    path = m.make_fixture(tmp_path / "suite")
    fixture = json.loads(path.read_text(encoding="utf8"))
    m.validate_live_fixture(path, fixture)
    with pytest.raises(ValueError, match="fixed"):
        m.validate_live_fixture(path, {**fixture, "cowork": "different prompt"})
    (Path(fixture["project_folder"]) / "marker.txt").write_text("unexpected")
    with pytest.raises(ValueError, match="modified"):
        m.validate_live_fixture(path, fixture)

def test_real_browser_submits_and_joins_only_its_job(tmp_path, monkeypatch):
    from contextlib import contextmanager, nullcontext
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    from types import SimpleNamespace
    from uuid import uuid4

    if not Path("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe").exists():
        pytest.skip("headless browser smoke runs on the Windows desktop build")
    browser_api = pytest.importorskip("playwright.sync_api")
    launch = browser_api.BrowserType.launch
    monkeypatch.setattr(browser_api.BrowserType, "launch",
                        lambda self, **kwargs: launch(self, args=[*kwargs.pop("args", []), "--disable-gpu"], **kwargs))
    m = module()
    monkeypatch.setattr(m, "production_online", lambda: False)
    monkeypatch.setattr(m, "pins", lambda: [])
    monkeypatch.setattr(m, "sample_gpu", lambda *a: nullcontext())
    data = tmp_path / "data"
    data.mkdir()
    (data / "control.token").write_text("fixture-token")
    fixture = m.make_fixture(tmp_path / "work")
    jobs = {}

    @contextmanager
    def serve(callback):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_OPTIONS(self):
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "*")
                self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
                self.end_headers()

            def do_GET(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                status, response = callback(self.path, json.loads(body) if body else {})
                self.send_response(status)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Type", "text/html" if isinstance(response, str) else "application/json")
                self.end_headers()
                if isinstance(response, str):
                    self.wfile.write(response.encode())
                else:
                    self.wfile.write(json.dumps(response).encode())

            do_POST = do_GET

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as httpd:
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                yield httpd.server_port
            finally:
                httpd.shutdown()
                t.join()

    def api(path, body):
        if path == "/v1/engine":
            return 200, dict(running=True, window=204800, slots=3, card="RTX 3090",
                             compact_cowork=False, eyes={"reads_pictures": True})
        if path == "/health":
            return 200, {"state": "idle", "build": "test"}
        if path == "/v1/engine/prepare-mode":
            from datetime import datetime
            with (data / "front_primes.jsonl").open("a") as f:
                for client, ticket in [(body["client_id"], "exact"), ("other", "foreign")]:
                    print(json.dumps(dict(client_id=client,sequence=body["sequence"],mode=body["mode"],
                          reason="mode_selected",ticket=ticket,state="ready",ok=True,
                          front_key="surface",at=datetime.now().astimezone().isoformat())), file=f)
            with (data / "engine_calls.jsonl").open("a") as f:
                print(json.dumps(dict(prime=True, mode_ticket="exact",slot=2,engine_call_id="warm")), file=f)
            return 202, {"state": "ready"}
        if path == "/v1/chat":
            assert body["measurement"] and not body["open_results"]
            job = str(uuid4())
            mode = body["workspace_mode"]
            jobs[job] = mode
            with (data / "engine_calls.jsonl").open("a") as f:
                print(json.dumps(dict(job_id=job, at="2026-12-05T00:00:00Z", slot=1)), file=f)
            return 200, {"id": job}
        if path == "/v1/engine/first-visible":
            with (data / "first_visible.jsonl").open("a") as f:
                print(json.dumps(body), file=f)
            return 200, {"recorded": True}
        if path.startswith("/v1/jobs/"):
            mode = jobs[path.split("/")[-1]]
            return 200, dict(status="completed", result={"answer": "MICA-7284" if mode == "code" else "MAPLE-6417"})
        return 404, {}

    with serve(api) as port:
        html = """<main class="jarvis-workspace"><form><textarea></textarea>
        <button class="send-button">send</button></form><button class="new-chat">new</button>
        <button role="tab" aria-label="Cowork" onclick="selectMode('cowork')">Cowork</button></main>
        <script>let mode=localStorage.getItem('jarvis.workspace.mode'), session='room';
        const post=(path,obj)=>fetch('http://127.0.0.1:PORT'+path,{method:'POST',
          headers:{'Content-Type':'application/json'},body:JSON.stringify(obj)}).then(r=>r.json());
        function selectMode(v){mode=v;post('/v1/engine/prepare-mode',{mode:v,scope:session,sequence:1,client_id:'tab'});}
        document.querySelector('form').onsubmit=async e=>{e.preventDefault();
          let job=await post('/v1/chat',{workspace_mode:mode,session_id:session,
            code_workspace:localStorage.getItem(mode==='code'?'jarvis.code.workspace':'jarvis.cowork.folder'),
            prompt:document.querySelector('textarea').value});
          await post('/v1/engine/first-visible',{mode,job_id:job.id,kind:'answer',elapsed_ms:276});};
        </script>""".replace("PORT", str(port))
        with serve(lambda *args: (200, html)) as web:
            args = SimpleNamespace(ui_url=f"http://127.0.0.1:{web}", api_port=port, data=data,
                                   fixture=fixture, initial="source-job", arm="B", allow_live=False,
                                   source="code", target="cowork", lead=0, channel="msedge", timeout=10,
                                   out=tmp_path / "trial.json")
            row = {"source": "code", "target": "cowork", "arm": "B"}
            m.trial(args, row)
    assert list(jobs.values()) == ["code", "cowork"]
    assert row["visible_s"] == {"answer": .276} and row["fixture_answer_exact"]
    assert row["arm_verified"] and len(row["engine_calls"]) == 1
    assert [p["ticket"] for p in row["scoped_primes"]] == ["exact"]
    assert row["scoped_primes"][0]["engine"][0]["slot"] == 2


