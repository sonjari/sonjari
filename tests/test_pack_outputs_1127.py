"""팩이 만든 파일을 산출물로 센다 · 자기가 만든 그림은 쓸 차례에도 본다 · 이미 입체로 그린 그림은 그대로 굽는다 (2026-11-27).

실물(PC 운영 · MCP 로 맡긴 판 04:14~04:20):
- 판 bd51df44 · 5b2a36e2: gen_image 로 PNG 2장을 실제로 만들었는데 대조표가 「❌ 실제 산출물 파일 만들기 — 열 수 있는 산출물 없음」 ·
  partial. 「파일 만들 차례」가 걸려 자기가 만든 그림 보기(local_view_image)가 `not_this_stage` 로 막혔고, 모델은 PNG 를 문서 도구로
  쓰려다 `format_not_writable:png` 를 다섯 번 되풀이했다(5b2a36e2 는 취소). 답 끝에는 「⚠ 정면 목록만 보고 쓴 것입니다」 — 요청의
  「정면에서 살짝 비스듬히」를 출처 이름으로 잡았다. 참고 그림 이름(.png)이 만들 형식을 잠근 것도 같은 판에서 나왔다(.jpg 면 깨짐).
- gen_3d(intent=figure)가 이미 명암 있는 피규어 렌더(명암 폭 88.4)를 출처(purpose=plain)만 보고 `redraw_for_3d` 로 거절했다.

양방향:
- 해야 할 것: 팩 도구가 돌려준 파일을 장부 · 계획이 센다 · 참고 그림 이름이 다른 그림 형식을 잡아도 팩 그림은 센다 · 「정면에서」는 출처가 아니다 ·
  이 판이 만든 그림 보기는 쓸 차례에도 받는다 · 명암 있는 그림 + figure 는 굽는다.
- 하면 안 되는 것: 끝나지 않은 3D 판의 파일을 셈 · 실행 기록(log)을 산출물로 셈 · 팩 아닌 손의 그림 · 문서 요구를 그림으로 채움 ·
  진짜 출처(쿠팡에서)를 버림 · 남의 그림 · 섞인 목록 보기를 받음 · 평면 스티커를 굽게 둠 · 못 읽는 그림을 통과시킴.

명암 폭 표본(눈 판정 라벨 · n=43)을 다시 재려면: PC `Documents/Sonjari/gen3d/g3_*/input.png`(같은 그림 빼고 32장) ·
`Documents/Sonjari/genimage/img_*/*.png`(10장) · 맥 그림 판 img_20261126_230351_41628(고양이 스티커)에 `check.shade_range` 를 부른다.
그림은 사용자 파일이라 저장소에 넣지 않았다 — 여기서는 같은 성질의 그림을 코드로 그려 양쪽을 본다.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from test_gen3d_handoff_1126 import _drawn, _tools
from test_gen3d_1114 import _wait

from alture_jarvis import plan
from alture_jarvis.agent import BrowserAgent, _step_evidence
from alture_jarvis.answer_gate import named_sources
from alture_jarvis.config import JarvisConfig
from alture_jarvis.events import EventBus
from alture_jarvis.gen3d.check import SHADE_SOLID, shade_range
from alture_jarvis.jobs import JobStore
from alture_jarvis.models import ToolResult
from alture_jarvis.pack_attach import PACK_MADE_TOOLS, made_files
from alture_jarvis.plan_nudges import _views_own_made_file


# ── 그림 만들기(코드로) ───────────────────────────────────────────────────
def _flat_sticker(path: Path) -> Path:
    """11-26 고양이 같은 스티커 — 흰 바탕 · 흰 테두리 · 진한 외곽선 · 색면(얕은 종이 결 ±3) · 같은 색 계열 줄무늬."""
    from PIL import Image, ImageDraw
    import random

    rng = random.Random(7)
    image = Image.new("RGB", (512, 512), (252, 252, 252))
    draw = ImageDraw.Draw(image)
    draw.ellipse((86, 86, 426, 426), fill=(255, 255, 255))
    draw.ellipse((100, 100, 412, 412), fill=(205, 160, 120), outline=(110, 70, 50), width=6)
    for x in (190, 250, 310):
        draw.rectangle((x, 120, x + 18, 200), fill=(150, 100, 75))
    draw.ellipse((180, 220, 230, 270), fill=(40, 40, 40))
    draw.ellipse((282, 220, 332, 270), fill=(40, 40, 40))
    pixels = image.load()
    for y in range(512):
        for x in range(512):
            r, g, b = pixels[x, y]
            d = rng.randint(-3, 3)
            pixels[x, y] = (max(0, min(255, r + d)), max(0, min(255, g + d)), max(0, min(255, b + d)))
    image.save(path)
    return path


def _shaded_ball(path: Path) -> Path:
    """무광 비닐 공 렌더 같은 그림 — 흰 바탕 · 왼쪽 위에서 빛 · 한 색 안에서 밝은 쪽 → 어두운 쪽이 이어짐."""
    from PIL import Image

    image = Image.new("RGB", (512, 512), (250, 250, 250))
    pixels = image.load()
    cx = cy = 256
    radius = 170
    for y in range(512):
        for x in range(512):
            dx, dy = (x - cx) / radius, (y - cy) / radius
            inside = dx * dx + dy * dy
            if inside > 1:
                continue
            nz = math.sqrt(1 - inside)
            light = max(0.0, (-0.5 * dx - 0.5 * dy + 0.7 * nz))
            shade = 0.35 + 0.65 * light
            pixels[x, y] = (int(150 * shade), int(130 * shade), int(225 * shade))
    image.save(path)
    return path


# ── 1. 팩이 만든 파일 ────────────────────────────────────────────────────
def test_made_files_reads_only_what_the_tool_returned() -> None:
    assert made_files("gen_image", {"ok": True, "image": "C:\\x\\a_s7.png", "seed": 7}) == ["C:\\x\\a_s7.png"]
    assert made_files("gen_image", {"ok": False, "fetching": True, "image": None}) == []
    done_3d = {"ok": True, "state": "done", "receipt": {"files": {
        "glb": "/o/g3/cat.glb", "views": "/o/g3/views.png", "beauty": ["/o/g3/b1.png", "/o/g3/b2.png"], "log": "/o/g3/run.log"}}}
    assert made_files("gen_3d_status", done_3d) == ["/o/g3/cat.glb", "/o/g3/views.png", "/o/g3/b1.png", "/o/g3/b2.png"]
    # 아직 굽는 중이면 영수증에 무엇이 적혀 있어도 산출물이 아니다
    assert made_files("gen_3d_status", {**done_3d, "state": "running"}) == []
    video = {"ok": True, "state": "done", "folder": "/o/video/v1",
             "receipt": {"files": {"clips": ["/o/video/v1/c1.mp4"], "pick_sheet": "pick_sheet.png", "logs": ["/o/l.txt"]}}}
    assert made_files("gen_video_status", video) == ["/o/video/v1/c1.mp4", str(Path("/o/video/v1") / "pick_sheet.png")]
    song = {"ok": True, "state": "done", "songs": [{"seed": 1, "state": "done", "file": "/o/s/1.wav"},
                                                    {"seed": 2, "state": "failed", "error": "x"}]}
    assert made_files("gen_song_status", song) == ["/o/s/1.wav"]
    # 파일을 만드는 팩 도구가 아니면 아무것도
    assert made_files("gen_3d", {"ok": True, "job_id": "g3_x", "image": "/x.png"}) == []
    assert {"gen_image", "gen_3d_status", "gen_video_status", "gen_song_status"} <= PACK_MADE_TOOLS


def test_the_ledger_keeps_the_pack_output_and_plan_counts_it(tmp_path: Path) -> None:
    png = tmp_path / "mascot_seed7_s7.png"
    png.write_bytes(b"\x89PNG made")
    raw = {"ok": True, "gen_id": "img_20261127_041417_7", "image": str(png), "seed": 7, "purpose": "plain",
           "refs": ["E:\\logo.png"]}
    kept = _step_evidence(raw, "gen_image")
    assert kept["output_paths"] == [str(png)]
    # 도구 이름이 없으면 예전 그대로(출력 칸 없음) — 이 칸을 만드는 것은 도구 이름이다
    assert "output_paths" not in _step_evidence(raw)
    steps = [{"tool": "gen_image", "ok": True, "status": "", "evidence": kept}]
    reqs = [plan.Requirement("artifact", "실제 산출물 파일 만들기", ())]
    [(req, ok, saw)] = plan.check(reqs, sources=[], steps=steps)
    assert ok, saw
    # 파일이 실제로 없으면(지어낸 경로) 세지 않는다
    png.unlink()
    [(req, ok, saw)] = plan.check(reqs, sources=[], steps=steps)
    assert not ok


# ── 참고 그림 이름 · 「정면에서」 ────────────────────────────────────────
#: 운영 판 bd51df44 요청 원문 그대로(줄여 쓰면 「언급」으로 서서 다른 판이 된다).
BD51 = '그림 팩(gen_image)으로 우리 마스코트 그림을 2장(씨앗만 다르게) 그려 주세요. 참고 그림(refs)으로 손자리 로고 한 장만 넣으세요: C:\\work\\monorepo\\tools\\alture-jarvis\\ui\\src-tauri\\icons\\Square310x310Logo.png . 그릴 것: 이 로고(한쪽이 트인 보라색 고리와 안쪽의 작은 점)를 그대로 캐릭터로 만든 귀여운 3D 피규어 — 무광 보라 비닐 장난감 공 몸통, 몸통 앞면에 로고의 트인 고리 모양이 파인 홈으로 새겨져 있고(트인 자리는 오른쪽 위), 로고의 점은 고리 안 아래쪽의 작은 동그란 입(「오!」 하고 놀란 입), 크림색 큰 타원 눈 둘, 손가락 없는 통통한 둥근 팔 둘과 짧은 다리 둘, 정면에서 살짝 비스듬히, 흰 바탕, 부드러운 스튜디오 조명. 끝난 상태: 그림 2장이 파일로 있고 각 파일 경로 · 씨앗 · 로고를 참고 그림으로 실제로 넣었는지가 답에 있음. 하지 않을 것: 손가락이나 집는 손 모양, 글자, 실존 캐릭터 닮게 하기.\n\n(돌려받을 항목 — 표 머리 · 소제목 · 「이름: 값」 어디에 쓰든 이 이름을 그대로 붙여 주세요: 파일 경로 · 씨앗 · 참고 그림)'


def test_a_pack_picture_counts_when_a_reference_name_set_another_picture_format(tmp_path: Path) -> None:
    """참고 그림 이름이 만들 형식을 잡는다(운영 판 그대로 · 등급도 그 이름으로 「시킴」). 그림 팩 그림은 그림 형식끼리 센다."""
    reqs = plan.extract(BD51)
    assert [(r.kind, r.target, r.grade) for r in reqs] == [("artifact", (".png",), "firm")]
    png = tmp_path / "m_s7.png"
    png.write_bytes(b"\x89PNG made")
    gen = _gen_step(png)
    jpg_ref = [plan.Requirement("artifact", "실제 산출물 파일 만들기", (".jpg",))]
    assert plan.check(jpg_ref, sources=[], steps=[gen])[0][1]
    # 지킬 것: 그림 팩이 아닌 손이 만든 그림은 예전대로 형식이 맞아야 한다 · 그림이 아닌 형식 요구는 그림으로 못 채운다
    written = {"tool": "local_write_file", "ok": True, "status": "", "evidence": {"output_path": str(png)}}
    assert not plan.check(jpg_ref, sources=[], steps=[written])[0][1]
    docx = [plan.Requirement("artifact", "실제 산출물 파일 만들기", (".docx",))]
    assert not plan.check(docx, sources=[], steps=[gen])[0][1]


def test_a_view_direction_is_not_a_source() -> None:
    assert named_sources(BD51) == []
    assert named_sources("정면에서 본 고양이 그림 그려 줘") == []
    assert named_sources("tools/alture-jarvis/bench 아래에서 스크립트를 모두 찾아") == []
    # 지킬 것
    assert named_sources("쿠팡에서 무선마우스 상위 3개 가격 알려줘") == ["쿠팡"]
    assert named_sources("사람인에서 서울 마케팅 공고 3개 찾아") == ["사람인"]


# ── 2. 자기가 만든 그림 보기 ─────────────────────────────────────────────
def _gen_step(path: Path) -> dict[str, Any]:
    return {"tool": "gen_image", "ok": True, "status": "",
            "evidence": _step_evidence({"ok": True, "image": str(path), "seed": 7}, "gen_image")}


def test_viewing_only_what_this_run_made(tmp_path: Path) -> None:
    mine = tmp_path / "a_s7.png"
    mine.write_bytes(b"\x89PNG")
    other = tmp_path / "someone_else.png"
    other.write_bytes(b"\x89PNG")
    steps = [_gen_step(mine)]
    assert _views_own_made_file("local_view_image", {"paths": [str(mine)], "question": "손가락 있나"}, steps)
    # 대소문자 · 빗금이 달라도 같은 파일
    assert _views_own_made_file("local_view_image", {"paths": [str(mine).upper().replace("\\", "/")]}, steps)
    assert not _views_own_made_file("local_view_image", {"paths": [str(other)]}, steps)
    assert not _views_own_made_file("local_view_image", {"paths": [str(mine), str(other)]}, steps)
    assert not _views_own_made_file("local_view_image", {"paths": []}, steps)
    assert not _views_own_made_file("local_view_image", {"paths": [str(mine)]}, [])
    # 보기 말고 다른 손은 이 문으로 못 지나간다
    assert not _views_own_made_file("local_read_text_file", {"path": str(mine)}, steps)
    assert not _views_own_made_file("browser_open", {"url": str(mine)}, steps)


class _Tools:
    names = {"gen_image", "local_view_image", "local_write_document"}
    ollama_tools = [{"type": "function", "function": {"name": name, "description": name, "parameters": {"type": "object", "properties": {}}}}
                    for name in sorted(names)]


class _Browser:
    def snapshot(self, *_a: Any, **_k: Any) -> dict[str, Any]:
        return {"url": "", "title": "", "elements": []}

    def start(self, *_a: Any, **_k: Any) -> dict[str, Any]:
        return {"started": True}


class _Gateway:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def execute(self, name: str, arguments: dict[str, Any], *, job_id: str = "") -> ToolResult:
        self.calls.append((name, dict(arguments)))
        if name == "gen_image":
            seed = int(arguments.get("seed") or 7)
            image = self.folder / f"mascot_s{seed}.png"
            image.write_bytes(b"\x89PNG made")
            return ToolResult(True, name, result={"ok": True, "gen_id": f"img_{seed}", "image": str(image), "seed": seed,
                                                  "purpose": "plain", "size": 1024})
        if name == "local_view_image":
            return ToolResult(True, name, result={"ok": True, "answer": "보라색 피규어 · 손가락 없음 · 글자 없음"})
        out = self.folder / "설명.docx"
        out.write_bytes(b"PK docx")
        return ToolResult(True, name, result={"action": "local_write_document", "output_path": str(out), "verified": True,
                                              "format": "docx"})


class _Model:
    """판 순서를 그대로 — 이름이 None 이면 도구 없이 한마디(되받기를 부른다), 끝나면 답."""

    def __init__(self, script: list[tuple[str | None, dict[str, Any]]], answer: str) -> None:
        self.script = list(script)
        self.answer = answer

    def chat_messages(self, messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        if kwargs.get("tools") and self.script:
            name, args = self.script.pop(0)
            if name is None:
                return {"role": "assistant", "content": "고양이 그림을 그렸습니다. 파일은 genimage 폴더에 있습니다."}
            return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}
        return {"role": "assistant", "content": self.answer}


def _agent(tmp_path: Path, model: _Model) -> tuple[BrowserAgent, JobStore, _Gateway]:
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "outputs",
                          browser_enabled=True, browser_task_timeout_sec=60)
    store = JobStore(tmp_path / "jarvis.db")
    folder = tmp_path / "genimage"
    folder.mkdir()
    gateway = _Gateway(folder)
    return BrowserAgent(config, model, gateway, _Browser(), _Tools(), store, EventBus()), store, gateway


def test_the_bd51df44_run_counts_its_two_pictures(tmp_path: Path) -> None:
    answer = "마스코트 그림 2장을 그렸습니다. 파일 경로 · 씨앗은 아래와 같습니다. 씨앗 7 · 씨앗 42."
    model = _Model([("gen_image", {"name": "m", "prompt": "cute 3D figurine", "seed": 7}),
                    ("gen_image", {"name": "m", "prompt": "cute 3D figurine", "seed": 42})], answer)
    agent, store, gateway = _agent(tmp_path, model)
    job = store.create_job("chat", "agent", {"prompt": BD51})
    store.claim_next()
    result = agent.run(BD51, job_id=job["id"], origin="chat")
    items = result.plan["items"]
    assert [(item["kind"], item["met"]) for item in items] == [("artifact", True)], items
    assert result.verification["completion_state"] != "partial"
    assert "정면 목록만" not in result.answer
    assert "열 수 있는 산출물 없음" not in result.answer


def test_on_the_file_turn_its_own_picture_can_be_viewed_but_not_anothers(tmp_path: Path) -> None:
    other = tmp_path / "someone_else.png"
    other.write_bytes(b"\x89PNG")
    prompt = "그림 팩(gen_image)으로 고양이 그림 한 장 그리고, 그 그림 설명을 워드 문서로 만들어 줘."
    made = str(tmp_path / "genimage" / "mascot_s7.png")
    model = _Model([("gen_image", {"name": "cat", "prompt": "cat", "seed": 7}),
                    (None, {}),  # 도구 없이 한마디 → 워드가 남아 「파일 만들 차례」가 걸린다
                    ("local_view_image", {"paths": [made], "question": "무엇이 그려졌나"}),
                    ("local_view_image", {"paths": [str(other)], "question": "무엇이 그려졌나"}),
                    ("local_write_document", {"path": "설명.docx", "blocks": [{"type": "paragraph", "text": "고양이"}]})],
                   "고양이 그림과 설명 워드 문서를 만들었습니다.")
    agent, store, gateway = _agent(tmp_path, model)
    job = store.create_job("chat", "agent", {"prompt": prompt})
    store.claim_next()
    result = agent.run(prompt, job_id=job["id"], origin="chat")
    views = [args["paths"] for name, args in gateway.calls if name == "local_view_image"]
    assert views == [[made]], gateway.calls
    refused = [step for step in result.steps if step.get("tool") == "local_view_image" and step.get("error") == "not_this_stage"]
    assert len(refused) == 1 and refused[0]["arguments"]["paths"] == [str(other)]


# ── 3. 이미 입체로 그린 그림 ─────────────────────────────────────────────
def test_shade_range_both_ways(tmp_path: Path) -> None:
    flat = shade_range(_flat_sticker(tmp_path / "sticker.png"))
    solid = shade_range(_shaded_ball(tmp_path / "ball.png"))
    assert flat is not None and flat < SHADE_SOLID, flat
    assert solid is not None and solid >= SHADE_SOLID, solid
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"\x89PNG fake")
    assert shade_range(broken) is None


def _drawn_real(tmp_path: Path, kind: str) -> Path:
    image = _drawn(tmp_path, "plain")
    (_shaded_ball if kind == "solid" else _flat_sticker)(image)
    return image


def test_figure_on_a_plain_but_already_shaded_picture_bakes(tmp_path: Path) -> None:
    tools, _ = _tools(tmp_path)
    out = tools.gen_3d({"image_path": str(_drawn_real(tmp_path, "solid")), "intent": "figure"})
    assert out["ok"], out
    _wait(tools.runner, out["job_id"])


def test_figure_on_a_flat_sticker_is_still_sent_to_redraw(tmp_path: Path) -> None:
    tools, _ = _tools(tmp_path)
    out = tools.gen_3d({"image_path": str(_drawn_real(tmp_path, "flat")), "intent": "figure"})
    assert out["ok"] is False and out["error"] == "redraw_for_3d"


def test_without_intent_a_shaded_picture_still_asks_but_offers_baking_as_is(tmp_path: Path) -> None:
    tools, _ = _tools(tmp_path)
    image = _drawn_real(tmp_path, "solid")
    out = tools.gen_3d({"image_path": str(image)})
    assert out["error"] == "needs_intent"
    first = out["next"][0]
    assert first["tool"] == "gen_3d" and first["arguments"] == {"image_path": str(image), "intent": "figure"}
    assert not list((tmp_path / "out").glob("g3_*"))  # 굽지 않았다


def test_the_receipt_is_still_what_decides_whose_picture_it_is(tmp_path: Path) -> None:
    """출처가 손자리 plain 그림이 아니면 이 눈금은 안 쓴다(사람 그림 · for_3d 는 예전대로 굽는다)."""
    tools, _ = _tools(tmp_path)
    image = _drawn(tmp_path, "for_3d")
    _flat_sticker(image)
    out = tools.gen_3d({"image_path": str(image), "intent": "figure"})
    assert out["ok"], out
    _wait(tools.runner, out["job_id"])
    receipt = json.loads((image.parent / "receipt.json").read_text(encoding="utf-8"))
    assert receipt["purpose"] == "for_3d"
