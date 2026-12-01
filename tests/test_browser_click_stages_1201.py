"""Local, disposable page. Run with -s to print median wall and stage times."""
import statistics
import time

from alture_jarvis.browser import BrowserWorker
from alture_jarvis.config import JarvisConfig
from playwright.sync_api import sync_playwright


def test_heavy_local_click(tmp_path):
    html = tmp_path / "page.html"
    html.write_text('<button type="button" data-jarvis-ref="j1" onclick="document.title=String(++window.n)">go</button>'
                    + '<script>window.n=0</script>' + '<article>result <span>123</span></article>' * 6000,
                    encoding="utf-8")
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "d", output_dir=tmp_path / "o",
                          browser_headless=True, browser_visual_overlay=False)
    worker = BrowserWorker(config)
    def setup():
        driver = sync_playwright().start()
        browser = driver.chromium.launch(headless=True)
        context = browser.new_context(offline=True)
        page = context.new_page()
        page.goto(html.as_uri())
        worker._page, worker._context = page, context
        # The disposable browser replaces the production CDP attachment.
        worker._current_page = lambda: page
        return driver, browser

    from alture_jarvis.events import EventBus
    from alture_jarvis.jobs import JobStore
    from alture_jarvis.models import RiskLevel
    from alture_jarvis.tool_gateway import ToolGateway, ToolSpec
    events = EventBus()
    gateway = ToolGateway(JobStore(tmp_path / "clicks.db"), events)
    gateway.register(ToolSpec("browser_click", "click", RiskLevel.L0,
                              lambda args: worker.execute("browser_click", args)))
    timings = []
    samples = []
    driver, browser = worker._submit(setup)
    try:
        for i in range(6):
            started = time.perf_counter()
            result = gateway.execute("browser_click", {"ref": "j1"}, job_id="job").result
            elapsed = round((time.perf_counter() - started) * 1000)
            assert result["action"] == "clicked" and result["title"] == str(i + 1)
            if i:
                timings.append(elapsed)
                samples.append([e.payload["_stage_ms"] for e in events.get_since(0) if e.event == "browser_stage_times"][-1])
        # Only one pre-click text read. The post-click read must still see a fresh DOM.
        reads = []
        def prepare_text_click():
            page = worker._page
            page.evaluate("""() => {
                document.querySelector('button').onclick = () => document.querySelector('article').textContent = 'changed';
            }""")
            original = worker._read
            def read(page, args):
                reads.append(page.locator("article").first.inner_text())
                return original(page, args)
            worker._read = read
        worker._submit(prepare_text_click)
        verified = worker.execute("browser_click", {"ref": "j1", "expect": {"kind": "text_appears", "value": "changed"}})
        assert verified["verified"] is True
        assert reads.count("result 123") == 1
    finally:
        worker._submit(browser.close)
        worker._submit(driver.stop)
        worker._executor.shutdown(wait=True)
    medians = {name: statistics.median(row.get(name, 0) for row in samples) for name in samples[0]}
    print("click_wall_ms", timings, "median", statistics.median(timings), "stages_ms", medians)
    assert {"guarded_click", "signals_before", "find_element", "new_window"} <= medians.keys()
    assert all(isinstance(value, int) and value >= 0 for row in samples for value in row.values())


def test_failed_click_keeps_timings_out_of_model_evidence(tmp_path):
    from alture_jarvis.agent import BrowserAgent
    from alture_jarvis.events import EventBus
    from alture_jarvis.jobs import JobStore
    from alture_jarvis.models import RiskLevel
    from alture_jarvis.tool_gateway import ToolGateway, ToolSpec

    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "d", output_dir=tmp_path / "o")
    worker = BrowserWorker(config)
    def fail(*args):
        raise RuntimeError("no target")
    worker._execute = fail
    events = EventBus()
    gateway = ToolGateway(JobStore(tmp_path / "jobs.db"), events)
    gateway.register(ToolSpec("browser_click", "click", RiskLevel.L0, lambda args: worker.execute("browser_click", args)))
    try:
        obs = gateway.execute("browser_click", {"ref": "j1"}, job_id="job").to_dict()
    finally:
        worker._executor.shutdown(wait=True)
    assert not obs["ok"]
    report, = [e.payload for e in events.get_since(0) if e.event == "browser_stage_times"]
    assert set(report) == {"tool", "job_id", "_stage_ms"}
    assert "worker_queue" in report["_stage_ms"]
    agent = object.__new__(BrowserAgent)
    agent.events, agent.attention = events, None
    steps, messages = [], []
    agent._record_observation(job_id="job", name="browser_click", arguments={}, step_number=1,
                              label="click", observation=obs, steps=steps, messages=messages,
                              evidence_urls=[], last_action_ids={}, tool_numbers=set(), tool_numbers_body=set())
    assert steps[0]["_stage_ms"] == report["_stage_ms"]
    assert "_stage_ms" not in str(messages)
