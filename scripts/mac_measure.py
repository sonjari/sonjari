"""합성 요청으로 맥 앞부분과 디스크 슬롯을 잰다. 모델 받기와 앱 설정 변경은 하지 않는다."""
from __future__ import annotations

import argparse
import copy
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from alture_jarvis import mac_front
from alture_jarvis.mac_slot_experiment import BUILD, BUILD_COMMIT, ENGINE_SHA, ENGINE_URL, MODELS, WINDOW, server
from alture_jarvis.mac_slot_experiment import verified_assets

SAMPLES = {
    "chat": "안녕하세요!",
    "browser": "웹에서 오늘 천문학 소식 하나를 검색해 알려 줘.",
    "files": "내 폴더에 있는 주간 일지 두 개를 읽어 워드 문서로 정리해 줘.",
    "code": "터미널에서 코드 저장소 테스트를 실행하는 방법을 알려 줘.",
    "mixed": "웹에서 천문학 소식을 찾아 워드 문서로 정리해 줘.",
    "web_to_document": "사람인에서 서울 마케팅 공고 3개 찾아 엑셀로 정리해줘",
}


def dump(value):
    return json.dumps(value, ensure_ascii=False)


def fixture(data):
    from alture_jarvis.agent import AGENT_SYSTEM_PROMPT
    from alture_jarvis.config import JarvisConfig
    from alture_jarvis.runtime import JarvisRuntime
    from alture_jarvis.tool_gateway import tool_runs_here
    from alture_jarvis.tool_roster import _platform_scoped_tool_definitions, _stable_tool_order

    runtime = JarvisRuntime(JarvisConfig(runtime_root=data, data_dir=data, output_dir=data / "out",
                                        control_token="mac-measure-fixture"))
    tools = [tool for collection in runtime.agent.tools.collections
             for tool in getattr(collection, "active_ollama_tools", collection.ollama_tools)
             if tool_runs_here(tool["function"]["name"], "darwin")]
    return AGENT_SYSTEM_PROMPT, _platform_scoped_tool_definitions(_stable_tool_order(tools), "")


def load_fixture():
    # Windows에서는 SQLite 연결을 연 프로세스가 종료된 뒤에만 임시 폴더를 치운다.
    with tempfile.TemporaryDirectory(prefix="sonjari-mac-measure-") as tmp:
        environment = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        result = subprocess.run([sys.executable, __file__, "_fixture", tmp], check=True,
                                capture_output=True, encoding="utf8", env=environment)
        return json.loads(result.stdout.splitlines()[-1])


def tool_rows(system, full):
    from alture_jarvis.transcript_policy import _TOOL_SCHEMA_CHARS_PER_TOKEN

    prefix_bytes = len(system.encode("utf8"))
    for kind, prompt in SAMPLES.items():
        compact = mac_front.surface(full, mac_front.kind_for(prompt))
        old, new = (dump(tools) for tools in (full, compact))
        print(dump({"종류": kind, "도구_전": len(full), "도구_후": len(compact),
                    "도구_바이트_전": len(old.encode("utf8")), "도구_바이트_후": len(new.encode("utf8")),
                    "도구_토큰_추정_감소": round((len(old) - len(new)) / _TOOL_SCHEMA_CHARS_PER_TOKEN),
                    "기본_지침_바이트": prefix_bytes}))


def local_url(url):
    parsed = urlsplit(url)
    if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in {"", "/"}):
        raise ValueError("측정 주소는 로컬 HTTP 원점만 허용합니다")
    return url.rstrip("/")


def body_for(model, system, tools, prompt, *, salt=""):
    tools = copy.deepcopy(tools)
    if salt:
        system = f"측정 표본 {salt}\n" + system
        if tools:
            # 템플릿이 시스템보다 도구를 앞에 둘 수도 있다.
            tool = tools[0]["function"]
            tool["description"] = f"측정 표본 {salt}. " + tool.get("description", "")
    return {"model": model, "messages": [{"role": "system", "content": system},
                                        {"role": "user", "content": prompt}],
            "tools": tools, "stream": True, "think": False, "keep_alive": "10m",
            "options": {"num_ctx": WINDOW, "num_predict": 24, "temperature": 0}}


def chat(url, body, *, probe_id=None):
    # 12-06 맥 실측: Ollama 가 도구 호출을 못 읽고 500 을 한 번 내자 측정 전체가 멈췄다 → 오류도 표본으로 남기고 계속.
    try:
        return _chat(url, body, probe_id=probe_id)
    except Exception as error:  # noqa: BLE001 — 측정 도구는 한 판 오류로 나머지를 잃지 않는다
        detail = ""
        if hasattr(error, "read"):  # HTTPError 본문에 Ollama 의 진짜 오류 문구가 있다(12-06: 없으면 「500」만 남음)
            try:
                detail = " | " + error.read().decode("utf8", "replace")[:500]
            except Exception:  # noqa: BLE001
                pass
        return {"첫_조각_초": None, "첫_글자_초": None, "보고한_입력_토큰": None, "호출한_도구": [],
                "펼침_호출": False, "읽기_초": None, "모델_적재_초": None, "오류": f"{type(error).__name__}: {error}{detail}"}


def _chat(url, body, *, probe_id=None):
    headers = {"Content-Type": "application/json"}
    if probe_id:
        headers["X-Sonjari-Measure-Id"] = probe_id
    request = Request(f"{local_url(url)}/api/chat", dump(body).encode("utf8"), headers)
    began = time.perf_counter()
    first, text, done = None, None, None
    called = set()
    with urlopen(request, timeout=300) as response:
        for line in response:
            event = json.loads(line)
            if event.get("error"):
                raise RuntimeError(str(event["error"]))
            message = event.get("message") or {}
            for call in message.get("tool_calls") or []:
                name = (call.get("function") or {}).get("name")
                if name:
                    called.add(name)
            if first is None and any(message.get(key) for key in ("content", "thinking", "tool_calls")):
                first = time.perf_counter() - began
            if text is None and message.get("content"):
                text = time.perf_counter() - began
            if event.get("done"):
                done = event
    if done is None:
        raise RuntimeError("모델이 완료 조각을 보내지 않았습니다")
    return {"첫_조각_초": first, "첫_글자_초": text, "보고한_입력_토큰": done.get("prompt_eval_count"),
            "호출한_도구": sorted(called), "펼침_호출": mac_front.MORE in called,
            "읽기_초": (done["prompt_eval_duration"] / 1e9 if "prompt_eval_duration" in done else None),
            "모델_적재_초": (done["load_duration"] / 1e9 if "load_duration" in done else None)}


def compare(args):
    system, full = load_fixture()
    tool_rows(system, full)
    for kind in args.kinds or SAMPLES:
        prompt = SAMPLES[kind]
        compact = mac_front.surface(full, mac_front.kind_for(prompt))
        # 웹→문서만 실제 회귀를 재현한다. 옛 규칙은 이 요청에서 파일 목록만 보냈다.
        baseline = mac_front._candidate_surface(full, ("files",)) if kind == "web_to_document" else full
        samples = {phase: [] for phase in ("전_처음", "전_반복", "전_강제_펼침", "후_처음", "후_반복", "후_강제_펼침")}
        for index in range(args.n):
            pairs = [("전", baseline), ("후", compact)]
            if index % 2:
                pairs.reverse()
            for label, tools in pairs:
                salt = uuid.uuid4().hex
                body = body_for(args.ollama_model, system, tools, prompt, salt=salt)
                if kind == "web_to_document":
                    body["options"]["num_predict"] = 256
                samples[label + "_처음"].append(chat(args.ollama, body))
                body["messages"][-1]["content"] = prompt + " 가능한 한 짧게 답해 줘."
                samples[label + "_반복"].append(chat(args.ollama, body))
                if mac_front.MORE in mac_front.tool_names(tools):
                    body = body_for(args.ollama_model, system, full, prompt, salt=salt)
                    if kind == "web_to_document":
                        body["options"]["num_predict"] = 256
                    body["messages"].extend([
                        {"role": "assistant", "content": "", "tool_calls": [
                            {"function": {"name": mac_front.MORE, "arguments": {}}}]},
                        {"role": "tool", "tool_name": mac_front.MORE,
                         "content": "이 판에서 사용 가능한 전체 도구 목록을 열었습니다."},
                    ])
                    samples[label + "_강제_펼침"].append(chat(args.ollama, body))
        for label, rounds in samples.items():
            if rounds:
                visible = [row["첫_글자_초"] for row in rounds if row["첫_글자_초"] is not None]
                first = [row["첫_조각_초"] for row in rounds if row["첫_조각_초"] is not None]
                forced = label.endswith("_강제_펼침")
                tools = full if forced else (baseline if label.startswith("전") else compact)
                print(dump({"종류": kind, "판": label, "표본": rounds, "도구_수": len(tools),
                            "모델_펼침_호출_수": None if forced else sum(row["펼침_호출"] for row in rounds),
                            "첫_조각_중앙_초": statistics.median(first) if first else None,
                            "첫_글자_중앙_초": statistics.median(visible) if visible else None}), flush=True)


def os_memory():
    if sys.platform != "darwin":
        return None
    return {key: subprocess.check_output(command, encoding="utf8").strip() for key, command in (
        ("스왑", ["sysctl", "-n", "vm.swapusage"]), ("메모리_페이지", ["vm_stat"]),
    )}


def receipt(data, probe_id):
    rows = [json.loads(line) for line in (data / "engine_calls.jsonl").read_text(encoding="utf8").splitlines()]
    return next((row for row in reversed(rows) if row.get("probe_id") == probe_id), {})


def disk(args):
    system, full = load_fixture()
    prompt = SAMPLES[args.kind]
    tools = mac_front.surface(full, mac_front.kind_for(prompt))
    alias = MODELS[args.asset][2]
    body = body_for(alias, system, tools, prompt)
    before = os_memory()
    misses = 0
    with verified_assets(args.archive, args.model_file, args.asset) as assets:
        root = args.state_dir.absolute()
        if args.phase == "both":
            root /= uuid.uuid4().hex
        for index in range(args.n):
            data = root / f"{args.kind}-{index + 1}"
            for phase in (("seed", "restore") if args.phase == "both" else (args.phase,)):
                if phase == "seed" and data.exists():
                    raise ValueError("새 슬롯 표본은 비어 있는 경로에만 만들 수 있습니다")
                if phase == "restore":
                    if not list((data / "engine_slots").glob("*.bin")):
                        raise ValueError("먼저 같은 표본 경로에 seed를 실행하세요")
                    body["messages"][-1]["content"] = prompt + " 앞서와 다른 마지막 문장입니다."
                else:
                    body["messages"][-1]["content"] = prompt
                started, probe = time.perf_counter(), uuid.uuid4().hex
                with server(assets, data) as (url, _bridge):
                    startup = time.perf_counter() - started
                    timing = chat(url, body, probe_id=probe)
                    memory = os_memory()
                row = receipt(data, probe)
                size = sum(file.stat().st_size for file in (data / "engine_slots").glob("*.bin"))
                hit = bool(row.get("restored") and row.get("cache_n")) if phase == "restore" else None
                misses += int(not size or (phase == "restore" and not hit))
                print(dump({"표본": index + 1, "판": phase, "기동_초": startup, "저장_바이트": size,
                            "복원_재사용_확인": hit, "측정": timing, "영수증": row,
                            "실행_전_메모리": before, "실행_중_메모리": memory}), flush=True)
    return min(1, misses)


def mlx(args):
    url = local_url(args.ollama)
    with urlopen(url + "/api/version", timeout=10) as response:
        version = json.load(response).get("version")
    payload = dump({"model": args.ollama_model}).encode("utf8")
    with urlopen(Request(url + "/api/show", payload, {"Content-Type": "application/json"}), timeout=15) as response:
        details = json.load(response).get("details") or {}
    prompt = "오늘 할 일은 무엇인가요?" if args.phase == "seed" else "할 일을 한 문장으로 다시 알려 주세요."
    body = body_for(args.ollama_model, "업무 요청에 한 문장으로 답하세요.\n" * 512, [],
                    prompt, salt=f"mlx-{args.replicate}")
    before = os_memory()
    sample = chat(url, body)
    files = [path for path in args.cache_dir.rglob("*") if path.is_file() and not path.is_symlink()]
    print(dump({"판": args.phase, "회차": args.replicate, "Ollama": version, "보고한_형식": details.get("format"),
                "표본": sample, "관측_파일": len(files),
                "관측_바이트": sum(path.stat().st_size for path in files),
                "실행_전_메모리": before, "실행_후_메모리": os_memory()}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="cmd", required=True)
    commands.add_parser("catalog", help="GPU 없이 도구 개수와 UTF-8 크기 비교")
    commands.add_parser("sources", help="Metal 실험 고정 파일 출처와 SHA-256 출력")
    hidden = commands.add_parser("_fixture")
    hidden.add_argument("data", type=Path)
    cmp = commands.add_parser("compare", help="Ollama 합성 작업 앞부분 비교")
    cmp.add_argument("--kinds", nargs="+", choices=SAMPLES)
    m = commands.add_parser("mlx", help="이미 실행 중인 실험용 MLX Ollama의 캐시 관측")
    for command in (cmp, m):
        command.add_argument("--ollama", default="http://127.0.0.1:11434")
        command.add_argument("--ollama-model", required=True)
    m.add_argument("--phase", choices=("seed", "restore"), required=True)
    m.add_argument("--cache-dir", type=Path, required=True)
    m.add_argument("--replicate", type=int, choices=(1, 2, 3), required=True)
    d = commands.add_parser("disk", help="Metal 슬롯의 저장·복원 및 메모리 비교")
    for command in (cmp, d):
        command.add_argument("--n", type=int, default=3)
    s = commands.add_parser("serve", help="명시적으로 켠 로컬 Metal 다리")
    for command in (d, s):
        command.add_argument("--archive", type=Path, required=True)
        command.add_argument("--model-file", type=Path, required=True)
        command.add_argument("--state-dir", type=Path, required=True)
        command.add_argument("--asset", choices=MODELS, default="ornith")
    d.add_argument("--kind", choices=SAMPLES, default="files")
    d.add_argument("--phase", choices=("both", "seed", "restore"), default="both")
    s.add_argument("--bridge-port", type=int, default=11438)
    args = parser.parse_args()
    if getattr(args, "n", 3) < 1:
        parser.error("표본 수는 1 이상이어야 합니다")
    if args.cmd == "_fixture":
        print(dump(fixture(args.data)))
    elif args.cmd == "catalog":
        tool_rows(*load_fixture())
    elif args.cmd == "compare":
        compare(args)
    elif args.cmd == "sources":
        print(dump({"llama.cpp": [BUILD, BUILD_COMMIT, ENGINE_URL, ENGINE_SHA], "모델": MODELS}))
    elif args.cmd == "mlx":
        mlx(args)
    elif args.cmd == "disk":
        return disk(args)
    elif args.cmd == "serve":
        with verified_assets(args.archive, args.model_file, args.asset) as assets:
            with server(assets, args.state_dir, bridge_port=args.bridge_port) as (url, _):
                print(f"JARVIS_OLLAMA_BASE_URL={url}\nJARVIS_OLLAMA_CHAT_MODEL={assets[-1]}", flush=True)
                try:
                    while True:
                        time.sleep(1)
                except KeyboardInterrupt:
                    pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
