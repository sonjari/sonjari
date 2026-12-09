"""맥의 좁은 도구 목록과 재기용 슬롯의 경계."""
from types import SimpleNamespace

import pytest

from alture_jarvis import mac_front


def names(rows):
    return [row["function"]["name"] for row in rows]


def schemas(*items):
    return [{"type": "function", "function": {"name": name, "description": name, "parameters": {}}}
            for name in items]


def test_web_document_and_other_high_miss_groups_keep_the_full_surface():
    rows = schemas("browser_search", "local_write_document", "local_run_project_command", "inhouse_lookup",
                   "gen_3d", "google_drive_read")
    for prompt in ("웹에서 찾아 워드 문서로 저장해 줘.", "웹 자료를 검색해 줘.",
                   "이 파일을 요약해 줘.", "코드 저장소를 빌드해 줘.", "웹에서 검색해 코드로 작성해 줘."):
        assert mac_front.surface(rows, mac_front.kind_for(prompt)) is rows


def test_lower_miss_code_combinations_keep_explicit_tools_and_can_expand():
    rows = schemas("browser_search", "local_write_document", "local_run_project_command", "inhouse_lookup",
                   "gen_3d", "google_drive_read")
    kind = mac_front.kind_for("웹에서 API를 조사하고 코드와 워드 문서에 반영해 줘.")
    first = mac_front.surface(rows, kind, {"google_drive_read"})
    assert names(first) == ["browser_search", "local_write_document", "local_run_project_command",
                            "google_drive_read", mac_front.MORE]
    assert mac_front.surface(rows, kind, expanded=True) is rows


@pytest.mark.parametrize(("prompt", "expected"), [
    ("사람인에서 서울 마케팅 공고 3개 찾아 엑셀로 정리해줘", ("browser", "files")),
    ("네이버 뉴스 오늘 AI 기사 요약해서 보고서로", ("browser", "files")),
    ("알라딘 베스트셀러 10권 워드로", ("browser", "files")),
    ("쿠팡에서 무선 이어폰 가격 비교해서 표로 만들어", ("browser", "files")),
    ("내 문서의 계약서 두 개 비교해 요약 문서로", ("files",)),
    ("엑셀 표로 정리해 줘", ("browser", "files")),
    ("채용 공고 비교 표", ("browser", "files")),
    ("이 파일에 나온 가격을 표로 정리해 줘", ("browser", "files")),
    ("~/Documents/계약서.pdf를 요약해 줘", ("files",)),
])
def test_work_needs_local_evidence_before_hiding_browser_tools(prompt, expected):
    assert mac_front.kind_for(prompt) == expected


def test_attachment_is_local_until_the_request_needs_web():
    assert mac_front.kind_for("이 내용을 요약해 줘.", attached=True) == ("files",)
    assert mac_front.kind_for("첨부한 목록에서 최신 정보를 찾아 줘.", attached=True) == ("browser", "files")


def test_chat_has_no_tools_and_ambiguous_work_keeps_the_full_surface():
    rows = schemas("browser_search", "local_write_document")
    assert mac_front.surface(rows, mac_front.kind_for("안녕하세요!")) == []
    assert mac_front.surface(rows, mac_front.kind_for("저번 거 이어서 해줘")) == rows
    assert mac_front.kind_for("안녕하세요!", attached=True) != ("chat",)


def test_local_guard_keeps_remote_and_other_models_unchanged(monkeypatch):
    monkeypatch.setattr(mac_front, "small_apple_silicon", lambda: True)
    cfg = SimpleNamespace(ollama_base_url="http://127.0.0.1:11434",
                          model_for=lambda _: "hf.co/ornith-ai/Ornith-1.5-9B-GGUF:Q4_K_M")
    assert mac_front.enabled(cfg)
    cfg.ollama_base_url = "http://home-pc:11434"
    assert not mac_front.enabled(cfg)
    cfg.ollama_base_url = "http://127.0.0.1:11434"
    cfg.model_for = lambda _: "qwen4:35b"
    assert not mac_front.enabled(cfg)


def test_local_file_with_code_keeps_preview_tools_without_web_research():
    rows = schemas("local_run_project_command", "browser_open", "browser_snapshot", "browser_search")
    kind = mac_front.kind_for("내 폴더에서 코드 저장소의 테스트를 실행해 줘.")
    assert names(mac_front.surface(rows, kind)) == [
        "local_run_project_command", "browser_open", "browser_snapshot", mac_front.MORE,
    ]
    assert names(mac_front.surface(rows, mac_front.kind_for("웹으로 찾아 코드에 반영해 줘."))) == names(rows)


def test_sleep_gap_uses_wall_clock_and_ignores_clock_rewind():
    assert mac_front.wake_gap(100, 160)
    assert not mac_front.wake_gap(100, 103)
    assert not mac_front.wake_gap(100, 90)


def test_experiment_is_off_without_flag(monkeypatch):
    from alture_jarvis import mac_slot_experiment as exp

    monkeypatch.delenv("JARVIS_MAC_SLOT_EXPERIMENT", raising=False)
    assert not exp.enabled()
    args = exp.server_argv("llama-server", "model.gguf", 18099, "slots")
    assert args[args.index("--host") + 1] == "127.0.0.1"
    assert args[args.index("--slot-save-path") + 1] == "slots"
    assert "--n-cpu-moe" not in args


def test_bridge_can_use_ornith_without_changing_the_default_alias():
    from alture_jarvis.engine_bridge import MODEL, engine_request

    body = {"messages": [{"role": "user", "content": "hello"}]}
    assert engine_request(body)["model"] == MODEL
    assert engine_request(body, model="ornith")["model"] == "ornith"


def test_mac_cold_prime_respects_other_resident_model_and_foreground(tmp_path, monkeypatch):
    from test_front_prime_1010 import Server

    from alture_jarvis import ollama, pack_ram
    from alture_jarvis.config import JarvisConfig

    monkeypatch.setattr(mac_front, "small_apple_silicon", lambda: True)
    monkeypatch.setattr(pack_ram, "heavy_busy", lambda: False)
    fake = Server()
    monkeypatch.setattr(ollama.httpx, "Client", fake.client)
    cfg = JarvisConfig(data_dir=tmp_path, ollama_base_url="http://127.0.0.1:11434", front_prime_enabled=True)
    model = "sonjari-text-qwen3.5-9b-q3"
    cfg.model_roles = {"chat": model}
    client = ollama.OllamaClient(cfg)
    request = {"model": model, "messages": [{"role": "system", "content": "지시"},
               {"role": "user", "content": "웹 검색"}],
               "tools": [*schemas("browser_search"), mac_front.MORE_SCHEMA], "options": {"num_ctx": 65536}}
    client._front_seen(request)
    client = ollama.OllamaClient(cfg)
    client.schedule_mac_front()
    assert client.prime_front()["skipped"] == "not_resident"
    assert not fake.posts
    fake.resident.clear()
    client.schedule_mac_front()
    resident = client._front_resident_or_none

    def foreground(*args, **kwargs):
        client._front_seen(request)
        return resident(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(client, "_front_resident_or_none", foreground)
        assert client.prime_front()["skipped"] == "foreground"
    assert not fake.posts
    client = ollama.OllamaClient(cfg)
    client.schedule_mac_front()
    assert client.prime_front()["ok"] and fake.posts[-1]["model"] == model
    assert client.prime_front()["skipped"] == "all_warm"


def test_refresh_preserves_narrow_and_full_prefix_order(tmp_path, monkeypatch):
    from alture_jarvis.config import JarvisConfig
    from alture_jarvis.ollama import OllamaClient

    monkeypatch.setattr(mac_front, "small_apple_silicon", lambda: True)
    config = JarvisConfig(data_dir=tmp_path, ollama_base_url="http://127.0.0.1:11434")
    model = "qwen3.5:9b"
    config.model_roles = {"chat": model}
    client = OllamaClient(config)
    tools = schemas(*(f"browser_{i}" for i in range(23)), "local_run_project_command")
    common = {"model": model, "messages": [{"role": "system", "content": "고정 지침"}],
              "options": {"num_ctx": 65536}}
    client._front_seen({**common, "tools": tools})
    narrow = mac_front._candidate_surface(tools, ("browser",))
    client._front_seen({**common, "tools": narrow})
    assert client.refresh_front(tools, "고정 지침") == "same"
    assert [front["tools"] for front in client._fronts_or_load()] == [narrow, tools]


def test_queued_work_releases_prime_before_any_model_call(tmp_path, monkeypatch):
    from alture_jarvis.config import JarvisConfig
    from alture_jarvis.events import EventBus
    from alture_jarvis.jobs import JobStore
    from alture_jarvis.ollama import OllamaClient
    from alture_jarvis.runtime import JarvisRuntime

    config = JarvisConfig(data_dir=tmp_path, output_dir=tmp_path / "out",
                          ollama_base_url="http://127.0.0.1:11434")
    config.model_roles = {"chat": "sonjari-text-qwen3.5-9b-q3"}
    monkeypatch.setattr(mac_front, "small_apple_silicon", lambda: True)
    runtime = object.__new__(JarvisRuntime)
    runtime.config, runtime.store, runtime.events = config, JobStore(tmp_path / "jobs.db"), EventBus()
    runtime.ollama = OllamaClient(config)
    closed = []
    runtime.ollama._prime_client = SimpleNamespace(close=lambda: closed.append(True))
    runtime.enqueue("chat", "질문", {"prompt": "안녕하세요"})
    assert closed == [True]
    assert runtime.ollama._last_send_at > 0


def test_agent_only_opens_the_full_surface_after_one_standalone_call(tmp_path, monkeypatch):
    from alture_jarvis.agent import BrowserAgent
    from alture_jarvis.config import JarvisConfig
    from alture_jarvis.events import EventBus
    from alture_jarvis.jobs import JobStore
    from alture_jarvis.models import ToolResult

    def call(name):
        return {"function": {"name": name, "arguments": {}}}

    class Model:
        def __init__(self):
            self.sent = []

        def chat_messages(self, messages, **kwargs):
            self.sent.append(kwargs.get("tools") or [])
            batches = [[call(mac_front.MORE), call("self_check")], [call(mac_front.MORE)],
                       [call("self_check")]]
            index = len(self.sent) - 1
            if index < len(batches):
                return {"role": "assistant", "content": "", "tool_calls": batches[index]}
            return {"role": "assistant", "content": "일을 끝냈습니다."}

    ran = []

    def execute(name, arguments, **kwargs):
        ran.append(name)
        return ToolResult(True, name, result={"text": "확인", "action": name})

    cfg = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path, output_dir=tmp_path / "out",
                       browser_enabled=True, ollama_base_url="http://127.0.0.1:11434", agent_stream_enabled=False)
    cfg.model_roles = {"chat": "sonjari-text-qwen3.5-9b-q3"}
    monkeypatch.setattr(mac_front, "small_apple_silicon", lambda: True)
    tools = schemas("browser_open", "self_check")
    catalog = SimpleNamespace(names=set(names(tools)), ollama_tools=tools, pack_bridge=lambda *a, **k: None)
    store = JobStore(tmp_path / "jobs.db")
    job = store.create_job("chat", "웹 자료 보기", {})
    store.claim_next()
    model = Model()
    agent = BrowserAgent(cfg, model, SimpleNamespace(execute=execute),
                         SimpleNamespace(status=lambda: {"started": True}), catalog, store, EventBus())
    agent.run("웹 자료와 코드를 살펴보고 엑셀로 정리해 줘.", job_id=job["id"], origin="chat")
    assert model.sent[0] == model.sent[1]
    assert mac_front.MORE in names(model.sent[1])
    assert "self_check" in names(model.sent[2]) and mac_front.MORE not in names(model.sent[2])
    assert ran == ["self_check"]


def test_web_to_document_benchmark_separates_model_expansion_and_forced_cost(monkeypatch, capsys):
    import importlib.util
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts" / "mac_measure.py"
    spec = importlib.util.spec_from_file_location("mac_measure_fix1", path)
    measure = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(measure)
    tools = schemas("browser_search", "local_write_document", "self_check")
    monkeypatch.setattr(measure, "load_fixture", lambda: ("시스템", tools))
    requested = []

    def chat(url, body):
        requested.append(names(body["tools"]))
        return {"첫_글자_초": None, "첫_조각_초": 1.0, "펼침_호출": mac_front.MORE in requested[-1]}

    monkeypatch.setattr(measure, "chat", chat)
    measure.compare(SimpleNamespace(kinds=["web_to_document"], n=1, ollama="unused", ollama_model="test"))
    by_phase = {row["판"]: row for line in capsys.readouterr().out.splitlines()
                if "판" in (row := json.loads(line))}
    assert by_phase["전_처음"]["모델_펼침_호출_수"] == 1
    assert by_phase["전_강제_펼침"]["모델_펼침_호출_수"] is None
    assert by_phase["후_처음"]["모델_펼침_호출_수"] == 0
    assert "후_강제_펼침" not in by_phase
    assert "browser_search" not in requested[0] and "browser_search" in requested[-1]
